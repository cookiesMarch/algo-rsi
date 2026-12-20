"""The browser's shared view model takes its objectives from the saved plan."""

import json
import subprocess


def test_schedule_metrics_and_unscored_attempt():
    state = {
        "experiment": {
            "plan": {
                "metrics": [
                    {"key": "tardiness", "label": "加权拖期", "direction": "min"}
                ]
            },
            "project": {"sha": "base"},
        },
        "baseline": {"valid": True, "tardiness": 60},
        "events": [
            {"phase": "started", "id": "P01", "parent": "base"},
            {
                "phase": "finished",
                "id": "P01",
                "parent": "base",
                "best": "base",
                "verdict": "invalid_response",
            },
            {
                "phase": "finished",
                "id": "P02",
                "parent": "base",
                "best": "child",
                "trial": {
                    "sha": "child",
                    "evaluation": {"valid": True, "tardiness": 0},
                },
            },
        ],
    }
    script = """
    import { candidates, series } from "./web/protocol.js"
    const record = JSON.parse(process.argv[1])
    console.log(JSON.stringify(series(candidates(record),record.experiment.plan.metrics[0])))
    """
    rows = json.loads(
        subprocess.check_output(
            ["node", "--input-type=module", "-e", script, json.dumps(state)], text=True
        )
    )
    assert rows == [
        {"id": "P00", "value": 60, "best": 60},
        {"id": "P01", "value": None, "best": 60},
        {"id": "P02", "value": 0, "best": 0},
    ]


def test_declined_or_replayed_runs_cannot_offer_review():
    script = """
    import { reviewable } from "./web/views.js"
    import { status } from "./web/protocol.js"
    const record = {experiment:{mode:'fixture'}, status:'eligible', decision:{eligible:true}}
    const observations = [status(record), reviewable({record})]
    record.experiment.mode = 'codex'
    observations.push(reviewable({record}))
    record.readOnly = true
    observations.push(reviewable({record}))
    record.readOnly = false
    record.decision.eligible = false
    observations.push(reviewable({record}))
    console.log(JSON.stringify(observations))
    """
    assert json.loads(
        subprocess.check_output(
            ["node", "--input-type=module", "-e", script], text=True
        )
    ) == ["工程验证通过", False, True, False, False]


def test_baseline_loading_requires_a_live_writer(tmp_path):
    from algo_rsi.experiment import snapshot
    from algo_rsi.experiment.records import lock
    from vrptw.adapter import GOAL, plan

    definition = {"project": {"sha": "base"}, "plan": plan(GOAL), "limit": 3}
    (tmp_path / "experiment.json").write_text(json.dumps(definition))
    (tmp_path / "events.jsonl").touch()
    (tmp_path / "writer").touch()
    with lock(tmp_path / "writer"):
        preparing = snapshot(tmp_path)
    interrupted = snapshot(tmp_path)
    (tmp_path / "decision.json").write_text(
        '{"status":"blocked","reason":"execution_failed"}'
    )
    blocked = snapshot(tmp_path)
    script = """
    import { context } from "./web/protocol.js"
    import { workspace } from "./web/views.js"
    import { conversation } from "./web/agent.js"
    import { deliveryScenario } from "./web/vrptw.js"
    const pages = JSON.parse(process.argv[1]).map(record => {
      const ctx = context({record, scenario:deliveryScenario, tab:'Overview', chats:[]})
      return workspace(ctx) + conversation(ctx)
    })
    console.log(JSON.stringify(pages))
    """
    loading, lost, failed = json.loads(
        subprocess.check_output(
            [
                "node",
                "--input-type=module",
                "-e",
                script,
                json.dumps([preparing, interrupted, blocked], ensure_ascii=False),
            ],
            text=True,
        )
    )
    assert "正在准备基线" in loading
    for page, label in ((lost, "运行中断"), (failed, "执行受阻")):
        assert label in page and "无基线" in page
        assert "正在准备基线" not in page
        assert "开发最佳" not in page


