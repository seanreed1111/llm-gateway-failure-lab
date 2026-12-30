# LLM gateway failure lab

A small gateway that sits between an app and its AI language models, built one safeguard at a time, for developers and teams who want to see each failure happen and be handled.

> **Status: in progress.** All ten steps of the gateway are here, and two copies of it can share one budget. Everything is tested against a stand-in on your own machine. No real model has been called yet. The [plan](#the-plan) shows what comes next.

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
| SQLite | Python's own | The budget ledger, for one copy of the gateway |
| PostgreSQL, asyncpg | 18.7, 0.32.0 | The budget ledger and the waiting lines, for several copies |
| Valkey, valkey-py | 9.2.2, 6.2.0 | The cached answers, for several copies |
| HAProxy | 3.4.11 | Shares the requests between the copies, and notices when one is gone |
| Docker Compose | 5.8.1 tried | Starts the two copies and everything they need |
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

## What two copies show

A service that matters runs in more than one copy, so that one can crash. But two copies that each keep their own notes also each allow the full amount. A second drill runs two real copies in containers, first with separate notes and then with shared ones.

| What happens | Each copy keeps its own | Shared |
| --- | --- | --- |
| A shop sends 200 questions with $0.10 for the day | $0.12 charged | $0.06 charged |
| A shop that may have 4 questions at the provider sends 24 | 8 at once | 4 at once |
| Both copies get the same question, one after the other | 2 requests | 1 request |
| A copy is killed while it holds a shop's last money for the day | Not tried | The money is free again when the hold runs out, after 30 seconds in the drill. The other copy keeps answering |

The waits are shortened for the lab. The answers are scripted, so the numbers show how the gateway behaves, and say nothing about how good a real model is.

## How it works

The app sends every question to the gateway, with the shop's key. The question passes through the layers from the outside in, and the answer comes back out the same way.

- **`gateway/`:** the door (`app.py`), one request to one model (`attempt.py`), the providers' formats (`providers.py`), and the order of the layers (`stack.py`).
- **`gateway/layers/`:** one small class for each safeguard.
- **`gateway/shared/`:** the budgets and waiting lines in Postgres, and the cached answers in Valkey. `gateway/stores.py` picks these or the in-process ones from the settings.
- **`parcel_desk/`:** the three invented shops and the two jobs they give the gateway.
- **`standin/`:** a stand-in for the model providers. It speaks their real streaming formats on your own machine, and fails on command.
- **`drills/`:** one drill for each step, and one for two copies.
- **`compose.yaml`, `balancer/`:** two copies behind a load balancer, with Postgres, Valkey and the stand-in.

When something shared goes down, the gateway picks the safe side. Without Postgres it can't tell what was spent, so it refuses new requests and gives out only cached answers. Without Valkey it asks the models again.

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

Two copies need Docker, in WSL through Docker Desktop's WSL integration or Docker Engine:

```bash
uv run python -m drills.two_copies       # the drill: starts its own containers, and removes them at the end
docker compose up --build --wait         # or two copies to try by hand, on port 8080
docker compose down --volumes            # stops them, and forgets what was spent
```

With `drills.serve` running, ask it something from a second terminal:

```bash
curl -s http://127.0.0.1:8000/v1/ask \
  -H "Authorization: Bearer northside-bikes-FAKEFAKEFAKE" -H "Content-Type: application/json" \
  -d '{"task": "policy_question", "message": "What is your return policy?"}'
```

For the two copies, use port 8080. Add `-i` to see which copy answered, in the `X-Served-By` header.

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
uv run pytest -m two_copies    # needs Docker: stops, freezes and kills real containers
```

Every pull request and every push to `main` runs these, every drill, a gitleaks scan of every commit, zizmor on the workflows, and [code-health](https://github.com/seanreed1111/claude-plugins-for-python-devs/tree/main/plugins/code-health), which only warns. A second workflow checks out each step's own commit and runs its tests and its drill there.

## The plan

Each phase is one pull request. The same list, with details, is in beads: run `bd bootstrap`, then `bd list --all`.

| Phase | What it adds | State |
| --- | --- | --- |
| 0 | Repo setup and checks | Done |
| 1 | The gateway, one commit for each of its ten steps | Done |
| 2 | Two copies behind a load balancer, with Postgres and Valkey | Done |
| 3 | A page with a button for each failure | Next |
| 4 | Streaming answers to the reader | Planned |
| 5 | Traces, and a page with cost, waits and fallbacks per shop | Planned |
| 6 | An architecture document with checked code references | Planned |
| 7 | Optional: the same questions sent to real models | Planned |

## Known limits

- By default the ledger is SQLite, and the waiting lines and the cache are kept in memory. That is right for one copy of the gateway. Several copies need `GATEWAY_POSTGRES_URL` and `GATEWAY_VALKEY_URL`.
- When a copy dies, the money and the places in line that it held stay taken until its holds run out. That is `GATEWAY_HOLD_SECONDS`: 600 unless you set it, and 90 in `compose.yaml`. With Postgres, it must be at least 5 seconds longer than a request may take, or the gateway won't start.
- The breaker and the spare retries stay in each copy's memory. Two copies each find out for themselves that a provider is down, and each has its own spare retries.
- Two copies that get the same new question at the same moment each ask it once.
- When a copy dies in the middle of a request, the provider may still charge for it, and the ledger never hears of it. The customer gets an error, and the request isn't sent again, because it could be paid for twice.
- When Postgres can't be told what a request cost, the gateway keeps the cost in memory and tells it again every second. If that copy stops before Postgres is back, the cost is missing from the day's total.
- Among several copies, a shop's waiting requests are served in order within each copy, but not across copies.
- The cache in memory never shrinks. The one in Valkey is limited to 64 MB.
- The guard finds links that start with `http:`, `https:` or `//`. A site written as plain words, such as `shop.example/pay`, gets through to the person who reads the draft.

## License

MIT. See [LICENSE](LICENSE).
