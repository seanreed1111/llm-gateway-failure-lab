"""Step 1. One door: the shop comes from its key, and the app never sees a provider's own mistakes.

uv run python -m drills.step_01_one_door
"""

import anthropic
import httpx2

from drills.lab import BIKES, FERN, POLICY, RETURNS, Lab, attempt, named, run_alone
from drills.report import Report
from parcel_desk.tasks import TASKS
from standin.server import CLEAR, Weather


async def without_a_gateway(lab: Lab) -> str:
    """What the app gets when it calls the model itself and joins up the text."""
    async with anthropic.AsyncAnthropic(
        api_key="claude-FAKEFAKEFAKE", base_url=lab.url, max_retries=0
    ) as client:
        try:
            async with client.messages.stream(
                model="claude-opus-5-6",
                max_tokens=2_000,
                system=[{"type": "text", "text": TASKS["policy_question"].instructions(FERN)}],
                messages=[{"role": "user", "content": RETURNS}],
            ) as stream:
                return "".join([text async for text in stream.text_stream])
        except anthropic.APIError as error:
            return f"anthropic.{type(error).__name__}"


async def drill(lab: Lab, report: Report) -> None:
    lab.state.now["claude"] = Weather(ends_early=True)
    before = await without_a_gateway(lab)
    after, _ = await attempt(lab.gateway(1), *POLICY)
    report.show(
        "Step 1. The model stops half way, with HTTP 200 and no error",
        f"taken for an answer: {before}",
        named(after),
    )
    report.holds(
        "the app alone gets half an answer", is_so=before.startswith('{"rule"') and before[-1] != "}"
    )
    report.equal("the gateway's verdict on half an answer", after, "CutOff")

    lab.state.now["claude"] = Weather(status=529)
    before = await without_a_gateway(lab)
    after, _ = await attempt(lab.gateway(1), *POLICY)
    report.show(
        "Step 1. The provider is overloaded",
        f"the app has to know {before}",
        f"{named(after)}, our own error",
    )
    report.holds("the app alone sees the provider's error", is_so=before.startswith("anthropic."))
    report.equal("the gateway's name for it", after, "Overloaded")

    lab.state.now["claude"] = CLEAR
    named_in_body = await lab.gateway(1).ask(FERN, "policy_question", RETURNS)
    transport = httpx2.ASGITransport(app=lab.app(1))
    async with httpx2.AsyncClient(transport=transport, base_url="http://gateway") as client:
        body = {"task": "policy_question", "message": RETURNS, "tenant": FERN}
        key = {"Authorization": f"Bearer {BIKES}-FAKEFAKEFAKE"}
        reply = (await client.post("/v1/ask", json=body, headers=key)).json()
        stranger = (await client.post("/v1/ask", json=body)).status_code
    report.show(
        "Step 1. Northside Bikes names Fern & Kettle in the request body",
        f"a door that believes the body: {named_in_body.text}",
        f"a door that reads the key:      {reply['text']}",
    )
    report.note(f"with no key at all: HTTP {stranger}")
    report.holds("the body's shop allows 30 days", is_so="30 days" in named_in_body.text)
    report.holds("the key's shop allows 14 days", is_so="14 days" in reply["text"])
    report.equal("a request with no key", stranger, 401)


if __name__ == "__main__":
    run_alone(drill)
