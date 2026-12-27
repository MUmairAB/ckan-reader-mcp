"""What is sent to Ollama, and what is made of its answers. No Ollama takes part."""

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from eval.harness.agent import (
    Reply,
    RequestedCall,
    WatchedPortal,
    attempt_question,
    opening_messages,
)
from eval.harness.conditions import NO_TOOLS, SERVERS, attempt
from eval.harness.ollama import (
    ModelHostError,
    ModelSettings,
    OllamaModel,
    build_http_client,
    describe_model,
    host_version,
    loaded_models,
)
from eval.harness.questions import load_questions
from eval.harness.scoring import failure_label
from tests.harness.fake_models import FakeModel, says
from tests.support.recorded_answers import toronto_portal

pytestmark = pytest.mark.anyio
QUESTION = load_questions("development")[0]
MODEL = "tiny:1b-q4"
OPENING = opening_messages("Q?", "Answer it.")
SETTINGS = ModelSettings(context_tokens=1_000, reply_tokens=200)

type Handler = Callable[[httpx2.Request], httpx2.Response]


def chat(content: str = "", **more: Any) -> dict[str, Any]:
    """Build an answer in the shape Ollama documents, with fields nobody here reads."""
    message = {"role": "assistant", "content": content} | more.pop("message", {})
    counts = {"prompt_eval_count": 700, "eval_count": 20, "total_duration": 5_000_000}
    return {
        "model": MODEL,
        "created_at": "2026-12-25T12:00:00Z",
        "message": message,
        "done": True,
        "done_reason": "stop",
        **counts,
        **more,
    }


def answering(*answers: dict[str, Any] | httpx2.Response) -> tuple[Handler, list[dict[str, Any]]]:
    """Return a handler that gives these answers in turn, and the bodies it was sent."""
    waiting = list(answers)
    sent: list[dict[str, Any]] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert (request.method, request.url.path) == ("POST", "/api/chat")
        sent.append(json.loads(request.content))
        answer = waiting.pop(0)
        return answer if isinstance(answer, httpx2.Response) else httpx2.Response(200, json=answer)

    return handle, sent


async def reply_to(answer: dict[str, Any] | httpx2.Response) -> Reply:
    handle, _ = answering(answer)
    async with build_http_client(httpx2.MockTransport(handle)) as http:
        return await OllamaModel(http, MODEL, SETTINGS, seed=1).reply(OPENING, [])


def refused(status: int, reason: str) -> httpx2.Response:
    return httpx2.Response(status, json={"error": reason})


async def test_a_request_states_the_seed_and_the_room_and_forbids_shortening() -> None:
    handle, sent = answering(chat("ANSWER: 1"))
    async with build_http_client(httpx2.MockTransport(handle)) as http:
        await OllamaModel(http, MODEL, SETTINGS, seed=3).reply(OPENING, [])

    assert sent == [
        {
            "model": MODEL,
            "messages": OPENING,
            "stream": False,
            "truncate": False,
            "shift": False,
            "options": {"num_ctx": 1_000, "num_predict": 200, "seed": 3},
        }
    ]


@pytest.mark.parametrize("thinks", [True, False])
async def test_thinking_is_named_only_if_it_was_chosen(thinks: bool) -> None:
    handle, sent = answering(chat("ANSWER: 1"))
    settings = SETTINGS.model_copy(update={"thinks": thinks})
    async with build_http_client(httpx2.MockTransport(handle)) as http:
        await OllamaModel(http, MODEL, settings, seed=1).reply(OPENING, [])

    assert sent[0]["think"] is thinks


@pytest.mark.parametrize("condition", SERVERS)
async def test_a_model_in_ollama_is_told_what_any_other_model_is_told(condition: str) -> None:
    """The leakage tests look at what a fake model gets; this ties the real one to them."""
    fake = FakeModel(says("ANSWER: 0"))
    await attempt(condition, fake, QUESTION.question, toronto_portal())
    handle, sent = answering(chat("ANSWER: 0"))

    async with build_http_client(httpx2.MockTransport(handle)) as http:
        model = OllamaModel(http, MODEL, SETTINGS, seed=1)
        await attempt(condition, model, QUESTION.question, toronto_portal())

    (request,) = sent
    assert request["messages"] == fake.conversations[0]
    assert request["tools"] == fake.tools
    assert request.keys() == {
        "model",
        "messages",
        "tools",
        "stream",
        "truncate",
        "shift",
        "options",
    }


