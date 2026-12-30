"""The backup answers when the main model can't, and only a sick model is rested."""

import asyncio

import httpx2
import pytest

from drills.lab import FERN, IMPATIENT, POLICY, REFUND, RETURNS, Lab, attempt, results
from gateway.errors import Broken
from gateway.layers.fallback import Breaker
from gateway.providers import MistralProvider
from gateway.settings import BACKUP_FOR, LATEST_STEP, STRONG, RetryRules, TimeLimits
from gateway.types import Answer, Call, Trace
from parcel_desk.tasks import TASKS
from standin.server import Weather


async def test_a_long_retry_after_goes_to_the_backup_at_once(lab: Lab):
    lab.state.now["claude"] = Weather(status=429, retry_after=60)
    result, trace = await attempt(lab.gateway(5), *REFUND)
    assert isinstance(result, Answer) and result.model == BACKUP_FOR[STRONG].model
    assert results(trace) == ["RateLimited", "ok"]


async def test_rate_limits_do_not_open_the_breaker(lab: Lab):
    gateway = lab.gateway(5, retry=RetryRules(tries=1))
    lab.state.now["claude"] = Weather(status=429)
    for _ in range(8):
        await attempt(gateway, *REFUND)
    assert lab.state.calls("claude") == 8


async def test_one_ask_tests_a_rested_model_while_the_others_use_the_backup(lab: Lab):
    gateway = lab.gateway(5)
    lab.state.now["claude"] = Weather(status=529)
    for _ in range(3):
        await attempt(gateway, *REFUND)
    await asyncio.sleep(0.6)  # the breaker rests for 0.5 s in the lab
    lab.state.seen.clear()
    lab.state.now["claude"] = Weather(works_for=0.3)
    await asyncio.gather(*(attempt(gateway, *REFUND) for _ in range(5)))
    assert lab.state.calls("claude") == 1 and lab.state.calls("mistral") == 4


async def test_a_garbled_reply_from_the_backup_is_one_of_our_errors(lab: Lab):
    provider = lab.gateway(5).providers["mistral"]
    assert isinstance(provider, MistralProvider)
    await provider.close()
    lies_about_its_encoding = httpx2.Response(
        200, headers={"content-encoding": "gzip"}, stream=httpx2.ByteStream(b"not gzip")
    )
    provider.client = httpx2.AsyncClient(
        base_url="http://mistral", transport=httpx2.MockTransport(lambda request: lies_about_its_encoding)
    )
    call = Call("", FERN, TASKS["policy_question"], RETURNS, {}, BACKUP_FOR[STRONG], Trace())
    with pytest.raises(Broken):
        async for _ in provider.stream(call):
            pass


async def test_running_out_of_our_own_time_does_not_blame_the_model(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.2)
    gateway = lab.gateway(5, time_limits=TimeLimits(first_sign=1, gap=1, total=0.1))
    breaker = next(layer for layer in gateway.layers if isinstance(layer, Breaker))
    result, _ = await attempt(gateway, *REFUND)
    assert result == "OutOfTime" and breaker.health[STRONG].failures == 0


async def test_both_providers_down_is_one_clear_error(lab: Lab):
    lab.state.now = {"claude": Weather(status=529), "mistral": Weather(status=500)}
    result, _ = await attempt(lab.gateway(LATEST_STEP), *REFUND)
    assert result == "Broken"


@pytest.mark.parametrize(
    ("weather", "name", "tries"),
    [
        (Weather(status=401), "AccountProblem", 1),
        (Weather(status=402), "AccountProblem", 1),
        (
            Weather(status=400, message="You have reached your specified API usage limits."),
            "AccountProblem",
            1,
        ),
        (Weather(status=409), "Broken", 3),
        (Weather(stop="max_tokens"), "Truncated", 1),
        (Weather(stop="schema_enforcement_failed"), "ShapeMissed", 3),
    ],
)
async def test_the_backup_answers_when_the_main_account_or_answer_fails(
    lab: Lab, weather: Weather, name: str, tries: int
):
    lab.state.now["claude"] = weather
    result, trace = await attempt(lab.gateway(LATEST_STEP), *POLICY)
    assert isinstance(result, Answer) and result.model in {backup.model for backup in BACKUP_FOR.values()}
    assert results(trace) == [name] * tries + ["ok"]


async def test_a_cancelled_mistral_answer_is_charged_in_full(lab: Lab):
    lab.state.now = {"claude": Weather(status=404), "mistral": Weather(stalls_for=3)}
    _, trace = await attempt(lab.gateway(5, time_limits=IMPATIENT), *REFUND)
    assert trace.attempts[-1].tokens_out == TASKS["refund_request"].max_output