def test_baseline_drift_suppresses_both_review_actions_but_keeps_verify():
    script = """
    import { context } from "./web/protocol.js"
    import { workspace } from "./web/views.js"
    import { conversation } from "./web/agent.js"
    const record = {
      experiment:{mode:'codex',project:{sha:'base'},plan:{metrics:[], probes:[]}},
      status:'eligible', decision:{eligible:true,reason:'passed'}, events:[],
      baseline:{valid:true}, best:'base', reviewBlocked:'基线已变化'
    }
    const ctx = context({record, tab:'Delivery', chats:[]})
    console.log(workspace(ctx) + conversation(ctx))
    """
    page = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    assert "基线已变化" in page and "离线复算" in page
    assert "可提交评审" not in page and 'data-act="review"' not in page


def test_record_selects_its_own_view_and_goal_not_the_current_form():
    script = """
    import { context } from "./web/protocol.js"
    import { workspace } from "./web/views.js"
    const job = {duration:2, weight:3}
    const score = order => ({valid:true,weightedCompletion:18,calls:2,cases:[
      {id:"dev-01",valid:true,instance:{jobs:[{...job,id:1},{...job,id:2}]},order,weightedCompletion:18}
    ]})
    const plan = {scenario:"scheduling",goal:"排程",budget:{jobs:2,development:1},constraints:[],probes:[],valid:true,
      metrics:[{key:"weightedCompletion",label:"加权完工时间",direction:"min"}]}
    const record = {experiment:{plan,description:"A < B",mode:"fixture",project:{sha:"base"}},
      baseline:score([1,2]), best:"base", attempts:1, status:"rejected",
      events:[{id:"P01",parent:"base",incumbent:"base",best:"base",verdict:"tie",feedback:[],
        trial:{sha:"child",evaluation:score([2,1])},feedbackOut:{reason:"tie"}}],
      decision:{reason:"cost_regression"}}
    const ctx = context({record,scenario:{title:"配送"}})
    console.log(["Overview","Evaluation","Delivery"].map(tab=>workspace({...ctx,tab})).join(""))
    """
    page = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    assert "加权完工时间" in page and "配送" not in page
    assert "1 → 2" in page and "2 → 1" in page
    assert "A &lt; B" in page and "留出实例加权完工时间增加" in page


def test_setup_shows_bound_evaluator_and_escapes_description():
    script = """
    import { setup } from "./web/agent.js"
    const spec = {id:"scheduling",title:"单机排程", evaluator:"scheduling.adapter.evaluate"}
    const index = {projects:[spec,{id:"other",title:"另一项目"}]}
    console.log(setup({index,spec,description:"</textarea><script>",mode:"fixture",limit:2}))
    """
    page = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    assert 'value="scheduling" selected' in page and "另一项目" in page
    assert "scheduling.adapter.evaluate" in page
    assert "&lt;/textarea&gt;&lt;script&gt;" in page and "<script>" not in page


def test_registered_attempt_input_and_policy_specific_budget_copy():
    script = """
    import { attemptLimit, setup } from "./web/agent.js"
    import { context } from "./web/protocol.js"
    import { workspace } from "./web/views.js"
    const spec = {id:"scheduling", title:"排程", datasetFormats:[]}
    const index = {projects:[spec], limits:{attempts:50}}
    const state = {index,spec,mode:"codex",limit:"50",project:{},scenario:{fixtureLimit:3}}
    const limits = ["", "0", "1", "2.5", "1e1", "50", "51"].map(
      limit => attemptLimit({...state,limit})
    )
    const plan = {scenario:"scheduling",budget:{development:1},goal:"排程",
      valid:true,metrics:[],probes:[],constraints:[]}
    const experiment = {mode:"codex",limit:8,timeoutSeconds:90,requestedModel:"codex",
      project:{sha:"base"},plan}
    const evaluation = experiment => workspace(context({index,tab:"Evaluation",
      record:{experiment,events:[],status:"rejected"}}))
    console.log(JSON.stringify({limits, codex:setup(state),
      fixture:setup({...state,mode:"fixture",limit:3}),
      current:evaluation({...experiment,policy:"attempts"}), legacy:evaluation(experiment)}))
    """
    out = json.loads(
        subprocess.check_output(
            ["node", "--input-type=module", "-e", script], text=True
        )
    )
    assert out["limits"] == [None, None, 1, None, None, 50, None]
    assert 'type="number" min="1" max="50" step="1"' in out["codex"]
    assert '<option value="3" selected>' in out["fixture"]
    assert '<option value="4"' not in out["fixture"]
    assert "最多 8 次尝试" in out["current"]
    assert "两份有效补丁后停止" not in out["current"]
    assert "两份有效补丁后停止" in out["legacy"]


