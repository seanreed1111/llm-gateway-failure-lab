"""Two real copies, a real Postgres and a real Valkey, with some of them stopped, frozen or killed."""

import asyncio
import contextlib
import uuid
from collections import Counter

import asyncpg
import pytest

from drills.lab import CHIPPED, FERN, PAPER
from drills.two_copies import BIG_ORDER, TwoCopies, bill, status
from gateway.errors import LedgerDown
from gateway.shared.postgres import Postgres, PostgresLedger, PostgresPlaces, new_number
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


async def test_many_copies_never_lend_more_places_than_there_are(running_containers: Running):
    url = await running_containers.postgres_url()
    copies = [Postgres(url) for _ in range(5)]
    for _ in range(10):
        shop = f"shop-{uuid.uuid4().hex}"
        lines = [
            PostgresPlaces(copies[n % 5], 4, hold_seconds=60) for n in range(20)
        ]  # each its own first in line
        taken = await asyncio.gather(*(line.take(shop, 0.1) for line in lines), return_exceptions=True)
        assert sum(not isinstance(place, BaseException) for place in taken) == 4
    await asyncio.gather(*(copy.close() for copy in copies))


async def test_asks_that_are_called_off_leave_nothing_behind(running_containers: Running):
    postgres, shop = Postgres(await running_containers.postgres_url()), f"shop-{uuid.uuid4().hex}"
    ledger, places = PostgresLedger(postgres, 60), PostgresPlaces(postgres, 1_000, 60)
    for wait in range(40):
        tasks = [asyncio.create_task(ledger.reserve(shop, 1, 10_000)) for _ in range(5)]
        tasks += [asyncio.create_task(places.take(shop, 5)) for _ in range(5)]
        await asyncio.sleep(wait / 4_000)
        for task in tasks:
            task.cancel()
        for task in tasks[:5]:  # some were quicker than us, and those are the asks' own to give back
            with contextlib.suppress(asyncio.CancelledError):
                await ledger.settle(await task or 0, 0)
        for task in tasks[5:]:
            with contextlib.suppress(asyncio.CancelledError):
                await places.give_back(shop, await task or 0)
    assert ledger.unsure.waiting  # or this test shows nothing
    await asyncio.sleep(0.5)  # a statement can go on for a moment after its connection is gone
    await ledger.close()
    await places.close()
    assert await postgres.value("SELECT count(*) FROM hold WHERE tenant = $1", shop) == 0
    assert await postgres.value("SELECT count(*) FROM place WHERE tenant = $1", shop) == 0
    await postgres.close()


