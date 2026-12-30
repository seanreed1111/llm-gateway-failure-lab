"""The shop comes from its key, and every ending is judged before anyone trusts the answer."""

from contextlib import asynccontextmanager

import httpx2
import pytest

from drills.lab import BIKES, CHIPPED, FERN, POLICY, REFUND, RETURNS, Lab, attempt
from gateway.settings import LATEST_STEP, STRONG, price
from standin.server import Weather


@asynccontextmanager
async def door(lab: Lab):
    transport = httpx2.ASGITransport(app=lab.app(LATEST_STEP))
    async with httpx2.AsyncClient(transport=transport, base_url="http://gateway") as client:
        yield client


def key_of(shop: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {shop}-FAKEFAKEFAKE"}


async def test_the_shop_comes_from_the_key_and_not_from_the_body(lab: Lab):
    body = {"task": "policy_question", "message": RETURNS, "tenant": FERN}
    async with door(lab) as client:
        reply = (await client.post("/v1/ask", json=body, headers=key_of(BIKES))).json()
        assert reply["status"] == "answered"
        assert "14 days" in reply["output"]["reply"]
        assert (await client.post("/v1/ask", json=body)).status_code == 401


async def test_an_outage_is_a_plain_try_later(lab: Lab):
    lab.state.now = {"claude": Weather(status=529), "mistral": Weather(status=529)}
    async with door(lab) as client:
        body = {"task": "policy_question", "message": RETURNS}
        down = await client.post("/v1/ask", json=body, headers=key_of(BIKES))
    assert down.status_code == 503 and down.json()["status"] == "try_later"


async def test_an_unknown_task_and_missing_facts_are_the_apps_mistakes(lab: Lab):
    async with door(lab) as client:
        no_facts = {"task": "refund_request", "message": CHIPPED}
        assert (await client.post("/v1/ask", json=no_facts, headers=key_of(FERN))).status_code == 422
        no_task = {"task": "horoscope", "message": CHIPPED}
        assert (await client.post("/v1/ask", json=no_task, headers=key_of(FERN))).status_code == 404


async def test_a_bad_request_is_never_sent_twice(lab: Lab):
    lab.state.now["claude"] = Weather(status=400)
    result, trace = await attempt(lab.gateway(LATEST_STEP), *REFUND)
    assert result == "BadRequest" and len(trace.attempts) == 1


async def test_a_refusal_goes_to_a_person_and_not_to_another_model(lab: Lab):
    lab.state.now["claude"] = Weather(stop="refusal")
    result, trace = await attempt(lab.gateway(LATEST_STEP), *POLICY)
    assert result == "Declined" and len(trace.attempts) == 1


@pytest.mark.parametrize(
    ("weather", "name"),
    [
        (Weather(status=401), "AccountProblem"),
        (Weather(status=402), "AccountProblem"),
        (Weather(status=400, message="You have reached your specified API usage limits."), "AccountProblem"),
        (Weather(status=404), "ModelGone"),
        (Weather(status=409), "Broken"),
        (Weather(status=429), "RateLimited"),
        (Weather(status=503), "Overloaded"),
        (Weather(cuts_off=True), "CutOff"),
        (Weather(ends_early=True), "CutOff"),
        (Weather(stop="max_tokens"), "Truncated"),
        (Weather(stop="schema_enforcement_failed"), "ShapeMissed"),
    ],
)
async def test_every_provider_error_becomes_one_of_ours(lab: Lab, weather: Weather, name: str):
    lab.state.now["claude"] = weather
    result, _ = await attempt(lab.gateway(1), *POLICY)
    assert result == name


async def test_half_an_answer_still_costs_money(lab: Lab):
    lab.state.now["claude"] = Weather(cuts_off=True)
    _, trace = await attempt(lab.gateway(1), *REFUND)
    assert trace.cost > 0


def test_prices_round_up():
    assert price(STRONG.model, 1_000_000, 0) == 4_000_000
    assert price(STRONG.model, 0, 0, tokens_cached=1) == 1
