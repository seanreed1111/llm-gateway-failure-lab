"""Step 6. A budget that holds when 200 requests arrive at once, and a fair share of the line.

uv run python -m drills.step_06_budget
"""

import asyncio

from drills.lab import BIKES, CHIPPED, FERN, PAPER, REFUND, Lab, attempt, named, run_alone
from drills.report import Report
from gateway.attempt import most_it_could_cost
from gateway.settings import STRONG, TimeLimits
from gateway.types import Answer, Call, Trace
from parcel_desk.shops import ORDER
from parcel_desk.tasks import TASKS
from standin.server import Weather

BULK = (BIKES, "refund_request", CHIPPED, ORDER)
LIMIT = 100_000  # micro-dollars: $0.10


async def drill(lab: Lab, report: Report) -> None:
    await a_flood_of_spending(lab, report)
    await a_crowded_line(lab, report)


async def a_flood_of_spending(lab: Lab, report: Report) -> None:
    calm = {"time_limits": TimeLimits(first_sign=10, gap=10, total=20), "asks_at_once_per_tenant": 200}

    gateway = lab.gateway(5, **calm)
    no_budget = sum(t.cost for _, t in await asyncio.gather(*(attempt(gateway, *BULK) for _ in range(200))))

    # The usual mistake: look at the total, then send, then add it up.
    gateway, looked_first = lab.gateway(5, **calm), 0

    async def look_then_send() -> None:
        nonlocal looked_first
        if looked_first < LIMIT:
            _, trace = await attempt(gateway, *BULK)
            looked_first += trace.cost

    await asyncio.gather(*(look_then_send() for _ in range(200)))

    gateway = lab.gateway(6, daily_budget_usd={FERN: 5.0, BIKES: LIMIT / 1e6, PAPER: 5.0}, **calm)
    asks = await asyncio.gather(*(attempt(gateway, *BULK) for _ in range(200)))
    held = sum(t.cost for _, t in asks)
    refused = sum(r == "BudgetSpent" for r, _ in asks)
    other, _ = await attempt(gateway, *REFUND)
    report.show(
        "Step 6. One shop sends 200 asks at once, with $0.10 for the day",
        f"${no_budget / 1e6:.3f} spent with no budget, ${looked_first / 1e6:.3f} if you look first and add up later",
        f"${held / 1e6:.3f} spent, {refused} asks told no, another shop still gets an {named(other)}",
    )
    call = Call("", BIKES, TASKS["refund_request"], CHIPPED, ORDER, STRONG, Trace())
    most = most_it_could_cost(call)
    report.note(f"the rest stays unspent, because one more ask could cost up to ${most / 1e6:.3f}")
    report.between("spent with no budget", no_budget, 2 * LIMIT, 4 * LIMIT)
    report.between("spent when looking first", looked_first, 2 * LIMIT, 4 * LIMIT)
    report.between("spent with a budget", held, LIMIT - most, LIMIT)
    report.between("asks told no", refused, 1, 199)
    report.equal("the other shop's ask", named(other), f"answer from {STRONG.model}")


async def a_crowded_line(lab: Lab, report: Report) -> None:
    lab.state.room_for, lab.state.now["claude"] = 6, Weather(works_for=0.3)
    lab.state.now["mistral"] = Weather(status=529)
    answered, still_waiting = [], 0
    for at_once in (100, 4):
        limits = TimeLimits(first_sign=10, gap=10, total=30)
        gateway = lab.gateway(6, asks_at_once_per_tenant=at_once, time_limits=limits)
        flood = [asyncio.create_task(attempt(gateway, *BULK)) for _ in range(60)]
        await asyncio.sleep(0.05)
        small = await asyncio.gather(*(attempt(gateway, *REFUND) for _ in range(5)))
        still_waiting = sum(not ask.done() for ask in flood)
        await asyncio.gather(*flood)
        answered.append(sum(isinstance(r, Answer) for r, _ in small))
    report.show(
        "Step 6. The provider takes 6 at a time, one shop sends 60, another sends 5",
        f"{answered[0]} of 5 of the small shop's asks answered",
        f"{answered[1]} of 5 answered with 4 at a time per shop, while {still_waiting} of the 60 still wait",
    )
    report.between("the small shop's answers in a crowd", answered[0], 0, 4)
    report.equal("the small shop's answers with a fair share", answered[1], 5)
    report.between("the big shop's asks still waiting by then", still_waiting, 20, 56)


if __name__ == "__main__":
    run_alone(drill)
