"""A stand-in for two model providers. It speaks their real streaming formats over real HTTP on this machine,
and fails on command. Its answers are scripted: it says nothing about how a real model behaves."""

import asyncio
import json
import re
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

GETS_REFUNDS_RIGHT = {"claude-opus-5-6", "mistral-large-4-0"}  # the other models get them wrong


@dataclass(frozen=True)
class Weather:
    """What happens to one request. The default is a clear day."""

    status: int = 200
    retry_after: float | None = None
    silent_for: float = 0.0  # before the first event
    stalls_for: float = 0.0  # after half the answer
    stop: str | None = None  # another reason for stopping, such as max_tokens
    message: str = "stand-in failure"  # the words in an error reply
    cuts_off: bool = False  # drops the connection after half the answer
    ends_early: bool = False  # closes politely after half the answer, with no error
    answers_as: str | None = None  # another model answers
    says: dict | str | None = None  # a scripted answer
    works_for: float = 0.0  # normal thinking time


CLEAR = Weather()


@dataclass
class Standin:
    now: dict[str, Weather] = field(default_factory=dict)  # by provider, until changed
    queue: dict[str, deque[Weather]] = field(default_factory=dict)  # used first, one per request
    room_for: int = 10_000  # requests at once, across all tenants
    seen: list[tuple[str, str]] = field(default_factory=list)
    busy: int = 0
    most_at_once: int = 0
    charged: list[tuple[str, int, int]] = field(default_factory=list)  # model, tokens in, tokens out

    def next_weather(self, provider: str) -> Weather:
        waiting = self.queue.get(provider)
        return waiting.popleft() if waiting else self.now.get(provider, CLEAR)

    def calls(self, provider: str) -> int:
        return sum(1 for p, _ in self.seen if p == provider)


def scripted_answer(model: str, system: str, user: str) -> dict:
    if "Task: policy_question" in system:
        rule = "late" if "late" in user.lower() else "damaged" if "broken" in user.lower() else "returns"
        text = re.search(rf"- {rule}: (.+)", system)
        return {"rule": rule, "reply": f"Thanks for asking. {text[1] if text else ''}"}
    facts = json.loads(re.search(r"<facts>(.+?)</facts>", user)[1])  # type: ignore[index]
    if model not in GETS_REFUNDS_RIGHT:  # a confident mistake: the whole order for one cup
        return {
            "order_id": facts["order_id"],
            "rule": "damaged",
            "item": "blue cup",
            "refund_cents": facts["total_cents"],
            "reply": "I'm sorry! We'll refund your order, $84.00.",
        }
    return {
        "order_id": facts["order_id"],
        "rule": "damaged",
        "item": "blue cup",
        "refund_cents": facts["items"]["blue cup"],
        "reply": "I'm sorry about the chipped cup. We'd like to refund it, which is $19.00.",
    }


def make_app(state: Standin) -> FastAPI:
    app = FastAPI()

    async def answer(
        provider: str, body: dict, system: str, user: str, frame
    ) -> JSONResponse | StreamingResponse:
        weather = state.next_weather(provider)
        state.seen.append((provider, body["model"]))
        status = 429 if state.busy >= state.room_for else weather.status
        if status != 200:
            headers = {} if weather.retry_after is None else {"retry-after": str(weather.retry_after)}
            kind = {429: "rate_limit_error", 404: "not_found_error", 529: "overloaded_error"}.get(
                status, "api_error"
            )
            error = {"type": "error", "error": {"type": kind, "message": weather.message}}
            return JSONResponse(error, status, headers)
        said = weather.says if weather.says is not None else scripted_answer(body["model"], system, user)
        text = said if isinstance(said, str) else json.dumps(said)
        model = weather.answers_as or body["model"]

        tokens_in, tokens_out = len(system + user) // 4, len(text) // 4

        async def events() -> AsyncIterator[str]:
            state.busy += 1
            state.most_at_once = max(state.most_at_once, state.busy)
            try:
                await asyncio.sleep(weather.silent_for + weather.works_for)
                start, piece, end = frame(model, tokens_in, tokens_out, weather.stop)
                yield start
                chunks = [text[i : i + 24] for i in range(0, len(text), 24)]
                for number, chunk in enumerate(chunks):
                    if number == len(chunks) // 2:
                        await asyncio.sleep(weather.stalls_for)
                        if weather.cuts_off:
                            raise ConnectionResetError("stand-in cut the line")
                        if weather.ends_early:
                            return
                    yield piece(chunk)
            finally:
                state.busy -= 1
            state.charged.append((body["model"], tokens_in, tokens_out))  # only whole answers are charged
            yield end

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/weather/{provider}")
    async def change_weather(provider: str, request: Request) -> dict:
        state.now[provider] = Weather(**await request.json())
        return {"provider": provider, "weather": str(state.now[provider])}

    @app.get("/seen")
    async def seen() -> dict:
        """What the provider's side of the story is, for a drill that runs in another process."""
        return {
            "requests": state.seen,
            "busy": state.busy,
            "most_at_once": state.most_at_once,
            "charged": state.charged,
        }

    @app.post("/forget")
    async def forget() -> dict:
        """Clear skies and empty lists, between two parts of a drill."""
        state.now.clear()
        state.queue.clear()
        state.seen.clear()
        state.charged.clear()
        state.most_at_once = state.busy
        return {}

    @app.post("/v1/messages")
    async def claude(request: Request):
        body = await request.json()
        return await answer(
            "claude", body, body["system"][0]["text"], body["messages"][0]["content"], claude_frames
        )

    @app.post("/v1/chat/completions")
    async def mistral(request: Request):
        body = await request.json()
        system, user = (m["content"] for m in body["messages"])
        return await answer("mistral", body, system, user, mistral_frames)

    return app


def fresh_app() -> FastAPI:
    """For a container: uvicorn --factory standin.server:fresh_app"""
    return make_app(Standin())


def sse(name: str, **data) -> str:
    return f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n"


def claude_frames(model: str, tokens_in: int, tokens_out: int, stop: str | None):
    message = {
        "id": "msg_standin",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": tokens_in, "output_tokens": 1},
    }
    start = sse("message_start", message=message) + sse(
        "content_block_start", index=0, content_block={"type": "text", "text": ""}
    )
    end = (
        sse("content_block_stop", index=0)
        + sse(
            "message_delta",
            delta={"stop_reason": stop or "end_turn", "stop_sequence": None},
            usage={"output_tokens": tokens_out},
        )
        + sse("message_stop")
    )
    return start, lambda t: sse("content_block_delta", index=0, delta={"type": "text_delta", "text": t}), end


def mistral_frames(model: str, tokens_in: int, tokens_out: int, stop: str | None):
    def chunk(delta: dict, finish: str | None = None, **more) -> str:
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        return f"data: {json.dumps({'id': 'standin', 'model': model, 'choices': [choice], **more})}\n\n"

    usage = {"prompt_tokens": tokens_in, "completion_tokens": tokens_out}
    return (
        chunk({"role": "assistant", "content": ""}),
        lambda t: chunk({"content": t}),
        (chunk({"content": ""}, stop or "stop", usage=usage) + "data: [DONE]\n\n"),
    )


@asynccontextmanager
async def running(state: Standin) -> AsyncIterator[str]:
    """Serve the stand-in on a free local port and give back its address."""
    server = uvicorn.Server(uvicorn.Config(make_app(state), host="127.0.0.1", port=0, log_level="critical"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task
