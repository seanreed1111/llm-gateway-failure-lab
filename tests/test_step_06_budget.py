"""Money is taken before it is spent, one database statement at a time."""

import asyncio
import sqlite3

import pytest

from drills.lab import BIKES, CHIPPED, FERN, REFUND, Lab, attempt
from gateway.attempt import most_it_could_cost
from gateway.layers.budget import Budget, SqliteLedger
from gateway.settings import STRONG, price
from gateway.types import Call, Trace
from parcel_desk.shops import ORDER
from parcel_desk.tasks import TASKS
from standin.server import Weather


async def test_the_budget_is_never_passed(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.01)
    gateway = lab.gateway(6, daily_budget_usd={BIKES: 0.10})
    asks = (attempt(gateway, BIKES, "refund_request", CHIPPED, ORDER) for _ in range(100))
    assert 0 < sum(trace.cost for _, trace in await asyncio.gather(*asks)) <= 100_000


def test_the_ledger_gives_the_last_dollar_once():
    ledger = SqliteLedger(":memory:")
    hold = ledger.reserve("shop", 600, 1000)
    assert hold is not None
    assert ledger.reserve("shop", 600, 1000) is None
    ledger.settle(hold, 100)
    assert ledger.reserve("shop", 600, 1000)
    assert ledger.spent_today("shop") == 100


def test_one_shops_spending_is_not_anothers():
    ledger = SqliteLedger(":memory:")
    spent = ledger.reserve("flower shop", 900, 1000)
    assert spent is not None
    ledger.settle(spent, 900)
    assert ledger.reserve("flower shop", 900, 1000) is None
    assert ledger.reserve("bike shop", 900, 1000)
    assert ledger.reserve("book shop", 900, 1000)


def test_a_failed_write_changes_nothing_and_does_not_stop_the_next_one():
    ledger = SqliteLedger(":memory:")
    first, second = ledger.reserve("shop", 300, 1000), ledger.reserve("shop", 300, 1000)
    assert first is not None and second is not None
    ledger.db.execute(
        "CREATE TRIGGER bad_disk BEFORE DELETE ON hold BEGIN SELECT RAISE(ABORT, 'disk error'); END"
    )
    with pytest.raises(sqlite3.Error):
        ledger.settle(first, 200)
    assert ledger.spent_today("shop") == 0
    ledger.db.execute("DROP TRIGGER bad_disk")
    ledger.settle(second, 200)
    assert ledger.spent_today("shop") == 200


def test_midnight_does_not_move_money_between_days():
    now = [86_390.0]  # ten seconds before midnight UTC
    ledger = SqliteLedger(":memory:", clock=lambda: now[0])
    old = ledger.reserve("shop", 400, 1000)
    assert old is not None
    now[0] += 20
    ledger.settle(old, 300)
    assert ledger.spent_today("shop") == 0
    assert [bool(ledger.reserve("shop", 400, 1000)) for _ in range(3)] == [True, True, False]


def test_a_crash_only_holds_money_for_a_while():
    now = [1000.0]
    ledger = SqliteLedger(":memory:", hold_seconds=60, clock=lambda: now[0])
    assert ledger.reserve("shop", 900, 1000)  # and then the process dies
    assert not ledger.reserve("shop", 900, 1000)
    now[0] += 61
    assert ledger.reserve("shop", 900, 1000)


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
