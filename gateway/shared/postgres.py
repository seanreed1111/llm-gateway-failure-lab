"""Budgets and places in line that several copies of the gateway share."""

import asyncio
import contextlib
import random
import secrets
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from gateway.errors import LedgerDown
from gateway.until_heard import UntilHeard

# Two things here differ from SQLite, which lets only one writer in at a time.
# In Postgres, two statements that run at once can both see the last dollar. So each function takes the
# tenant's lock first, and only then looks: a statement sees everything committed before it began.
# The clock is the database's, so copies on machines with different clocks agree. It's clock_timestamp() and
# not now(), because now() stays at the moment before the wait for the lock.
TABLES = """
-- CREATE IF NOT EXISTS can still fail when two copies start together, so they take turns.
SELECT pg_advisory_xact_lock(hashtextextended('tables', 0));

CREATE TABLE IF NOT EXISTS spent (tenant text, day date, cost bigint NOT NULL, PRIMARY KEY (tenant, day));
CREATE TABLE IF NOT EXISTS hold (
    id bigint PRIMARY KEY,
    tenant text NOT NULL, day date NOT NULL, amount bigint NOT NULL, expires timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS hold_by_tenant ON hold (tenant, day);
CREATE TABLE IF NOT EXISTS place (
    id bigint PRIMARY KEY, tenant text NOT NULL, expires timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS place_by_tenant ON place (tenant);

CREATE OR REPLACE FUNCTION utc_day() RETURNS date LANGUAGE sql VOLATILE AS
    $$ SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date $$;

CREATE OR REPLACE FUNCTION take_money(
    number bigint, who text, wanted bigint, most bigint, hold_seconds float8
) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    today date;
    moment timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('money:' || who, 0));
    today := utc_day();
    moment := clock_timestamp();
    INSERT INTO hold (id, tenant, day, amount, expires)
    SELECT number, who, today, wanted, moment + make_interval(secs => hold_seconds)
    WHERE wanted
        + COALESCE((SELECT cost FROM spent WHERE tenant = who AND day = today), 0)
        + COALESCE((SELECT sum(amount) FROM hold WHERE tenant = who AND day = today AND expires > moment), 0)
        <= most;
    RETURN FOUND;
END $$;

CREATE OR REPLACE FUNCTION take_place(number bigint, who text, at_once bigint, hold_seconds float8)
RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    moment timestamptz;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('place:' || who, 0));
    moment := clock_timestamp();
    DELETE FROM place WHERE tenant = who AND expires <= moment;
    INSERT INTO place (id, tenant, expires)
    SELECT number, who, moment + make_interval(secs => hold_seconds)
    WHERE (SELECT count(*) FROM place WHERE tenant = who) < at_once;
    RETURN FOUND;
END $$;
"""

CONNECTIONS = 10  # for each copy of the gateway

# One statement, so nobody can look between the two halves and see neither the hold nor the cost.
SETTLE = """
WITH done AS (DELETE FROM hold WHERE id = $1 RETURNING tenant, day)
INSERT INTO spent (tenant, day, cost) SELECT tenant, day, $2 FROM done
ON CONFLICT (tenant, day) DO UPDATE SET cost = spent.cost + excluded.cost
"""


class MaybeDone(LedgerDown):
    """The statement was sent, and we don't know whether it ran."""


def new_number() -> int:
    """For a hold or a place. It's our choice, so we can undo it even when the database's reply gets lost."""
    return secrets.randbits(62)


