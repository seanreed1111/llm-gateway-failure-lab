# LLM gateway failure lab

A small gateway that sits between an app and its AI language models, built one safeguard at a time, for developers and teams who want to see each failure happen and be handled.

> **Status: in progress.** The repo and its checks are set up. The gateway itself comes next, one safeguard per commit.

## Why this exists

Companies that build on language models depend on services that are slow, charge by the word, go down, and sometimes answer wrongly with full confidence. One bad afternoon can mean customers left waiting, a month's budget gone by lunch, or a promise the business never made.

This project will show, with code that anyone can run for free, how one well-placed service contains those problems, and which ones it can't. The example is Parcel Desk, an invented service that drafts customer replies for three small online shops.

## Tech stack at a glance

| Technology | Version | Why it's here |
| --- | --- | --- |
| Python | 3.13 | The language of the gateway and its tests |
| uv | 0.11.32 | Installs the exact packages in the lockfile |
| Ruff | 0.17.8 | Lint and format |
| Pyright | 1.1.414 | Type checks |
| pytest | 9.2.0 | Tests |
| gitleaks | 8.30.1 | Looks for secrets in every commit. Fake test values contain `FAKEFAKEFAKE`, so that the scan knows them |
| zizmor | 1.33.1 | Security checks for the CI workflows |
| beads | 1.5.0 | Issue tracker that lives in the repo |

The gateway's own packages, such as FastAPI and Pydantic, arrive with the code that uses them.

## The plan

Each phase is one pull request. The same list, with details, is in beads: run `bd bootstrap`, then `bd list --all`.

| Phase | What it adds | State |
| --- | --- | --- |
| 0 | Repo setup and checks | Done |
| 1 | The gateway, one commit for each of its ten steps | Next |
| 2 | Two copies behind a load balancer, with Postgres and Valkey | Planned |
| 3 | A page with a button for each failure | Planned |
| 4 | Streaming answers to the reader | Planned |
| 5 | Traces, and a page with cost, waits and fallbacks per shop | Planned |
| 6 | An architecture document with checked code references | Planned |
| 7 | Optional: the same questions sent to real models | Planned |

## Setup (WSL or Linux)

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs Python 3.13 by itself if it's missing.

```bash
git clone https://github.com/seanreed1111/llm-gateway-failure-lab
cd llm-gateway-failure-lab
uv sync
```

## Testing and CI

```bash
uv run ruff check . && uv run ruff format --check .
uv run pyright
uv run pytest
```

Every pull request and every push to `main` runs these three, a gitleaks scan of every commit, zizmor on the workflows, and [code-health](https://github.com/seanreed1111/claude-plugins-for-python-devs/tree/main/plugins/code-health), which only warns.

## License

MIT. See [LICENSE](LICENSE).
