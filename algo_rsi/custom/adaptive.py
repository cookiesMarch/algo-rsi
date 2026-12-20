"""Replayable credit assignment for native, elite and divergent branches."""

from collections import Counter
from collections.abc import Callable
from math import isfinite, log, sqrt
from typing import TYPE_CHECKING

from openevolve.database import Program

from .native_sampling import native_inspirations, native_sample
from .quality import QualitySampling, Shape, _branch, _shape, _unique, order, origin

if TYPE_CHECKING:
    from .islands import Search


_ARMS = ("native", "elite", "diverse")
STRUCTURAL_FEATURE = "structureFromBaseline"


def _shape_distance(left: Shape, right: Shape) -> float:
    return 1 - len(left & right) / max(1, len(left | right)) if left or right else 0.0


def _numeric(evaluation: dict, excluded: frozenset[str]) -> dict[str, float]:
    return {
        key: value
        for key, value in evaluation["metrics"].items()
        if key not in excluded and type(value) in (int, float) and isfinite(value)
    }


class AdaptiveSampling(QualitySampling):
    def __init__(
        self, request_limit: int, iterations: int, initial: str, behavior: dict | None
    ) -> None:
        super().__init__()
        self.request_limit = request_limit
        self.iterations = iterations
        self.pulls = Counter()
        self.credit = Counter()
        self.branch_uses = Counter()
        self.arm = None
        self.outcome = None
        self.score = None
        self.best = None
        self.accepted = 0
        self.baseline_shape = _shape(initial)
        self.behavior = tuple(behavior or ())
        self.metric_keys = ()
        self.metrics = {}
        self.local_metrics: frozenset[str] = frozenset()
        self.result_key: Callable[[dict], tuple | None] | None = None
        self.results = {}

    def observe_history(self, baseline: dict, events: list[dict], attempt: int) -> None:
        if self.behavior:
            return
        rows = {"P00": baseline}
        for event in events:
            label = event["id"]
            evaluation = event.get("evaluation")
            if evaluation and evaluation["valid"] and int(label[1:]) < attempt:
                rows[label] = evaluation
        self.metrics = {
            label: _numeric(result, self.local_metrics) for label, result in rows.items()
        }
        if self.result_key:
            self.results = {
                label: key
                for label, result in rows.items()
                if (key := self.result_key(result)) is not None
            }
        # Ignore score aliases copied into the metric object. A baseline metric
        # that happens to equal the score can still be auxiliary if a prior
        # valid evaluation shows it behaves differently.
        self.metric_keys = tuple(
            key
            for key in sorted(self.metrics["P00"])
            if any(
                key in self.metrics[label]
                and self.metrics[label][key] != result["score"]
                for label, result in rows.items()
            )
        )

    def _distinct_references(self, db, parent, references):
        # Keep the upstream order within each group. Equivalent output can
        # still come from different mechanisms, so keep it as a fallback.
        seen = {self.results.get(parent.id.split(":")[0])}
        distinct, repeated = [], []
        for role, program in references:
            key = self.results.get(program.id.split(":")[0])
            if key is not None and key in seen:
                repeated.append((role, program))
            else:
                distinct.append((role, program))
                seen.add(key)
        if repeated and len(distinct) < 4:
            known = {parent.code, *(p.code for _, p in references)}
            for program in _unique(db, db.programs):
                key = self.results.get(program.id.split(":")[0])
                if key is not None and key not in seen and program.code not in known:
                    distinct.append(("behavior", program))
                    seen.add(key)
                    if len(distinct) == 4:
                        break
        return distinct + repeated

    def _metric_distance(self, left: Program, right: Program) -> tuple[float, int]:
        a = self.metrics.get(left.id.split(":")[0], {})
        b = self.metrics.get(right.id.split(":")[0], {})
        baseline = self.metrics.get("P00", {})
        components = []
        for key in self.metric_keys:
            if key not in a or key not in b:
                continue
            scale = max(abs(baseline[key]), abs(a[key]), abs(b[key]))
            components.append(
                abs(a[key] / scale - b[key] / scale) / 2 if scale else 0.0
            )
        return sum(components) / len(components) if components else 0.0, len(components)

    def structural_feature(self, code: str) -> float:
        # Fourth-root scaling retains the zero cell for unchanged mechanism
        # and makes localized structural edits visible in a large program.
        return _shape_distance(self.baseline_shape, _shape(code)) ** 0.25

    def _separation(self, db: "Search", left: Program, right: Program) -> float:
        a, b = self.sources[left.id], self.sources[right.id]
        pair = (min(a, b), max(a, b))
        if pair not in self.distances:
            self.distances[pair] = _shape_distance(
                self._profile(left, a), self._profile(right, b)
            )
        behavior = (
            sum(abs(left.metrics[k] - right.metrics[k]) for k in self.behavior)
            / len(self.behavior)
            if self.behavior
            else self._metric_distance(left, right)[0]
        )
        return self.distances[pair] + behavior

    def record(self, fitness: float) -> None:
        self.outcome = fitness
        self.accepted += 1

    def _settle(self):
        if self.arm is None:
            return {}
        reward = -1.0
        outcome = "failedOrDuplicate"
        if self.outcome is not None:
            fitness = self.outcome
            outcome = "valid"
            reward = 0.0
            if fitness > self.score:
                reward += 0.5
            if fitness > self.best:
                reward += 0.5
        self.credit[self.arm] += reward
        return {"priorOutcome": outcome, "priorReward": reward}

    def _arm(self, eligible, attempt):
        # UCB1 gives unsuccessful choices less budget while retaining exploration.
        for arm in eligible:
            if not self.pulls[arm]:
                return arm
        return max(
            eligible,
            key=lambda arm: (
                self.credit[arm] / self.pulls[arm]
                + sqrt(2 * log(attempt) / self.pulls[arm])
            ),
        )

    def choose(
        self, db: "Search", island: int
    ) -> tuple[Program, list[tuple[str, Program]]]:
        prior = self._settle()
        self._snapshot(db)
        best = db.programs[db.best_program_id]
        alternative_pool = set(db.archive)
        alternative_pool.update(
            k for grid in db.island_feature_maps for k in grid.values()
        )
        alternatives = [p for p in _unique(db, alternative_pool) if p.code != best.code]
        remaining = min(
            self.request_limit - db.attempt + 1, self.iterations - self.accepted
        )
        eligible = _ARMS if alternatives else _ARMS[:2]
        # A recent improvement gets one immediate follow-up. The last affordable
        # round uses the current best unless its own proposals have exhausted credit.
        fresh = origin(best) and origin(best) == db.attempt - 1 and self.arm != "elite"
        near_end = remaining <= 2 and self.credit["elite"] >= 0
        self.arm = "elite" if (fresh or near_end) else self._arm(eligible, db.attempt)
        if db.attempt == 1:
            self.arm = "native"
        if self.arm == "native":
            parent, native = native_sample(db, island)
        elif self.arm == "elite":
            parent = best
            native = native_inspirations(db, island, parent)
        else:
            parent = min(
                alternatives,
                key=lambda p: (
                    self.branch_uses[_branch(p)],
                    self._uses(p),
                    -self._separation(db, best, p),
                    order(p),
                    p.id,
                ),
            )
            native = native_inspirations(db, island, parent)
        self.reason = "newBestFollowup" if fresh and self.arm == "elite" else "adaptive"
        self.evidence = {
            "arm": self.arm,
            "armAttempts": self.pulls[self.arm],
            "armCredit": self.credit[self.arm],
            "remainingRoundsUpperBound": remaining,
            "parentUses": self._uses(parent),
            "branchUses": self.branch_uses[_branch(parent)],
            "branch": _branch(parent),
            "distanceFromBest": round(self._separation(db, best, parent), 6),
            "behaviorAvailable": db.behavioral,
            "parentStructureFromBaseline": round(parent.metrics[STRUCTURAL_FEATURE], 6),
            "structureScale": "token-shape-jaccard-fourth-root",
            **prior,
        }
        self.pulls[self.arm] += 1
        self.branch_uses[_branch(parent)] += 1
        self.uses[self.sources[parent.id]] += 1
        self.outcome = None
        self.score = parent.metrics["combined_score"]
        self.best = best.metrics["combined_score"]
        # Include an actual native inspiration first, then complementary archive
        # and cross-island references. Migrant aliases share source identity.
        known = {parent.code}
        references = []
        for role, program in (
            native[:1] + self.references(db, island, parent) + native[1:]
        ):
            if program.code not in known:
                known.add(program.code)
                references.append((role, program))
        if self.results:
            references = self._distinct_references(db, parent, references)
        selected = references[:4]
        counts = [self._metric_distance(parent, program)[1] for _, program in selected]
        self.evidence.update(
            auxiliaryMetricCount=len(self.metric_keys),
            parentBestComparableMetrics=self._metric_distance(parent, best)[1],
            referenceComparableMetrics=sum(counts),
        )
        return parent, selected
