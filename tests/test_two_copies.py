"""Two real copies, a real Postgres and a real Valkey, with some of them stopped, frozen or killed."""

import asyncio
import uuid

import asyncpg
import pytest

from drills.lab import CHIPPED, FERN, PAPER
from drills.two_copies import BIG_ORDER, TwoCopies, status
from gateway.shared.postgres import Postgres, PostgresLedger, PostgresPlaces
from tests.conftest import Running

pytestmark = pytest.mark.two_copies


def new_question() -> str:
    """One that no cache has seen."""
    return f"May I return parcel {uuid.uuid4().hex}?"


async def test_two_copies_that_start_together_can_both_make_the_tables(running_containers: Running):
    url = await running_containers.postgres_url()
    admin = await asyncpg.connect(url)
    try:
        for _ in range(5):
            name = f"fresh_{uuid.uuid4().hex[:8]}"
            await admin.execute(f"CREATE DATABASE {name}")
            copies = [Postgres(url.removesuffix("/gateway") + f"/{name}") for _ in range(4)]
            assert await asyncio.gather(*(copy.value("SELECT 1") for copy in copies)) == [1] * 4
            await asyncio.gather(*(copy.close() for copy in copies))
    finally:
        await admin.close()


async def test_two_copies_never_hold_more_than_there_is(running_containers: Running):
    url, shop = await running_containers.postgres_url(), f"shop-{uuid.uuid4().hex}"
    copies = [Postgres(url), Postgres(url)]
    ledgers = [PostgresLedger(copy, 60) for copy in copies]
    holds = await asyncio.gather(*(ledgers[n % 2].reserve(shop, 100, 1000) for n in range(200)))
    assert sum(hold is not None for hold in holds) == 10
    await asyncio.gather(*(copy.close() for copy in copies))


async def test_the_statement_that_is_enough_for_sqlite_overspends_in_postgres(running_containers: Running):
    """Why gateway/shared/postgres.py takes a lock first."""
    url, shop = await running_containers.postgres_url(), f"shop-{uuid.uuid4().hex}"
    await (tables := Postgres(url)).value("SELECT 1")
    await tables.close()
    statement = """
        INSERT INTO hold (tenant, day, amount, expires)
        SELECT $1::text, utc_day(), 600, now() + interval '60 seconds'
        WHERE 600 + (SELECT COALESCE(SUM(amount), 0) FROM hold WHERE tenant = $1::text) <= 1000
        RETURNING id
    """
    one, two = await asyncpg.connect(url), await asyncpg.connect(url)
    try:
        async with one.transaction(), two.transaction():
            holds = [await one.fetchval(statement, shop), await two.fetchval(statement, shop)]
        assert None not in holds
        assert await one.fetchval("SELECT sum(amount) FROM hold WHERE tenant = $1", shop) == 1200
    finally:
        await one.close()
        await two.close()


async def test_a_dead_copys_places_in_line_come_back(running_containers: Running):
    url, shop = await running_containers.postgres_url(), f"shop-{uuid.uuid4().hex}"
    dead, alive = Postgres(url), Postgres(url)
    for _ in range(4):
        await PostgresPlaces(dead, 4, hold_seconds=2).take(shop, 1)
    await dead.close()
    places = PostgresPlaces(alive, 4, hold_seconds=2)
    with pytest.raises(TimeoutError):
        await places.take(shop, 0.3)
    await places.take(shop, 10)
    await alive.close()


async def test_without_postgres_only_cached_answers_go_out(running_containers: Running):
    async with running_containers.system() as system:
        known = new_question()
        assert status(await system.ask(FERN, known)) == "answered"
        await running_containers.ours.compose("stop", "postgres")
        try:
            assert (await system.ask(FERN, known)).json()["from_cache"]
            refused = await system.ask(FERN, new_question())
            assert refused.status_code == 503
            assert refused.json()["reason"] == "the budget can't be read"
        finally:
            await running_containers.ours.back_up("postgres")
        await until_answered(system)


async def test_a_frozen_postgres_cannot_freeze_the_gateway(running_containers: Running):
    async with running_containers.system() as system:
        assert status(await system.ask(FERN, new_question())) == "answered"
        await running_containers.ours.compose("pause", "postgres")
        try:
            async with asyncio.timeout(11):  # less than the 12 seconds that an ask may take
                assert (await system.ask(FERN, new_question())).status_code == 503
        finally:
            await running_containers.ours.compose("unpause", "postgres")
        await until_answered(system)


async def test_what_was_spent_while_postgres_was_down_is_counted_later(running_containers: Running):
    async with running_containers.system() as system:
        ours = running_containers.ours
        before = await running_containers.spent_today(PAPER)
        await system.new_day(works_for=6)
        ask = asyncio.create_task(system.ask(PAPER, CHIPPED, BIG_ORDER))
        while (await system.provider())["busy"] == 0:
            await asyncio.sleep(0.05)
        await ours.compose("stop", "--timeout", "1", "postgres")
        try:
            assert status(await ask) == "answered"
        finally:
            await system.new_day()
            await ours.back_up("postgres")
        async with asyncio.timeout(20):
            while await running_containers.spent_today(PAPER) == before:
                await asyncio.sleep(0.2)


async def test_without_valkey_answers_still_go_out(running_containers: Running):
    async with running_containers.system() as system:
        await system.new_day()
        question = new_question()
        await running_containers.ours.kill("valkey")
        try:
            replies = [await system.ask(FERN, question) for _ in range(2)]
            assert [(status(r), r.json()["from_cache"]) for r in replies] == [("answered", False)] * 2
        finally:
            await running_containers.ours.back_up("valkey")
        assert status(await system.ask(FERN, question)) == "answered"
        assert (await system.ask(FERN, question)).json()["from_cache"]


async def test_an_ask_that_a_dead_copy_had_is_not_sent_again(running_containers: Running):
    """It may have been paid for already. The next ones go to the copy that is left."""
    async with running_containers.system() as system:
        await system.new_day(works_for=8)
        asks = [asyncio.create_task(system.ask(FERN, new_question())) for _ in range(2)]  # one for each copy
        while (await system.provider())["busy"] < 2:
            await asyncio.sleep(0.05)
        await running_containers.ours.kill("gateway-b")
        try:
            replies = await asyncio.gather(*asks)
            assert sorted(r.status_code for r in replies) == [200, 502]
            assert len((await system.provider())["requests"]) == 2
            await system.new_day()
            later = [await system.ask(FERN, new_question()) for _ in range(6)]
            assert {(r.status_code, r.headers["X-Served-By"]) for r in later} == {(200, "gateway-a")}
        finally:
            await running_containers.ours.back_up("gateway-b")


async def until_answered(system: TwoCopies) -> None:
    """A service that is back is used again, without a restart of the gateways."""
    async with asyncio.timeout(20):
        while status(await system.ask(FERN, new_question())) != "answered":
            await asyncio.sleep(0.2)
