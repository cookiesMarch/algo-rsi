"""Bounded development evidence for task scheduling; never used to rank programs."""

import ast
import builtins
import re
from collections import Counter
from hashlib import sha256
from math import isfinite, ulp
from textwrap import dedent

_FEATURE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
_BUILTINS = vars(builtins)
_REPRESENTATION = (
    ast.ClassDef,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.Set,
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
    ast.GeneratorExp,
    ast.Subscript,
)
_CONTROL = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.If,
    ast.IfExp,
    ast.Match,
    ast.Try,
    ast.Break,
    ast.Continue,
    ast.Return,
    ast.Yield,
    ast.YieldFrom,
    ast.Raise,
)


# Fixed syntactic categories. There is no attempt to infer what a call does
# or whether a container or attribute actually stores search history.
_PROFILE_NODES = {
    "sequence": (ast.List, ast.Tuple, ast.ListComp, ast.GeneratorExp),
    "mappingOrSet": (ast.Dict, ast.Set, ast.DictComp, ast.SetComp),
    "access": (ast.Subscript, ast.Attribute),
    "loop": (ast.For, ast.AsyncFor, ast.While, ast.comprehension),
    "decision": (ast.If, ast.IfExp, ast.Match, ast.Try, ast.TryStar),
    "definition": (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda),
    "call": (ast.Call,),
    "update": (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr),
}


def _profile_bucket(count, size):
    if count == 0:
        return 0
    return 1 + sum(100 * count > boundary * size for boundary in (5, 15, 35))


def _numeric(value):
    return (type(value) is int and abs(value) <= 2**53 - 1) or (
        type(value) is float and isfinite(value)
    )


def _structure(sources, *, coarse=False):
    families = {name: sha256() for name in ("representation", "control", "mechanism")}
    parsed = False
    counts = Counter()
    size = 0
    for _, source in sorted(sources.items()):
        try:
            tree = ast.parse(dedent(source))
        except (SyntaxError, ValueError, RecursionError):
            # A partial parse is not evidence of whole-program similarity.
            return {}
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                aliases.update(
                    (a.asname or a.name.split(".")[0], a.name) for a in node.names
                )
            elif isinstance(node, ast.ImportFrom):
                aliases.update(
                    (a.asname or a.name, f"{node.level}:{node.module}.{a.name}")
                    for a in node.names
                )
        for digest in families.values():
            digest.update(b"region\n")
        parsed |= bool(tree.body)
        for node in ast.walk(tree):
            if coarse:
                size += isinstance(node, (ast.stmt, ast.expr))
                counts.update(
                    name
                    for name, types in _PROFILE_NODES.items()
                    if isinstance(node, types)
                )
            children = ",".join(
                type(child).__name__ for child in ast.iter_child_nodes(node)
            )
            shape = f"{type(node).__name__}({children})\n".encode()
            if isinstance(node, _REPRESENTATION):
                families["representation"].update(shape)
            if isinstance(node, _CONTROL):
                families["control"].update(shape)
            families["mechanism"].update(shape)
            if isinstance(node, ast.Call):
                target = node.func
                attributes = []
                while isinstance(target, ast.Attribute):
                    attributes.append(target.attr)
                    target = target.value
                if isinstance(target, ast.Name):
                    module = aliases.get(target.id)
                    if (
                        module is None
                        and not attributes
                        and callable(_BUILTINS.get(target.id))
                    ):
                        module = f"builtin:{target.id}"
                    if module is not None:
                        api = ".".join([module, *reversed(attributes)])
                        families["mechanism"].update(api.encode() + b"\n")
    signals = (
        {key: value.hexdigest() for key, value in families.items()} if parsed else {}
    )
    if coarse and size:
        signals["structureProfile"] = {
            name: _profile_bucket(counts[name], size) for name in _PROFILE_NODES
        }
    return signals


def describe(sources: dict[str, str], evaluation: dict | None, *, coarse=False) -> dict:
    """Fingerprint authorized Python and an optional trusted evaluator projection.

    The projection is a top-level platform field. Arbitrary evaluator artifacts,
    solver diagnostics, data, literals, and names are not surfaced. Runtime
    features have a declared normalized [0, 1] scale. Repeat scores represent
    valid measurements of this same version under the same frozen protocol.
    The optional structure profile contains only fixed AST frequency buckets.
    """
    result = evaluation or {}
    raw = result.get("searchObservation") if result.get("valid") is True else None
    observation = raw if isinstance(raw, dict) else {}
    evidence = {}
    behavior = observation.get("behavior")
    if isinstance(behavior, dict) and len(behavior) <= 8:
        evidence["behavior"] = {
            key: value
            for key, value in behavior.items()
            if isinstance(key, str)
            and _FEATURE.fullmatch(key)
            and _numeric(value)
            and 0 <= value <= 1
        }
        if not evidence["behavior"]:
            del evidence["behavior"]
    resolution = observation.get("scoreResolution")
    if _numeric(resolution) and resolution > 0:
        evidence["scoreResolution"] = resolution
    repeats = observation.get("repeatedScores")
    if (
        isinstance(repeats, list)
        and 2 <= len(repeats) <= 16
        and all(_numeric(value) for value in repeats)
    ):
        spread = max(repeats) - min(repeats)
        if isfinite(spread):
            evidence["observedRepeatSpread"] = spread
    return _structure(sources, coarse=coarse) | evidence


