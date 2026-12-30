"""Step 4: try again, but only when it can help, and never in a crowd."""

import asyncio
import random
from collections import defaultdict

from gateway.errors import ProviderFailure
from gateway.settings import RetryRules
from gateway.types import Answer, Call, Next


class Retries:
    def __init__(self, rules: RetryRules):
        self.rules = rules
        # Spare retries per provider, shared by every tenant. An outage empties it, successes refill it.
        self.spare: dict[str, float] = defaultdict(lambda: rules.spare_retries)

    async def __call__(self, call: Call, next: Next) -> Answer:
        provider = call.target.provider
        for number in range(1, self.rules.tries + 1):
            try:
                answer = await next(call)
            except ProviderFailure as failure:
                if not failure.worth_retrying or number == self.rules.tries:
                    raise
                if self.spare[provider] < 1:
                    call.trace.notes.append("no spare retries")
                    raise
                wait = self._wait(number, failure.retry_after)
                if wait > self.rules.longest_wait or wait >= call.seconds_left():
                    raise  # waiting won't fit, so let the next layer try something else
                self.spare[provider] -= 1
                await asyncio.sleep(wait)
            else:
                full = self.rules.spare_retries
                self.spare[provider] = min(full, self.spare[provider] + self.rules.earned_per_success)
                return answer
        raise AssertionError("unreachable")

    def _wait(self, number: int, asked_for: float | None) -> float:
        longest = min(self.rules.longest_wait, self.rules.first_wait * 2 ** (number - 1))
        jitter = random.uniform(0, longest)
        return jitter if asked_for is None else asked_for + jitter / 4
