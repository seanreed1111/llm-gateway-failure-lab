"""Step 3: one deadline for the whole ask. OneAttempt enforces it, with two shorter limits of its own."""

import time

from gateway.types import Answer, Call, Next


class Deadline:
    def __init__(self, total: float):
        self.total = total

    async def __call__(self, call: Call, next: Next) -> Answer:
        return await next(call.but(deadline=time.monotonic() + self.total))
