"""The cheap model goes first, unless the ask looks hard."""

from drills.lab import CHIPPED, FERN, REFUND, Lab
from gateway.settings import CHEAP, STRONG, price
from parcel_desk.shops import ORDER


async def test_the_cheap_model_goes_first_and_the_strong_one_repairs(lab: Lab):
    answer = await lab.gateway(9).ask(*REFUND)
    assert answer.model == STRONG.model
    assert [model for _, model in lab.state.seen] == [CHEAP.model, STRONG.model]


async def test_a_large_order_starts_with_the_strong_model(lab: Lab):
    await lab.gateway(9).ask(FERN, "refund_request", CHIPPED, ORDER | {"total_cents": 25_000})
    assert [model for _, model in lab.state.seen] == [STRONG.model]


def test_even_the_cheap_model_costs_something():
    assert price(CHEAP.model, 1, 0) == 1
