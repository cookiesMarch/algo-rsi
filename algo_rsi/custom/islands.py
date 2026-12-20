"""Replayable population policy for OpenEvolve's serial, budgeted controller."""

from random import Random

from openevolve.config import DatabaseConfig
from openevolve.database import Program, ProgramDatabase
from openevolve.population import (
    ArchiveDecision,
    MigrationMove,
    PopulationSnapshot,
    PopulationStrategy,
    ProgramState,
)

from .adaptive import STRUCTURAL_FEATURE, AdaptiveSampling
from .native_sampling import native_sample
from .quality import QualitySampling, origin
from .quality import order as _order
from .worker import fitness


def _archive(state: PopulationSnapshot, program: ProgramState) -> ArchiveDecision:
    # MAP-Elites cells belong to each island. Keep the global best K distinct
    # versions independently, even after a cell has changed hands.
    if program.metadata.get("migrant"):
        return ArchiveDecision(False)
    if len(state.archive) < state.archive_limit:
        return ArchiveDecision(True)
    worst = max((state.programs[k] for k in state.archive), key=_order)
    if _order(program) < _order(worst):
        return ArchiveDecision(True, worst.id)
    return ArchiveDecision(False)


def _migrations(state: PopulationSnapshot) -> list[MigrationMove]:
    # Same ring as OpenEvolve. Resolve ties before copying so hash order cannot
    # change the population on replay. Two islands have only one neighbor.
    moves = []
    count = len(state.islands)
    for i, members in enumerate(state.islands):
        originals = [state.programs[k] for k in members if ":" not in k]
        size = max(1, int(len(originals) * state.migration_rate))
        for p in sorted(originals, key=_order)[:size]:
            for j in sorted({(i + 1) % count, (i - 1) % count}):
                moves.append(MigrationMove(p.id, j))
    return moves


def _evict(state: PopulationSnapshot, count: int, protected: frozenset) -> list[str]:
    # Protect the entire elite archive, then prefer MAP-Elites cell owners.
    owners = {p for grid in state.feature_maps for p in grid.values()}
    eligible = state.programs.keys() - protected - state.archive
    return sorted(
        eligible,
        key=lambda k: (k not in owners, _order(state.programs[k]), k),
        reverse=True,
    )[:count]


