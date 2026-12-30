"""Step 5. Stop asking a sick model, and ask another company's model instead.

uv run python -m drills.step_05_fallback
"""

import asyncio

from drills.lab import IMPATIENT, REFUND, Lab, attempt, named, results, run_alone, timed
from drills.report import Report
from gateway.settings import BACKUP_FOR, STRONG, price
from gateway.types import Answer
from standin.server import CLEAR, Weather

BACKUP = f"answer from {BACKUP_FOR[STRONG].model}"


async def drill(lab: Lab, report: Report) -> None:
    await an_outage(lab, report)
    await other_ways_to_fail(lab, report)
    what_a_cold_cache_costs(report)


async def an_outage(lab: Lab, report: Report) -> None:
    lab.state.now["claude"] = Weather(status=529)
    alone = lab.gateway(4)
    before = [await attempt(alone, *REFUND) for _ in range(20)]
    lab.state.seen.clear()
    gateway = lab.gateway(5)
    after = [await timed(attempt(gateway, *REFUND)) for _ in range(20)]
    answered_before = sum(isinstance(r, Answer) for r, _ in before)
    answered_after = sum(isinstance(r, Answer) for (r, _), _ in after)
    wasted, first, last = lab.state.calls("claude"), after[0][1], after[-1][1]
    report.show(
        "Step 5. The main provider is down for 20 asks, one after another",
        f"{answered_before} of 20 answered",
        f"{answered_after} of 20 answered by the backup, {wasted} requests wasted on the sick model",
    )
    report.note(f"first ask {first * 1000:.0f} ms, last ask {last * 1000:.0f} ms")
    report.equal("answered without a backup", answered_before, 0)
    report.equal("answered with one", answered_after, 20)
    report.equal("requests wasted on the sick model", wasted, 5)

    lab.state.now["claude"] = CLEAR
    await asyncio.sleep(0.6)  # the breaker rests for 0.5 s in the lab
    result, _ = await attempt(gateway, *REFUND)
    report.note(f"the provider recovers, the breaker lets one ask through: {named(result)}")
    report.equal("who answers after the outage", named(result), f"answer from {STRONG.model}")


async def other_ways_to_fail(lab: Lab, report: Report) -> None:
    for title, weather, error, attempts in [
        ("The model stalls half way", Weather(stalls_for=3), "TooSlow", ["TooSlow", "ok"]),
        ("The line drops half way", Weather(cuts_off=True), "CutOff", ["CutOff"] * 3 + ["ok"]),
        ("The stream ends early with no error", Weather(ends_early=True), "CutOff", ["CutOff"] * 3 + ["ok"]),
        ("The model was retired (404)", Weather(status=404), "ModelGone", ["ModelGone", "ok"]),
    ]:
        lab.state.now["claude"] = weather
        before, _ = await attempt(lab.gateway(4, time_limits=IMPATIENT), *REFUND)
        after, trace = await attempt(lab.gateway(5, time_limits=IMPATIENT), *REFUND)
        report.show(f"Step 5. {title}", named(before), f"{named(after)}, attempts: {results(trace)}")
        report.equal(f"{title}, without a backup", before, error)
        report.equal(f"{title}, with one", named(after), BACKUP)
        report.equal(f"{title}, attempts", results(trace), attempts)

    lab.state.now["claude"] = Weather(answers_as="claude-opus-5-5")
    _, trace = await attempt(lab.gateway(5), *REFUND)
    a = trace.attempts[0]
    print(f"\n  A different model answers: asked for {a.target.model}, the record shows {a.model_answered}")
    report.equal("the model in the record", a.model_answered, "claude-opus-5-5")


def what_a_cold_cache_costs(report: Report) -> None:
    """Arithmetic, not a drill: what a fallback costs when the other model's prompt cache is cold."""
    prompt, reply = 50_000, 500
    backup = BACKUP_FOR[STRONG]
    warm = price(STRONG.model, 0, reply, prompt)
    during = price(backup.model, prompt, reply)
    cold = price(STRONG.model, prompt * 5 // 4, reply)
    print("\nWhat one ask costs with a 50,000-token prompt and a 500-token reply:")
    report.note(f"{STRONG.model}, prompt already in Claude's cache: ${warm / 1e6:.3f}")
    report.note(f"{backup.model}, during the outage: ${during / 1e6:.3f}")
    report.note(f"{STRONG.model}, once its cache has expired and is written again: ${cold / 1e6:.3f}")
    report.equal("the three costs in micro-dollars", (warm, during, cold), (20_000, 36_050, 260_000))


if __name__ == "__main__":
    run_alone(drill)
