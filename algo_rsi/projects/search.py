"""Live and offline project searches share scoring, parentage and stop decisions."""

import asyncio
import os
import re
import tempfile
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
from time import monotonic

from openevolve.config import PromptConfig

from algo_rsi import concurrency, feasibility, proposal_context
from algo_rsi.agent import routing
from algo_rsi.agent.provider import ProposalProvider, matches_model
from algo_rsi.custom.audit import (
    STOP_MESSAGES,
    check_elapsed,
    messages_for,
    search_status,
)
from algo_rsi.custom.engine import controller_for
from algo_rsi.custom.islands import Search
from algo_rsi.custom.strategy import stop_reason, validate
from algo_rsi.custom.worker import compare
from algo_rsi.engine import BLOCKING_ERRORS
from algo_rsi.experiment.records import digest, now, save

from . import (
    batch,
    business,
    continuous_control,
    directions,
    discovery,
    dispatch_feedback,
    environment,
    gh_b,
    gh_c,
    gh_distance,
    gh_e_discovery,
    gh_native,
    gh_study,
    history,
    quality,
    scope,
    task,
    timed,
    worker,
)
from .scope import check


def prepare(
    files,
    config,
    strategy,
    limit,
    *,
    replay_record=None,
    check_mode=None,
    model_policy=None,
    contextual=False,
    saved_output=None,
):
    if replay_record is not None and "modelPolicy" in replay_record:
        model_policy = replay_record["modelPolicy"]
        check(replay_record["mode"] == routing.provider_of(model_policy))
        routing.validate(model_policy)
    validate(strategy, allow_followup=True)
    # Bind stage-specific semantics on new plans even for older manifests.
    # Existing records retain their original config and replay contract.
    if contextual and replay_record is None and isinstance(config, dict):
        config = {"searchGuards": {}} | config
    preview = scope.validate(files, config, replay=replay_record is not None)
    if replay_record is None or replay_record.keys() == {"baseline"}:
        scope.require_blind(preview, config)
        check(
            not any(
                scope.is_local_reference_metric(name)
                for name in config.get("searchGuards", {})
            ),
            "本地参考指标不能作为搜索保护指标",
        )
    native_study = gh_study.registered(files, config)
    max_calls = gh_study.call_cap(files, config, native_study)
    check(
        type(limit) is int and 1 <= limit <= max_calls,
        f"调用上限须为 1–{max_calls} 的整数",
    )
    if replay_record is None:
        history.delivery_files(files, config)
    native = native_study is not None
    cap = gh_study.iteration_cap(native_study)
    if cap is not None:
        check(strategy["iterations"] <= cap, f"GH1000 有效迭代上限为 {cap}")
    if native:
        check(0 < strategy["seconds"] <= 3600, "GH1000 搜索时限须为 1–3600 秒")
    prompt_config = (
        scope.manifest({"rsi.json": files["rsi.json"]}) if native else config
    )
    if gh_study.full(native_study):
        native_study.require_original(files, config)
    else:
        worker.prompt(prompt_config, preview, {}, native=native)
    # A second timed solve would produce a different sequence of iterations.
    study = batch.registered(files, config)
    if saved_output:
        check(replay_record is not None and not config["test"])
        baseline = task.review_output(
            files, config, replay_record["baseline"], saved_output
        )
    elif native:
        if replay_record is None:
            check_environment(native_study)
        baseline = (
            native_study.replay(files, config, replay_record["baseline"])
            if replay_record is not None
            else native_study.baseline(files, config)
        )
    elif study:
        data = batch.cases(files, config)
        baseline = (
            batch.replay(data, replay_record["baseline"])
            if replay_record is not None
            else batch.measure(data, files["greedy.py"])
        )
    elif replay_record is not None and timed.matches(files, config):
        baseline = timed.replay(files, replay_record.get("baseline"))
    else:
        baseline = task.score(files, config)
    check(
        baseline["valid"],
        "基线无效 · "
        + (baseline.get("feedback") or "请核对入口、输入和评测约束")[:120],
    )
    task.require_search_baseline(config, baseline["metrics"])
    fields = {
        "config": config,
        "snapshot": digest(files),
        "baseline": baseline,
        "strategy": strategy,
        "limit": limit,
        "testHash": digest(files[config["test"]]) if config["test"] else None,
    }
    # A matched comparison reuses only the baseline, not a historical policy.
    frozen = replay_record
    if replay_record is not None and replay_record.keys() == {"baseline"}:
        frozen = None
    if (frozen is None or "business" in frozen) and (
        view := business.project(files, config)
    ):
        fields["business"] = view
        prompt_config = business.prompt_config(prompt_config, fields)
    # Historical prompt hashes include the former source-size instruction.
    if frozen is None or "sourcePolicy" in frozen:
        fields["sourcePolicy"] = "project-budget-v1"
    if strategy.get("searchMode") in ("native", "adaptive") and (
        frozen is None or "controllerPolicy" in frozen
    ):
        fields["controllerPolicy"] = (
            frozen["controllerPolicy"] if frozen is not None else "continuous-2"
        )
        check(fields["controllerPolicy"] in ("continuous-1", "continuous-2"))
    if fields.get("controllerPolicy") == "continuous-2":
        # Only reviewed profiles change the default worker count. The host
        # verifies the original numeric tree, judge, input and single-thread
        # environment. A project's own dependency pins cannot opt it in.
        profile = environment.sampling_profile(files, config)
        independent = profile is not None and profile.independent_solve
        managed = native or independent
        parallel = not study and min(limit, strategy["iterations"]) > 1
        if frozen is not None:
            requested = frozen.get("candidateWorkers", 1)
        else:
            default = "2" if managed else "1"
            requested = (
                2 if os.environ.get("ALGO_RSI_CANDIDATE_WORKERS", default) == "2" else 1
            )
        fields["candidateWorkers"] = requested if parallel else 1
        check(type(requested) is int and requested in (1, 2))
        if managed and (frozen is None or "solveSlots" in frozen):
            fields["solveSlots"] = fields["candidateWorkers"] if independent else 1
    if frozen is not None:
        check(
            "solveSlots" not in frozen
            or (
                type(frozen["solveSlots"]) is int
                and frozen["solveSlots"] == fields.get("solveSlots")
            )
        )
        check(frozen.get("controllerPolicy") == fields.get("controllerPolicy"))
    if strategy.get("qualitySearch"):
        fields["qualityContext"] = quality.policy(strategy, frozen).copy()
    if fields.get("qualityContext") == quality.AUTONOMOUS_POLICY:
        if frozen is None or "researchPolicy" in frozen:
            fields["researchPolicy"] = 1
            if fields.get("controllerPolicy") == "continuous-2" and (
                frozen is None or "exchangePolicy" in frozen
            ):
                fields["exchangePolicy"] = 1
                if frozen is None or "dispatchPolicy" in frozen:
                    fields["dispatchPolicy"] = 1
        profile = environment.sampling_profile(files, config)
        if profile and profile.unordered_rows == "circles":
            fields["feedbackProfile"] = "circle-v1"
    if frozen is not None:
        check(
            (
                "researchPolicy" not in frozen
                or (
                    type(frozen["researchPolicy"]) is int
                    and frozen["researchPolicy"] == fields.get("researchPolicy")
                )
            )
            and (
                "exchangePolicy" not in frozen
                or (
                    type(frozen["exchangePolicy"]) is int
                    and frozen["exchangePolicy"] == fields.get("exchangePolicy")
                )
            )
            and (
                "dispatchPolicy" not in frozen
                or (
                    type(frozen["dispatchPolicy"]) is int
                    and frozen["dispatchPolicy"] == fields.get("dispatchPolicy")
                )
            )
            and frozen.get("feedbackProfile") == fields.get("feedbackProfile")
            and digest(frozen.get("qualityContext"))
            == digest(fields.get("qualityContext"))
        )
    if native:
        fields["study"] = (
            native_study.spec(config)
            if gh_study.full(native_study)
            else native_study.SPEC
        )
    elif study:
        fields["study"] = batch.SPEC
    if gh_study.full(native_study):
        if frozen is None or "contractVersion" in frozen:
            fields["contractVersion"] = 5
        fields["proposalContext"] = native_study.proposal_context(
            files, baseline, config
        )
        fields["promptPreview"], _, _ = discovery.sample(
            fields,
            {"id": "P01", "island": 1, "parent": "P00"},
            worker.pack(preview),
            [],
        )
    elif native:
        context = (
            gh_c.proposal_context
            if gh_study.alns(native_study)
            else worker.native_context
        )
        fields["proposalContext"] = context(
            baseline, total_distance=gh_study.distance(native_study)
        )
    elif contextual or (
        replay_record is not None and "proposalContext" in replay_record
    ):
        fields["proposalContext"] = proposal_context.project(files, config, baseline)
    if study and "proposalContext" in fields:
        fields["proposalContext"]["searchGuards"]["vehicles"] = {
            "direction": "min",
            "perInstance": [
                row["vehicles"] for row in baseline["artifacts"]["instances"]
            ],
        }
    if model_policy is not None:
        fields["modelPolicy"] = model_policy
    if strategy.get("qualitySearch") and not gh_study.full(native_study):
        fields["promptPreview"], _ = quality_prompt(
            fields,
            {"id": "P01", "parent": "P00", "island": 1},
            preview,
            [],
            prompt_config,
            baseline["score"],
            native,
        )
    elif not gh_study.full(native_study) and (
        (frozen is None and contextual)
        or (frozen is not None and "promptPreview" in frozen)
    ):
        fields["promptPreview"] = worker.prompt(
            prompt_config,
            preview,
            {
                "parent": "P00",
                "id": "P01",
                "parentScore": baseline["score"],
                "feedback": [],
            },
            read_only=fields.get("proposalContext"),
            native=native,
        )
    if check_mode is not None and (native or not timed.matches(files, config)):
        fields["checkMode"] = check_mode
        fields["validation"] = feasibility.project_report(
            files, config, baseline, check_mode
        )
    return fields | {"token": digest(fields), "preview": preview}


