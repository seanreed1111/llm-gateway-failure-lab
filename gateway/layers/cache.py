"""Step 8: don't pay twice for the same question, and never share answers between tenants."""

import asyncio
import hashlib
import json
import time
from collections.abc import Sequence
from dataclasses import replace
from typing import Protocol

from pydantic import BaseModel, ValidationError

from gateway.errors import OutOfTime, TooBusy
from gateway.types import Answer, Call, Next, Target


def cache_key(call: Call, targets: Sequence[Target]) -> str:
    """Everything that could change the answer belongs in here. The tenant comes first."""
    parts = [
        call.tenant,
        call.task.name,
        call.task.prompt_version,
        call.task.instructions(call.tenant),
        [target.model for target in targets],
        call.facts,
        " ".join(call.message.casefold().split()),
    ]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class AnswerStore(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def put(self, key: str, answer: str, keep_seconds: float) -> None: ...


class MemoryAnswers:
    """For one copy of the gateway. It never shrinks. ValkeyAnswers is shared, and has a size limit."""

    def __init__(self) -> None:
        self.kept: dict[str, tuple[float, str]] = {}

    async def get(self, key: str) -> str | None:
        until, answer = self.kept.get(key, (0.0, None))
        return answer if until > time.monotonic() else None

    async def put(self, key: str, answer: str, keep_seconds: float) -> None:
        self.kept[key] = (time.monotonic() + keep_seconds, answer)


class KeptAnswer(BaseModel):
    """An answer as text, because a store outside this process can't hold Python objects."""

    text: str
    model: str
    target: Target
    is_checked: bool


def packed(answer: Answer) -> str:
    kept = KeptAnswer(
        text=answer.text, model=answer.model, target=answer.target, is_checked=answer.output is not None
    )
    return kept.model_dump_json()


def unpacked(kept: str, call: Call) -> Answer | None:
    """None when it can't be read, such as an answer kept by another version of the app."""
    try:
        it = KeptAnswer.model_validate_json(kept)
        output = call.task.output.model_validate_json(it.text) if it.is_checked else None
    except ValidationError:
        return None
    return Answer(it.text, it.model, it.target, output, from_cache=True)


class Cache:
    def __init__(self, store: AnswerStore, keep_seconds: float, targets: Sequence[Target]):
        self.store = store
        self.keep_seconds = keep_seconds
        self.targets = targets  # only these are kept, so a backup's answer goes when the outage does
        self.key = cache_key
        self.running: dict[str, asyncio.Task[Answer]] = {}  # each copy of the gateway has its own

    async def __call__(self, call: Call, next: Next) -> Answer:
        if not call.task.may_be_cached:
            return await next(call)
        key = self.key(call, self.targets)
        while True:
            if key not in self.running:  # we are the first to ask
                task = self.running[key] = asyncio.create_task(self._find_or_ask(key, call, next))
                task.add_done_callback(lambda t: t.cancelled() or t.exception())  # someone may have left
                return await asyncio.shield(task)  # goes on if this customer hangs up
            try:  # the same question is being asked right now, so share that answer
                return replace(await asyncio.shield(self.running[key]), from_cache=True)
            except (OutOfTime, TooBusy):  # the first customer's time ran out, not ours
                if call.seconds_left() <= 0:
                    raise

    async def _find_or_ask(self, key: str, call: Call, next: Next) -> Answer:
        try:
            if found := await self._find(key, call):
                return found
            answer = await next(call)  # a failed check raises, so only checked answers are kept
            if answer.target in self.targets:
                await self._keep(key, call, answer)
            return answer
        finally:
            del self.running[key]

    # Nobody's answer depends on the cache. So when it's down, ask as if it weren't there.

    async def _find(self, key: str, call: Call) -> Answer | None:
        try:
            kept = await self.store.get(key)
        except Exception:  # noqa: BLE001  whatever went wrong, the models can still answer
            call.trace.notes.append("the cache couldn't be read")
            return None
        return unpacked(kept, call) if kept else None

    async def _keep(self, key: str, call: Call, answer: Answer) -> None:
        try:
            await self.store.put(key, packed(answer), self.keep_seconds)
        except Exception:  # noqa: BLE001  the answer is still good
            call.trace.notes.append("the answer couldn't be kept")