def structure_profile(signal) -> dict:
    """Return the bounded profile from a recorded development signal."""
    profile = signal.get("structureProfile") if isinstance(signal, dict) else None
    if (
        isinstance(profile, dict)
        and profile.keys() == _PROFILE_NODES.keys()
        and all(type(value) is int and 0 <= value <= 4 for value in profile.values())
    ):
        return profile
    return {}


def _profile_concentration(rows):
    profiles = [structure_profile(signal) for _, signal in rows]
    if not all(profiles):
        return None
    branches = {
        (event.get("selectionEvidence") or {}).get("branch") or event.get("parent")
        for event, _ in rows
    } - {None}
    if len(branches) < 2 or any(
        max(profile[name] for profile in profiles)
        - min(profile[name] for profile in profiles)
        > 1
        for name in _PROFILE_NODES
    ):
        return None
    # Conflicting measurements veto a structural match even when some rows
    # lack the same measurements. Missing features do not confirm similarity.
    observed = {}
    for event, signal in rows:
        for behavior in (event.get("behavior"), signal.get("behavior")):
            for name, value in (behavior or {}).items():
                if _numeric(value) and 0 <= value <= 1:
                    observed.setdefault(name, []).append(value)
    if any(max(values) - min(values) > 0.10 for values in observed.values()):
        return None
    return "similar_structure_profile"


def concentration(events):
    """Recognize convergent structure across branches without equating names to mechanisms."""
    signals = [e.get("mechanismSignals") or {} for e in events]
    structural = [s for s in signals if "mechanism" in s]
    if len(structural) < 3:
        return None
    if any("structureProfile" in signal for signal in structural):
        return _profile_concentration(
            [
                (event, signal)
                for event, signal in zip(events, signals, strict=True)
                if "mechanism" in signal
            ]
        )
    same_mechanism = len({s["mechanism"] for s in structural}) == 1
    if len({(s["representation"], s["control"]) for s in structural}) != 1:
        return None
    # Existing runner-derived features and future task-supplied features are
    # comparable only on identical, normalized dimensions.
    behavior = [
        e.get("behavior") or s.get("behavior") or {}
        for e, s in zip(events, signals, strict=True)
        if "mechanism" in s
    ]
    keys = behavior[0].keys()
    comparable = bool(keys) and all(
        item.keys() == keys and all(_numeric(v) and 0 <= v <= 1 for v in item.values())
        for item in behavior
    )
    if comparable:
        if any(
            max(item[k] for item in behavior) - min(item[k] for item in behavior) > 0.10
            for k in keys
        ):
            return None
        return "similar_structure_and_behavior"
    return "same_mechanism" if same_mechanism else None


def progress(record, events, valid_ids):
    """Separate scale/representation from observed repeat variability."""
    baseline = record["baseline"]["score"]
    anchor = baseline
    minimize = record["config"]["direction"] == "min"
    base = describe({}, record["baseline"])
    precision = base.get("scoreResolution")
    noise = base.get("observedRepeatSpread")
    last_gain = 0
    last_fraction = None
    for index, event in enumerate(events, 1):
        if event["id"] not in valid_ids:
            continue
        score = event["evaluation"]["score"]
        measured = event.get("mechanismSignals") or {}
        resolution = measured.get("scoreResolution", precision)
        spread = measured.get("observedRepeatSpread", noise)
        # A single reported step still counts as improvement. Actual measured
        # repeat variability is stronger evidence than a fixed relative cutoff.
        floor = max(
            0.5 * min(ulp(score), ulp(anchor)),
            0.5 * max(resolution or 0, precision or 0),
            spread or 0,
            noise or 0,
        )
        gain = anchor - score if minimize else score - anchor
        if gain > floor:
            scale = max(abs(baseline), abs(anchor), abs(score))
            last_fraction = gain / scale if isfinite(gain) else None
            anchor, last_gain = score, index
            precision, noise = resolution, spread
    return len(events) - last_gain, last_fraction


def constraint_pressure(events):
    """Use repeated observed pressure, without treating unknown coverage as clear."""
    pressured = 0
    for event in events:
        feedback = event.get("constraintFeedback") or {}
        if feedback.get("status") not in ("observed", "partial"):
            continue
        pressured += any(
            row.get("maxViolation", 0) > 0
            or (
                row.get("evaluated", 0) > 0
                and row.get("active", 0) * 2 >= row["evaluated"]
            )
            for row in feedback.get("constraints", [])
        )
    return pressured >= 2
