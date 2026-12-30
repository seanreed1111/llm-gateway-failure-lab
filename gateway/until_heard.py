"""For news that a database has to hear, even if it can't listen right now."""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable


class UntilHeard[News]:
    """Tells it again every second or so. Telling the same news twice has to be harmless."""

    def __init__(
        self, tell: Callable[[News], Awaitable[None]], try_again_after: float = 1.0, first_wait: float = 0.0
    ):
        self.tell = tell
        self.try_again_after = try_again_after
        self.first_wait = first_wait  # how old the news has to be before anyone hears it
        self.waiting: list[tuple[float, News]] = []  # and when it can first be told
        self.telling: asyncio.Task[None] | None = None

    def add(self, news: News) -> None:
        self.waiting.append((time.monotonic() + self.first_wait, news))
        if self.telling is None or self.telling.done():
            self.telling = asyncio.create_task(self._keep_telling())

    async def _keep_telling(self) -> None:
        while self.waiting:
            await asyncio.sleep(self.try_again_after)
            await self._tell([one for one in self.waiting if one[0] <= time.monotonic()])

    async def _tell(self, these: list[tuple[float, News]]) -> None:
        for one in these:
            with contextlib.suppress(Exception):  # the rest may still get through
                await self.tell(one[1])
                self.waiting.remove(one)

    async def close(self) -> None:
        """Two last tries, before the database is closed."""
        if self.telling:
            self.telling.cancel()
            await asyncio.wait([self.telling])
        await self._tell(list(self.waiting))
        if self.waiting:
            await asyncio.sleep(1.1)  # longer than Postgres.rest_seconds
            await self._tell(list(self.waiting))
