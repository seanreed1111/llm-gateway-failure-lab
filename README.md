# LLM gateway failure lab

A small gateway that sits between an app and its AI language models, built one safeguard at a time, for developers and teams who want to see each failure happen and be handled.

> **Status: in progress.** All ten steps of the gateway are here and tested against a stand-in on your own machine. No real model has been called yet. The [plan](#the-plan) shows what comes next.

## Why this exists

Companies that build on language models depend on services that are slow, charge by the word, go down, and sometimes answer wrongly with full confidence. One bad afternoon can mean customers left waiting, a month's budget gone by lunch, or a promise the business never made.

This project shows, with code that anyone can run for free, how one well-placed service contains those problems, and which ones it can't. The example is Parcel Desk, an invented service that drafts customer replies for three small online shops.

## Tech stack at a glance

| Technology | Version | Why it's here |
| --- | --- | --- |
| Python | 3.13 | The language of the gateway and its tests |
| FastAPI | 0.170.4 | The gateway's own API, async throughout |
| anthropic | 2.25.0 | Claude's own library, for its real streaming format |
| httpx2 | 2.18.4 | Async HTTP, for Mistral's streaming format |
| Pydantic | 2.14.4 | Typed requests and typed model output |
| pydantic-settings | 2.16.4 | One settings object, read once at startup |
| structlog | 26.1.0 | One log row for each request |
| SQLite | Python's own | The budget ledger |
| uv | 0.11.32 | Installs the exact packages in the lockfile |
| pytest, Pyright, Ruff | 9.2.0, 1.1.414, 0.17.8 | Tests, type checks, lint and format |
| gitleaks, zizmor | 8.30.1, 1.33.1 | Keep secrets out of the repo, and check the CI workflows |
| beads | 1.5.0 | Issue tracker that lives in the repo |

## What each step shows

Each safeguard is one step, and each step has a drill: a small program that makes the failure happen without the safeguard, then with it, and fails if its numbers are wrong.

| Step | The failure | Without the step | With it |
| --- | --- | --- | --- |
| 1. One door | The model stops half way, with no error | Half an answer is taken for a whole one | A clear error of our own |
| 1. One door | A shop names another shop in its request | It gets the other shop's rules | It gets its own, because its key decides |
| 2. Record | Someone asks what happened to a request | No trace of it | The model, the outcome and the cost, without the customer's words |
| 3. Deadline | The model says nothing for 3 seconds | The customer waits 3 seconds | Given up after 0.3 seconds |
| 4. Retries | One "slow down", then one "overloaded" | An error | An answer on the third try |
| 4. Retries | The provider is down and three places retry | 27 requests for one question | 3 requests |
| 5. Fallback | The provider is down for 20 questions | None answered | All 20 answered by another company's model |
| 6. Budget | One shop sends 200 questions with $0.10 for the day | $0.27 spent | $0.06 spent, and the other shops keep working |
| 6. Fair share | One shop fills the provider's line | Another shop's 5 questions go unanswered | All 5 are answered, while the first shop still waits in line |
| 7. Checks | The model offers $84.00 for a $19.00 cup | Delivered | Stopped |
| 8. Cache | 20 customers ask the same question at once | 20 requests | 1 request |
| 9. Routing | 8 easy questions and 2 refunds | $0.0089 | $0.0030, all 10 still answered |
| 10. Guard | A customer's email plants a link to another site | The link goes out | Held for a person |
| None | A customer lies about what broke | A normal refund draft | The same. Only a person can catch it |

The waits are shortened for the lab. The answers are scripted, so the numbers show how the gateway behaves, and say nothing about how good a real model is.

## How it works

The app sends every question to the gateway, with the shop's key. The question passes through the layers from the outside in, and the answer comes back out the same way.

- **`gateway/`:** the door (`app.py`), one request to one model (`attempt.py`), the providers' formats (`providers.py`), and the order of the layers (`stack.py`).
- **`gateway/layers/`:** one small class for each safeguard.
- **`parcel_desk/`:** the three invented shops and the two jobs they give the gateway.
- **`standin/`:** a stand-in for the model providers. It speaks their real streaming formats on your own machine, and fails on command.
- **`drills/`:** one drill for each step.

## Setup (WSL or Linux)

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs Python 3.13 by itself if it's missing. You don't need an API key, and nothing here costs money.

```bash
git clone https://github.com/seanreed1111/llm-gateway-failure-lab
cd llm-gateway-failure-lab
uv sync
```

## Usage

```bash
uv run python -m drills                          # every drill, in under a minute
uv run python -m drills.step_01_one_door         # one drill
GATEWAY_LAB_STEP=10 uv run python -m drills.serve   # the gateway on port 8000, built up to one step
```

With `drills.serve` running, ask it something from a second terminal:

```bash
curl -s http://127.0.0.1:8000/v1/ask \
  -H "Authorization: Bearer northside-bikes-FAKEFAKEFAKE" -H "Content-Type: application/json" \
  -d '{"task": "policy_question", "message": "What is your return policy?"}'
```

Each step is one commit, and works by itself.

```bash
git log --oneline --grep '^step-'    # the steps
scripts/check_step.sh 01             # the tests and the drill of one step, at its own commit
```

## Testing and CI

```bash
uv run ruff check . && uv run ruff format --check .
uv run pyright
uv run pytest
```

Every pull request and every push to `main` runs these three, every drill, a gitleaks scan of every commit, zizmor on the workflows, and [code-health](https://github.com/seanreed1111/claude-plugins-for-python-devs/tree/main/plugins/code-health), which only warns. A second workflow checks out each step's own commit and runs its tests and its drill there.

## The plan

Each phase is one pull request. The same list, with details, is in beads: run `bd bootstrap`, then `bd list --all`.

| Phase | What it adds | State |
| --- | --- | --- |
| 0 | Repo setup and checks | Done |
| 1 | The gateway, one commit for each of its ten steps | Done |
| 2 | Two copies behind a load balancer, with Postgres and Valkey | Next |
| 3 | A page with a button for each failure | Planned |
| 4 | Streaming answers to the reader | Planned |
| 5 | Traces, and a page with cost, waits and fallbacks per shop | Planned |
| 6 | An architecture document with checked code references | Planned |
| 7 | Optional: the same questions sent to real models | Planned |

## Known limits

- The ledger is SQLite, and the fair share, the breaker and the spare retries are kept in memory. That is right for one copy of the gateway. Two copies would each allow the full amount, which is what phase 2 is about.
- The cache lives in memory and never shrinks.
- The guard finds links that start with `http:`, `https:` or `//`. A site written as plain words, such as `shop.example/pay`, gets through to the person who reads the draft.

## License

MIT. See [LICENSE](LICENSE).