def quality_prompt(
    record,
    start,
    regions,
    references,
    config,
    score,
    native,
    *,
    grant=None,
    read_regions=None,
):
    screening = None
    if "study" in record:
        # prepare() sets this only for a recognized evaluator and frozen runner.
        screening = batch.feedback
        if record["study"].get("objective") == "totalDistance":
            screening = gh_distance.development_screening
    audit = {}
    context, feedback = quality.sample(
        record,
        start,
        regions,
        references,
        screening=screening,
        audit=audit,
        defer_reference_code=record.get("controllerPolicy") == "continuous-2",
    )
    research = (
        directions.context(
            record,
            start
            | {
                "explorationType": context["explorationType"],
                "referenceIds": [
                    ref["id"]
                    for ref in context["references"]
                    if not ref.get("codeWithheld")
                ],
            },
            read_regions=read_regions,
        )
        if record.get("researchPolicy") == 1
        else None
    )
    if research and record.get("dispatchPolicy") == 1:
        dispatch_feedback.reserve(
            research, context["references"], record["qualityContext"]["referenceLimit"]
        )
    payload = {
        "parent": start["parent"],
        "id": start["id"],
        "parentScore": score,
        "feedback": feedback,
        "qualitySearch": context,
    }
    options = {
        "read_only": record.get("proposalContext"),
        "legacy_size": "sourcePolicy" not in record,
        "native": native,
        "research": research,
    }
    if record.get("controllerPolicy") == "continuous-2":
        prompt, context, material = discovery.project_sample(
            config, regions, references, payload, **options
        )
        if grant is not None:
            grant.update(material)
            if research is not None:
                grant["research"] = research
    else:
        prompt = worker.prompt(config, regions, payload, **options)
    if research:
        audit.update(dispatch_feedback.audit(research))
    return prompt, quality.evidence(context, prompt) | audit


