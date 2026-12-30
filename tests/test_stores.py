"""What every ledger, every waiting line and every cache promises, wherever it keeps its data."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import pytest

from drills.lab import POLICY, REFUND, Lab, attempt
from gateway.layers.budget import Ledger, MemoryPlaces, Places, SqliteLedger
from gateway.layers.cache import AnswerStore, MemoryAnswers
from gateway.settings import TimeLimits
from gateway.shared.postgres import Postgres, PostgresLedger, PostgresPlaces
from gateway.shared.valkey import ValkeyAnswers
from gateway.stores import stores_for
from gateway.types import Answer
from tests.conftest import Running

NOBODY = "127.0.0.1:1"  # nothing listens on this port


@pytest.fixture(params=["in this process", pytest.param("shared", marks=pytest.mark.two_copies)])
def shared(request: pytest.FixtureRequest) -> Running | None:
    """Every test that uses this runs twice, and the second time with Postgres and Valkey in containers."""
    return request.getfixturevalue("running_containers") if request.param == "shared" else None


@pytest.fixture
def shop() -> str:
    """A new shop for each test, because the containers are the same for all of them."""
    return f"shop-{uuid.uuid4().hex[:8]}"


@dataclass
class TimeMachine:
    """A ledger, and a way to let time pass for it. Its holds last 60 seconds."""

    ledger: Ledger
    pass_seconds: Callable[[int], Awaitable[object]]
    to_tomorrow: Callable[[], Awaitable[object]]


@pytest.fixture
async def machine(shared: Running | None, shop: str) -> AsyncIterator[TimeMachine]:
    if shared is None:
        now = [1_800_000_000.0]

        async def pass_seconds(seconds: int) -> None:
            now[0] += seconds

        ledger = SqliteLedger(":memory:", hold_seconds=60, clock=lambda: now[0])
        yield TimeMachine(ledger, pass_seconds, lambda: pass_seconds(86_400))
        return
    postgres = Postgres(await shared.postgres_url())

    # The clock is the database's own, so the rows move into the past instead.
    async def rows_grow_old(seconds: int) -> None:
        await postgres.value(
            "UPDATE hold SET expires = expires - make_interval(secs => $1) WHERE tenant = $2", seconds, shop
        )

    async def rows_are_yesterdays() -> None:
        await postgres.value("UPDATE hold SET day = day - 1 WHERE tenant = $1", shop)
        await postgres.value("UPDATE spent SET day = day - 1 WHERE tenant = $1", shop)

    yield TimeMachine(PostgresLedger(postgres, 60), rows_grow_old, rows_are_yesterdays)
    await postgres.close()


async def test_the_last_dollar_is_given_once(machine: TimeMachine, shop: str):
    hold = await machine.ledger.reserve(shop, 600, 1000)
    assert hold is not None
    assert await machine.ledger.reserve(shop, 600, 1000) is None
    await machine.ledger.settle(hold, 100)
    assert await machine.ledger.reserve(shop, 600, 1000) is not None
    assert await machine.ledger.spent_today(shop) == 100


async def test_many_at_once_get_no_more_than_there_is(machine: TimeMachine, shop: str):
    holds = await asyncio.gather(*(machine.ledger.reserve(shop, 300, 1000) for _ in range(50)))
    assert sum(hold is not None for hold in holds) == 3


async def test_one_shops_spending_is_not_anothers(machine: TimeMachine, shop: str):
    hold = await machine.ledger.reserve(shop, 900, 1000)
    assert hold is not None
    await machine.ledger.settle(hold, 900)
    assert await machine.ledger.reserve(shop, 900, 1000) is None
    assert await machine.ledger.reserve(f"{shop}-next-door", 900, 1000) is not None


async def test_settling_twice_counts_once(machine: TimeMachine, shop: str):
    hold = await machine.ledger.reserve(shop, 500, 1000)
    assert hold is not None
    await machine.ledger.settle(hold, 200)
    await machine.ledger.settle(hold, 200)
    assert await machine.ledger.spent_today(shop) == 200


async def test_midnight_does_not_move_money_between_days(machine: TimeMachine, shop: str):
    old = await machine.ledger.reserve(shop, 400, 1000)
    assert old is not None
    await machine.to_tomorrow()
    await machine.ledger.settle(old, 300)
    assert await machine.ledger.spent_today(shop) == 0
    today = [await machine.ledger.reserve(shop, 400, 1000) is not None for _ in range(3)]
    assert today == [True, True, False]


async def test_a_crash_only_holds_money_for_a_while(machine: TimeMachine, shop: str):
    assert await machine.ledger.reserve(shop, 900, 1000) is not None  # and then the process dies
    await machine.pass_seconds(58)
    assert await machine.ledger.reserve(shop, 900, 1000) is None
    await machine.pass_seconds(3)
    assert await machine.ledger.reserve(shop, 900, 1000) is not None


async def test_a_cost_that_comes_after_its_hold_ran_out_still_counts(machine: TimeMachine, shop: str):
    hold = await machine.ledger.reserve(shop, 900, 1000)
    assert hold is not None
    await machine.pass_seconds(61)
    await machine.ledger.settle(hold, 250)
    assert await machine.ledger.spent_today(shop) == 250


@pytest.fixture
async def places(shared: Running | None) -> AsyncIterator[Places]:
    if shared is None:
        yield MemoryPlaces(2)
        return
    postgres = Postgres(await shared.postgres_url())
    yield PostgresPlaces(postgres, 2, hold_seconds=60)
    await postgres.close()


async def test_a_full_line_waits_until_someone_leaves(places: Places, shop: str):
    first, _ = await places.take(shop, 1), await places.take(shop, 1)
    waiting = asyncio.create_task(places.take(shop, 10))
    await asyncio.sleep(0.2)
    assert not waiting.done()
    assert await places.take(f"{shop}-next-door", 1) is not None  # nobody else has to wait
    await places.give_back(shop, first)
    async with asyncio.timeout(5):
        await waiting


async def test_nobody_waits_longer_than_they_have(places: Places, shop: str):
    first, _ = await places.take(shop, 1), await places.take(shop, 1)
    waits = await asyncio.gather(*(places.take(shop, 0.2) for _ in range(5)), return_exceptions=True)
    assert all(isinstance(w, TimeoutError) for w in waits)
    await places.give_back(shop, first)
    await places.take(shop, 5)  # the ones who gave up took nothing with them


@pytest.fixture
async def answers(shared: Running | None) -> AsyncIterator[AnswerStore]:
    if shared is None:
        yield MemoryAnswers()
        return
    store = ValkeyAnswers(await shared.valkey_url())
    yield store
    await store.close()


async def test_an_answer_is_kept_for_a_while(answers: AnswerStore, shop: str):
    assert await answers.get(shop) is None
    await answers.put(shop, "30 days, naïve café ✓", 0.3)
    assert await answers.get(shop) == "30 days, naïve café ✓"
    await asyncio.sleep(0.5)
    assert await answers.get(shop) is None


async def test_no_postgres_means_no_spending_and_says_why(lab: Lab):
    gateway = lab.gateway(10, postgres_url=f"postgresql://gateway@{NOBODY}/gateway")
    result, _ = await attempt(gateway, *REFUND)
    assert result == "LedgerDown" and lab.state.calls("claude") == 0


async def test_no_valkey_means_paying_again_and_nothing_worse(lab: Lab):
    gateway = lab.gateway(10, valkey_url=f"valkey://{NOBODY}/0")
    for _ in range(2):
        result, trace = await attempt(gateway, *POLICY)
        assert isinstance(result, Answer) and not result.from_cache
        assert trace.notes == ["the cache couldn't be read", "the answer couldn't be kept"]


def test_an_empty_address_counts_as_none(lab: Lab):
    """Compose files that are put on top of each other can empty a setting more surely than remove it."""
    stores = stores_for(lab.settings(10, postgres_url="", valkey_url=""))
    assert isinstance(stores.ledger, SqliteLedger)
    assert isinstance(stores.places, MemoryPlaces) and isinstance(stores.answers, MemoryAnswers)


def test_a_shared_hold_has_to_outlive_its_ask(lab: Lab):
    url, limits = f"postgresql://gateway@{NOBODY}/gateway", TimeLimits(total=60)
    with pytest.raises(ValueError, match="hold_seconds"):
        lab.settings(10, postgres_url=url, time_limits=limits, hold_seconds=60)
    assert lab.settings(10, postgres_url=url, time_limits=limits, hold_seconds=65)