async def test_a_conversation_with_tool_calls_is_carried_on() -> None:
    asked = {"function": {"index": 0, "name": "search_datasets", "arguments": {"query": "trees"}}}
    handle, sent = answering(
        chat(message={"thinking": "Look first.", "tool_calls": [{"id": "call_1"} | asked]}),
        chat("Found it.\nANSWER: 12"),
    )
    async with build_http_client(httpx2.MockTransport(handle)) as http:
        model = OllamaModel(http, MODEL, SETTINGS, seed=1)
        transcript = await attempt("designed", model, "Where?", toronto_portal())

    assert [call.tool for call in transcript.calls] == ["search_datasets"]
    assert not transcript.calls[0].is_error
    assert transcript.final_message == "Found it.\nANSWER: 12"
    assert (transcript.prompt_tokens, transcript.reply_tokens) == (1_400, 40)
    assistant, result = sent[1]["messages"][-2:]
    assert assistant == {
        "role": "assistant",
        "content": "",
        "thinking": "Look first.",
        "tool_calls": [{"function": {"name": "search_datasets", "arguments": {"query": "trees"}}}],
    }
    assert result == {
        "role": "tool",
        "content": transcript.calls[0].result,
        "tool_name": "search_datasets",
    }


async def test_no_tools_are_named_if_there_are_none() -> None:
    handle, sent = answering(chat("ANSWER: 0"))
    async with build_http_client(httpx2.MockTransport(handle)) as http:
        model = OllamaModel(http, MODEL, SETTINGS, seed=1)
        await attempt(NO_TOOLS, model, "Where?", toronto_portal())

    assert "tools" not in sent[0]


@pytest.mark.parametrize(
    ("answer", "ran_out"),
    [
        (chat("cut", done_reason="length"), True),
        (chat("x", prompt_eval_count=980, eval_count=20), False),
        (chat("x", prompt_eval_count=981, eval_count=20), True),
        # One of the two engines never says that a conversation is over the size asked for.
        (chat("x", prompt_eval_count=20_000), True),
        (refused(400, "the prompt is longer than the context length currently available"), True),
        (refused(400, "input length (9 tokens) exceeds the model's maximum context length"), True),
        (refused(500, "the request exceeds the available context size, try increasing it"), True),
        (refused(500, "prediction aborted, token repeat limit reached"), True),
    ],
)
async def test_a_conversation_that_does_not_fit_is_noticed(
    answer: dict[str, Any] | httpx2.Response, ran_out: bool
) -> None:
    assert (await reply_to(answer)).ran_out_of_room is ran_out


@pytest.mark.parametrize(
    "reason",
    [
        "XML syntax error on line 4: element <function> closed by </parameter>",
        "EOF",
        "expected element type <function> but have <call>",
        "failed to parse JSON: unexpected end of JSON input",
        "empty function name",
        'llama-server returned invalid tool call arguments for "query_table": unexpected end',
        "expected 'call:' prefix",
        "expected '{' in tool call",
        "invalid arguments in call to tool \"query_table\": invalid character 'x'",
    ],
)
async def test_a_call_ollama_cannot_read_is_the_models_failure(reason: str) -> None:
    handle, _ = answering(refused(500, reason))
    async with build_http_client(httpx2.MockTransport(handle)) as http:
        model = OllamaModel(http, MODEL, SETTINGS, seed=1)
        transcript = await attempt("designed", model, QUESTION.question, toronto_portal())

    assert transcript.ended_in_unreadable_call
    assert failure_label(QUESTION, transcript, "Any title") == "malformed_tool_call"
    # The reason tells whether the model or the parser is to blame.
    assert (await reply_to(refused(500, reason))).host_said == reason


@pytest.mark.parametrize(
    "answer",
    [
        refused(500, "model runner has unexpectedly stopped"),
        refused(500, 'Post "http://127.0.0.1:50021/completion": EOF'),
        refused(500, "unexpected EOF"),
        refused(503, "server busy, please try again"),
        refused(404, "model 'tiny:1b-q4' not found"),
        httpx2.Response(502, text="<html>"),
        httpx2.Response(500, json=["no object"]),
        httpx2.Response(200, text="not json"),
        httpx2.Response(200, json={"done": True}),
        chat("half", done=False),
        httpx2.Response(302, headers={"location": "https://example.org/api/chat"}),
    ],
)
async def test_a_failure_of_the_host_is_no_reply(answer: dict[str, Any] | httpx2.Response) -> None:
    with pytest.raises(ModelHostError):
        await reply_to(answer)


@pytest.mark.parametrize(
    "error", [httpx2.ConnectError, httpx2.ReadTimeout, httpx2.RemoteProtocolError]
)
async def test_no_answer_is_a_failure_of_the_host(error: type[httpx2.TransportError]) -> None:
    def handle(_request: httpx2.Request) -> httpx2.Response:
        raise error("gone")

    async with build_http_client(httpx2.MockTransport(handle)) as http:
        with pytest.raises(ModelHostError, match=error.__name__):
            await OllamaModel(http, MODEL, SETTINGS, seed=1).reply([], [])


