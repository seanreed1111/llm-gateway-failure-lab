"""The innermost part: one request to one model, timed, counted and read to its end."""

import asyncio
import math
import time
from collections.abc import AsyncIterator, Mapping

from gateway.errors import (
    CutOff,
    Declined,
    GatewayError,
    OutOfTime,
    ProviderFailure,
    ShapeMissed,
    TooSlow,
    Truncated,
)
from gateway.settings import BILLS_AFTER_HANG_UP, TimeLimits, price
from gateway.types import Answer, Attempt, Call, Done, Piece, Provider


def all_text(call: Call) -> str:
    return call.task.instructions(call.tenant) + str(call.facts) + call.message


def likely_tokens(text: str) -> int:
    """About four characters to a token in English. For counting what a provider didn't report."""
    return len(text) // 4 + 1


def most_it_could_cost(call: Call) -> int:
    """High on purpose: a token per byte, the price of writing it all to the cache, and a full-length answer."""
    tokens_in = math.ceil(1.25 * (len(all_text(call).encode()) + 500))
    return price(call.target.model, tokens_in, call.task.max_output)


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
    def __init__(self, providers: Mapping[str, Provider], limits: TimeLimits | None):
        self.providers = providers
        self.limits = limits  # None below step 3

    async def __call__(self, call: Call) -> Answer:
        if call.seconds_left() <= 0:
            raise OutOfTime("no time left to start")
        started = time.monotonic()
        parts: list[str] = []
        done: Done | None = None
        result, billed = "unfinished", True
        try:
            async for event in self._timed(self.providers[call.target.provider].stream(call), call):
                match event:
                    case Piece(text):
                        parts.append(text)
                    case Done():
                        done = event
            answer = Answer("".join(parts), must_be_finished(done).model, call.target)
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
            full = call.target.provider in BILLS_AFTER_HANG_UP
            tokens_out = call.task.max_output if full else likely_tokens("".join(parts))
        return Attempt(
            target=call.target,
            result=result,
            cost=price(call.target.model, tokens_in, tokens_out, cached),
            tokens_in=tokens_in + cached,
            tokens_out=tokens_out,
            seconds=took,
            model_answered=done.model if done else None,
        )

    async def _timed(self, events: AsyncIterator[Piece | Done], call: Call) -> AsyncIterator[Piece | Done]:
        if self.limits is None:
            async for event in events:
                yield event
            return
        waiting_for, limit = "the first sign of life", self.limits.first_sign
        while True:
            left = call.seconds_left()
            try:
                async with asyncio.timeout(max(0.0, min(limit, left))):
                    event = await anext(events)
            except StopAsyncIteration:
                return
            except TimeoutError:
                if left < limit:  # our clock ran out first
                    raise OutOfTime(f"no time left for {waiting_for}") from None
                raise TooSlow(f"gave up waiting for {waiting_for}") from None
            yield event
            waiting_for, limit = "more text", self.limits.gap