def test_upload_shows_registered_format_and_development_scope_only():
    script = """
    import { setup } from "./web/agent.js"
    import { context } from "./web/protocol.js"
    import { workspace } from "./web/views.js"
    const spec = {id:"scheduling", title:"排程",datasetFormats:["csv","json"]}
    const index = {projects:[spec]}
    const form = setup({index,spec,mode:"fixture",upload:{name:"<jobs>.csv"}})
    const plan = {scenario:"scheduling",budget:{totalJobs:4,development:2,holdout:12},
                  constraints:[],metrics:[],probes:[],valid:true,dataSource:"upload"}
    const experiment = {plan,project:{sha:"base"},datasetSha256:"a".repeat(64),
                        dataset:[{name:"A"},{name:"B"}]}
    const record = {experiment,events:[],status:"rejected"}
    const ctx = context({record,index,tab:"Evaluation"})
    console.log(form+workspace(ctx))
    """
    page = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    assert 'accept=".csv,.json"' in page and "&lt;jobs&gt;.csv" in page
    assert "开发 2 例" in page and "4 个作业" in page and "undefined" not in page
    assert "12 例独立合成" in page and "a" * 64 in page


def test_pending_candidate_keeps_last_measured_score_until_selected():
    script = """
    import { context } from "./web/protocol.js"
    import { plot } from "./web/views.js"
    const metric={key:"cost",label:"代价"}
    const record = {experiment:{project:{sha:"base"},plan:{metrics:[metric]}},
      baseline:{valid:true,cost:9},events:[
        {id:"P01",phase:"finished",trial:{sha:"one",evaluation:{valid:true,cost:6}}},
        {id:"P02",phase:"started",incumbent:"one"}
      ],status:"running"}
    const auto=context({record})
    const node={clientWidth:600,clientHeight:180}
    plot(auto,node)
    console.log(JSON.stringify([auto.row.id,context({record,pick:"P02"}).row.id,node.innerHTML.includes("待评")]))
    """
    result = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    assert json.loads(result) == ["P01", "P02", True]


def test_scenario_budget_route_question_and_large_metric():
    script = r"""
    import { scenarioFor } from "./web/scenarios.js"
    import { answer } from "./web/agent.js"
    import { plot } from "./web/views.js"
    const scenario = scenarioFor('vrptw')
    const metric = {key:'cost',label:'成本'}
    const row = {id:'P01',sha:'candidate',best:'candidate',score:{valid:true,cost:765000000}}
    const ctx = {scenario,row,parent:{id:'P00',score:{cost:765000001}},plan:{metrics:[metric]}}
    const reply = answer(ctx,'路线呢？')
    const node = {clientWidth:400,clientHeight:200}
    plot({row,rows:[row],metric},node)
    const axis = Number(node.innerHTML.match(/<text x="(\d+)"/)[1])
    console.log(JSON.stringify([scenario.fixtureLimit,reply.tab,reply.at,axis]))
    """
    result = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    limit, tab, anchor, margin = json.loads(result)
    assert (limit, tab, anchor) == (3, "Evaluation", "comparison")
    assert margin >= len("765,000,000") * 7


def test_dense_chart_keeps_all_attempts_selectable_and_shows_selected_label():
    script = """
    import {plot} from "./web/views.js"
    const metric = {key:'cost',label:'成本',direction:'min'}
    const rows = Array.from({length:51}, (_,i) => ({
      id:'P'+String(i).padStart(2,'0'), sha:String(i), best:String(i),
      score:{valid:true,cost:100-i}
    }))
    const node = {clientWidth:320,clientHeight:180}
    plot({row:rows[50],rows,metric},node)
    console.log(node.innerHTML)
    """
    chart = subprocess.check_output(
        ["node", "--input-type=module", "-e", script], text=True
    )
    assert chart.count("data-pick=") == 51
    assert 'aria-label="P50 成本 50" aria-pressed="true"' in chart
    assert ">P50</text>" in chart and ">P49</text>" not in chart
