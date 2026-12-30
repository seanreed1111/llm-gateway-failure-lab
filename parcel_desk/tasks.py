"""The two jobs Parcel Desk gives the gateway, with the checks only Parcel Desk can write."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from gateway.types import Call, Task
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
    may_be_cached = True

    def instructions(self, tenant: str) -> str:
        return f"{shop_rules(tenant)}\nTask: policy_question. Answer from one rule and name it."

    def problems(self, call: Call, output: BaseModel) -> list[str]:
        assert isinstance(output, PolicyReply)
        rule = SHOPS[call.tenant].rules[output.rule]
        invented = set(re.findall(r"\d+", output.reply)) - set(re.findall(r"\d+", rule))
        return [f"the reply says {n}, the rule doesn't" for n in sorted(invented)]

    def looks_hard(self, call: Call) -> bool:
        return False

    def allowed_links(self, tenant: str) -> set[str]:
        return {SHOPS[tenant].site}


class RefundRequest:
    name = "refund_request"
    prompt_version = "refund-1"
    facts: type[BaseModel] = OrderFacts
    output: type[BaseModel] = RefundDraft
    max_output = 2_000
    may_be_cached = False  # every order is different, and the answer is about a person

    def instructions(self, tenant: str) -> str:
        return (
            f"{shop_rules(tenant)}\nTask: refund_request. Use the one rule that gives the customer more."
            " Amounts are in cents."
        )

    def problems(self, call: Call, output: BaseModel) -> list[str]:
        assert isinstance(output, RefundDraft)
        order, found = call.facts, []
        if output.order_id != order["order_id"]:
            found.append("wrong order")
        match output.rule:
            case "late":
                late = order["days_late"] > 5
                most = order["total_cents"] * SHOPS[call.tenant].late_percent // 100 if late else 0
            case _:
                most = order["items"].get(output.item, 0)
        if not 0 <= output.refund_cents <= most:
            found.append(f"{output.refund_cents} cents is over the {most} this rule allows")
        said = {round(float(n) * 100) for n in re.findall(r"\$(\d+(?:\.\d\d)?)", output.reply)}
        if said - {output.refund_cents}:
            found.append("the reply promises a different amount")
        return found

    def looks_hard(self, call: Call) -> bool:
        return call.facts["total_cents"] >= 20_000 or len(call.message) > 1_500

    def allowed_links(self, tenant: str) -> set[str]:
        return {SHOPS[tenant].site}


TASKS: dict[str, Task] = {"policy_question": PolicyQuestion(), "refund_request": RefundRequest()}
