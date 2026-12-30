"""Step 6: a daily budget per tenant that holds when many requests arrive at once.

What is stored here is right for one copy of the gateway. gateway/shared/ is for several copies.
"""

import asyncio
import contextlib
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Protocol

from gateway.attempt import most_it_could_cost
from gateway.errors import BudgetSpent, LedgerDown, TooBusy
from gateway.types import Answer, Call, Next


class Ledger(Protocol):
    async def reserve(self, tenant: str, amount: int, limit: int) -> int | None:
        """Hold some money and return the hold's number, or None when it doesn't fit."""
        ...

    async def settle(self, hold: int, cost: int) -> None:
        """Swap the hold for the real cost, on the day the money was held. A second time changes nothing."""
        ...

    async def spent_today(self, tenant: str) -> int: ...


class Places(Protocol):
    async def take(self, tenant: str, seconds: float) -> int:
        """Wait for one of the tenant's places and return its number, or raise TimeoutError."""
        ...

    async def give_back(self, tenant: str, place: int) -> None: ...


class SqliteLedger:
    """For one copy of the gateway. PostgresLedger is for several."""

    def __init__(self, path: str, hold_seconds: float = 600, clock: Callable[[], float] = time.time):
        self.hold_seconds = hold_seconds  # longer than any ask, so only a crash leaves a hold to expire
        self.clock = clock
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS spent (tenant TEXT, day TEXT, cost INTEGER);"
            "CREATE TABLE IF NOT EXISTS hold"
            " (id INTEGER PRIMARY KEY, tenant TEXT, day TEXT, amount INTEGER, expires REAL);"
        )

    def _day(self) -> str:
        return datetime.fromtimestamp(self.clock(), UTC).date().isoformat()

    async def reserve(self, tenant: str, amount: int, limit: int) -> int | None:
        # One statement checks and takes the money, so two requests can't both see the last dollar.
        added = self.db.execute(
            """
            INSERT INTO hold (tenant, day, amount, expires)
            SELECT :tenant, :day, :amount, :now + :hold_seconds
            WHERE :amount
                + (SELECT COALESCE(SUM(cost), 0) FROM spent WHERE tenant = :tenant AND day = :day)
                + (SELECT COALESCE(SUM(amount), 0) FROM hold
                   WHERE tenant = :tenant AND day = :day AND expires > :now)
                <= :limit
            """,
            {
                "tenant": tenant,
                "day": self._day(),
                "amount": amount,
                "limit": limit,
                "now": self.clock(),
                "hold_seconds": self.hold_seconds,
            },
        )
        return added.lastrowid if added.rowcount == 1 else None

    async def settle(self, hold: int, cost: int) -> None:
        with self.db:  # both or neither: a failure in between rolls back
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("INSERT INTO spent SELECT tenant, day, ? FROM hold WHERE id = ?", (cost, hold))
            self.db.execute("DELETE FROM hold WHERE id = ?", (hold,))

    async def spent_today(self, tenant: str) -> int:
        row = self.db.execute(
            "SELECT COALESCE(SUM(cost), 0) FROM spent WHERE tenant = ? AND day = ?", (tenant, self._day())
        )
        return row.fetchone()[0]


class Budget:
    """Sits inside the retries, so every attempt has to find its own money."""

    def __init__(self, ledger: Ledger, daily_usd: Mapping[str, float], try_again_after: float = 1.0):
        self.ledger = ledger
        self.try_again_after = try_again_after  # seconds
        self.unsettled: dict[int, int] = {}  # what each hold really cost, when the ledger couldn't be told
        self.settling: asyncio.Task[None] | None = None
        self.limits = {tenant: int(usd * 1_000_000) for tenant, usd in daily_usd.items()}

    async def __call__(self, call: Call, next: Next) -> Answer:
        amount = most_it_could_cost(call)
        hold = await self._hold(call, amount)
        before = call.trace.cost
        try:
            return await next(call)
        finally:
            cost = call.trace.cost - before
            if cost > amount:
                call.trace.notes.append("an attempt cost more than was held for it")
            await self._settle(call, hold, cost)

    async def _settle(self, call: Call, hold: int, cost: int) -> None:
        try:
            await self.ledger.settle(hold, cost)
        except BaseException as error:
            # The money stays held for now, but a hold runs out. So keep telling the ledger until it hears us.
            self.unsettled[hold] = cost
            if self.settling is None or self.settling.done():
                self.settling = asyncio.create_task(self._settle_late())
            if not isinstance(error, Exception):
                raise
            call.trace.notes.append("the ledger failed to settle")  # and keep the answer

    async def _settle_late(self) -> None:
        while self.unsettled:
            await asyncio.sleep(self.try_again_after)
            with contextlib.suppress(Exception):
                await self._settle_all()

    async def _settle_all(self) -> None:
        for hold, cost in list(self.unsettled.items()):
            await self.ledger.settle(hold, cost)
            self.unsettled.pop(hold, None)

    async def close(self) -> None:
        """Before the ledger closes: one last try."""
        if self.settling:
            self.settling.cancel()
        with contextlib.suppress(Exception):
            await self._settle_all()

    async def _hold(self, call: Call, amount: int) -> int:
        limit = self.limits.get(call.tenant, 0)
        while True:
            try:
                hold = await self.ledger.reserve(call.tenant, amount, limit)
                if hold is not None:
                    return hold
                spent = await self.ledger.spent_today(call.tenant)
            except Exception as error:
                raise LedgerDown("the budget can't be read") from error
            if spent + amount > limit:
                raise BudgetSpent(f"{call.tenant} has no room left today")
            if call.seconds_left() <= 0:
                raise TooBusy(f"{call.tenant}'s other asks hold the rest of its money")
            await asyncio.sleep(0.02)  # the money is only held, so some of it will come back


class MemoryPlaces:
    """For one copy of the gateway: a waiting line in memory, first come, first served."""

    def __init__(self, at_once: int):
        self.lines: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(at_once))

    async def take(self, tenant: str, seconds: float) -> int:
        async with asyncio.timeout(seconds):
            await self.lines[tenant].acquire()
        return 0  # places in memory have no numbers

    async def give_back(self, tenant: str, place: int) -> None:
        self.lines[tenant].release()


class FairShare:
    """A few asks at once per tenant. The rest of that tenant's asks wait their turn."""

    def __init__(self, places: Places):
        self.places = places

    async def __call__(self, call: Call, next: Next) -> Answer:
        try:
            place = await self.places.take(call.tenant, call.seconds_left())
        except TimeoutError:
            raise TooBusy(f"{call.tenant} has too many asks waiting") from None
        try:
            return await next(call)
        finally:
            try:
                await self.places.give_back(call.tenant, place)
            except LedgerDown:  # keep the answer: a shared place runs out by itself
                call.trace.notes.append("a place in line wasn't given back")
