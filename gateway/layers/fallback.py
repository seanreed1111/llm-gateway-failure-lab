"""Step 5: stop asking a sick model, and ask another one instead."""

import time
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from gateway.errors import BreakerOpen, ProviderFailure
from gateway.settings import BreakerRules
from gateway.types import Answer, Call, Next, Target


@dataclass
class Health:
    failures: int = 0
    rests_until: float = 0.0
    is_being_tested: bool = False


class Breaker:
    """After a few failures in a row, fail at once for a while. Then let one request through to test."""

    def __init__(self, rules: BreakerRules):
        self.rules = rules
        self.health: dict[Target, Health] = defaultdict(Health)

    async def __call__(self, call: Call, next: Next) -> Answer:
        health = self.health[call.target]
        is_test = False
        if health.failures >= self.rules.failures:
            if time.monotonic() < health.rests_until or health.is_being_tested:
                raise BreakerOpen(f"{call.target.model} is resting")
            health.is_being_tested = is_test = True
        try:
            answer = await next(call)
        except ProviderFailure as failure:
            if failure.counts_against_health:
                health.failures += 1
                health.rests_until = time.monotonic() + self.rules.rest_seconds
            raise
        else:
            health.failures = 0
            return answer
        finally:
            if is_test:
                health.is_being_tested = False


class Fallback:
    def __init__(self, backup_for: Mapping[Target, Target]):
        self.backup_for = backup_for

    async def __call__(self, call: Call, next: Next) -> Answer:
        try:
            return await next(call)
        except ProviderFailure as failure:
            backup = self.backup_for.get(call.target)
            if backup is None or call.seconds_left() <= 0:
                raise
            call.trace.notes.append(f"fell back to {backup.model} after {type(failure).__name__}")
            return await next(call.but(target=backup))
