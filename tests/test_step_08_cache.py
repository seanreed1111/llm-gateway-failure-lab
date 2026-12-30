"""One question is paid for once, and one shop never hears another shop's answer."""

import asyncio
import json
from collections import deque
from dataclasses import replace

import pytest

from drills.lab import BIKES, FERN, POLICY, REFUND, RETURNS, Lab, attempt
from gateway.layers.cache import Cache, MemoryAnswers, cache_key
from gateway.settings import BACKUP_FOR, LATEST_STEP, STRONG, TimeLimits
from gateway.types import Answer, Call, Trace
from parcel_desk.tasks import PolicyQuestion, PolicyReply
from standin.server import Weather

# As a version of the app with another reply format could have left it.
OLD_SHAPE = json.dumps(
    {
        "text": '{"answer": "30 days"}',
        "model": STRONG.model,
        "target": {"provider": STRONG.provider, "model": STRONG.model},
        "is_checked": True,
    }
)


async def test_tenants_never_share_a_cached_answer(lab: Lab):
    gateway = lab.gateway(LATEST_STEP)
    fern = await gateway.ask(FERN, "policy_question", RETURNS)
    bikes = await gateway.ask(BIKES, "policy_question", RETURNS)
    again = await gateway.ask(FERN, "policy_question", "  what is YOUR return policy? ")
    assert "30 days" in fern.text and "14 days" in bikes.text
    assert again.from_cache and lab.state.calls("claude") == 2


async def test_refunds_are_never_cached(lab: Lab):
    gateway = lab.gateway(8)
    await gateway.ask(*REFUND)
    await gateway.ask(*REFUND)
    assert lab.state.calls("claude") == 2


async def test_a_customer_who_hangs_up_does_not_spoil_it_for_the_others(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.1)
    gateway = lab.gateway(8)
    first = asyncio.create_task(gateway.ask(*POLICY))
    await asyncio.sleep(0.03)
    second = asyncio.create_task(gateway.ask(*POLICY))
    await asyncio.sleep(0.03)
    first.cancel()
    assert "30 days" in (await second).text
    assert lab.state.calls("claude") == 1


async def test_a_follower_does_not_inherit_the_first_askers_clock(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.02)
    gateway = lab.gateway(8, time_limits=TimeLimits(first_sign=1, gap=1, total=0.25))
    cache = next(layer for layer in gateway.layers if isinstance(layer, Cache))
    lab.state.queue["claude"] = deque([Weather(works_for=0.5)])
    first = asyncio.create_task(attempt(gateway, *POLICY))
    await asyncio.sleep(0.2)
    second, _ = await attempt(gateway, *POLICY)
    assert (await first)[0] == "OutOfTime"
    assert isinstance(second, Answer) and not cache.running


async def test_a_follower_does_not_inherit_the_first_askers_place_in_line(lab: Lab):
    limits = TimeLimits(first_sign=5, gap=5, total=1)
    gateway = lab.gateway(8, asks_at_once_per_tenant=1, time_limits=limits)
    place = await gateway.stores.places.take(FERN, 1)  # someone else has the shop's only place
    first = asyncio.create_task(attempt(gateway, *POLICY))
    await asyncio.sleep(0.5)
    second = asyncio.create_task(attempt(gateway, *POLICY))
    assert (await first)[0] == "TooBusy"
    await gateway.stores.places.give_back(FERN, place)
    assert isinstance((await second)[0], Answer)


async def test_an_old_answer_is_asked_again(lab: Lab):
    gateway = lab.gateway(8, cache_seconds=0.05)
    await gateway.ask(*POLICY)
    await asyncio.sleep(0.1)
    assert not (await gateway.ask(*POLICY)).from_cache


async def test_a_longer_model_name_in_the_reply_is_still_the_model_we_asked(lab: Lab):
    lab.state.now["claude"] = Weather(answers_as="claude-opus-5-6-20261015")
    gateway = lab.gateway(8)
    await gateway.ask(*POLICY)
    assert (await gateway.ask(*POLICY)).from_cache


def test_the_key_holds_the_shop_even_when_the_prompt_does_not_name_it():
    class SamePromptForAll(PolicyQuestion):
        def instructions(self, tenant: str) -> str:
            return "Answer politely."

    call = Call("", FERN, SamePromptForAll(), RETURNS, {}, STRONG, Trace())
    assert cache_key(call, [STRONG]) != cache_key(call.but(tenant=BIKES), [STRONG])


async def test_a_backups_answer_is_not_kept(lab: Lab):
    gateway = lab.gateway(LATEST_STEP)
    lab.state.now["claude"] = Weather(status=404)
    backups = {backup.model for backup in BACKUP_FOR.values()}
    assert (await gateway.ask(*POLICY)).model in backups
    lab.state.now.clear()
    again = await gateway.ask(*POLICY)
    assert again.model not in backups and not again.from_cache


async def test_an_answer_comes_out_of_the_cache_as_it_went_in(lab: Lab):
    gateway = lab.gateway(LATEST_STEP)
    first, again = await gateway.ask(*POLICY), await gateway.ask(*POLICY)
    assert again == replace(first, from_cache=True) and isinstance(again.output, PolicyReply)


class OneNote:
    """A store that has the same text for every question."""

    def __init__(self, text: str):
        self.text = text

    async def get(self, key: str) -> str | None:
        return self.text

    async def put(self, key: str, answer: str, keep_seconds: float) -> None:
        self.text = answer


@pytest.mark.parametrize("text", ["not JSON", "{}", OLD_SHAPE])
async def test_a_kept_answer_that_makes_no_sense_is_asked_again(lab: Lab, text: str):
    gateway = lab.gateway(LATEST_STEP)
    cache = next(layer for layer in gateway.layers if isinstance(layer, Cache))
    cache.store = OneNote(text)
    assert not (await gateway.ask(*POLICY)).from_cache
    assert (await gateway.ask(*POLICY)).from_cache


async def test_a_late_customer_never_finds_the_question_neither_kept_nor_running(lab: Lab):
    """The first look at a slow store and the first answer can cross. That must not cost a second request."""

    class SlowStore(MemoryAnswers):
        async def get(self, key: str) -> str | None:
            found = await super().get(key)
            await asyncio.sleep(0.1)  # and only now is the reply on its way back
            return found

    gateway = lab.gateway(8)
    next(layer for layer in gateway.layers if isinstance(layer, Cache)).store = SlowStore()
    asks = []
    for _ in range(20):
        asks.append(asyncio.create_task(gateway.ask(*POLICY)))
        await asyncio.sleep(0.01)
    await asyncio.gather(*asks)
    assert lab.state.calls("claude") == 1