async def test_what_was_said_with_too_much_room_does_not_count() -> None:
    """The other engine refuses such a conversation, so a right answer there would be unfair."""
    asked = {"function": {"name": "search_datasets", "arguments": {"query": "trees"}}}
    answer = chat("ANSWER: 12", prompt_eval_count=20_000, message={"tool_calls": [asked]})

    assert await reply_to(answer) == Reply(
        ran_out_of_room=True, prompt_tokens=20_000, reply_tokens=20
    )


async def test_counts_that_are_missing_are_not_known() -> None:
    answer = chat("x")
    del answer["prompt_eval_count"], answer["eval_count"]

    reply = await reply_to(answer)

    assert (reply.prompt_tokens, reply.reply_tokens) == (None, None)


@pytest.mark.parametrize("ask", [host_version, loaded_models])
async def test_a_refusal_to_say_something_is_a_failure_of_the_host(
    ask: Callable[[httpx2.AsyncClient], Any],
) -> None:
    def refuse(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, json={"version": "0", "models": [], "error": "not now"})

    async with build_http_client(httpx2.MockTransport(refuse)) as http:
        with pytest.raises(ModelHostError, match="status 500, not now"):
            await ask(http)


async def test_only_this_machine_is_asked() -> None:
    async with build_http_client() as http:
        assert http.base_url.host == "127.0.0.1"
        assert not http.follow_redirects
        assert not http.trust_env


def installed(**shown: Any) -> Handler:
    """Answer for an Ollama with one local and one cloud model."""
    show = {
        "details": {
            "format": "gguf",
            "family": "tiny",
            "parameter_size": "1.0B",
            "quantization_level": "Q4_K_M",
            "runner": "ggml",
        },
        "parameters": "temperature                    1\ntop_p                          0.95\n"
        'stop                           "<|end|>"',
        "capabilities": ["completion", "tools", "thinking"],
    } | shown

    def handle(request: httpx2.Request) -> httpx2.Response:
        match request.url.path:
            case "/api/version":
                return httpx2.Response(200, json={"version": "0.40.25"})
            case "/api/ps":
                return httpx2.Response(200, json={"models": [{"name": "other:12b"}]})
            case "/api/tags":
                local = {"name": MODEL, "digest": "abc123", "size": 900}
                cloud = {"name": "big:cloud", "remote_host": "https://ollama.com:443"}
                other = {"name": "vast:cloud", "remote_model": "vast"}
                return httpx2.Response(200, json={"models": [local, cloud, other]})
            case "/api/show":
                assert json.loads(request.content) == {"model": MODEL}
                return httpx2.Response(200, json=show)
        raise AssertionError(request.url.path)

    return handle


async def test_an_installed_model_is_described() -> None:
    async with build_http_client(httpx2.MockTransport(installed())) as http:
        described = await describe_model(http, MODEL)

        assert await host_version(http) == "0.40.25"
        assert await loaded_models(http) == ["other:12b"]
    assert described.model_dump() == {
        "name": MODEL,
        "digest": "abc123",
        "size_bytes": 900,
        "format": "gguf",
        "engine": "ggml",
        "parameter_size": "1.0B",
        "quantization": "Q4_K_M",
        "sampling": {"temperature": "1", "top_p": "0.95"},
        "can_think": True,
    }


@pytest.mark.parametrize(
    ("name", "shown", "reason"),
    [
        ("tiny", {}, "is not installed, and nothing here downloads it"),
        ("big:cloud", {}, "runs in Ollama's cloud"),
        ("vast:cloud", {}, "runs in Ollama's cloud"),
        (MODEL, {"capabilities": ["completion"]}, "cannot call tools"),
    ],
)
async def test_a_model_that_cannot_be_used_is_refused(
    name: str, shown: dict[str, Any], reason: str
) -> None:
    async with build_http_client(httpx2.MockTransport(installed(**shown))) as http:
        with pytest.raises(ModelHostError, match=reason):
            await describe_model(http, name)


async def test_the_loop_ends_with_an_unreadable_call_and_keeps_what_came_before() -> None:
    asked = Reply(calls=(RequestedCall("search_datasets", {"query": "trees"}),))
    model = FakeModel(asked, Reply(has_unreadable_call=True))
    watched = WatchedPortal(toronto_portal())

    transcript = await attempt_question(model, "Where?", SERVERS["designed"](watched), watched)

    assert len(transcript.calls) == 1
    assert transcript.ended_in_unreadable_call
