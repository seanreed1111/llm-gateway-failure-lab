"""Two copies of the gateway behind a load balancer: first each with its own stores, then with shared ones.

Needs Docker, starts its own containers and removes them at the end: uv run python -m drills.two_copies
"""

import asyncio
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2

from drills.compose import SEPARATE, SHARED, Containers, containers
from drills.lab import BIKES, CHIPPED, FERN, PAPER
from drills.report import Report
from gateway.settings import price
from parcel_desk.shops import ORDER

LIMIT = 0.10  # dollars a day for Northside Bikes, as compose.yaml has it
HOLD_SECONDS = 30  # as compose.drill.yaml has it
# A big order goes straight to the strong model. Paperlark's $0.06 has room for one such ask at a time.
BIG_ORDER = {**ORDER, "total_cents": 25_000}


@dataclass
class TwoCopies:
    """The running system, seen from outside."""

    client: httpx2.AsyncClient
    balancer: str
    copies: dict[str, str]  # each copy's own address
    standin: str

    async def ask(self, shop: str, message: str, order: dict[str, Any] | None = None, at: str = "") -> Any:
        """Through the balancer, or straight to one copy."""
        body = {"task": "refund_request" if order else "policy_question", "message": message}
        return await self.client.post(
            f"http://{at or self.balancer}/v1/ask",
            json=body | ({"facts": order} if order else {}),
            headers={"Authorization": f"Bearer {shop}-FAKEFAKEFAKE"},
        )

    async def provider(self) -> dict[str, Any]:
        """The provider's side of the story: what was asked, and what it charges for."""
        return (await self.client.get(f"http://{self.standin}/seen")).json()

    async def until_busy(self, asks: int = 1) -> None:
        """Wait until the provider is working on this many asks."""
        async with asyncio.timeout(20):
            while (await self.provider())["busy"] < asks:
                await asyncio.sleep(0.05)

    async def new_day(self, **weather: Any) -> None:
        """Empty the stand-in's lists and set how it behaves from now on."""
        await self.client.post(f"http://{self.standin}/forget")
        await self.client.post(f"http://{self.standin}/weather/claude", json=weather)


@asynccontextmanager
async def seen_from_outside(ours: Containers) -> AsyncIterator[TwoCopies]:
    names = ("gateway-a", "gateway-b")
    limits = httpx2.Limits(max_connections=None, max_keepalive_connections=0)
    # Everything is on this machine, so a proxy from the environment has no business here.
    async with httpx2.AsyncClient(timeout=60, limits=limits, trust_env=False) as client:
        yield TwoCopies(
            client,
            await ours.address("balancer", 8080),
            {name: await ours.address(name, 8000) for name in names},
            await ours.address("standin", 9000),
        )


def status(reply: Any) -> str:
    return reply.json()["status"]


def bill(charged: list[tuple[str, int, int]]) -> float:
    """In dollars, from the provider's list and not from our ledger, which is what's being tested."""
    return sum(price(*one) for one in charged) / 1e6


async def stay_clear_of_midnight(seconds: float = 90) -> None:
    """A budget starts again at midnight UTC, and then the numbers would be about two days."""
    now = datetime.now(UTC)
    left = 86_400 - (now.hour * 3600 + now.minute * 60 + now.second)
    if left < seconds:
        print(f"\nWaiting {left + 1} seconds, for a new day to start.")
        await asyncio.sleep(left + 1)


async def a_flood_of_spending(system: TwoCopies) -> tuple[float, Counter[str], Counter[str]]:
    """What the provider charged, who answered, and what the shop was told."""
    await system.new_day()
    replies = await asyncio.gather(*(system.ask(BIKES, CHIPPED, ORDER) for _ in range(200)))
    told = Counter(map(status, replies))
    answered_by = Counter(r.headers["X-Served-By"] for r in replies if status(r) == "answered")
    return bill((await system.provider())["charged"]), answered_by, told


async def a_crowded_line(system: TwoCopies) -> int:
    """The most asks of one shop that the provider saw at one moment."""
    await system.new_day(works_for=0.5)
    replies = await asyncio.gather(*(system.ask(FERN, f"May I return parcel {n}?") for n in range(24)))
    assert {status(r) for r in replies} == {"answered"}
    return (await system.provider())["most_at_once"]


async def the_same_question_twice(system: TwoCopies) -> int:
    """How many requests it takes when a different copy gets the question the second time."""
    await system.new_day()
    for address in system.copies.values():
        assert status(await system.ask(FERN, "What is your return policy?", at=address)) == "answered"
    return len((await system.provider())["requests"])


