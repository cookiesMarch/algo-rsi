#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

for path in model-profile opencode.json opencode.jsonc .opencode; do
    if [ -e "$path" ] || [ -L "$path" ]; then
        printf 'Development configuration belongs in Dev Hub: %s\n' "$path" >&2
        exit 1
    fi
done

for doc in docs/agents/issue-tracker.md docs/agents/domain.md; do
    if [ ! -f "$doc" ] || [ ! -s "$doc" ] || ! grep -Fq "($doc)" AGENTS.md; then
        printf 'Expected a non-empty %s linked from AGENTS.md\n' "$doc" >&2
        exit 1
    fi
done
printf 'Project guidance OK\n'

if [ -d test ]; then
    node --test
fi

export PYTHONDONTWRITEBYTECODE=1
uv lock --check
uv run --frozen pytest
uv run --frozen ruff check --no-cache