def check_environment(study):
    if gh_study.full(study):
        study.check_environment()
    elif gh_study.alns(study) and gh_study.distance(study):
        from . import gh_alns

        gh_alns.check_environment(total_distance=True)
    else:
        (gh_c if study is gh_c else gh_native).check_environment()


def begin(folder, files, plan, mode=None):
    frozen_provider = routing.provider_of(plan.get("modelPolicy", {}))
    if mode is None:
        mode = frozen_provider
    if "modelPolicy" in plan:
        check(mode == frozen_provider)
    folder.mkdir(mode=0o700, parents=True)
    save(folder / "snapshot.json", files)
    record = {k: v for k, v in plan.items() if k != "preview"}
    record.update(
        id=folder.name,
        createdAt=now(),
        mode=mode,
        status="running",
        events=[],
        elites=["P00"],
        selected="P00",
        best="P00",
        reason="准备初始版本",
        stopReason=None,
        testReport=None,
    )
    if record["limit"] > 4:
        record["confirmedLimit"] = record["limit"]
    history.store(folder, record)
    return record


@contextmanager
def controller(files, cfg, db, provider, *, native=False):
    if provider is None:
        yield None, None, 0
        return
    with tempfile.TemporaryDirectory(prefix="rsi-turn-") as temp:
        folder = Path(temp)
        # Do not stage the holdout or a copy of its contents in the search worker.
        staged = {
            k: v
            for k, v in files.items()
            if k.endswith(".py") or k == cfg["development"]
        }
        save(folder / "development.json", staged)
        # Keep room for both the original snapshot and the confirmed manifest.
        export = history.delivery_files(files, cfg)
        reserved = max(
            sum(len(v.encode()) for k, v in snapshot.items() if k not in staged)
            for snapshot in (files, export)
        )
        cascade = not native and batch.registered(files, cfg)
        options = {}
        if db.behavioral or getattr(db, "continuous", False):
            options["transport"] = discovery.transport(folder)
        elif db.mode is not None:
            (folder / "full_rewrite_user.txt").write_text("{current_program}")
            options["transport"] = PromptConfig(
                template_dir=str(folder),
                num_diverse_programs=quality.POLICY["referenceLimit"],
                include_artifacts=False,
                use_template_stochasticity=False,
            )
        engine = controller_for(
            folder,
            "",
            db,
            worker.Client,
            batch.evaluator(folder) if cascade else worker.__file__,
            provider,
            768 * 1024,
            cascade=cascade,
            **options,
        )
        if getattr(db, "asynchronous", False) and environment.long_task(cfg):
            # Keep the historical outer watchdog for the callback including
            # native prefetch. The sandbox enforces each individual solve.
            engine.config.evaluator.timeout = environment.turn_seconds(cfg) * db.workers
        engine.start()
        try:
            yield engine, folder, reserved
        finally:
            engine.stop()