@dataclass
class Crash:
    customer_got_an_answer: bool
    told_meanwhile: str  # what the next ask heard while the dead copy's money was still held
    seconds_until_free: float
    answered_by: set[str]


async def a_copy_dies(ours: Containers, system: TwoCopies) -> Crash:
    """Kill the copy that is waiting for an answer, and see when the money it held can be spent again."""
    await system.new_day(works_for=11)
    asked = asyncio.create_task(system.ask(PAPER, CHIPPED, BIG_ORDER, at=system.copies["gateway-a"]))
    await system.until_busy()
    held_since = time.monotonic()  # a moment after the hold was made
    await ours.kill("gateway-a")
    [lost] = await asyncio.gather(asked, return_exceptions=True)
    await system.new_day()

    told_meanwhile = status(await system.ask(PAPER, CHIPPED, BIG_ORDER))
    while status(reply := await system.ask(PAPER, CHIPPED, BIG_ORDER)) != "answered":
        assert time.monotonic() < held_since + 3 * HOLD_SECONDS, "the money never came back"
    seconds = time.monotonic() - held_since
    others = await asyncio.gather(*(system.ask(FERN, f"Do you ship to island {n}?") for n in range(10)))
    answered_by = {r.headers["X-Served-By"] for r in [reply, *others] if status(r) == "answered"}
    return Crash(not isinstance(lost, httpx2.RequestError), told_meanwhile, seconds, answered_by)


async def drill(ours: Containers, report: Report) -> None:
    await stay_clear_of_midnight()
    await ours.up(files=SEPARATE)
    async with seen_from_outside(ours) as system:
        spent_apart, answered_apart, _ = await a_flood_of_spending(system)
        crowd_apart = await a_crowded_line(system)
        requests_apart = await the_same_question_twice(system)
    await ours.down()  # the shared stores start empty, whatever the first half did
    await stay_clear_of_midnight()
    await ours.up(files=SHARED)
    async with seen_from_outside(ours) as system:
        spent, answered, told = await a_flood_of_spending(system)
        crowd = await a_crowded_line(system)
        requests = await the_same_question_twice(system)
        crash = await a_copy_dies(ours, system)

    report.show(
        f"Budget. One shop sends 200 asks to two copies, with ${LIMIT:.2f} for the day",
        f"${spent_apart:.3f} charged when each copy keeps its own ledger",
        f"${spent:.3f} charged with one ledger, {told['over_budget']} asks told no,"
        f" answers from both copies: {dict(sorted(answered.items()))}",
    )
    report.between("charged with a ledger for each copy", spent_apart, LIMIT + 0.001, 2 * LIMIT)
    report.between("charged with one ledger", spent, LIMIT / 2, LIMIT)
    report.equal("copies that answered, apart", len(answered_apart), 2)
    report.equal("copies that answered, sharing", len(answered), 2)

    report.show(
        "Fair share. One shop sends 24 asks at once, and may have 4 at the provider",
        f"up to {crowd_apart} at the provider at once",
        f"up to {crowd}",
    )
    report.between("at once, with a line for each copy", crowd_apart, 5, 8)
    report.between("at once, with one line", crowd, 2, 4)

    report.show(
        "Cache. The same question reaches one copy, and then the other",
        f"{requests_apart} requests",
        f"{requests} request",
    )
    report.equal("requests with a cache for each copy", requests_apart, 2)
    report.equal("requests with one cache", requests, 1)

    print("\nCrash. A copy is killed while it waits for an answer, holding the shop's last money for the day")
    report.note(f"the next ask was told: {crash.told_meanwhile}")
    report.note(
        f"the money was free again after {crash.seconds_until_free:.1f} s. A hold lasts {HOLD_SECONDS} s"
    )
    report.note(f"meanwhile, asks were answered by {', '.join(sorted(crash.answered_by))}")
    report.holds("the ask on the killed copy was lost", is_so=not crash.customer_got_an_answer)
    report.equal("the next ask while the money was held", crash.told_meanwhile, "try_later")
    # It can't come early. It's seen as late as one ask takes to notice, plus some room for a busy machine.
    report.between("seconds until free", crash.seconds_until_free, HOLD_SECONDS - 2, HOLD_SECONDS + 5)
    report.equal("who answers after the crash", crash.answered_by, {"gateway-b"})


async def main() -> int:
    report = Report()
    async with containers("gateway-lab-drill") as ours:
        await drill(ours, report)
        if report.wrong:
            print(await ours.what_happened())
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
