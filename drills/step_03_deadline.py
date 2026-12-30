"""Step 3. Three clocks: one for the whole ask, one for the first sign of life, one for the gaps.

uv run python -m drills.step_03_deadline
"""

from drills.lab import IMPATIENT, REFUND, Lab, attempt, named, run_alone, timed
from drills.report import Report
from gateway.settings import TimeLimits
from standin.server import Weather


async def drill(lab: Lab, report: Report) -> None:
    lab.state.now["claude"] = Weather(silent_for=3)
    (_, before) = await timed(attempt(lab.gateway(2), *REFUND))
    ((result, _), after) = await timed(attempt(lab.gateway(3, time_limits=IMPATIENT), *REFUND))
    report.show(
        "Step 3. The model says nothing for 3 seconds",
        f"waited {before:.1f} s",
        f"{named(result)} after {after:.1f} s",
    )
    report.between("seconds of waiting without a limit", before, 2.9, 10)
    report.between("seconds of waiting with one", after, 0.25, 1.5)
    report.equal("why it gave up", result, "TooSlow")

    lab.state.now["claude"] = Weather(stalls_for=3)
    ((result, trace), after) = await timed(attempt(lab.gateway(3, time_limits=IMPATIENT), *REFUND))
    tokens = trace.attempts[0].tokens_out
    report.note(
        f"stalls half way: {named(result)} after {after:.1f} s, charged for about {tokens} output tokens"
    )
    report.between("seconds until a stall is noticed", after, 0.25, 1.5)
    report.equal("why it gave up on the stall", result, "TooSlow")
    report.equal("estimated output tokens of the half answer", tokens, 25)

    # The model is well and on its way, but the ask as a whole has only 0.2 seconds.
    lab.state.now["claude"] = Weather(works_for=1)
    hurried = TimeLimits(first_sign=5, gap=5, total=0.2)
    ((result, _), after) = await timed(attempt(lab.gateway(3, time_limits=hurried), *REFUND))
    report.note(f"the whole ask has 0.2 s: {named(result)} after {after:.1f} s, and the model isn't blamed")
    report.equal("why it gave up on the whole ask", result, "OutOfTime")
    report.between("seconds until the whole ask is given up", after, 0.15, 0.9)


if __name__ == "__main__":
    run_alone(drill)