class Trial:
    def __init__(
        self,
        folder,
        files,
        record,
        provider: routing.Providers | ProposalProvider | None,
    ):
        self.resource_root = None
        self.folder = folder
        self.files = files
        self.record = record
        self.cfg = record["config"]
        self.native_study = gh_study.registered(files, self.cfg)
        self.native = self.native_study is not None
        self.prompt_config = (
            scope.manifest({"rsi.json": files["rsi.json"]}) if self.native else self.cfg
        )
        self.prompt_config = business.prompt_config(self.prompt_config, record)
        self.direction = self.cfg["direction"]
        self.score = record["baseline"]["score"]
        self.guard_baseline = {
            name: record["baseline"]["metrics"][name]
            for name in self.cfg.get("searchGuards", {})
        }
        self.site = None
        self.provider = provider
        self.replay = provider is None
        self.saved_output = None
        self.unavailable_outputs = []
        self.full = gh_study.full(self.native_study)
        self.continuous = "controllerPolicy" in record
        self.asynchronous = record.get("controllerPolicy") == "continuous-2"
        if self.continuous:
            from algo_rsi.custom.continuous import ContinuousSearch

            database = ContinuousSearch
        else:
            database = Search
        self.search = database(
            record["strategy"],
            worker.pack(scope.preview(files, self.cfg)),
            self.score,
            self.direction,
            request_limit=record["limit"],
            **(
                {
                    "workers": record.get("candidateWorkers", 1),
                    "asynchronous": self.asynchronous,
                    "exchange": record.get("exchangePolicy") == 1,
                    "dispatch": record.get("dispatchPolicy") == 1,
                }
                if self.continuous
                else {}
            ),
            features=gh_e_discovery.behavior(record["baseline"]) if self.full else None,
        )
        if self.search.adaptive:
            profile = environment.sampling_profile(files, self.cfg)
            if profile:
                self.search.adaptive.local_metrics = profile.local_metrics
                self.search.adaptive.result_key = profile.result_key
        self.valid = self.stale = 0
        self.best = "P00"
        self.seen = [worker.signature(files, self.cfg)]
        self.feedback = []
        self.elapsed = 0
        self.block = None
        self.provider_failures = 0

    def reason(self, attempts, seconds):
        reason = self.block or stop_reason(
            self.record["strategy"],
            limit=self.record["limit"],
            attempts=attempts,
            valid=self.valid,
            stale=self.stale,
            best=self.score,
            direction=self.direction,
            elapsed=seconds,
        )

        budget = self.record["strategy"]["seconds"]
        if (
            not reason
            and environment.long_task(self.cfg)
            and budget
            and budget - seconds < environment.turn_seconds(self.cfg)
        ):
            return "insufficient_time"
        return reason

    def version(self, label, sources, receipt, parent=None):
        before = parent["sources"] if parent else {}
        ref = parent["sha"] if parent else None
        diff = history.difference(before, sources) if sources and parent else ""
        if self.replay:
            saved = history.select(self.folder, self.record, label)
            sha = saved["sha"]
            if sources:
                check(re.fullmatch("[0-9a-f]{40}", sha))
                if self.folder.parent.resolve() != history.BUNDLED:
                    history.verify_commit(self.folder, sha, sources, ref)
            else:
                check(sha is None)
        else:
            sha = history.commit(self.folder, label, sources, ref) if sources else None
        data = {"sources": sources, "diff": diff, "receipt": receipt, "sha": sha}
        if self.replay:
            check(digest(saved) == digest(data))
        else:
            save(self.folder / (label + ".json"), data)
        return digest(data)

    def _read_regions(self, label):
        version = history.select(self.folder, self.record, label)
        return scope.preview(self.files | version["sources"], self.cfg)

    def request(self, i):
        self.search.observe_history(self.record["baseline"], self.record["events"], i)
        parent, island = self.search.select(i)
        previous = history.select(self.folder, self.record, parent)
        files = self.files | previous["sources"]
        regions = scope.preview(files, self.cfg)
        check(worker.pack(regions) == self.search.parent.code)
        start = {
            "id": f"P{i:02d}",
            "phase": "started",
            "parent": parent,
            "island": island,
            **self.search.lineage(),
        }
        if "modelPolicy" in self.record:
            start["requestedModel"] = routing.pick(self.record["modelPolicy"], i)
        if self.full:
            prompt, details, self.grant = discovery.sample(
                self.record,
                start,
                self.search.parent.code,
                self.search.references,
                read_regions=self._read_regions,
            )
            if i == 1:
                check(prompt == self.record["promptPreview"])
            return previous, files, start | details, prompt
        score = self.search.parent.metrics["combined_score"] * (
            1 if self.direction == "max" else -1
        )
        if self.record["strategy"].get("qualitySearch"):
            self.grant = {}
            prompt, details = quality_prompt(
                self.record,
                start,
                regions,
                self.search.references,
                self.prompt_config,
                score,
                self.native,
                grant=self.grant,
                read_regions=self._read_regions,
            )
            if i == 1:
                check(prompt == self.record["promptPreview"])
            if not self.continuous:
                self.grant = {"prompt": prompt, "promptSha256": details["promptSha256"]}
            return previous, files, start | details, prompt
        prompt = worker.prompt(
            self.prompt_config,
            regions,
            {
                "parent": parent,
                "id": start["id"],
                "parentScore": score,
                "feedback": self.feedback[-8:],
            },
            read_only=self.record.get("proposalContext"),
            legacy_size="sourcePolicy" not in self.record,
            native=self.native,
        )
        if i == 1 and "promptPreview" in self.record:
            check(prompt == self.record["promptPreview"])
        return previous, files, start, prompt

    def publish_grant(
        self, i, slots, path, start, previous, prompt, reserved, deadline, lane
    ):
        record = self.record
        folder = path.parent
        path.mkdir()
        if slots:
            slots.authorize(i, self.search)
        save(
            (path if slots else folder) / "grant.json",
            {
                **(
                    {"requestedModel": start["requestedModel"]}
                    if "requestedModel" in start
                    else {}
                ),
                "id": start["id"],
                **(
                    self.grant
                    if self.full or record["strategy"].get("qualitySearch")
                    else {"prompt": prompt}
                ),
                "config": self.cfg,
                **({"dependencySite": str(self.site)} if self.site else {}),
                **(
                    {"baselineMetrics": self.guard_baseline}
                    if self.guard_baseline
                    else {}
                ),
                **(
                    {"developmentBaseline": record["baseline"]}
                    if ("study" in record and not self.native)
                    or gh_study.alns(self.native_study)
                    else {}
                ),
                **(
                    {
                        "nativeDeadline": deadline,
                        "nativeKind": self.native_study.SPEC["kind"],
                        **(
                            {"nativeFull": True}
                            if gh_study.full(self.native_study)
                            else {}
                        ),
                    }
                    if self.native
                    else {"searchDeadline": deadline}
                    if deadline is not None
                    else {}
                ),
                **(
                    {
                        "evaluationSlot": str(lane.evaluation),
                        "evaluationSlotDeadline": monotonic() + 130,
                    }
                    if lane is not None
                    else {}
                ),
                **(
                    {"journal": str(self.folder.resolve())}
                    if slots or self.resource_root
                    else {}
                ),
                **({"evaluationLease": str(path / "grant.json")} if slots else {}),
                **(
                    {"searchClock": slots.clock}
                    if slots and "solveSlots" in record
                    else {}
                ),
                **(
                    {"solveSlot": str(folder / "solve.lock")}
                    if slots
                    and self.search.workers > record.get("solveSlots", 1)
                    and (
                        self.native
                        or self.cfg.get("environment")
                        or self.cfg.get("solverSeconds")
                        or timed.matches(self.files, self.cfg)
                    )
                    else {}
                ),
                **(
                    {"resourceRoot": str(self.resource_root)}
                    if self.resource_root
                    else {}
                ),
                "parentSources": previous["sources"],
                "seen": self.seen,
                "reserved": reserved,
            },
        )

    def check_receipt(self, start, prompt, receipt):
        check(
            receipt["prompt"] == prompt
            and receipt["prompt_sha256"] == sha256(prompt.encode()).hexdigest()
        )
        if self.record["mode"] in ("codex", "qoder"):
            check(
                matches_model(
                    receipt,
                    start.get("requestedModel", routing.LEGACY_MODEL),
                    strict="modelPolicy" in self.record,
                    provider=self.record["mode"],
                )
            )
        else:
            check(
                receipt["requested_model"] is None
                and receipt["model"] is None
                and receipt["usage"] is None
            )
        check(type(receipt["elapsed_ms"]) is int and receipt["elapsed_ms"] >= 0)

    def deadline_event(
        self, start, previous, prompt, receipt, elites, *, cancelled=False
    ):
        if receipt is not None:
            self.check_receipt(start, prompt, receipt)
        return start | {
            "phase": "finished",
            "verdict": "cancelled" if cancelled else "deadline",
            "reason": "手动停止，已发出的请求计入预算"
            if cancelled
            else "本机达到搜索时限，末轮计入调用预算",
            "hypothesis": "",
            "evaluation": None,
            "best": self.best,
            "hasVersion": False,
            "detailHash": self.version(start["id"], {}, receipt, previous),
            "elites": elites,
        }

    @contextmanager
    def preserve_interruption(
        self, engine, path, start, previous, prompt, clock, *, pipelined=False
    ):
        """Persist a paid but unfinished attempt before disposing of its worker."""
        try:
            yield
        except (Exception, asyncio.CancelledError) as error:
            record = self.record
            if (
                not (self.full or self.continuous or pipelined)
                or record["events"][-1]["phase"] != "started"
            ):
                raise
            # A cancelled waiter may leave a running worker. Stop it before
            # taking the last atomic receipt snapshot.
            try:
                engine.stop()
            finally:
                if (path / "started.json").is_file():
                    self.record_interruption(
                        path, start, previous, prompt, clock, error
                    )
                elif self.continuous or pipelined:
                    record["events"].pop()
                    history.store(self.folder, record)
            raise

    def interrupt_pipeline(self, *, partner_block=None):
        self.record.update(
            status="interrupted",
            reason=(
                f"另一通道已停止（{messages_for(self.record['mode'])[partner_block]}），已保留完成的版本与回执"
                if partner_block
                else "流水线中断，已保留完成的版本与回执"
            ),
            selected="P00",
            stopReason="engine_error",
            elapsed=self.elapsed,
            completedAt=now(),
        )
        history.store(self.folder, self.record)

    def record_interruption(self, path, start, previous, prompt, clock, error):
        check(history.raw(path, "started.json") == start["id"])
        receipt = (
            history.raw(path, "receipt.json")
            if (path / "receipt.json").is_file()
            else None
        )
        if receipt is not None:
            self.check_receipt(start, prompt, receipt)
        reason = (
            "求解隔离环境中断"
            if isinstance(error, gh_native.RunnerUnavailable)
            else "候选调度或评测中断"
        )
        reason += (
            "，已保存模型回执，候选未参与选优"
            if receipt is not None
            else "，未收到完整模型回执，本次请求已计入预算"
        )
        self.elapsed = monotonic() - clock
        record = self.record
        record["events"][int(start["id"][1:]) - 1] = start | {
            "phase": "finished",
            "verdict": "interrupted",
            "reason": reason,
            "hypothesis": "",
            "evaluation": None,
            "best": record["best"],
            "hasVersion": False,
            "detailHash": self.version(start["id"], {}, receipt, previous),
            "elites": record["elites"],
            "elapsed": self.elapsed,
            "providerStarted": True,
            "receiptPreserved": receipt is not None,
        }
        history.store(self.folder, record)

    def process(self, start, previous, files, prompt, receipt, measured):
        label = start["id"]
        self.check_receipt(start, prompt, receipt)
        verdict = receipt["status"]
        sources = {}
        hypothesis = ""
        code = result = None
        proposal = {}
        if verdict == "ok" or (
            verdict == "duplicate" and "researchPolicy" in self.record
        ):
            proposal = worker.decode(
                receipt["response_text"],
                files,
                self.cfg,
                self.seen[: start.get("seenCount")],
                native=self.native,
                alns=gh_study.alns(self.native_study),
                full=gh_study.full(self.native_study),
                research=directions.context(self.record, start)
                if self.record.get("researchPolicy") == 1
                else None,
                replacements_only=start.get("promptVersion") == 6
                and start.get("explorationType") == "independent",
            )
            check(receipt["response"] == proposal)
            check(bool(proposal.get("duplicate")) == (verdict == "duplicate"))
            hypothesis = proposal["hypothesis"]
        if verdict == "ok":
            child = scope.apply(files, self.cfg, proposal["changes"])
            if (
                "dispatchedAfter" in start
                and worker.signature(child, self.cfg) in self.seen
            ):
                verdict = "duplicate"
        if verdict == "ok":
            sources = history.changed(child, self.cfg)
            self.seen.append(worker.signature(child, self.cfg))
            code = worker.pack(scope.preview(child, self.cfg))
            if gh_study.alns(self.native_study) or gh_study.distance(self.native_study):
                result = self.native_study.replay(
                    child, self.cfg, measured, baseline=self.record["baseline"]
                )
            elif self.native_study is gh_b:
                result = gh_b.replay(child, self.cfg, measured)
            elif "study" in self.record:
                result = batch.replay(
                    batch.cases(self.files, self.cfg),
                    measured,
                    baseline=self.record["baseline"],
                    cascade=True,
                )
            elif not self.replay:
                result = measured
            elif self.saved_output:
                check(isinstance(measured, dict))
                if self.saved_output in measured.get("artifacts", {}):
                    result = task.review_output(
                        self.files, self.cfg, measured, self.saved_output
                    )
                else:
                    # A failure without a retained layout has no score to replay.
                    check(
                        measured.get("valid") is False and measured.get("score") is None
                    )
                    self.unavailable_outputs.append(label)
                    result = measured
            elif timed.matches(self.files, self.cfg):
                result = timed.replay(self.files, measured)
            else:
                result = task.measure(self.files, self.cfg, child)
            if self.replay:
                result = task.enforce_search_guards(
                    result, self.cfg, self.guard_baseline
                )
            check(isinstance(result, dict))
            if result["valid"]:
                self.valid += 1
                verdict = {1: "promoted", 0: "tie", -1: "rejected"}[
                    compare(result, self.score, self.direction)
                ]
                if verdict == "promoted":
                    self.best = label
                    self.score = result["score"]
                    self.stale = 0
                else:
                    self.stale += 1
            else:
                verdict = "invalid_candidate"
        elif not proposal:
            check(
                verdict
                in BLOCKING_ERRORS | {"invalid_response", "duplicate", "timeout"}
                and receipt["response"] is None
                and receipt["response_text"] is None
            )
            if verdict in BLOCKING_ERRORS:
                self.block = verdict
        # Only new, bounded Qoder turns participate. Old journals keep their
        # recorded stopping policy. Count by actual commit order, not slot ID.
        if self.record["mode"] == "qoder" and receipt.get("transport"):
            if verdict in ("invalid_response", "timeout"):
                self.provider_failures += 1
                if self.provider_failures >= 4 and not self.block:
                    self.block = "cli_error"
            else:
                self.provider_failures = 0
        features = None
        if self.full and sources:
            start = start | gh_e_discovery.changes(previous["sources"], sources)
            if self.record.get("dispatchPolicy") == 1 and (
                evidence := gh_e_discovery.submission_evidence(
                    result, self.record["baseline"]
                )
            ):
                start["submissionEvidence"] = evidence
            if result["valid"]:
                features = gh_e_discovery.behavior(result)
                start["behavior"] = features
        if sources and self.record.get("qualityContext") == quality.AUTONOMOUS_POLICY:
            from . import constraint_feedback, search_signals

            observed = result
            if self.full and result["valid"]:
                observed = result | {
                    "searchObservation": gh_e_discovery.score_observation(result)
                }
            start["mechanismSignals"] = search_signals.describe(
                scope.preview(child, self.cfg),
                observed,
                coarse=self.record.get("exchangePolicy") == 1,
            )
            start["constraintFeedback"] = constraint_feedback.summarize(
                self.record, result
            )
        if "research" in proposal:
            start["research"] = directions.bind(
                start, proposal["research"], result, verdict
            )
        if self.replay:
            self.search.apply(int(label[1:]), code, result, features=features)
        best, elites = self.search.selection()
        check(
            best == self.best
            and elites[0] == self.best
            and sum(self.search.island_generations) == self.valid
        )
        key = self.version(label, sources, receipt, previous)
        guard_result = result.get("searchGuard") if result else None
        prompt_guard = guard_result
        screening = None
        if "study" in self.record and result:
            if gh_study.distance(self.native_study):
                screening, prompt_guard = gh_distance.feedback(result, guard_result)
            else:
                screening = batch.feedback(result)
        self.feedback.append(
            {
                "id": label,
                "verdict": verdict,
                "score": result and result["score"],
                "feedback": result["feedback"][:240] if result else "",
                **({"searchGuard": prompt_guard} if prompt_guard else {}),
                **({"screening": screening} if screening else {}),
            }
        )
        diagnostic = receipt.get("diagnostic") or {}
        explanation = messages_for(self.record["mode"])[verdict]
        if (
            self.record["mode"] == "qoder"
            and receipt.get("transport")
            and verdict in ("invalid_response", "cli_error")
        ):
            explanation = {
                "permission": "提案尝试修改授权范围外的代码，已阻断",
                "schema": "提案缺少必要字段或格式不符",
                "json": "提案未返回完整的 JSON 对象",
                "code": "候选源码未通过静态校验",
                "turn_limit": "Qoder 内部轮次已耗尽，未收到最终提案",
                "transient_service": "Qoder 服务暂时不可用，未收到最终提案",
            }.get(diagnostic.get("reason"), explanation)
        return start | {
            "phase": "finished",
            "verdict": verdict,
            "reason": (
                result["feedback"]
                if guard_result
                or ("study" in self.record and result and not result["valid"])
                else explanation
            ),
            "hypothesis": hypothesis,
            "evaluation": result,
            "best": best,
            "hasVersion": bool(sources),
            "detailHash": key,
            "elites": elites,
        }

    async def run(self, admit, finish, *, _lane=None):
        if self.native:
            check_environment(self.native_study)
        # Recreate and verify once before admitting any paid proposal. The
        # sandbox only receives a read-only view of this experiment's packages.
        activation = (
            environment.activate(self.files, self.cfg["environment"])
            if "environment" in self.cfg
            else nullcontext()
        )
        try:
            with activation as site:
                self.site = site
                await self._run(admit, finish, _lane)
        finally:
            if self.continuous:
                self.search.close()

    async def _run(self, admit, finish, lane):
        record = self.record
        initial = self.version("P00", history.changed(self.files, self.cfg), None)
        record.update(initial=initial, reason="正在提案")
        history.store(self.folder, record)
        clock = monotonic()
        ending = self.reason(0, 0)
        if not ending:
            with controller(
                self.files,
                self.cfg,
                self.search,
                self.provider,
                native=self.native,
            ) as (
                engine,
                folder,
                reserved,
            ):
                if self.asynchronous:
                    ending = await continuous_control.run(
                        self, engine, folder, reserved, clock, admit, lane
                    )
                else:
                    for i in range(1, record["limit"] + 1):
                        if lane is not None:
                            await lane.reserve()
                        previous, files, start, prompt = self.request(i)
                        self.elapsed = monotonic() - clock
                        ending = self.reason(i - 1, self.elapsed)
                        deadline = (
                            clock + record["strategy"]["seconds"]
                            if self.native
                            else None
                        )
                        if not ending and deadline is not None:
                            remaining = deadline - monotonic()
                            if remaining <= worker.NATIVE_RESERVE + 1:
                                while (
                                    monotonic() < deadline
                                    and not (self.folder / "stop.request").exists()
                                ):
                                    await asyncio.sleep(
                                        min(0.1, max(0, deadline - monotonic()))
                                    )
                                self.elapsed = monotonic() - clock
                                ending = "time"
                        if ending or not admit(start):
                            ending = ending or "manual"
                            break
                        record["events"].append(start)
                        history.store(self.folder, record)
                        path = folder / start["id"]
                        self.publish_grant(
                            i,
                            None,
                            path,
                            start,
                            previous,
                            prompt,
                            reserved,
                            deadline,
                            lane,
                        )
                        with self.preserve_interruption(
                            engine,
                            path,
                            start,
                            previous,
                            prompt,
                            clock,
                            pipelined=lane is not None,
                        ):
                            watcher = (
                                asyncio.create_task(
                                    lane.release_on_receipt(path / "receipt.json")
                                )
                                if lane is not None
                                else None
                            )
                            try:
                                await asyncio.wait_for(
                                    engine.run_evolution(
                                        start_iteration=i, max_iterations=1
                                    ),
                                    timeout=max(0, deadline - monotonic())
                                    if deadline is not None
                                    else environment.turn_seconds(self.cfg)
                                    if environment.long_task(self.cfg)
                                    else 150,
                                )
                            except TimeoutError:
                                if deadline is None or monotonic() < deadline:
                                    raise
                            finally:
                                if watcher is not None:
                                    watcher.cancel()
                                    await asyncio.gather(
                                        watcher, return_exceptions=True
                                    )
                            if lane is not None and (path / "receipt.json").is_file():
                                lane.consume_receipt(path / "receipt.json")
                            if (path / "unsent.json").exists():
                                record["events"].pop()
                                self.elapsed = monotonic() - clock
                                ending = "manual"
                                break
                            if (path / "nativeUnavailable.json").is_file():
                                raise gh_native.RunnerUnavailable(
                                    "GH1000 专用隔离运行环境已中断"
                                )
                            if (
                                deadline is not None
                                and (path / "nativeCutoff.json").is_file()
                            ):
                                while (
                                    monotonic() < deadline
                                    and not (self.folder / "stop.request").exists()
                                ):
                                    await asyncio.sleep(
                                        min(0.1, max(0, deadline - monotonic()))
                                    )
                                if monotonic() < deadline:
                                    record["events"].pop()
                                    ending = "manual"
                                    break
                            if deadline is not None and monotonic() >= deadline:
                                if (
                                    gh_study.alns(self.native_study)
                                    or gh_study.distance(self.native_study)
                                ) and not (path / "started.json").is_file():
                                    # No provider request was admitted by the per-turn clock.
                                    record["events"].pop()
                                    self.elapsed = max(
                                        record["strategy"]["seconds"],
                                        monotonic() - clock,
                                    )
                                    history.store(self.folder, record)
                                    ending = "time"
                                    break
                                # OpenEvolve may have added a candidate just before its turn
                                # returned. Keep the last fully journaled selection.
                                engine.stop()
                                receipt = (
                                    history.raw(path, "receipt.json")
                                    if (path / "receipt.json").is_file()
                                    else None
                                )
                                event = self.deadline_event(
                                    start, previous, prompt, receipt, record["elites"]
                                )
                                self.elapsed = max(
                                    record["strategy"]["seconds"], monotonic() - clock
                                )
                                record["events"][-1] = event | {"elapsed": self.elapsed}
                                history.store(self.folder, record)
                                ending = "time"
                                break
                            if (path / "cancelled.json").exists():
                                check((self.folder / "stop.request").exists())
                                receipt = (
                                    history.raw(path, "receipt.json")
                                    if (path / "receipt.json").exists()
                                    else None
                                )
                                event = self.deadline_event(
                                    start,
                                    previous,
                                    prompt,
                                    receipt,
                                    record["elites"],
                                    cancelled=True,
                                )
                                self.elapsed = monotonic() - clock
                                record["events"][-1] = event | {"elapsed": self.elapsed}
                                history.store(self.folder, record)
                                ending = "manual"
                                break
                            receipt = history.raw(path, "receipt.json")
                            measured = (
                                history.raw(path, "evaluation.json")
                                if receipt["status"] == "ok"
                                else None
                            )
                            event = self.process(
                                start, previous, files, prompt, receipt, measured
                            )
                            self.elapsed = monotonic() - clock
                            record["events"][-1] = event | {"elapsed": self.elapsed}
                            record.update(best=self.best, elites=event["elites"])
                            history.store(self.folder, record)
                            ending = self.reason(i, self.elapsed)
                            if ending:
                                break
        requested = finish()
        if requested:
            record["stopRequestedAt"] = requested
            if not (ending == "time" and self.deadline_reached()):
                ending = self.block or "manual"
        record.update(stopReason=ending, elapsed=self.elapsed, decisionAt=now())
        if lane is not None:
            lane.drain()
            await lane.wait_drained(own_block=self.block)
        root = (
            self.resource_root
            if search_status(ending) == "completed"
            and self.best != "P00"
            and self.cfg["test"]
            else None
        )
        with concurrency.slot(root, "solves"):
            self.decide(ending)

    def deadline_reached(self):
        events = self.record["events"]
        return bool(
            events
            and (
                any(e.get("verdict") == "deadline" for e in events)
                if self.asynchronous
                else events[-1]["verdict"] == "deadline"
            )
        )

    def decide(self, ending):
        record = self.record
        status = search_status(ending)
        report = None
        selected = "P00"
        reason = STOP_MESSAGES.get(ending) or messages_for(record["mode"])[ending]
        if (
            status == "completed"
            and (self.native or self.valid >= 2)
            and self.best != "P00"
            and self.cfg["test"]
        ):
            if self.replay:
                check(
                    record["frozen"] == self.best
                    and record["decisionAt"]
                    <= record["frozenAt"]
                    <= record["completedAt"]
                )
            else:
                record.update(
                    frozen=self.best,
                    frozenAt=now(),
                    reason="已冻结开发最佳，正在独立复评",
                )
                history.store(self.folder, record)
            winner = history.select(self.folder, record, self.best)
            if self.native:
                if self.replay:
                    check(record["testReport"] is not None)
                report = self.native_study.assess(
                    self.files,
                    self.cfg,
                    self.files | winner["sources"],
                    saved=record["testReport"] if self.replay else None,
                )
            elif "study" in record:
                if self.replay:
                    check(record["testReport"] is not None)
                report = batch.assess(
                    self.files,
                    self.cfg,
                    self.files | winner["sources"],
                    saved=record["testReport"] if self.replay else None,
                )
            else:
                report = task.assess(
                    self.files, self.cfg, self.files | winner["sources"], site=self.site
                )
            if report["passed"]:
                selected = self.best
            reason += "。" + report["reason"]
        else:
            check("frozen" not in record and "frozenAt" not in record)
            reason += "。" + (
                "独立测试未启封" if self.cfg["test"] else "未提供独立测试集"
            )
        decision = {
            "status": status,
            "reason": reason,
            "testReport": report,
            "selected": selected,
            "best": self.best,
            "elites": (
                max(
                    record["events"],
                    key=lambda row: row.get("commitOrder", int(row["id"][1:])),
                )["elites"]
                if self.deadline_reached()
                else self.search.selection()[1]
            ),
            "stopReason": ending,
        }
        if self.replay:
            check(all(digest(record[k]) == digest(v) for k, v in decision.items()))
        else:
            record.update(**decision, completedAt=now())
            history.store(self.folder, record)

    def verify(self):
        try:
            self._verify()
        finally:
            if self.continuous:
                self.search.close()

    def _verify(self):
        record = self.record
        check(record["mode"] in ("offline", "codex", "qoder"))
        if record["mode"] == "qoder":
            check(routing.provider_of(record["modelPolicy"]) == "qoder")
        check(record["createdAt"] <= record["decisionAt"] <= record["completedAt"])
        check(
            record.get("confirmedLimit")
            == (record["limit"] if record["limit"] > 4 else None)
        )
        check(
            self.version("P00", history.changed(self.files, self.cfg), None)
            == record["initial"]
        )
        requested = record.get("stopRequestedAt")
        if requested:
            check(record["createdAt"] <= requested <= record["decisionAt"])
        if self.asynchronous:
            continuous_control.replay(self, requested)
        else:
            for i, event in enumerate(record["events"], 1):
                check(
                    not self.reason(i - 1, self.elapsed)
                    and record["createdAt"]
                    <= event["at"]
                    <= (requested or record["decisionAt"])
                )
                if self.continuous:
                    # With one worker 0.4.1 primes one job per island (two for
                    # a single island), then one replacement per consumed future.
                    window = max(2, len(self.search.islands))
                    first = 1 if i == 1 else i + window - 1
                    for slot in range(first, min(i + window, record["limit"] + 1)):
                        self.search.sample_from_island(
                            self.search.island_for(slot),
                            quality.POLICY["referenceLimit"],
                        )
                previous, files, start, prompt = self.request(i)
                start["at"] = event["at"]
                receipt = history.select(self.folder, record, start["id"])["receipt"]
                if event["verdict"] == "cancelled":
                    check(
                        requested
                        and i == len(record["events"])
                        and record["stopReason"] == "manual"
                    )
                    rebuilt = self.deadline_event(
                        start,
                        previous,
                        prompt,
                        receipt,
                        self.search.selection()[1],
                        cancelled=True,
                    )
                elif event["verdict"] == "deadline":
                    check(
                        (self.native or self.continuous)
                        and record["strategy"]["seconds"] > 0
                        and i == len(record["events"])
                        and event["elapsed"] >= record["strategy"]["seconds"]
                        and record["stopReason"] == "time"
                    )
                    rebuilt = self.deadline_event(
                        start, previous, prompt, receipt, self.search.selection()[1]
                    )
                else:
                    rebuilt = self.process(
                        start, previous, files, prompt, receipt, event.get("evaluation")
                    )
                check_elapsed(event["elapsed"], self.elapsed)
                self.elapsed = event["elapsed"]
                check(digest(rebuilt | {"elapsed": self.elapsed}) == digest(event))
        check_elapsed(record["elapsed"], self.elapsed)
        ending = self.block or (
            "time"
            if self.deadline_reached()
            else "manual"
            if requested
            else self.reason(len(record["events"]), record["elapsed"])
        )
        check(ending)
        self.decide(ending)


def verify(folder, *, saved_outputs=False):
    record = history.load(folder)
    files = history.snapshot(folder, record)
    key = None
    if saved_outputs:
        profile = environment.sampling_profile(files, record["config"])
        check(profile and profile.unordered_rows and not record["config"]["test"])
        key = profile.unordered_rows
    plan = prepare(
        files,
        record["config"],
        record["strategy"],
        record["limit"],
        replay_record=record,
        check_mode=record.get("checkMode"),
        saved_output=key,
    )
    check(plan.get("study") == record.get("study"))
    check(
        digest(record.get("preflight", {}).get("feasibility"))
        == digest(plan.get("validation"))
    )
    check(
        all(digest(v) == digest(record[k]) for k, v in plan.items() if k != "preview")
    )
    trial = Trial(folder, files, record, None)
    trial.saved_output = key
    trial.verify()
    if saved_outputs:
        return {
            "verified": True,
            "scope": "savedOutputs",
            "missingInvalidOutputs": trial.unavailable_outputs,
        }
    return {"verified": True}
