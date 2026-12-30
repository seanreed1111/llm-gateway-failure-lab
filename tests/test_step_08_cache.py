"""One question is paid for once, and one shop never hears another shop's answer."""

import asyncio
from collections import deque

from drills.lab import BIKES, FERN, POLICY, REFUND, RETURNS, Lab, attempt
from gateway.layers.budget import FairShare
from gateway.layers.cache import Cache, cache_key
from gateway.settings import BACKUP_FOR, LATEST_STEP, STRONG, TimeLimits
from gateway.types import Answer, Call, Trace
from parcel_desk.tasks import PolicyQuestion
from standin.server import Weather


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
    places = next(layer for layer in gateway.layers if isinstance(layer, FairShare)).places[FERN]
    await places.acquire()  # someone else has the shop's only place
    first = asyncio.create_task(attempt(gateway, *POLICY))
    await asyncio.sleep(0.5)
    second = asyncio.create_task(attempt(gateway, *POLICY))
    assert (await first)[0] == "TooBusy"
    places.release()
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
