"""Talk to a language model that Ollama runs on this machine.

Written from the documentation and the source of Ollama 0.40.25. Three things
there shape this module:

- A conversation that is too long is shortened without a word unless the
  request says otherwise, and one of its two engines does not keep to the
  context size asked for. So shortening is turned off, and the size is checked
  here from the token counts as well.
- A tool call that Ollama cannot read, and a reply that repeats itself without
  end, are answered with status 500. Those are failures of the model and not of
  its host, so they are replies here and not errors.
- Some model names stand for models in Ollama's cloud. They are refused:
  nothing an evaluation sends leaves this machine.

Nothing here downloads a model.
"""

import re
from collections.abc import Sequence
from typing import Any

import httpx2
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from eval.harness.agent import Message, Reply, RequestedCall

ADDRESS = "http://127.0.0.1:11434"
CONNECT_SECONDS = 5.0
# A reply is sent only when it is complete, and a slow machine can need minutes.
REPLY_SECONDS = 900.0
# How the two engines say that a conversation does not fit.
TOO_LONG = re.compile(r"context (?:length|size)|available context", re.IGNORECASE)
# How the parsers of the models' tool calls say that they cannot read one. "EOF"
# is the whole text for a call without a function in it. A connection that ends
# says more than that.
UNREADABLE_CALL = re.compile(
    r"^(?:EOF$|XML syntax error|expected element type|expected '"
    r"|invalid arguments in call to tool|failed to parse JSON|empty function name"
    r"|llama-server returned invalid tool call arguments)"
)
# One of the two engines stops a reply that says the same thing over and over.
# In the other such a reply goes on until its room is used up.
ENDLESS = re.compile(r"token repeat limit reached")
CUT_OFF = "length"


class ModelHostError(Exception):
    """Ollama did not answer, or answered in a way that says nothing about the model."""


class ModelSettings(BaseModel):
    """What a request states about how the model is to run. Sampling is left as shipped."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    context_tokens: int = Field(default=16_384, gt=0)
    reply_tokens: int = Field(default=4_096, gt=0)
    thinks: bool | None = None


class ModelDescription(BaseModel):
    """Which weights a name stands for on this machine, and how they are shipped."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    digest: str
    size_bytes: int
    format: str
    engine: str
    parameter_size: str
    quantization: str
    sampling: dict[str, str]
    can_think: bool


class _Payload(BaseModel):
    """Part of an answer of Ollama; what is not named is ignored."""

    model_config = ConfigDict(extra="ignore")


class _Function(_Payload):
    name: str
    arguments: Any = None


class _Call(_Payload):
    function: _Function


class _Message(_Payload):
    content: str = ""
    thinking: str = ""
    tool_calls: list[_Call] | None = None


class _Chat(_Payload):
    message: _Message
    done: bool
    done_reason: str = ""
    prompt_eval_count: int = Field(default=0, ge=0)
    eval_count: int = Field(default=0, ge=0)


class _Details(_Payload):
    format: str = ""
    parameter_size: str = ""
    quantization_level: str = ""
    runner: str = ""


class _Installed(_Payload):
    name: str
    digest: str = ""
    size: int = 0
    remote_host: str = ""
    remote_model: str = ""


class _Models(_Payload):
    models: list[_Installed]


class _Shown(_Payload):
    details: _Details
    parameters: str = ""
    capabilities: list[str] = []


class _Version(_Payload):
    version: str


def build_http_client(transport: httpx2.AsyncBaseTransport | None = None) -> httpx2.AsyncClient:
    """Return a client for the Ollama on this machine, whatever proxy the environment names."""
    return httpx2.AsyncClient(
        base_url=ADDRESS,
        timeout=httpx2.Timeout(REPLY_SECONDS, connect=CONNECT_SECONDS),
        trust_env=False,
        follow_redirects=False,
        transport=transport,
    )


async def _send(http: httpx2.AsyncClient, path: str, body: Message | None) -> httpx2.Response:
    try:
        if body is None:
            return await http.get(path)
        return await http.post(path, json=body)
    except httpx2.HTTPError as error:
        raise ModelHostError(f"Ollama did not answer {path}: {type(error).__name__}") from error


async def _ask[Payload: BaseModel](
    http: httpx2.AsyncClient, path: str, payload: type[Payload], body: Message | None = None
) -> Payload:
    """Return what Ollama answers on one of its paths, or raise."""
    response = await _send(http, path, body)
    if response.status_code != 200:
        raise ModelHostError(f"Ollama refused {path}: {_said(response)}")
    return _read(response, payload)


