"""Queue reproducible OpenEvolve samples without changing the active attempt."""

from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, replace
from multiprocessing import get_context
from sys import float_info

from openevolve.config import DatabaseConfig
from openevolve.database import Program, ProgramDatabase
from openevolve.population import PopulationSnapshot
from openevolve.selection import IslandSelectionContext

from .islands import Search


class _OrderedSet(set[str]):
    def __iter__(self):
        return iter(sorted(super().__iter__()))


@dataclass(frozen=True)
class _Population:
    programs: dict[str, Program]
    islands: list[list[str]]
    archive: list[str]
    island_bests: list[str | None]
    best: str
    current_island: int
    feature_stats: dict
    branches: dict[str, str] | None


def _sampling_weights(
    programs: dict[str, Program], dimensions: list[str]
) -> tuple[dict[str, Program], bool]:
    scores = sorted({p.metrics["combined_score"] for p in programs.values()})
    # OpenEvolve 0.4.1 floors weights at 0.001, then sums them as floats.
    if scores[0] >= 0.001 and scores[-1] <= float_info.max / len(programs):
        return programs, False
    # Dense ranks retain strict order and ties without subtracting extreme
    # scores or letting one outlier collapse useful distinctions.
    weights = {score: 1 + i / max(1, len(scores) - 1) for i, score in enumerate(scores)}
    view = {}
    for key, program in programs.items():
        score = program.metrics["combined_score"]
        metrics = program.metrics | {"combined_score": weights[score]}
        if "score" in dimensions:
            # Preserve the stock score feature, which otherwise reads fitness.
            metrics.setdefault("score", float(score))
        view[key] = replace(program, metrics=metrics)
    return view, True


def _exchange_reference(
    view: ProgramDatabase, parent: Program, island: int, branches: dict[str, str]
) -> Program | None:
    # The first child of P00 identifies a branch, including descendants
    # sampled via a migrant or an ancestor no longer in the live population.
    own = branches[parent.id.split(":")[0]]
    tops = view.get_top_programs(len(view.programs), metric="combined_score")
    fallback = None
    for program in tops:
        if ":" in program.id or program.id == "P00" or program.code == parent.code:
            continue
        if branches[program.id] == own:
            continue
        if (
            program.id == view.best_program_id
            or program.metadata.get("island") != island
        ):
            return program
        if fallback is None:
            fallback = program
    return fallback


def _sample_in_worker(
    config: DatabaseConfig, state: _Population, island: int, count: int
) -> tuple[str, list[str], bool, str | None]:
    # The stock sampler uses process-global randomness. Only this dedicated
    # process is seeded. Reads that update feature statistics stay in the view.
    view = ProgramDatabase(config)
    view.programs, projected_weights = _sampling_weights(
        state.programs, config.feature_dimensions
    )
    view.islands = [_OrderedSet(members) for members in state.islands]
    view.archive = _OrderedSet(state.archive)
    view.feature_stats = state.feature_stats
    view.island_best_programs = state.island_bests
    view.best_program_id = state.best
    view.set_current_island(state.current_island)
    if not view.islands[view.current_island]:
        fallback = next((i for i, members in enumerate(view.islands) if members), None)
        if fallback is None:
            # The global best may outlive its original feature cell. Reuse
            # its ID so OpenEvolve never creates an unrecorded UUID clone.
            view.islands[view.current_island].add(state.best)
        else:
            view.set_current_island(fallback)
    parent, inspirations = view.sample_from_island(island, count)
    exchanged = (
        _exchange_reference(view, parent, island, state.branches)
        if count and state.branches is not None
        else None
    )
    if exchanged is not None:
        inspirations.insert(0, exchanged)
    seen = {parent.code}
    ids = []
    for program in inspirations:
        if program.code not in seen:
            seen.add(program.code)
            ids.append(program.id)
    return (
        parent.id,
        ids[:count],
        projected_weights,
        exchanged.id if exchanged else None,
    )


@dataclass(frozen=True)
class _Sample:
    after: int
    parent: Program
    inspirations: tuple[Program, ...]
    projected_weights: bool
    exchange_reference: str | None
    placement: tuple[tuple[int, ...], str] | None = None


