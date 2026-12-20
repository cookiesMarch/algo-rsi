"""Budget-bound parent and inspiration selection for the opt-in project policy."""

from __future__ import annotations

import io
import json
import tokenize
from collections import Counter
from collections.abc import Iterable, Iterator
from hashlib import sha256
from random import Random
from textwrap import dedent
from typing import TYPE_CHECKING

from openevolve.database import Program
from openevolve.population import ProgramState

if TYPE_CHECKING:
    from .islands import Search

type Shape = frozenset[tuple[str, ...]]


def origin(program: Program | ProgramState) -> int:
    return int(program.id.split(":")[0][1:])


def order(program: Program | ProgramState) -> tuple[float, int]:
    # Lower is better. Stable attempt numbers break ties, even after P99.
    return -program.metrics["combined_score"], origin(program)


def _shape(code: str) -> Shape:
    """Measure source structure without treating new literal values as new logic."""
    try:
        regions = json.loads(code)
    except json.JSONDecodeError:
        regions = None
    if not isinstance(regions, dict):
        regions = {"": code}
    patterns = set()
    for region, source in regions.items():
        if not isinstance(source, str):
            continue
        tokens = []
        try:
            for item in tokenize.generate_tokens(io.StringIO(dedent(source)).readline):
                if item.type in (tokenize.NAME, tokenize.OP):
                    tokens.append(item.string)
                elif item.type in (tokenize.NUMBER, tokenize.STRING, tokenize.INDENT):
                    tokens.append(tokenize.tok_name[item.type])
        except (tokenize.TokenError, IndentationError):
            # A selected block can contain only part of a Python expression.
            pass
        tokens = ["BEGIN", *tokens, "END"]
        patterns.update(
            (region, *window) for window in zip(tokens, tokens[1:], tokens[2:])
        )
    return frozenset(patterns)


def _unique(db: Search, keys: Iterable[str]) -> Iterator[Program]:
    """Use one eligible representative per source, independent of set iteration."""
    choices = sorted((db.programs[k] for k in keys), key=lambda p: (order(p), p.id))
    seen = set()
    for program in choices:
        if program.metrics.get("valid") and program.code not in seen:
            seen.add(program.code)
            yield program


def _branch(program: Program) -> str:
    return program.metadata.get("qualityBranch", program.id.split(":")[0])


class QualitySampling:
    def __init__(self) -> None:
        self.uses: Counter[bytes] = Counter()
        self.reason: str | None = None
        self.evidence: dict[str, int] = {}
        self.sources: dict[str, bytes] = {}
        self.shapes: dict[bytes, Shape] = {}
        self.distances: dict[tuple[bytes, bytes], float] = {}

    def _snapshot(self, db: Search) -> None:
        # Keep only live source profiles and reuse one across migrant copies.
        # Attempt counts outlive eviction, storing only the source digest.
        previous = self.sources
        self.sources = {
            key: previous[key] if key in previous else sha256(p.code.encode()).digest()
            for key, p in db.programs.items()
        }
        alive = set(self.sources.values())
        self.shapes = {key: shape for key, shape in self.shapes.items() if key in alive}
        self.distances.clear()

    def _uses(self, program: Program) -> int:
        return self.uses[self.sources[program.id]]

    def _profile(self, program: Program, key: bytes) -> Shape:
        if key not in self.shapes:
            self.shapes[key] = _shape(program.code)
        return self.shapes[key]

    def _separation(self, db: Search, left: Program, right: Program) -> float:
        a, b = self.sources[left.id], self.sources[right.id]
        pair = (a, b) if a < b else (b, a)
        if pair not in self.distances:
            left_shape, right_shape = self._profile(left, a), self._profile(right, b)
            total = len(left_shape) + len(right_shape)
            common = len(left_shape.intersection(right_shape))
            self.distances[pair] = (total - 2 * common) / max(1, total - common)
        distance = self.distances[pair]
        if db.behavioral:
            keys = db.config.feature_dimensions
            distance += sum(
                abs(left.metrics[k] - right.metrics[k]) for k in keys
            ) / len(keys)
        return distance

    def choose(self, db: Search, island: int) -> Program:
        self._snapshot(db)
        best = db.programs[db.best_program_id]
        stale = db.attempt - 1 - origin(best)
        novelty_after = max(3, len(db.islands))
        local = list(_unique(db, db.islands[island]))
        rng = Random(f"{db.seed}:{db.attempt}")
        draw = rng.random()
        if db.followup_parent:
            parent, reason = best, "newBestFollowup"
        elif stale >= novelty_after and (stale - novelty_after) % 3 == 0:
            alternatives = [p for p in _unique(db, db.programs) if p.code != best.code]
            if alternatives:
                parent = min(
                    alternatives,
                    key=lambda p: (
                        self._uses(p),
                        -self._separation(db, p, best),
                        _branch(p) == _branch(best),
                        order(p),
                    ),
                )
                reason = "stagnationNovelty"
            else:
                parent, reason = best, "fallback"
        elif not local:
            parent, reason = (
                self._ranked(list(_unique(db, db.archive)), rng),
                "fallback",
            )
        elif draw < db.config.exploration_ratio:
            fewest = min(self._uses(p) for p in local)
            parent = rng.choice([p for p in local if self._uses(p) == fewest])
            reason = "exploration"
        elif draw < db.config.exploration_ratio + db.config.exploitation_ratio:
            keys = {p.id for p in local if p.id.split(":")[0] in db.archive}
            keys.update(
                k for k in db.archive if db.programs[k].metadata["island"] == island
            )
            parent, reason = (
                self._ranked(list(_unique(db, keys or db.archive)), rng),
                "elite",
            )
        else:
            parent, reason = self._ranked(local, rng), "weighted"
        self.reason = reason
        self.evidence = {
            "parentUses": self._uses(parent),
            "attemptsSinceBest": stale,
            "noveltyAfter": novelty_after,
        }
        # A failed or duplicate proposal used the same parent and request budget.
        # Migrant copies and equivalent source share that history.
        self.uses[self.sources[parent.id]] += 1
        return parent

    def _ranked(self, options: list[Program], rng: Random) -> Program:
        weights = [
            (len(options) - i) / (1 + self._uses(p)) for i, p in enumerate(options)
        ]
        return rng.choices(options, weights=weights)[0]

    def references(
        self, db: Search, island: int, parent: Program
    ) -> list[tuple[str, Program]]:
        seen = {parent.code}
        branches = {_branch(parent)}
        selected: list[tuple[str, Program]] = []

        def take(role: str, keys: Iterable[str], *, diverse: bool = False) -> None:
            options = (p for p in _unique(db, keys) if p.code not in seen)
            if diverse:
                anchors = [parent, *(p for _, p in selected)]
                reference = min(
                    options,
                    key=lambda p: (
                        _branch(p) in branches,
                        -min(self._separation(db, p, other) for other in anchors),
                        order(p),
                    ),
                    default=None,
                )
            else:
                reference = next(options, None)
            if reference is not None:
                selected.append((role, reference))
                seen.add(reference.code)
                branches.add(_branch(reference))

        take("global", db.archive)
        take("neighbor", db.islands[island], diverse=True)
        take(
            "crossIsland",
            (
                p.id
                for p in db.programs.values()
                if not p.metadata.get("migrant") and p.metadata["island"] != island
            ),
            diverse=True,
        )
        take("behavior", db.programs, diverse=True)
        return selected