class Postgres:
    """A few connections, opened when they are first needed. Every problem comes out as LedgerDown."""

    def __init__(self, url: str, patience: float = 3.0, rest_seconds: float = 1.0):
        self.url = url
        self.patience = patience  # seconds for one statement, so a hung database can't hang the gateway
        self.rest_seconds = rest_seconds
        self.rests_until = 0.0
        self.pool: asyncpg.Pool | None = None
        self.opening = asyncio.Lock()

    async def value(self, statement: str, *args: Any) -> Any:
        """Run one statement and return its first value."""
        self._stop_if_resting()
        was_sent = False
        try:
            async with asyncio.timeout(self.patience):
                pool = self.pool or await self._open()
                async with self._connection(pool) as connection:
                    was_sent = True
                    return await connection.fetchval(statement, *args)
        except Exception as error:  # asyncpg has errors of many families for a connection that breaks
            is_our_own_crowd = not was_sent and self._is_full()
            if isinstance(error, (OSError, TimeoutError)) and not is_our_own_crowd:
                # It can't be reached, or doesn't answer.
                # Asks wait in line for this. If each took the whole patience, the last would wait minutes.
                self.rests_until = time.monotonic() + self.rest_seconds
            raise (MaybeDone if was_sent else LedgerDown)(type(error).__name__) from error

    @asynccontextmanager
    async def _connection(self, pool: asyncpg.Pool) -> AsyncIterator[Any]:
        async with pool.acquire(timeout=self.patience) as connection:
            try:
                yield connection
            except asyncio.CancelledError:
                connection.terminate()  # or the pool would wait for a statement that may never end
                raise

    def _is_full(self) -> bool:
        return self.pool is not None and self.pool.get_size() - self.pool.get_idle_size() >= CONNECTIONS

    def _stop_if_resting(self) -> None:
        if time.monotonic() < self.rests_until:
            raise LedgerDown("Postgres didn't answer a moment ago")

    async def _open(self) -> asyncpg.Pool:
        async with self.opening:
            self._stop_if_resting()  # someone else may have tried while we waited
            if self.pool is None:
                pool = asyncpg.create_pool(
                    self.url,
                    min_size=0,
                    max_size=CONNECTIONS,
                    timeout=self.patience,
                    server_settings={
                        "application_name": "llm-gateway",
                        "default_transaction_isolation": "read committed",
                        # In milliseconds. Shorter than our patience, so the database gives up first.
                        "lock_timeout": str(int(self.patience * 600)),
                        "statement_timeout": str(int(self.patience * 800)),
                    },
                )
                await pool
                try:
                    async with self._connection(pool) as connection:
                        # Sent together, so it's one transaction, and the lock lasts until its end.
                        await connection.execute(TABLES)
                except BaseException:
                    pool.terminate()
                    raise
                self.pool = pool
            return self.pool

    async def close(self) -> None:
        if self.pool:
            with contextlib.suppress(
                Exception
            ):  # when it takes too long, the pool hangs up without a goodbye
                async with asyncio.timeout(self.patience):
                    await self.pool.close()
            self.pool = None


class PostgresLedger:
    def __init__(self, postgres: Postgres, hold_seconds: float):
        self.postgres = postgres
        self.hold_seconds = hold_seconds
        # Holds that may exist, and that nobody will use. The statement that makes one can still be
        # running, so the first wait lasts until Postgres must have ended it.
        self.unsure = UntilHeard[int](self._let_go, first_wait=postgres.patience)

    async def reserve(self, tenant: str, amount: int, limit: int) -> int | None:
        hold = new_number()
        try:
            is_held = await self.postgres.value(
                "SELECT take_money($1, $2, $3, $4, $5)", hold, tenant, amount, limit, self.hold_seconds
            )
        except (MaybeDone, asyncio.CancelledError):
            self.unsure.add(hold)
            raise
        return hold if is_held else None

    async def settle(self, hold: int, cost: int) -> None:
        """This also counts the cost of an ask that outlived its hold."""
        await self.postgres.value(SETTLE, hold, cost)

    async def _let_go(self, hold: int) -> None:
        await self.settle(hold, 0)

    async def spent_today(self, tenant: str) -> int:
        return await self.postgres.value(
            "SELECT COALESCE((SELECT cost FROM spent WHERE tenant = $1 AND day = utc_day()), 0)", tenant
        )

    async def close(self) -> None:
        await self.unsure.close()


class PostgresPlaces:
    """Each place is lent for a while, so the places of a copy that died come back by themselves."""

    def __init__(self, postgres: Postgres, at_once: int, hold_seconds: float):
        self.postgres = postgres
        self.at_once = at_once
        self.hold_seconds = hold_seconds
        self.first_in_line: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.left = UntilHeard[int](
            self._free, first_wait=postgres.patience
        )  # places that nobody uses any more

    async def take(self, tenant: str, seconds: float) -> int:
        until = time.monotonic() + seconds
        line = self.first_in_line[tenant]
        async with asyncio.timeout(seconds):
            await line.acquire()  # only one ask per tenant and copy goes on to bother the database
        try:
            while not await self._take_one(place := new_number(), tenant):
                if time.monotonic() >= until:
                    raise TimeoutError
                await asyncio.sleep(random.uniform(0.01, 0.05))  # uneven, so that no copy is always first
            return place
        finally:
            line.release()

    async def _take_one(self, place: int, tenant: str) -> bool:
        try:
            return await self.postgres.value(
                "SELECT take_place($1, $2, $3, $4)", place, tenant, self.at_once, self.hold_seconds
            )
        except (MaybeDone, asyncio.CancelledError):  # it may be ours all the same
            self.left.add(place)
            raise

    async def give_back(self, tenant: str, place: int) -> None:
        try:
            await self._free(place)
        except BaseException as error:
            self.left.add(place)
            if not isinstance(error, Exception):
                raise

    async def _free(self, place: int) -> None:
        await self.postgres.value("DELETE FROM place WHERE id = $1", place)

    async def close(self) -> None:
        await self.left.close()
