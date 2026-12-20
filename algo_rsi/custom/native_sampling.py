"""Run locked OpenEvolve sampling against an ordered, detached database view."""

from copy import deepcopy
from random import Random
from types import FunctionType, MethodType
from typing import TYPE_CHECKING

from openevolve.database import Program, ProgramDatabase

if TYPE_CHECKING:
    from .islands import Search

# Methods in 0.4.1 that draw from the database module's shared random generator.
_RANDOM_METHODS = (
    "sample_from_island",
    "_sample_parent",
    "_sample_exploration_parent",
    "_sample_exploitation_parent",
    "_sample_random_parent",
    "_sample_from_island_random",
    "_sample_from_island_weighted",
    "_sample_from_archive_for_island",
    "_sample_inspirations",
)


class _OrderedSet(set):
    def __iter__(self):
        return iter(sorted(super().__iter__()))


def _sampling_view(db: "Search", random: Random) -> ProgramDatabase:
    # Keep the upstream implementations, substituting only their RNG binding.
    # Rebinding function globals locally avoids touching other threads, live MAP
    # feature statistics, the process RNG, or the installed package.
    view = object.__new__(ProgramDatabase)
    view.__dict__.update(db.__dict__)
    view.programs = {
        key: program
        for key, program in sorted(db.programs.items())
        if program.metrics.get("valid")
    }
    view.islands = [
        _OrderedSet(members & view.programs.keys()) for members in db.islands
    ]
    view.archive = _OrderedSet(db.archive & view.programs.keys())
    view.island_best_programs = db.island_best_programs.copy()
    view.feature_stats = deepcopy(db.feature_stats)
    # The stock empty-island fallback can create a UUID clone when even the
    # current island is empty. Fall back through a populated island (or existing
    # best archival program) without allocating a new parent ID.
    if not view.islands[view.current_island]:
        view.current_island = next(
            (i for i, members in enumerate(view.islands) if members),
            view.current_island,
        )
        if not view.islands[view.current_island]:
            view.islands[view.current_island].add(db.best_program_id)
    for name in _RANDOM_METHODS:
        method = getattr(ProgramDatabase, name)
        isolated = FunctionType(
            method.__code__,
            method.__globals__ | {"random": random},
            name,
            method.__defaults__,
            method.__closure__,
        )
        setattr(view, name, MethodType(isolated, view))
    return view


def native_sample(
    db: "Search", island: int, count: int = 4
) -> tuple[Program, list[tuple[str, Program]]]:
    view = _sampling_view(db, Random(f"native:{db.seed}:{db.attempt}"))
    parent, programs = view.sample_from_island(island, count)
    return parent, _references(parent, programs[:count])


def native_inspirations(
    db: "Search", island: int, parent: Program, count: int = 4
) -> list[tuple[str, Program]]:
    view = _sampling_view(db, Random(f"inspirations:{db.seed}:{db.attempt}"))
    programs = view._sample_inspirations(parent, n=count, island_id=island)
    return _references(parent, programs[:count])


def _references(parent: Program, programs: list[Program]) -> list[tuple[str, Program]]:
    seen = {parent.code}
    references = []
    for program in programs:
        if program.code not in seen:
            references.append(("native", program))
            seen.add(program.code)
    return references
