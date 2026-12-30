#!/usr/bin/env bash
# Checks one step exactly as it was committed, in a folder of its own: lint, types, every test, and that step's drill.
# Usage: scripts/check_step.sh 04
set -euo pipefail

step="${1:?Which step? For example: scripts/check_step.sh 04}"
commit="$(git log -1 --format=%H --grep="^step-${step}: ")"
if [[ -z "$commit" ]]; then
  echo "No commit here starts with 'step-${step}: '. Was the pull request squashed?" >&2
  exit 1
fi

copy="$(mktemp -d)"
trap 'git worktree remove --force "$copy"' EXIT
git -c core.hooksPath=/dev/null worktree add --quiet --detach "$copy" "$commit"
cd "$copy"
git log -1 --format='Checking %h %s'

drills=(drills/step_*.py)
newest="${drills[-1]}"
if [[ "$newest" != "drills/step_${step}_"* ]]; then
  echo "The newest drill in this commit is $newest, not step $step's." >&2
  exit 1
fi
newest="${newest%.py}"

uv sync --locked --quiet
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pyright
uv run --locked pytest -q
uv run --locked python -m "${newest//\//.}"