class Search(ProgramDatabase):
    """One live database per experiment. Replay uses select/apply without workers."""

    def __init__(
        self,
        strategy: dict,
        algorithm: str,
        score: float,
        direction: str,
        *,
        features=None,
        request_limit=None,
    ):
        self.direction = direction
        self.seed = strategy["seed"]
        self.attempt = 0
        self.parent = None
        self.quality_search = strategy.get("qualitySearch", False)
        self.mode = strategy.get("searchMode")
        self.adaptive = (
            AdaptiveSampling(
                request_limit or strategy["iterations"],
                strategy["iterations"],
                algorithm,
                features,
            )
            if self.mode == "adaptive"
            else None
        )
        self.quality = (
            QualitySampling() if self.quality_search and not self.mode else None
        )
        self.follow_new_best = not self.mode and (
            self.quality_search or strategy.get("followNewBest", False)
        )
        self.migrations = []
        self.last_migration_attempt = 0
        self.followup_parent = None
        self.last_followup = 0
        self.references = []
        self.behavioral = bool(features)
        dimensions = list(features or ("complexity", "score"))
        if self.adaptive:
            dimensions.append(STRUCTURAL_FEATURE)
        config = DatabaseConfig(
            random_seed=None,  # Keep the service's process-global RNG untouched.
            num_islands=strategy["islands"],
            population_size=strategy["population"],
            archive_size=strategy["archive"],
            feature_dimensions=dimensions,
            feature_bins={k: strategy["bins"] for k in dimensions},
            exploration_ratio=strategy["exploration"] / 100,
            exploitation_ratio=strategy["exploitation"] / 100,
            migration_interval=strategy["migrationInterval"],
            migration_rate=strategy["migrationRate"] / 100,
            log_prompts=False,
        )
        super().__init__(
            config,
            population_strategy=PopulationStrategy(
                archive=_archive, migrate=_migrations, evict=_evict
            ),
        )
        # Runtime descriptors already have a fixed unit scale. Seed both endpoints
        # so OpenEvolve's min/max normalization keeps each cell stable across turns.
        if self.behavioral:
            for name in dimensions:
                self._update_feature_stats(name, 0.0)
                self._update_feature_stats(name, 1.0)
        baseline_metrics = fitness(score, direction) | (features or {})
        if self.adaptive:
            self._update_feature_stats(STRUCTURAL_FEATURE, 0.0)
            self._update_feature_stats(STRUCTURAL_FEATURE, 1.0)
            baseline_metrics[STRUCTURAL_FEATURE] = 0.0
        super().add(
            Program(
                id="P00",
                code=algorithm,
                metrics=baseline_metrics,
            )
        )

    def _enforce_population_limit(self, exclude_program_id=None):
        # OpenEvolve normally protects the just-inserted program. When K equals
        # capacity even a new candidate must compete with every archived entry.
        super()._enforce_population_limit()

    def add(self, program: Program, iteration=None, target_island=None) -> str | None:
        # OpenEvolve allocates UUIDs for children and migrant copies. Stable IDs
        # also let the audit resolve each migrated parent to its original commit.
        if program.metadata.get("migrant"):
            program.id = f"{program.parent_id}:{target_island}"
        else:
            if not program.metrics.get("valid"):
                return None
            program.id = f"P{iteration:02d}"
            if self.quality or self.adaptive:
                parent = self.programs.get(program.parent_id)
                program.metadata["qualityBranch"] = (
                    parent.metadata["qualityBranch"]
                    if parent and origin(parent)
                    else program.id
                )
            if self.adaptive:
                program.metrics[STRUCTURAL_FEATURE] = self.adaptive.structural_feature(
                    program.code
                )
        added = super().add(program, iteration, target_island)
        if self.adaptive and added is not None and not program.metadata.get("migrant"):
            self.adaptive.record(program.metrics["combined_score"])
        return added

    def should_migrate(self) -> bool:
        # OpenEvolve's default rounds a zero rate up to one migrant.
        return (
            len(self.islands) > 1
            and self.migration_rate > 0
            and (
                not self.adaptive
                or (
                    self.attempt < self.adaptive.request_limit
                    and self.adaptive.accepted < self.adaptive.iterations
                )
            )
            and super().should_migrate()
        )

    def migrate_programs(self):
        if not self.mode:
            return super().migrate_programs()
        self.last_migration_attempt = self.attempt
        before = set().union(*self.islands)
        super().migrate_programs()
        self.migrations = sorted(
            key for key in set().union(*self.islands) - before if ":" in key
        )

    def observe_history(self, baseline: dict, events: list[dict], attempt: int) -> None:
        if self.adaptive:
            self.adaptive.observe_history(baseline, events, attempt)

    def island_for(self, attempt: int) -> int:
        return (attempt - 1) % len(self.islands)

    def select(self, attempt: int) -> tuple[str, int]:
        island = self.island_for(attempt)
        if (
            (self.mode or self.quality)
            and attempt == self.attempt
            and self.parent is not None
        ):
            return self.parent.id.split(":")[0], island + 1
        if self.follow_new_best and attempt != self.attempt:
            self.followup_parent = None
            best = self.best_program_id
            # A refreshed best can claim a turn after two ordinary requests.
            # A newer best supersedes any refresh that happened during cooldown.
            if (
                best != "P00"
                and int(best[1:]) >= self.last_followup
                and (not self.last_followup or attempt - self.last_followup >= 3)
            ):
                self.followup_parent = best
                self.last_followup = attempt
        if self.mode and self.attempt and self.last_migration_attempt != self.attempt:
            self.migrations = []
        self.attempt = attempt
        if self.adaptive:
            self.parent, self.references = self.adaptive.choose(self, island)
        elif self.mode == "native":
            self.parent, self.references = native_sample(self, island)
        elif self.quality:
            self.parent = self.quality.choose(self, island)
            self.references = self.quality.references(self, island, self.parent)
        else:
            self.parent, _ = self.sample_from_island(island)
        return self.parent.id.split(":")[0], island + 1

    def lineage(self) -> dict:
        # A fallback parent on another island is not necessarily a migrant.
        attempt = origin(self.parent)
        selection = {}
        if self.mode:
            selection = {
                "parentSelection": self.adaptive.reason if self.adaptive else "native",
                "selectionEvidence": {
                    "policy": "adaptive-1" if self.adaptive else "openevolve-0.4.1",
                    "parentCopy": self.parent.id,
                    "retainedMigrationsAfterPreviousAttempt": self.migrations.copy(),
                    **(self.adaptive.evidence if self.adaptive else {}),
                },
            }
        elif self.quality:
            selection = {
                "parentSelection": self.quality.reason,
                "selectionEvidence": self.quality.evidence.copy(),
            }
        elif self.followup_parent:
            selection = {"parentSelection": "newBestFollowup"}
        return {
            "migrant": bool(self.parent.metadata.get("migrant")),
            "fromIsland": self.island_for(attempt) + 1 if attempt else 1,
            **selection,
        }

    def sample_from_island(self, island_id: int, num_inspirations=None) -> tuple:
        if self.mode or self.quality:
            # The controller submits after the grant has already been authored.
            # Use the exact same parent and reference programs, with no second draw.
            if self.parent is None or island_id != self.island_for(self.attempt):
                raise ValueError("missing_selection")
            references = (
                self.references[:num_inspirations]
                if self.mode or self.behavioral
                else []
            )
            return self.parent, [program for _, program in references]
        # The grant and controller must draw exactly the same program. The stock
        # implementation samples unordered sets using shared process randomness.
        rng = Random(f"{self.seed}:{self.attempt}")
        local = sorted(self.islands[island_id])
        draw = rng.random()
        if self.followup_parent:
            key = self.followup_parent
        elif not local:
            key = "P00" if "P00" in self.programs else self.best_program_id
        elif draw < self.config.exploration_ratio:
            key = rng.choice(local)
        elif draw < self.config.exploration_ratio + self.config.exploitation_ratio:
            # A migrant is a local copy of the same archived version. Original
            # elites displaced from their cell remain eligible on their island.
            nearby = {k for k in local if k.split(":")[0] in self.archive}
            nearby.update(
                k
                for k in self.archive
                if self.programs[k].metadata["island"] == island_id
            )
            key = rng.choice(sorted(nearby or self.archive))
        else:
            # Rank weights preserve fitness order for either sign and scale.
            ranked = sorted(local, key=lambda k: _order(self.programs[k]), reverse=True)
            key = rng.choices(ranked, weights=range(1, len(ranked) + 1))[0]
        parent = self.programs[key]
        if not self.behavioral:
            return parent, []
        self.references = self._references(island_id, parent)
        return parent, [program for _, program in self.references[:num_inspirations]]

    def _references(self, island, parent):
        """Read population snapshots without touching the RNG or re-binning."""
        seen = {parent.code}
        selected = []

        def take(role, pool, *, distant=False):
            def rank(key):
                program = self.programs[key]
                separation = (
                    sum(
                        abs(program.metrics[k] - parent.metrics[k])
                        for k in self.config.feature_dimensions
                    )
                    if distant
                    else 0
                )
                return -separation, _order(program), key

            eligible = (
                k
                for k in pool
                if k in self.programs and self.programs[k].code not in seen
            )
            if (key := min(eligible, key=rank, default=None)) is not None:
                program = self.programs[key]
                selected.append((role, program))
                seen.add(program.code)

        take("global", self.archive)
        take("neighbor", self.islands[island])
        take(
            "crossIsland",
            (
                key
                for i, members in enumerate(self.islands)
                if i != island
                for key in members
                if self.island_for(int(key.split(":")[0][1:]) or 1) != island
            ),
        )
        take(
            "behavior",
            (key for grid in self.island_feature_maps for key in grid.values()),
            distant=True,
        )
        return selected

    def selection(self) -> tuple[str, list[str]]:
        return self.best_program_id, sorted(
            self.archive, key=lambda k: _order(self.programs[k])
        )

    def apply(
        self,
        attempt: int,
        source: str | None,
        evaluation: dict | None,
        *,
        features=None,
    ) -> tuple:
        """Replay the controller's accepted-child path using re-evaluated scores."""
        if self.attempt != attempt or self.parent is None:
            raise ValueError("missing_parent")
        if evaluation and evaluation["valid"]:
            island = self.island_for(attempt)
            child = Program(
                id=f"P{attempt:02d}",
                code=source,
                parent_id=self.parent.id,
                generation=self.parent.generation + 1,
                metrics=fitness(evaluation["score"], self.direction) | (features or {}),
            )
            self.add(child, attempt, island)
            self.increment_island_generation(island)
            if self.should_migrate():
                self.migrate_programs()
        return self.selection()
