"""Step 9: start with the cheapest model that might do, and move up when its answer fails the check."""

from collections.abc import Sequence

from gateway.errors import CheckFailed, ProviderFailure
from gateway.types import Answer, Call, Next, Target


class Route:
    def __init__(self, cheap_to_strong: Sequence[Target]):
        self.targets = cheap_to_strong

    async def __call__(self, call: Call, next: Next) -> Answer:
        start = len(self.targets) - 1 if call.task.looks_hard(call) else 0
        for target in self.targets[start:-1]:
            try:
                return await next(call.but(target=target))
            except CheckFailed as failure:
                call.trace.notes.append(f"{target.model}: {failure}")
            except ProviderFailure as failure:  # the cheap model and its backup are both down
                call.trace.notes.append(f"{target.model}: {type(failure).__name__}")
        return await next(call.but(target=self.targets[-1]))
