"""Budgets and places in line that several copies of the gateway share."""

import asyncio
import random
import time
from collections import defaultdict
from typing import Any

import asyncpg

from gateway.errors import LedgerDown

# Two things here differ from SQLite, which lets only one writer in at a time.
# In Postgres, two statements that run at once can both see the last dollar. So each function takes the
# tenant's lock first, and only then looks: a statement sees everything committed before it began.
# The clock is the database's, so copies on machines with different clocks agree. It's clock_timestamp() and
# not now(), because now() stays at the moment before the wait for the lock.
TABLES = """
CREATE TABLE IF NOT EXISTS spent (tenant text, day date, cost bigint NOT NULL, PRIMARY KEY (tenant, day));
CREATE TABLE IF NOT EXISTS hold (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant text NOT NULL, day date NOT NULL, amount bigint NOT NULL, expires timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS hold_by_tenant ON hold (tenant, day);
CREATE TABLE IF NOT EXISTS place (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant text NOT NULL, expires timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS place_by_tenant ON place (tenant);

CREATE OR REPLACE FUNCTION utc_day() RETURNS date LANGUAGE sql VOLATILE AS
    $$ SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date $$;

CREATE OR REPLACE FUNCTION take_money(who text, wanted bigint, most bigint, hold_seconds float8)
RETURNS bigint LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    today date;
    moment timestamptz;
    number bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('money:' || who, 0));
    today := utc_day();
    moment := clock_timestamp();
    INSERT INTO hold (tenant, day, amount, expires)
    SELECT who, today, wanted, moment + make_interval(secs => hold_seconds)
    WHERE wanted
        + COALESCE((SELECT cost FROM spent WHERE tenant = who AND day = today), 0)
        + COALESCE((SELECT sum(amount) FROM hold WHERE tenant = who AND day = today AND expires > moment), 0)
        <= most
    RETURNING id INTO number;
    RETURN number;
END $$;

CREATE OR REPLACE FUNCTION take_place(who text, at_once bigint, hold_seconds float8)
RETURNS bigint LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    moment timestamptz;
    number bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('place:' || who, 0));
    moment := clock_timestamp();
    DELETE FROM place WHERE tenant = who AND expires <= moment;
    INSERT INTO place (tenant, expires)
    SELECT who, moment + make_interval(secs => hold_seconds)
    WHERE (SELECT count(*) FROM place WHERE tenant = who) < at_once
    RETURNING id INTO number;
    RETURN number;
END $$;
"""

# One statement, so nobody can look between the two halves and see neither the hold nor the cost.
SETTLE = """
WITH done AS (DELETE FROM hold WHERE id = $1 RETURNING tenant, day)
INSERT INTO spent (tenant, day, cost) SELECT tenant, day, $2 FROM done
ON CONFLICT (tenant, day) DO UPDATE SET cost = spent.cost + excluded.cost
"""


class Postgres:
    """A few connections, opened when they are first needed. Every problem comes out as LedgerDown."""

    def __init__(self, url: str, patience: float = 3.0):
        self.url = url
        self.patience = patience  # seconds for each step, so a hung database can't hang the gateway
        self.pool: asyncpg.Pool | None = None
        self.opening = asyncio.Lock()

    async def value(self, statement: str, *args: Any) -> Any:
        """Run one statement and return its first value."""
        try:
            pool = self.pool or await self._open()
            async with pool.acquire(timeout=self.patience) as connection:
                return await connection.fetchval(statement, *args, timeout=self.patience)
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as error:
            raise LedgerDown(type(error).__name__) from error

    async def _open(self) -> asyncpg.Pool:
        async with self.opening:
            if self.pool is None:
                milliseconds = str(int(self.patience * 1000))
                pool = asyncpg.create_pool(
                    self.url,
                    min_size=0,
                    max_size=10,
                    timeout=self.patience,
                    server_settings={
                        "application_name": "llm-gateway",
                        "default_transaction_isolation": "read committed",
                        "lock_timeout": milliseconds,
                        "statement_timeout": milliseconds,
                    },
                )
                await pool
                try:
                    async with pool.acquire(timeout=self.patience) as connection, connection.transaction():
                        # CREATE IF NOT EXISTS can still fail when two copies start together, so take turns.
                        await connection.execute(
                            "SELECT pg_advisory_xact_lock(hashtextextended('tables', 0))"
                        )
                        await connection.execute(TABLES)
                except BaseException:
                    pool.terminate()
                    raise
                self.pool = pool
            return self.pool

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()
            self.pool = None


class PostgresLedger:
    def __init__(self, postgres: Postgres, hold_seconds: float):
        self.postgres = postgres
        self.hold_seconds = hold_seconds

    async def reserve(self, tenant: str, amount: int, limit: int) -> int | None:
        return await self.postgres.value(
            "SELECT take_money($1, $2, $3, $4)", tenant, amount, limit, self.hold_seconds
        )

    async def settle(self, hold: int, cost: int) -> None:
        """This also counts the cost of an ask that outlived its hold."""
        await self.postgres.value(SETTLE, hold, cost)

    async def spent_today(self, tenant: str) -> int:
        return await self.postgres.value(
            "SELECT COALESCE((SELECT cost FROM spent WHERE tenant = $1 AND day = utc_day()), 0)", tenant
        )


class PostgresPlaces:
    """Each place is lent for a while, so the places of a copy that died come back by themselves."""

    def __init__(self, postgres: Postgres, at_once: int, hold_seconds: float):
        self.postgres = postgres
        self.at_once = at_once
        self.hold_seconds = hold_seconds
        self.first_in_line: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def take(self, tenant: str, seconds: float) -> int:
        until = time.monotonic() + seconds
        line = self.first_in_line[tenant]
        async with asyncio.timeout(seconds):
            await line.acquire()  # only one ask per tenant and copy goes on to bother the database
        try:
            while True:
                # Never cut this short with a timeout: the place could be taken and nobody would know.
                place = await self.postgres.value(
                    "SELECT take_place($1, $2, $3)", tenant, self.at_once, self.hold_seconds
                )
                if place is not None:
                    return place
                if time.monotonic() >= until:
                    raise TimeoutError
                await asyncio.sleep(random.uniform(0.01, 0.05))  # uneven, so that no copy is always first
        finally:
            line.release()

    async def give_back(self, tenant: str, place: int) -> None:
        await self.postgres.value("DELETE FROM place WHERE id = $1", place)
