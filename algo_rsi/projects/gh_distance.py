"""Pinned total-distance revisions of the two GH1000 experiments."""

from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from importlib import import_module
from pathlib import Path

from algo_rsi.experiment.records import digest

from . import batch, gh_b, gh_c, scope
from .scope import check

MAX_CALLS = 2_000
MAX_ITERATIONS = 600
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


@dataclass(frozen=True)
class Study:
    name: str
    alns: bool
    project_sha: str
    development_sha: str
    judge_sha: str

    @property
    def SPEC(self):
        spec = gh_c.SPEC if self.alns else gh_b.SPEC
        return spec | {"objective": "totalDistance"}

    @cached_property
    def reference(self):
        files = {
            path.name: path.read_bytes().decode()
            for path in (EXAMPLES / self.name).iterdir()
            if path.name != "test.json" and path.suffix.lower() in scope.EXTENSIONS
        }
        check(digest(files) == self.development_sha, "GH1000 总距离登记项目摘要不符")
        return files, scope.manifest(files)

    def matches(self, files, cfg, *, development_only=False):
        return ("original_policy.py" in files) == self.alns and gh_b._matches(
            files,
            cfg,
            development_only=development_only,
            reference=lambda: self.reference,
            direction="min",
            judge_sha=self.judge_sha,
        )

    def original(self, files, cfg):
        return self.matches(files, cfg) and digest(files) == self.project_sha

    @cached_property
    def judge(self):
        source = EXAMPLES / self.name / "judge.py"
        check(
            sha256(source.read_bytes()).hexdigest() == self.judge_sha,
            "GH1000 裁判摘要不符",
        )
        return import_module("examples." + self.name + ".judge")

    def run(self, case, source, deadline=None):
        from . import gh_alns

        return gh_b._run(
            case,
            source,
            deadline,
            runner=gh_alns.solve_distance if self.alns else None,
            judge=self.judge,
        )

    def measure_cases(self, cases, source, base=None, *, phase, deadline=None):
        return gh_b._measure(
            cases,
            source,
            base,
            phase=phase,
            deadline=deadline,
            run=self.run,
            judge=self.judge,
            direction="min",
        )

    def replay_cases(self, cases, saved, base=None, *, phase):
        return gh_b._replay(
            cases, saved, base, phase=phase, judge=self.judge, direction="min"
        )

    @cached_property
    def official(self):
        check(not self.alns)
        files, cfg = self.reference
        return gh_b._official_baseline(
            gh_b._cases(files, cfg), judge=self.judge, direction="min"
        )

    def baseline(self, files, cfg):
        check(self.original(files, cfg), "GH1000 总距离实验须从登记原版开始")
        if not self.alns:
            return deepcopy(self.official)
        return self.measure_cases(gh_b._cases(files, cfg), None, phase="full") | {
            "baselineSource": gh_c.BASELINE_SOURCE
        }

    def replay_baseline(self, cases, saved):
        check(
            isinstance(saved, dict)
            and saved.get("baselineSource") == gh_c.BASELINE_SOURCE,
            "ALNS 原版基线回执缺失",
        )
        evidence = {
            key: value for key, value in saved.items() if key != "baselineSource"
        }
        base = self.replay_cases(cases, evidence, phase="full")
        check(base["valid"], "ALNS 原版基线无效")
        return base | {"baselineSource": gh_c.BASELINE_SOURCE}

    def measure(self, files, cfg, *, deadline=None, baseline=None):
        check(
            self.matches(files, cfg, development_only=True), "GH1000 开发项目与登记不符"
        )
        cases = gh_b._cases(files, cfg)
        base = self.replay_baseline(cases, baseline) if self.alns else self.official
        return self.measure_cases(
            cases, files["policy.py"], base, phase="full", deadline=deadline
        )

    def replay(self, files, cfg, saved, *, baseline=None):
        check(self.matches(files, cfg), "GH1000 项目与登记不符")
        cases = gh_b._cases(files, cfg)
        if baseline is not None:
            return self.replay_cases(cases, saved, baseline, phase="full")
        check(self.original(files, cfg), "GH1000 总距离实验须从登记原版开始")
        if self.alns:
            return self.replay_baseline(cases, saved)
        result = self.official
        check(digest(result) == digest(saved), "GH1000 原版基线回执不符")
        return deepcopy(result)

    def assess(self, files, cfg, winner, saved=None):
        check(
            self.original(files, cfg) and self.matches(winner, cfg),
            "GH1000 项目与登记不符",
        )
        return gh_b._assess(
            gh_b._cases(files, cfg, test=True),
            winner["policy.py"],
            saved,
            measure=self.measure_cases,
            replay=self.replay_cases,
            direction="min",
        )


B = Study(
    "gh1000-b-distance",
    False,
    "9f116075bffead28fbb2546cd34c6fbda339ecc7391648ab450b83094403a9a5",
    "5ee6a8bea47226fc2352a94c5f092ebfb86b92c398f01afe3802c3f5da16c7ec",
    "cdff4c6015f78634fe1418b876cc3bebb379bf98e8e68db66404b5077ee803f1",
)
C = Study(
    "gh1000-c-distance",
    True,
    "d95dbe333fc79ceb5a6c23a5c949d3640117a35217615661f12a62e5eb0adc4d",
    "9a451c8b7420823525a7eb1aa12b064655b553be6494d1a348020c80872386fa",
    "cdff4c6015f78634fe1418b876cc3bebb379bf98e8e68db66404b5077ee803f1",
)


def development_screening(result: dict) -> dict:
    screening = batch.feedback(result)
    comparison = result["artifacts"].get("comparison")
    if comparison is not None:
        screening["meanGainPct"] = comparison["meanGainPct"]
    return screening


def feedback(result, guard):
    screening = development_screening(result)
    if guard is None:
        return screening, None
    positions = {
        row["name"]: index
        for index, row in enumerate(result["artifacts"]["instances"], 1)
    }
    return screening, guard | {
        "failures": [
            {k: v for k, v in failure.items() if k != "instance"}
            | {"case": positions[failure["instance"]]}
            for failure in guard["failures"]
        ]
    }
