"""For news that a database has to hear, even if it can't listen right now."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable


class UntilHeard[News]:
    """Tells it again every second or so. Telling the same news twice has to be harmless."""

    def __init__(self, tell: Callable[[News], Awaitable[None]], try_again_after: float = 1.0):
        self.tell = tell
        self.try_again_after = try_again_after
        self.waiting: list[News] = []
        self.telling: asyncio.Task[None] | None = None

    def add(self, news: News) -> None:
        self.waiting.append(news)
        if self.telling is None or self.telling.done():
            self.telling = asyncio.create_task(self._keep_telling())

    async def _keep_telling(self) -> None:
        while self.waiting:
            await asyncio.sleep(self.try_again_after)
            with contextlib.suppress(Exception):
                await self._tell_all()

    async def _tell_all(self) -> None:
        while self.waiting:
            await self.tell(self.waiting[0])  # stays in the list when this fails
            del self.waiting[0]

    async def close(self) -> None:
        """One last try, before the database is closed."""
        if self.telling:
            self.telling.cancel()
            await asyncio.wait([self.telling])
        with contextlib.suppress(Exception):
            await self._tell_all()
