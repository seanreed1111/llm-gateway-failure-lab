"""The innermost part: one request to one model, counted and read to its end."""

import time
from collections.abc import Mapping

from gateway.errors import (
    CutOff,
    Declined,
    GatewayError,
    ProviderFailure,
    ShapeMissed,
    Truncated,
)
from gateway.settings import price
from gateway.types import Answer, Attempt, Call, Done, Piece, Provider


def all_text(call: Call) -> str:
    return call.task.instructions(call.tenant) + str(call.facts) + call.message


def likely_tokens(text: str) -> int:
    """About four characters to a token in English. For counting what a provider didn't report."""
    return len(text) // 4 + 1


def must_be_finished(done: Done | None) -> Done:
    """HTTP 200 isn't enough, and neither is an ending. It has to be a normal ending."""
    if done is None:
        raise CutOff("the stream just stopped")
    match done.stop:
        case "end_turn" | "stop":
            return done
        case "refusal":
            raise Declined("the model declined this request")
        case "schema_enforcement_failed":
            raise ShapeMissed("the model never matched the schema")
        case _:
            raise Truncated(f"stopped by {done.stop}")


class OneAttempt:
    def __init__(self, providers: Mapping[str, Provider]):
        self.providers = providers

    async def __call__(self, call: Call) -> Answer:
        started = time.monotonic()
        parts: list[str] = []
        done: Done | None = None
        result, billed = "unfinished", True
        try:
            async for event in self.providers[call.target.provider].stream(call):
                match event:
                    case Piece(text):
                        parts.append(text)
                    case Done():
                        done = event
            answer = Answer("".join(parts), must_be_finished(done).model)
            result = "ok"
            return answer
        except GatewayError as error:
            result = type(error).__name__
            billed = bool(parts) or (isinstance(error, ProviderFailure) and error.maybe_billed)
            raise
        finally:
            call.trace.add(self._count(call, result, parts, done, time.monotonic() - started, billed=billed))

    def _count(
        self, call: Call, result: str, parts: list[str], done: Done | None, took: float, *, billed: bool
    ) -> Attempt:
        tokens_in = tokens_out = cached = 0
        if done:
            tokens_in, tokens_out, cached = done.tokens_in, done.tokens_out, done.tokens_cached
        elif billed:  # no usage report came, so guess
            tokens_in = likely_tokens(all_text(call))
            tokens_out = likely_tokens("".join(parts))
        return Attempt(
            target=call.target,
            result=result,
            cost=price(call.target.model, tokens_in, tokens_out, cached),
            tokens_in=tokens_in + cached,
            tokens_out=tokens_out,
            seconds=took,
            model_answered=done.model if done else None,
        )