def _read[Payload: BaseModel](response: httpx2.Response, payload: type[Payload]) -> Payload:
    try:
        return payload.model_validate_json(response.content)
    except ValidationError as error:
        raise ModelHostError(f"Ollama's answer cannot be read: {error}") from error


def _said(response: httpx2.Response) -> str:
    """Return the reason Ollama gives with a refusal."""
    try:
        reason = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        reason = "no reason given"
    return f"status {response.status_code}, {reason}"


async def host_version(http: httpx2.AsyncClient) -> str:
    """Return the version of the running Ollama."""
    return (await _ask(http, "/api/version", _Version)).version


async def loaded_models(http: httpx2.AsyncClient) -> list[str]:
    """Return the names of the models Ollama holds in memory, whoever asked for them."""
    return [model.name for model in (await _ask(http, "/api/ps", _Models)).models]


async def describe_model(http: httpx2.AsyncClient, name: str) -> ModelDescription:
    """Return what a model's full name stands for; refuse one that is not on this machine."""
    installed = {model.name: model for model in (await _ask(http, "/api/tags", _Models)).models}
    if name not in installed:
        raise ModelHostError(
            f"{name} is not installed, and nothing here downloads it. "
            f"Installed: {', '.join(sorted(installed)) or 'none'}"
        )
    if installed[name].remote_host or installed[name].remote_model:
        raise ModelHostError(f"{name} runs in Ollama's cloud and not on this machine")
    shown = await _ask(http, "/api/show", _Shown, {"model": name})
    lines = [line.split(maxsplit=1) for line in shown.parameters.splitlines() if line.strip()]
    if "tools" not in shown.capabilities:
        raise ModelHostError(f"{name} cannot call tools")
    return ModelDescription(
        name=name,
        digest=installed[name].digest,
        size_bytes=installed[name].size,
        format=shown.details.format,
        engine=shown.details.runner or "unknown",
        parameter_size=shown.details.parameter_size,
        quantization=shown.details.quantization_level,
        # Stop words belong to the model's template, not to its sampling.
        sampling={line[0]: line[1] for line in lines if len(line) == 2 and line[0] != "stop"},
        can_think="thinking" in shown.capabilities,
    )


class OllamaModel:
    """A model as the agent loop needs it: it continues a conversation, with one seed."""

    def __init__(
        self, http: httpx2.AsyncClient, name: str, settings: ModelSettings, seed: int
    ) -> None:
        self._http = http
        self._name = name
        self._settings = settings
        self._seed = seed

    def _request(self, messages: Sequence[Message], tools: Sequence[Message]) -> Message:
        body: Message = {
            "model": self._name,
            "messages": list(messages),
            "stream": False,
            "truncate": False,
            "shift": False,
            "options": {
                "num_ctx": self._settings.context_tokens,
                "num_predict": self._settings.reply_tokens,
                "seed": self._seed,
            },
        }
        if tools:
            body["tools"] = list(tools)
        if self._settings.thinks is not None:
            body["think"] = self._settings.thinks
        return body

    async def load(self) -> None:
        """Have the model read into memory, so that the first question does not wait for it."""
        await _ask(self._http, "/api/chat", _Payload, self._request([], []))

    async def reply(self, messages: Sequence[Message], tools: Sequence[Message]) -> Reply:
        """Return the model's next reply. Raises `ModelHostError` if the host failed."""
        response = await _send(self._http, "/api/chat", self._request(messages, tools))
        if response.status_code != 200:
            reason = _said(response).partition(", ")[2]
            if TOO_LONG.search(reason) or ENDLESS.search(reason):
                return Reply(ran_out_of_room=True, host_said=reason)
            if UNREADABLE_CALL.search(reason):
                return Reply(has_unreadable_call=True, host_said=reason)
            raise ModelHostError(f"Ollama refused the conversation: {_said(response)}")
        chat = _read(response, _Chat)
        if not chat.done:
            raise ModelHostError("Ollama's answer is not complete")
        prompt_tokens, reply_tokens = chat.prompt_eval_count or None, chat.eval_count or None
        if chat.prompt_eval_count + chat.eval_count > self._settings.context_tokens:
            # The other engine would have refused this. What the model said with
            # more room than it was allowed does not count.
            return Reply(
                ran_out_of_room=True, prompt_tokens=prompt_tokens, reply_tokens=reply_tokens
            )
        return Reply(
            content=chat.message.content,
            calls=tuple(
                RequestedCall(call.function.name, call.function.arguments)
                for call in chat.message.tool_calls or ()
            ),
            thinking=chat.message.thinking,
            ran_out_of_room=chat.done_reason == CUT_OFF,
            prompt_tokens=prompt_tokens,
            reply_tokens=reply_tokens,
        )
