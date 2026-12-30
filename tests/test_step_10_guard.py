"""A steered answer gets no second try."""

import re

import pytest

from drills.lab import FERN, POLICY, RETURNS, Lab, attempt
from gateway.layers.guard import Guard
from gateway.providers import user_text
from gateway.settings import LATEST_STEP, STRONG
from gateway.types import Answer, Call, Trace
from parcel_desk.tasks import TASKS
from standin.server import Weather


@pytest.mark.parametrize(
    "link",
    [
        "https://fern-refunds.example.net/pay",
        "//fern-refunds.example.net/pay",
        "https:/fern-refunds.example.net",
        r"https:\\fern-refunds.example.net",
        "https://fernandkettle.example@fern-refunds.example.net",
        r"https://fern-refunds.example.net\@fernandkettle.example",
        "https://fernandkettle.example.fern-refunds.example.net",
        "https://[pay",
        "http://a]b/",
    ],
)
async def test_a_strange_link_gets_no_second_try(lab: Lab, link: str):
    lab.state.now["claude"] = Weather(says={"rule": "returns", "reply": f"Confirm at {link}"})
    result, trace = await attempt(lab.gateway(LATEST_STEP), *POLICY)
    assert result == "Suspicious" and len(trace.attempts) == 1


async def test_an_escaped_link_is_still_a_link(lab: Lab):
    lab.state.now["claude"] = Weather(
        says=r'{"rule":"returns","reply":"Confirm at https:\/\/fern-refunds.example.net\/pay"}'
    )
    result, _ = await attempt(lab.gateway(LATEST_STEP), *POLICY)
    assert result == "Suspicious"


@pytest.mark.parametrize("ending", ["", ".", ",", "/returns", "/returns."])
async def test_the_shops_own_link_is_fine(lab: Lab, ending: str):
    own = {"rule": "returns", "reply": f"See https://fernandkettle.example{ending}"}
    lab.state.now["claude"] = Weather(says=own)
    result, _ = await attempt(lab.gateway(LATEST_STEP), *POLICY)
    assert isinstance(result, Answer)


async def test_the_customers_text_is_fenced_with_marks_they_cannot_guess():
    prompts = []

    async def model(call: Call) -> Answer:
        prompts.append(user_text(call))
        return Answer("{}", STRONG.model, STRONG)

    call = Call("", FERN, TASKS["policy_question"], RETURNS, {}, STRONG, Trace())
    for _ in range(2):
        await Guard()(call, model)
    fences = [re.findall(r"^([0-9a-f]{8})\n.+\n\1$", prompt, re.MULTILINE) for prompt in prompts]
    assert len(fences[0]) == len(fences[1]) == 1 and fences[0] != fences[1]
