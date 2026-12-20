"""Select complete, authorized code units for comparing reference programs."""

import ast
import difflib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from hashlib import sha256
from textwrap import dedent
from typing import NotRequired, TypedDict

from algo_rsi.agent.provider import check_model_text
from algo_rsi.experiment.records import encode

from .scope import check


@dataclass(frozen=True)
class Unit:
    source: str
    definition: str | None = None
    usages: frozenset[str] = frozenset()


type Change = tuple[str, str, Unit, Unit]


class MechanismGroup(TypedDict):
    sha256: str
    units: list[dict[str, str]]
    omittedHunks: NotRequired[int]


class MechanismReport(TypedDict):
    mechanisms: list[MechanismGroup]
    omittedGroups: int
    omittedUnits: int
    omittedHunks: int


class MechanismEvidence(TypedDict):
    mechanismSha256: list[str]
    omittedGroups: int
    omittedUnits: int
    omittedHunks: int


def _units(source: str) -> dict[str, Unit]:
    """Partition at top-level definitions without rewriting source or indentation."""
    try:
        tree = ast.parse(dedent(source))
    except SyntaxError:
        return {"region": Unit(source)} if source else {}
    return _partition(source.splitlines(keepends=True), tree.body, 0, "")


def _partition(
    lines: list[str], body: list[ast.stmt], start: int, prefix: str
) -> dict[str, Unit]:
    units = {}
    cursor = start
    counts = {}
    for node in body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        row = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
        counts[node.name] = counts.get(node.name, 0) + 1
        key = f"{prefix}{type(node).__name__}:{node.name}:{counts[node.name]}"
        if row > cursor:
            units[f"before:{key}"] = Unit("".join(lines[cursor:row]))
        if isinstance(node, ast.ClassDef):
            units.update(
                _partition(lines[: node.end_lineno], node.body, row, f"{key}/")
            )
        else:
            usages = frozenset(
                item.id if isinstance(item, ast.Name) else item.attr
                for item in ast.walk(node)
                if isinstance(item, ast.Attribute)
                or (isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load))
            )
            units[key] = Unit("".join(lines[row : node.end_lineno]), node.name, usages)
        cursor = node.end_lineno
    if cursor < len(lines):
        units[f"{prefix}tail"] = Unit("".join(lines[cursor:]))
    return units


def _changes(before: Mapping[str, str], after: Mapping[str, str]) -> Iterator[Change]:
    for region, source in sorted(before.items()):
        if source == after[region]:
            continue
        old, new = _units(source), _units(after[region])
        shared = old.keys() & new.keys()
        if [key for key in old if key in shared] != [
            key for key in new if key in shared
        ]:
            # Reordering otherwise identical statements can change Python behavior.
            yield (region, "reordered region", Unit(source), Unit(after[region]))
            continue
        empty = Unit("")
        for name in sorted(old.keys() | new.keys()):
            a, b = old.get(name, empty), new.get(name, empty)
            if a.source != b.source:
                yield region, name, a, b


def _groups(changes: list[Change]) -> Iterator[list[Change]]:
    """Keep modified callers and the changed definitions they reference together."""
    by_name = {}
    for i, (_, _, old, new) in enumerate(changes):
        for name in {old.definition, new.definition} - {None}:
            by_name.setdefault(name, set()).add(i)
    links = [{i} for i in range(len(changes))]
    for i, (_, _, old, new) in enumerate(changes):
        for name in old.usages | new.usages:
            matches = by_name.get(name, ())
            if len(matches) == 1:
                for target in matches:
                    links[i].add(target)
                    links[target].add(i)
    seen = set()
    for i in range(len(changes)):
        if i in seen:
            continue
        group, pending = set(), {i}
        while pending:
            j = pending.pop()
            group.add(j)
            pending.update(links[j] - group)
        seen.update(group)
        yield [changes[j] for j in sorted(group)]


def compare(
    before: Mapping[str, str], after: Mapping[str, str], *, limit: int = 6144
) -> MechanismReport:
    """Return whole groups, with content hashes for traceability and omission counts."""
    check(before.keys() == after.keys(), "参考程序超出了已授权选区")
    check_model_text(after.values())
    groups = list(_groups(list(_changes(before, after))))
    groups.sort(
        key=lambda group: (
            -len(group),
            -sum(bool(a.definition or b.definition) for _, _, a, b in group),
        )
    )
    selected: list[MechanismGroup] = []
    unavailable: list[list[Change]] = []
    for group in groups:
        units = [_source(*change) for change in group]
        raw = encode(units)
        if len(raw) + 128 > limit:
            units = [_patch(*change) for change in group]
            raw = encode(units)
        if len(raw) + 128 > limit:
            unavailable.append(group)
            continue
        selected.append({"sha256": sha256(raw).hexdigest(), "units": units})
        limit -= len(raw) + 128
    omitted_groups = omitted_units = omitted_hunks = 0
    for group in unavailable:
        pieces = [_hunks(_patch(*change)) for change in group]
        # Visit every changed unit before trying a second hunk from any unit.
        excerpts = []
        taken = set()
        used = 128
        for index in range(max(map(len, pieces))):
            for unit, hunks in enumerate(pieces):
                if index >= len(hunks):
                    continue
                candidate = hunks[index]
                size = len(encode(candidate)) + 1
                if used + size > limit:
                    continue
                excerpts.append(candidate)
                taken.add(unit)
                used += size
        missing = sum(map(len, pieces)) - len(excerpts)
        if excerpts:
            selected.append(
                {
                    "sha256": sha256(encode(excerpts)).hexdigest(),
                    "units": excerpts,
                    "omittedHunks": missing,
                }
            )
            limit -= used
        else:
            omitted_groups += 1
        omitted_units += len(group) - len(taken)
        omitted_hunks += missing
    return {
        "mechanisms": selected,
        "omittedGroups": omitted_groups,
        "omittedUnits": omitted_units,
        "omittedHunks": omitted_hunks,
    }


def _source(region, name, old, new):
    return {
        "region": region,
        "unit": name,
        "reference": new.source,
        "operation": "replace"
        if old.source and new.source
        else ("add" if new.source else "remove"),
    }


def _patch(region, name, old, new):
    diff = "\n".join(
        difflib.unified_diff(
            old.source.splitlines(),
            new.source.splitlines(),
            fromfile="parent",
            tofile="reference",
            lineterm="",
        )
    )
    return {"region": region, "unit": name, "patch": diff}


def _hunks(unit):
    hunks = []
    for line in unit["patch"].splitlines():
        if line.startswith("@@ "):
            hunks.append([])
        if hunks:
            hunks[-1].append(line)
    return [
        {"region": unit["region"], "unit": unit["unit"], "patch": "\n".join(lines)}
        for lines in hunks
    ]


def evidence(reference: MechanismReport) -> MechanismEvidence:
    return {
        "mechanismSha256": [group["sha256"] for group in reference["mechanisms"]],
        "omittedGroups": reference["omittedGroups"],
        "omittedUnits": reference["omittedUnits"],
        "omittedHunks": reference["omittedHunks"],
    }
