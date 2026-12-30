"""Step 9. The cheapest model that will do, and a stronger one when the check says no.

uv run python -m drills.step_09_routing
"""

from drills.lab import FERN, REFUND, RETURNS, Lab, attempt, run_alone
from drills.report import Report
from gateway.types import Answer


async def a_day(lab: Lab, step: int) -> tuple[int, int, int]:
    """The cost in micro-dollars, the good answers and the requests for 8 easy questions and 2 refunds."""
    gateway = lab.gateway(step)
    # Different questions, so that the cache can't help.
    asks = [(FERN, "policy_question", f"{RETURNS} (customer {number})") for number in range(8)]
    done = [await attempt(gateway, *ask) for ask in [*asks, REFUND, REFUND]]
    good = sum(isinstance(result, Answer) for result, _ in done)
    return sum(t.cost for _, t in done), good, sum(len(t.attempts) for _, t in done)


async def drill(lab: Lab, report: Report) -> None:
    before, after = await a_day(lab, 8), await a_day(lab, 9)
    report.show(
        "Step 9. 8 easy questions and 2 refunds",
        f"${before[0] / 1e6:.4f}, {before[1]} good answers, {before[2]} requests",
        f"${after[0] / 1e6:.4f}, {after[1]} good answers, {after[2]} requests",
    )
    _, trace = await attempt(lab.gateway(9), *REFUND)
    report.note(f"the refund: {trace.notes}")
    report.note("this shows the arithmetic, not how good a real cheap model is")
    report.equal("cost on the strong model alone, in hundredths of a cent", round(before[0] / 100), 89)
    report.equal("cost with routing, in hundredths of a cent", round(after[0] / 100), 30)
    report.equal("good answers and requests, strong model alone", before[1:], (10, 10))
    report.equal("good answers and requests, with routing", after[1:], (10, 12))


if __name__ == "__main__":
    run_alone(drill)