class ContinuousSearch(Search):
    """One stock sample per submission, activated in recorded attempt order."""

    continuous = True

    def __init__(
        self,
        strategy,
        algorithm,
        score,
        direction,
        *,
        features=None,
        request_limit=None,
        workers=1,
        asynchronous=False,
        exchange=False,
        dispatch=False,
    ):
        super().__init__(
            strategy | {"searchMode": "native"},
            algorithm,
            score,
            direction,
            features=features,
            request_limit=request_limit,
        )
        self._sampler = ProcessPoolExecutor(
            max_workers=1, mp_context=get_context("spawn")
        )
        self.workers = workers
        self.asynchronous = asynchronous
        # Retain balanced native replacement for one or two islands: shifting
        # a slot could leave the only other search direction without work.
        self.island_selector = (
            self._select_island if dispatch and len(self.islands) > 2 else None
        )
        self._placement: tuple[tuple[int, ...], str, int] | None = None
        self._island_samples = [0] * len(self.islands)
        self._followed_best = "P00"
        self._deferred_island: int | None = None
        self._migration_generation = 0
        self._migrated_best = "P00"
        if dispatch and len(self.islands) > 1 and self.migration_rate > 0:
            self.population_strategy = replace(
                self.population_strategy, migration_due=self._migration_due
            )
        self._branches: dict[str, str] | None = {"P00": "P00"} if exchange else None
        self.before_sample = None
        self.completed = 0
        self.placements = {}
        # OpenEvolve 0.4.1 retains this prefetch width with a custom selector.
        batch = min(workers * 2, request_limit or workers * 2)
        self.per_island = max(1, batch // len(self.islands))
        self.window = self.per_island * len(self.islands)
        self._submitted = 0
        self._pending: dict[int, _Sample] = {}
        self._active_sample: _Sample | None = None

    def add(self, program: Program, iteration=None, target_island=None) -> str | None:
        added = super().add(program, iteration, target_island)
        if (
            self._branches is not None
            and added is not None
            and not program.metadata.get("migrant")
        ):
            # Keep the original branch after migration or parent eviction.
            parent = program.parent_id.split(":")[0]
            self._branches[added] = added if parent == "P00" else self._branches[parent]
        return added

    def _migration_due(self, state: PopulationSnapshot) -> bool:
        # Keep the native per-island cadence on plateaus. A rising best may
        # spread earlier once, then wait a full interval of accepted updates.
        interval = state.migration_interval
        if state.best_program_id != self._migrated_best:
            threshold = interval if self._migration_generation else (interval + 1) // 2
            return sum(state.generations) - self._migration_generation >= threshold
        return max(state.generations) - state.last_migration_generation >= interval

    def migrate_programs(self):
        super().migrate_programs()
        self._migration_generation = sum(self.island_generations)
        self._migrated_best = self.best_program_id

    def _select_island(self, context: IslandSelectionContext) -> int:
        if self.before_sample:
            self.before_sample()
        return self.choose_island(context.iteration, context.pending_counts)

    def choose_island(self, attempt: int, pending: tuple[int, ...]) -> int:
        """Place a native slot, using the same pending state during replay."""
        if attempt != self._submitted + 1 or self._placement is not None:
            raise ValueError("out_of_order_island")
        minimum = min(pending)
        available = [i for i, count in enumerate(pending) if count == minimum]
        balanced = min(
            available, key=lambda island: (self._island_samples[island], island)
        )
        chosen = balanced
        reason = "coverage" if self._island_samples[balanced] == 0 else "balanced"
        best = self.best_program_id
        if self._deferred_island is not None:
            if self._deferred_island in available:
                chosen = self._deferred_island
            self._deferred_island = None
            reason = "rebalance"
        elif reason == "balanced" and best != self._followed_best:
            copies = {
                i for i, members in enumerate(self.islands) if f"{best}:{i}" in members
            }
            followup = [
                i
                for i, count in enumerate(pending)
                if count <= minimum + 1
                and self._island_samples[i] <= self._island_samples[balanced] + 1
                and (i in copies or best in self.islands[i])
            ]
            if followup:
                chosen = min(
                    followup,
                    key=lambda island: (
                        island not in copies,
                        pending[island],
                        self._island_samples[island],
                        island,
                    ),
                )
                if chosen != balanced:
                    self._deferred_island = balanced
                reason = "newBest"
                self._followed_best = best
        self._placement = pending, reason, chosen
        return chosen

    def island_for(self, attempt):
        if attempt in self.placements:
            return self.placements[attempt]
        return ((attempt - 1) % self.window) // self.per_island

    def sample_from_island(self, island_id, num_inspirations=None):
        attempt = self._submitted + 1
        if self.before_sample:
            self.before_sample()
        if self.island_selector is not None and (
            self._placement is None or self._placement[2] != island_id
        ):
            raise ValueError("missing_island_selection")
        if self.asynchronous or self.island_selector is not None:
            self.placements[attempt] = island_id
        elif island_id != self.island_for(attempt):
            raise ValueError("out_of_order_island")
        count = 4 if num_inspirations is None else min(max(num_inspirations, 0), 4)
        programs = {
            key: replace(program, prompts=None, artifacts_json=None, artifact_dir=None)
            for key, program in sorted(self.programs.items())
            if program.metrics.get("valid")
        }
        state = _Population(
            programs=programs,
            islands=[sorted(members & programs.keys()) for members in self.islands],
            archive=sorted(self.archive & programs.keys()),
            island_bests=self.island_best_programs.copy(),
            best=self.best_program_id,
            current_island=self.current_island,
            feature_stats=self.feature_stats,
            branches=self._branches.copy() if self._branches is not None else None,
        )
        config = replace(
            self.config, random_seed=f"continuous:{self.seed}:{attempt}", db_path=None
        )
        parent_id, ids, projected_weights, exchange_reference = self._sampler.submit(
            _sample_in_worker, config, state, island_id, count
        ).result()
        parent = deepcopy(programs[parent_id])
        inspirations = tuple(deepcopy(programs[key]) for key in ids)
        self._pending[attempt] = _Sample(
            self.completed if self.asynchronous else self.attempt,
            parent,
            inspirations,
            projected_weights,
            exchange_reference,
            self._placement[:2] if self._placement is not None else None,
        )
        self._placement = None
        self._island_samples[island_id] += 1
        self._submitted = attempt
        return parent, list(inspirations)

    def select(self, attempt):
        if self.asynchronous:
            sample = self._pending[attempt]
            self._active_sample = sample
            self.attempt = attempt
            self.parent = sample.parent
            self.references = [("native", program) for program in sample.inspirations]
        elif attempt != self.attempt or self.parent is None:
            if attempt != self.attempt + 1 or attempt not in self._pending:
                raise ValueError("missing_selection")
            sample = self._pending.pop(attempt)
            if self.attempt and self.last_migration_attempt != self.attempt:
                self.migrations = []
            self.attempt = attempt
            self.parent = sample.parent
            self.references = [("native", program) for program in sample.inspirations]
            self._active_sample = sample
        return self.parent.id.split(":")[0], self.island_for(attempt) + 1

    def committed(self, attempt):
        self._pending.pop(attempt)
        self.completed += 1
        if self.last_migration_attempt != attempt:
            self.migrations = []

    def lineage(self):
        lineage = super().lineage()
        lineage["selectionEvidence"].update(
            policy="openevolve-0.4.1-continuous",
            sampledAfter=self._active_sample.after,
            sampledIds=[program.id for _, program in self.references],
            weightTransform="positive-rank"
            if self._active_sample.projected_weights
            else None,
        )
        if self._active_sample.placement is not None:
            pending, reason = self._active_sample.placement
            lineage["selectionEvidence"]["islandPlacement"] = {
                "pending": list(pending),
                "reason": reason,
            }
        if self._branches is not None:
            parent = self.parent.id.split(":")[0]
            lineage["selectionEvidence"]["branch"] = (
                f"P{self.attempt:02d}" if parent == "P00" else self._branches[parent]
            )
            lineage["selectionEvidence"]["exchangeReference"] = (
                self._active_sample.exchange_reference
            )
        return lineage

    def close(self):
        self._pending.clear()
        self._sampler.shutdown(wait=True, cancel_futures=True)
