"""Step 8: don't pay twice for the same question, and never share answers between tenants."""

import asyncio
import hashlib
import json
import time
from collections.abc import Sequence
from dataclasses import replace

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


class Cache:
    def __init__(self, keep_seconds: float, targets: Sequence[Target]):
        self.keep_seconds = keep_seconds
        self.targets = targets  # only these are kept, so a backup's answer goes when the outage does
        self.key = cache_key
        self.answers: dict[str, tuple[float, Answer]] = {}
        self.running: dict[str, asyncio.Task[Answer]] = {}

    async def __call__(self, call: Call, next: Next) -> Answer:
        if not call.task.may_be_cached:
            return await next(call)
        key = self.key(call, self.targets)
        while True:
            if (hit := self.answers.get(key)) and hit[0] > time.monotonic():
                return replace(hit[1], from_cache=True)
            if key not in self.running:  # we are the first to ask
                task = self.running[key] = asyncio.create_task(self._ask(key, call, next))
                task.add_done_callback(lambda t: t.cancelled() or t.exception())  # someone may have left
                return await asyncio.shield(task)  # goes on if this customer hangs up
            try:  # the same question is being asked right now, so share that answer
                return replace(await asyncio.shield(self.running[key]), from_cache=True)
            except (OutOfTime, TooBusy):  # the first customer's time ran out, not ours
                if call.seconds_left() <= 0:
                    raise

    async def _ask(self, key: str, call: Call, next: Next) -> Answer:
        try:
            answer = await next(call)  # a failed check raises, so only checked answers are kept
            if answer.target in self.targets:
                self.answers[key] = (time.monotonic() + self.keep_seconds, answer)
            return answer
        finally:
            del self.running[key]
