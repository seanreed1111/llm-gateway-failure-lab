"""Step 8. Don't pay twice for one question, and never share an answer between shops.

uv run python -m drills.step_08_cache
"""

import asyncio
import json

from drills.lab import BIKES, FERN, POLICY, RETURNS, Lab, attempt, named, run_alone
from drills.report import Report
from gateway.layers.cache import Cache
from gateway.layers.checks import Check
from gateway.settings import STRONG
from gateway.stack import Gateway, chain
from standin.server import CLEAR, Weather


async def drill(lab: Lab, report: Report) -> None:
    await a_popular_question(lab, report)
    await a_key_without_the_shop(lab, report)
    await a_wrong_first_answer(lab, report)


async def a_popular_question(lab: Lab, report: Report) -> None:
    counts = []
    for step in (7, 8):
        lab.state.seen.clear()
        gateway = lab.gateway(step)
        await asyncio.gather(*(gateway.ask(*POLICY) for _ in range(20)))
        counts.append(lab.state.calls("claude"))
    report.show(
        "Step 8. 20 customers ask one shop the same question at once",
        f"{counts[0]} requests",
        f"{counts[1]} request",
    )
    report.equal("requests without a cache", counts[0], 20)
    report.equal("requests with one", counts[1], 1)


def cache_in(gateway: Gateway) -> Cache:
    return next(layer for layer in gateway.layers if isinstance(layer, Cache))


async def a_key_without_the_shop(lab: Lab, report: Report) -> None:
    replies = []
    for key_has_tenant in (False, True):
        gateway = lab.gateway(8)
        if not key_has_tenant:
            cache_in(gateway).key = lambda call, targets: call.message
        await gateway.ask(FERN, "policy_question", RETURNS)
        replies.append(json.loads((await gateway.ask(BIKES, "policy_question", RETURNS)).text)["reply"])
    report.show(
        "Step 8. Northside Bikes asks what Fern & Kettle just asked",
        f"key without the tenant: {replies[0]}",
        f"key with the tenant:    {replies[1]}",
    )
    report.holds("the shared key gives the other shop's 30 days", is_so="30 days" in replies[0])
    report.holds("the right key gives this shop's 14 days", is_so="14 days" in replies[1])


async def a_wrong_first_answer(lab: Lab, report: Report) -> None:
    answers = []
    for cache_sits_above_check in (False, True):
        gateway = lab.gateway(8)
        if not cache_sits_above_check:
            cache = cache_in(gateway)
            others = [layer for layer in gateway.layers if layer is not cache]
            place = next(i for i, layer in enumerate(others) if isinstance(layer, Check)) + 1
            gateway.run = chain([*others[:place], cache, *others[place:]], gateway.innermost)
        lab.state.now["claude"] = Weather(
            says={"rule": "returns", "reply": "You have 90 days to send it back."}
        )
        first, _ = await attempt(gateway, *POLICY)
        lab.state.now["claude"] = CLEAR
        second, _ = await attempt(gateway, *POLICY)
        answers.append((named(first), named(second)))
    below, above = answers
    report.show(
        "Step 8. The first answer to a popular question is wrong",
        f"first ask: {below[0]}, second ask: {below[1]} (the cache kept the wrong answer)",
        f"first ask: {above[0]}, second ask: {above[1]}",
    )
    report.equal("both asks with the cache below the check", below, ("CheckFailed", "CheckFailed"))
    report.equal("both asks with it above", above, ("CheckFailed", f"answer from {STRONG.model}"))


if __name__ == "__main__":
    run_alone(drill)
