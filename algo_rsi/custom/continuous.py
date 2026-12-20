"""Queue reproducible OpenEvolve samples without changing the active attempt."""

from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, replace
from multiprocessing import get_context
from sys import float_info

from openevolve.config import DatabaseConfig
from openevolve.database import Program, ProgramDatabase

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


def _sample_in_worker(
    config: DatabaseConfig, state: _Population, island: int, count: int
) -> tuple[str, list[str], bool]:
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
    seen = {parent.code}
    ids = []
    for program in inspirations:
        if program.code not in seen:
            seen.add(program.code)
            ids.append(program.id)
    return parent.id, ids[:count], projected_weights


@dataclass(frozen=True)
class _Sample:
    after: int
    parent: Program
    inspirations: tuple[Program, ...]
    projected_weights: bool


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
        self.before_sample = None
        self.completed = 0
        self.placements = {}
        # 0.4.1 fills each island contiguously, then replaces the slot
        # freed by each publication. Never choose the island here.
        batch = min(workers * 2, request_limit or workers * 2)
        self.per_island = max(1, batch // len(self.islands))
        self.window = self.per_island * len(self.islands)
        self._submitted = 0
        self._pending: dict[int, _Sample] = {}
        self._active_sample: _Sample | None = None

    def island_for(self, attempt):
        if self.asynchronous and attempt in self.placements:
            return self.placements[attempt]
        return ((attempt - 1) % self.window) // self.per_island

    def sample_from_island(self, island_id, num_inspirations=None):
        attempt = self._submitted + 1
        if self.before_sample:
            self.before_sample()
        if self.asynchronous:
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
        )
        config = replace(
            self.config, random_seed=f"continuous:{self.seed}:{attempt}", db_path=None
        )
        parent_id, ids, projected_weights = self._sampler.submit(
            _sample_in_worker, config, state, island_id, count
        ).result()
        parent = deepcopy(programs[parent_id])
        inspirations = tuple(deepcopy(programs[key]) for key in ids)
        self._pending[attempt] = _Sample(
            self.completed if self.asynchronous else self.attempt,
            parent,
            inspirations,
            projected_weights,
        )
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
        return lineage

    def close(self):
        self._pending.clear()
        self._sampler.shutdown(wait=True, cancel_futures=True)
