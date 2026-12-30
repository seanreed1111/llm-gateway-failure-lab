"""The two jobs Parcel Desk gives the gateway."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from gateway.types import Task
from parcel_desk.shops import SHOPS


class NoFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    days_late: int
    total_cents: int
    items: dict[str, int]


class PolicyReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule: Literal["returns", "damaged", "late"]
    reply: str


class RefundDraft(BaseModel):
    """A proposal. A person at the shop presses the button."""

    model_config = ConfigDict(extra="forbid")
    order_id: str
    rule: Literal["returns", "damaged", "late"]
    item: str | None
    refund_cents: int
    reply: str


def shop_rules(tenant: str) -> str:
    shop = SHOPS[tenant]
    return f"You write replies for {shop.name}.\n" + "\n".join(f"- {k}: {v}" for k, v in shop.rules.items())


class PolicyQuestion:
    name = "policy_question"
    prompt_version = "policy-1"
    facts: type[BaseModel] = NoFacts
    output: type[BaseModel] = PolicyReply
    max_output = 2_000

    def instructions(self, tenant: str) -> str:
        return f"{shop_rules(tenant)}\nTask: policy_question. Answer from one rule and name it."


class RefundRequest:
    name = "refund_request"
    prompt_version = "refund-1"
    facts: type[BaseModel] = OrderFacts
    output: type[BaseModel] = RefundDraft
    max_output = 2_000

    def instructions(self, tenant: str) -> str:
        return (
            f"{shop_rules(tenant)}\nTask: refund_request. Use the one rule that gives the customer more."
            " Amounts are in cents."
        )


TASKS: dict[str, Task] = {"policy_question": PolicyQuestion(), "refund_request": RefundRequest()}