class GoesSilent:
    """Passes everything on to Postgres, until one connection hears a certain word and never speaks again."""

    def __init__(self, address: str, word: bytes):
        self.host, _, self.port = address.partition(":")
        self.word = word
        self.has_happened = False
        self.tasks: set[asyncio.Task[None]] = set()

    async def __call__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        to_reader, to_writer = await asyncio.open_connection(self.host, int(self.port))
        is_silent = asyncio.Event()

        async def pass_on(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
            while data := await source.read(65_536):
                if self.word in data and not self.has_happened:
                    self.has_happened = True
                    is_silent.set()
                if not is_silent.is_set():
                    target.write(data)

        for source, target in ((reader, to_writer), (to_reader, writer)):
            self.tasks.add(asyncio.create_task(pass_on(source, target)))


@pytest.mark.parametrize("word", [b"CREATE TABLE", b"SELECT 'hello'"])
async def test_one_silent_connection_is_one_failure(running_containers: Running, word: bytes):
    """Whether it goes silent while the tables are made or later, the next ask gets a new connection."""
    proxy = GoesSilent(await running_containers.ours.address("postgres", 5432), word)
    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    address = f"postgresql://gateway:gateway-FAKEFAKEFAKE@127.0.0.1:{port}/gateway"
    postgres = Postgres(address, patience=1, rest_seconds=0.1)
    async with asyncio.timeout(3):
        with pytest.raises(LedgerDown):
            await postgres.value("SELECT 'hello'")
    assert proxy.has_happened
    await asyncio.sleep(0.2)
    async with asyncio.timeout(3):
        assert await postgres.value("SELECT 'hello again'") == "hello again"
        await postgres.close()
    server.close()
    for task in proxy.tasks:
        task.cancel()


async def test_a_gateway_can_stop_while_postgres_is_silent(running_containers: Running):
    postgres = Postgres(await running_containers.postgres_url(), patience=1)
    await postgres.value("SELECT 1")
    await running_containers.ours.compose("pause", "postgres")
    try:
        async with asyncio.timeout(3):
            await postgres.close()
    finally:
        await running_containers.ours.compose("unpause", "postgres")


async def test_the_statement_that_is_enough_for_sqlite_overspends_in_postgres(running_containers: Running):
    """Why gateway/shared/postgres.py takes a lock first."""
    url, shop = await running_containers.postgres_url(), f"shop-{uuid.uuid4().hex}"
    await (tables := Postgres(url)).value("SELECT 1")
    await tables.close()
    statement = """
        INSERT INTO hold (id, tenant, day, amount, expires)
        SELECT $2::bigint, $1::text, utc_day(), 600, now() + interval '60 seconds'
        WHERE 600 + (SELECT COALESCE(SUM(amount), 0) FROM hold WHERE tenant = $1::text) <= 1000
        RETURNING id
    """
    one, two = await asyncpg.connect(url), await asyncpg.connect(url)
    try:
        async with one.transaction(), two.transaction():
            holds = [
                await one.fetchval(statement, shop, new_number()),
                await two.fetchval(statement, shop, new_number()),
            ]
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
                replies = await asyncio.gather(*(system.ask(FERN, new_question()) for _ in range(20)))
            assert {(r.status_code, r.json()["reason"]) for r in replies} == {
                (503, "the budget can't be read")
            }
        finally:
            await running_containers.ours.compose("unpause", "postgres")
        await until_answered(system)


async def test_an_outage_in_the_middle_of_asks_loses_no_money_and_no_places(running_containers: Running):
    async with running_containers.system() as system:
        ours = running_containers.ours
        before = await running_containers.spent_today(PAPER)
        await system.new_day(works_for=6)
        asks = [
            asyncio.create_task(system.ask(FERN, new_question())) for _ in range(4)
        ]  # all of Fern's places
        asks.append(asyncio.create_task(system.ask(PAPER, CHIPPED, BIG_ORDER)))
        await system.until_busy(5)
        await ours.compose("stop", "--timeout", "1", "postgres")
        try:
            assert [status(reply) for reply in await asyncio.gather(*asks)] == ["answered"] * 5
        finally:
            await system.new_day()
            await ours.back_up("postgres")
        async with asyncio.timeout(8):  # a hold lasts 30 seconds, so nobody had to wait for one to run out
            await until_answered(system)
            while await running_containers.spent_today(PAPER) == before:
                await asyncio.sleep(0.2)


async def test_a_crash_of_postgres_in_a_flood_keeps_the_books_right(running_containers: Running):
    async with running_containers.system() as system:
        before = await running_containers.spent_today(FERN)
        await system.new_day(works_for=0.1)
        codes: Counter[int] = Counter()
        is_over = asyncio.Event()

        async def customer() -> None:
            while not is_over.is_set():
                codes[(await system.ask(FERN, new_question())).status_code] += 1

        customers = [asyncio.create_task(customer()) for _ in range(12)]
        await asyncio.sleep(1)
        await running_containers.ours.kill("postgres")
        await asyncio.sleep(1)
        await running_containers.ours.back_up("postgres")
        await asyncio.sleep(2)
        is_over.set()
        await asyncio.gather(*customers)
        assert codes[200] and codes[503] and set(codes) <= {200, 429, 503}
        charged = round(bill((await system.provider())["charged"]) * 1e6)
        async with asyncio.timeout(10):
            while await running_containers.spent_today(FERN) - before != charged:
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
        await system.until_busy(2)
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
