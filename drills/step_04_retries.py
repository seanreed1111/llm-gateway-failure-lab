"""Step 4. Try again, but only when it can help, in one place, and never in a crowd.

uv run python -m drills.step_04_retries
"""

import asyncio
from collections import deque

from drills.lab import REFUND, Lab, attempt, named, results, run_alone, timed
from drills.report import Report
from gateway.providers import ClaudeProvider
from gateway.settings import RetryRules, TimeLimits
from gateway.stack import Gateway
from standin.server import Standin, Weather


async def requests_from(state: Standin, gateway: Gateway, asks: int) -> int:
    state.seen.clear()
    await asyncio.gather(*(attempt(gateway, *REFUND) for _ in range(asks)))
    return state.calls("claude")


async def drill(lab: Lab, report: Report) -> None:
    bad_minute = [Weather(status=429, retry_after=0.2), Weather(status=529)]
    lab.state.queue["claude"] = deque(bad_minute)
    before, _ = await attempt(lab.gateway(3), *REFUND)
    lab.state.queue["claude"] = deque(bad_minute)
    (after, trace), took = await timed(attempt(lab.gateway(4), *REFUND))
    report.show(
        "Step 4. One 429, then one 529",
        named(before),
        f"{named(after)}, attempts: {results(trace)}, {took:.1f} s",
    )
    report.equal("without retries", before, "RateLimited")
    report.equal("attempts with retries", results(trace), ["RateLimited", "Overloaded", "ok"])

    # Three layers that each try three times, against a provider that is down.
    lab.state.now["claude"] = Weather(status=529)
    lab.state.seen.clear()
    patient = RetryRules(first_wait=0.001, longest_wait=0.5, spare_retries=1000)
    stacked = lab.gateway(4, retry=patient, time_limits=TimeLimits(total=60))
    provider = stacked.providers["claude"]
    assert isinstance(provider, ClaudeProvider)
    provider.client = provider.client.with_options(max_retries=2)  # the SDK's own default
    for _ in range(3):  # and the app tries three times
        await attempt(stacked, *REFUND)
    before = lab.state.calls("claude")
    after = await requests_from(lab.state, lab.gateway(4), 1)
    report.show(
        "Step 4. One ask while the provider is down",
        f"{before} requests (SDK, gateway and app each try 3 times)",
        f"{after} requests (only the gateway retries)",
    )
    report.equal("requests when three places retry", before, 27)
    report.equal("requests when one place retries", after, 3)

    generous = RetryRules(first_wait=0.05, longest_wait=0.5, spare_retries=1000)
    before = await requests_from(lab.state, lab.gateway(4, retry=generous), 50)
    after = await requests_from(lab.state, lab.gateway(4), 50)
    report.show(
        "Step 4. 50 asks while the provider is down",
        f"{before} requests with no limit on spare retries",
        f"{after} requests with 10 spare retries to share",
    )
    report.equal("requests with no limit", before, 150)
    report.equal("requests with 10 spare retries", after, 60)


if __name__ == "__main__":
    run_alone(drill)
