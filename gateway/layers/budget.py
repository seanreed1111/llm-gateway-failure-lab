"""Step 6: a daily budget per tenant that holds when many requests arrive at once."""

import asyncio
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
    def reserve(self, tenant: str, amount: int, limit: int) -> int | None: ...
    def settle(self, hold: int, cost: int) -> None: ...
    def spent_today(self, tenant: str) -> int: ...


class SqliteLedger:
    """Good for one gateway process. Several copies need one shared database, such as Postgres."""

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

    def reserve(self, tenant: str, amount: int, limit: int) -> int | None:
        """Hold some money and return the hold's number, or None when it doesn't fit."""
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

    def settle(self, hold: int, cost: int) -> None:
        """Swap the hold for the real cost, on the day the money was held."""
        with self.db:  # both or neither: a failure in between rolls back
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("INSERT INTO spent SELECT tenant, day, ? FROM hold WHERE id = ?", (cost, hold))
            self.db.execute("DELETE FROM hold WHERE id = ?", (hold,))

    def spent_today(self, tenant: str) -> int:
        row = self.db.execute(
            "SELECT COALESCE(SUM(cost), 0) FROM spent WHERE tenant = ? AND day = ?", (tenant, self._day())
        )
        return row.fetchone()[0]


class Budget:
    """Sits inside the retries, so every attempt has to find its own money."""

    def __init__(self, ledger: Ledger, daily_usd: Mapping[str, float]):
        self.ledger = ledger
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
            try:
                self.ledger.settle(hold, cost)
            except Exception:  # noqa: BLE001  keep the answer: the money stays held for now, which is the safe side
                call.trace.notes.append("the ledger failed to settle")

    async def _hold(self, call: Call, amount: int) -> int:
        limit = self.limits.get(call.tenant, 0)
        while True:
            try:
                hold = self.ledger.reserve(call.tenant, amount, limit)
                spent = self.ledger.spent_today(call.tenant)
            except Exception as error:
                raise LedgerDown("the budget can't be read") from error
            if hold is not None:
                return hold
            if spent + amount > limit:
                raise BudgetSpent(f"{call.tenant} has no room left today")
            if call.seconds_left() <= 0:
                raise TooBusy(f"{call.tenant}'s other asks hold the rest of its money")
            await asyncio.sleep(0.02)  # the money is only held, so some of it will come back


class FairShare:
    """A few asks at once per tenant. The rest of that tenant's asks wait their turn."""

    def __init__(self, at_once: int):
        self.places: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(at_once))

    async def __call__(self, call: Call, next: Next) -> Answer:
        places = self.places[call.tenant]
        try:
            async with asyncio.timeout(call.seconds_left()):
                await places.acquire()
        except TimeoutError:
            raise TooBusy(f"{call.tenant} has too many asks waiting") from None
        try:
            return await next(call)
        finally:
            places.release()
