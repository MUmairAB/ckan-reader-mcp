"""An Ollama in memory whose model follows the scripted callers."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2

from eval.harness.agent import RequestedCall
from eval.harness.questions import load_questions
from eval.harness.scripted import CALLERS
from tests.support.recorded_answers import SNAPSHOT_DIRECTORY

MODEL = "tiny:1b-q4"
DIGEST = "d1" * 32
QUESTIONS = {question.question: question for question in load_questions("development")}


def run_command(out: Path, condition: str, *more: str) -> list[str]:
    """Return the arguments that run the model of this Ollama over the recorded portal."""
    return [
        *("--model", MODEL, "--condition", condition, "--snapshot", str(SNAPSHOT_DIRECTORY)),
        *("--out", str(out), "--transcripts", str(out.parent / "transcripts"), *more),
    ]


type Spoils = Callable[[str, str, int], str | None]


def nothing_spoiled(_condition: str, _question: str, _seed: int) -> str | None:
    """Let every caller answer."""
    return None


class FakeOllama:
    """Answers the paths the harness uses.

    The model makes the calls of a question's scripted caller. `spoils` can
    give it another final message for a condition, a question and a seed.
    """

    def __init__(self, spoils: Spoils = nothing_spoiled) -> None:
        self.spoils = spoils
        self.loaded: list[str] = []
        self.chats: list[dict[str, Any]] = []
        # Statuses to answer the next conversations with, instead of a reply.
        self.failures: list[int] = []
        # Messages to answer with before the scripted callers are asked.
        self.says: list[dict[str, Any]] = []

    def client(self, _transport: object = None) -> httpx2.AsyncClient:
        """Return a client that reaches this Ollama and nothing else."""
        return httpx2.AsyncClient(
            base_url="http://127.0.0.1:11434", transport=httpx2.MockTransport(self.handle)
        )

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Answer one request."""
        body = json.loads(request.content) if request.content else {}
        match request.url.path:
            case "/api/version":
                return httpx2.Response(200, json={"version": "0.40.25"})
            case "/api/ps":
                return httpx2.Response(200, json={"models": [{"name": n} for n in self.loaded]})
            case "/api/tags":
                model = {"name": MODEL, "digest": DIGEST, "size": 900}
                return httpx2.Response(200, json={"models": [model]})
            case "/api/show":
                details = {
                    "format": "gguf",
                    "parameter_size": "1.0B",
                    "quantization_level": "Q4_K_M",
                    "runner": "ggml",
                }
                shown = {"details": details, "parameters": "top_k   20", "capabilities": ["tools"]}
                return httpx2.Response(200, json=shown)
            case "/api/chat":
                return self._chat(body)
        return httpx2.Response(404, json={"error": "not found"})

    def _chat(self, body: dict[str, Any]) -> httpx2.Response:
        self.chats.append(body)
        if not body["messages"]:
            self.loaded = [body["model"]]
            return httpx2.Response(200, json={"done": True, "done_reason": "load"})
        if self.failures:
            return httpx2.Response(self.failures.pop(0), json={"error": "the runner stopped"})
        counts = {"prompt_eval_count": 1_000, "eval_count": 10}
        if self.says:
            answer = {"message": self.says.pop(0), "done": True, "done_reason": "stop", **counts}
            return httpx2.Response(200, json=answer)
        question = QUESTIONS[body["messages"][1]["content"]]
        offered = [tool["function"]["name"] for tool in body.get("tools", [])]
        condition = {"ckan_api": "passthrough"}.get(offered[0], "designed") if offered else "none"
        results = [each["content"] for each in body["messages"] if each["role"] == "tool"]
        message: dict[str, Any] = {"role": "assistant", "content": "ANSWER: unknown"}
        if offered:
            step = next_step(condition, question.id, results)
            if isinstance(step, RequestedCall):
                call = {"function": {"name": step.tool, "arguments": step.arguments}}
                message = {"role": "assistant", "content": "", "tool_calls": [call]}
            else:
                spoiled = self.spoils(condition, question.id, body["options"]["seed"])
                message["content"] = f"ANSWER: {step}" if spoiled is None else spoiled
        answer = {"message": message, "done": True, "done_reason": "stop", **counts}
        return httpx2.Response(200, json=answer)


def next_step(condition: str, question: str, results: list[str]) -> Any:
    """Return a caller's next call after these results, or its answer once it is done."""
    script = CALLERS[condition][question]()
    try:
        step: Any = next(script)
        for result in results:
            step = script.send(result)
    except StopIteration as finished:
        return finished.value
    return step
