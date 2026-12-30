"""Money is taken before it is spent. What every ledger promises is in test_stores.py."""

import asyncio
import sqlite3

import pytest

from drills.lab import BIKES, CHIPPED, FERN, REFUND, Lab, attempt
from gateway.attempt import most_it_could_cost
from gateway.layers.budget import Budget, SqliteLedger
from gateway.settings import STRONG, price
from gateway.types import Answer, Attempt, Call, Trace
from gateway.until_heard import UntilHeard
from parcel_desk.shops import ORDER
from parcel_desk.tasks import TASKS
from standin.server import Weather


async def test_the_budget_is_never_passed(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.01)
    gateway = lab.gateway(6, daily_budget_usd={BIKES: 0.10})
    asks = (attempt(gateway, BIKES, "refund_request", CHIPPED, ORDER) for _ in range(100))
    assert 0 < sum(trace.cost for _, trace in await asyncio.gather(*asks)) <= 100_000


async def test_a_failed_write_changes_nothing_and_does_not_stop_the_next_one():
    ledger = SqliteLedger(":memory:")
    first, second = await ledger.reserve("shop", 300, 1000), await ledger.reserve("shop", 300, 1000)
    assert first is not None and second is not None
    ledger.db.execute(
        "CREATE TRIGGER bad_disk BEFORE DELETE ON hold BEGIN SELECT RAISE(ABORT, 'disk error'); END"
    )
    with pytest.raises(sqlite3.Error):
        await ledger.settle(first, 200)
    assert await ledger.spent_today("shop") == 0
    ledger.db.execute("DROP TRIGGER bad_disk")
    await ledger.settle(second, 200)
    assert await ledger.spent_today("shop") == 200


def test_the_hold_covers_languages_that_need_more_tokens():
    task = TASKS["policy_question"]
    call = Call("", FERN, task, "返品について教えてください。" * 1000, {}, STRONG, Trace())
    assert most_it_could_cost(call) > price(STRONG.model, len(call.message), task.max_output)


async def test_no_ledger_means_no_spending(lab: Lab):
    gateway = lab.gateway(6)
    budget = next(layer for layer in gateway.layers if isinstance(layer, Budget))
    assert isinstance(budget.ledger, SqliteLedger)
    budget.ledger.db.close()
    result, _ = await attempt(gateway, *REFUND)
    assert result == "LedgerDown" and lab.state.calls("claude") == 0


class ForgetfulLedger(SqliteLedger):
    """Can't be told anything for a while."""

    is_down = False

    async def settle(self, hold: int, cost: int) -> None:
        if self.is_down:
            raise OSError("no ledger")
        await super().settle(hold, cost)


def one_ask() -> Call:
    return Call("", BIKES, TASKS["refund_request"], CHIPPED, ORDER, STRONG, Trace())


async def spends_100(call: Call) -> Answer:
    call.trace.add(Attempt(call.target, "ok", 100, 0, 0, 0.0))
    return Answer("", call.target.model, call.target)


async def test_a_cost_the_ledger_missed_is_told_again_even_after_the_hold_ran_out():
    now = [1000.0]
    ledger = ForgetfulLedger(":memory:", hold_seconds=60, clock=lambda: now[0])
    budget = Budget(ledger, {BIKES: 1.0}, try_again_after=0.01)
    ledger.is_down = True
    call = one_ask()
    assert await budget(call, spends_100)  # the customer still gets the answer
    assert call.trace.notes == ["the ledger failed to settle"]
    now[0] += 61
    await asyncio.sleep(0.05)
    assert await ledger.spent_today(BIKES) == 0 and budget.unsettled.waiting
    ledger.is_down = False
    async with asyncio.timeout(2):
        while budget.unsettled.waiting:
            await asyncio.sleep(0.01)
    assert await ledger.spent_today(BIKES) == 100


async def test_closing_tells_the_ledger_one_last_time():
    ledger = ForgetfulLedger(":memory:")
    budget = Budget(ledger, {BIKES: 1.0}, try_again_after=60)
    ledger.is_down = True
    await budget(one_ask(), spends_100)
    ledger.is_down = False
    await budget.close()
    assert await ledger.spent_today(BIKES) == 100


async def test_an_ask_that_is_called_off_still_pays_for_what_it_used():
    ledger = SqliteLedger(":memory:")
    budget = Budget(ledger, {BIKES: 1.0})

    async def spends_and_waits(call: Call) -> Answer:
        await spends_100(call)
        await asyncio.sleep(60)
        raise AssertionError("unreachable")

    ask = asyncio.create_task(budget(one_ask(), spends_and_waits))
    await asyncio.sleep(0.01)
    ask.cancel()
    await asyncio.wait([ask])
    assert await ledger.spent_today(BIKES) == 100


async def test_news_that_never_gets_through_does_not_stop_the_rest():
    heard = []

    async def tell(news: str) -> None:
        if news == "bad":
            raise OSError
        heard.append(news)

    until_heard = UntilHeard[str](tell, try_again_after=0.01)
    for news in ("bad", "good"):
        until_heard.add(news)
    await asyncio.sleep(0.05)
    assert heard == ["good"] and [news for _, news in until_heard.waiting] == ["bad"]
    until_heard.add("young")
    await until_heard.close()
    assert heard == ["good", "young"]
