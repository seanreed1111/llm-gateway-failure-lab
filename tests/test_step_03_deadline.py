"""One clock covers everything, whatever the later layers do inside it."""

import asyncio

from drills.lab import IMPATIENT, REFUND, Lab, attempt
from gateway.settings import LATEST_STEP, TimeLimits
from standin.server import Weather


async def test_the_whole_deadline_covers_every_try(lab: Lab):
    lab.state.now = {name: Weather(silent_for=5) for name in ("claude", "mistral")}
    started = asyncio.get_running_loop().time()
    result, _ = await attempt(lab.gateway(LATEST_STEP, time_limits=IMPATIENT), *REFUND)
    assert result == "TooSlow"
    assert asyncio.get_running_loop().time() - started < 2.5


async def test_our_own_clock_has_its_own_name(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.2)
    result, _ = await attempt(lab.gateway(3, time_limits=TimeLimits(first_sign=1, gap=1, total=0.1)), *REFUND)
    assert result == "OutOfTime"
