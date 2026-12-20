"""Inline project consent is specific to one measured request."""

import subprocess

import pytest
from test_project_search import TASK, app, configured  # noqa: F401

from algo_rsi.agent import settings
from algo_rsi.custom.strategy import PRESETS
from algo_rsi.server import Problem


def test_bound_inline_consent():
    subprocess.run(
        ["node", "--input-type=module"],
        check=True,
        input=r"""
    import assert from 'node:assert/strict'
    import {prepared} from './web/preflight.js'
    import {authorized,grant,bindLaunch,setLaunchActivity} from './web/workbench.js'
    for (const limit of [2,4,5,40,60]) {
      const p={config:{entry:'m:solve',targets:['m#module']},limit,strategy:{seconds:90},
        provider:limit===5?'qoder':'codex',baseline:{valid:true,score:2},ticket:'t',token:'k',
        promptPreview:'<request>',preview:{'m#module':'<editable>'},proposalContext:{x:'<read>'},
        selftestGate:{blocked:false,status:'passed'}}
      const html=prepared(p,false)
      assert.doesNotMatch(html,/查看发送范围|&lt;editable&gt;|&lt;read&gt;/)
      const reused=prepared({...p,config:{...p.config,test:'test.json'},holdoutReuse:{scope:'project',count:6}},false)
      assert.doesNotMatch(reused,/本机可见历史中|反复依据复评结果/)
      assert.doesNotMatch(html,/首轮发送预览|&lt;request&gt;|<dialog|confirm-limit|<request>|<editable>|<read>|\schecked[ >]/)
      assert.doesNotMatch(html,/修改实验定义|id="consent"|越高越好|越低越好/)
      assert.equal(html.match(/data-act="start"/g).length,1)
      assert.match(html,/data-act="start">开始进化/)
      const pending=prepared({...p,preflight:{durationMs:30,feasibility:{version:1,status:'review'}}},false)
      assert.doesNotMatch(pending,/预检通过/)
      assert.match(pending,/可行性未验证/)
      const button={disabled:false}
      const click={type:'click',isTrusted:true,target:button}
      global.document={querySelector:()=>button}
      bindLaunch(p)
      for (const job of [{active:'busy'}, {otherActive:true}]) {
        setLaunchActivity(p,job)
        assert.equal(button.disabled,true)
        assert.equal(authorized(p,click),false)
        setLaunchActivity({...p},{active:null,otherActive:false})
        assert.equal(button.disabled,true)
        setLaunchActivity(p,{active:null,otherActive:false})
        assert.equal(authorized(p,click),true)
      }
      assert.equal(authorized(p),false)
      assert.equal(authorized(p,{...click,isTrusted:false}),false)
      assert.equal(authorized(p,{...click,target:{}}),false)
      assert.deepEqual(grant(p,click),{ticket:'t',confirm:'k',consent:true,confirmProvider:p.provider,
        ...(limit>4?{confirmLimit:limit}:{})})
      assert.throws(()=>grant(p,click))
      for(const patch of [{limit:9},{provider:'other'},{promptPreview:'other'},{strategy:{seconds:10}},
          {token:'new'},{selftestGate:{blocked:true}},{preview:{x:'changed'}}]){
        const q={...p}
        button.disabled=false;bindLaunch(q);assert.equal(authorized(q,click),true)
        setLaunchActivity(q,{otherActive:true})
        Object.assign(q,patch)
        setLaunchActivity(q,{active:null,otherActive:false})
        assert.equal(button.disabled,true)
        assert.throws(()=>grant(q,click))
      }
      for(const patch of [{promptPreview:' '},{ticket:null},{preview:{}},{baseline:{valid:false}},
          {selftestGate:{blocked:true,status:'failed'}},{developmentChecks:{P00:{passed:false}}},
          {preflight:{feasibility:{status:'failed'}}}]){
        assert.match(prepared({...p,...patch},false),/data-act="start" disabled/)
      }
      assert.match(prepared(p,true),/data-act="start" disabled/)
    }
    """,
        text=True,
        timeout=10,
    )


def test_provider_and_preview_must_match_inline_plan(app, monkeypatch):  # noqa: F811
    meta = app.write("/api/projects/inspect", {"files": TASK.copy()})
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "config": configured(meta),
            "strategy": PRESETS["quick"]
            | {"qualitySearch": True, "searchMode": "adaptive"},
            "limit": 5,
            "inlineConsent": True,
        },
    )
    req = {
        "ticket": plan["ticket"],
        "confirm": plan["token"],
        "consent": True,
        "confirmLimit": 5,
    }
    with pytest.raises(Problem, match="供应商"):
        app.write("/api/projects/start", req)
    req["confirmProvider"] = "codex"
    for changes in [
        {"consent": False},
        {"confirmLimit": 6},
        {"confirmLimit": 5.0},
        {"ticket": "old"},
    ]:
        with pytest.raises(Problem):
            app.write("/api/projects/start", req | changes)
    with pytest.raises(Problem):
        app.write("/api/projects/start", req | {"confirmProvider": "qoder"})
    with monkeypatch.context() as m:
        m.setattr(settings, "configured_provider", lambda: "qoder")
        with pytest.raises(Problem, match="供应商"):
            app.write("/api/projects/start", req)
    app.projects.pending[2]["promptPreview"] = ""
    with pytest.raises(Problem, match="预览"):
        app.write("/api/projects/start", req)
    assert not app.projects.active


def test_imported_classic_budget_has_actual_inline_preview(app, tmp_path):  # noqa: F811
    from algo_rsi.projects import search

    meta = app.write("/api/projects/inspect", {"files": TASK.copy()})
    plan = app.write(
        "/api/projects/plan",
        {
            "snapshot": meta["snapshot"],
            "trusted": True,
            "inlineConsent": True,
            "config": configured(meta),
            "strategy": PRESETS["quick"] | {"qualitySearch": False},
            "limit": 2,
        },
    )
    run = app.write(
        "/api/projects/start",
        {
            "ticket": plan["ticket"],
            "confirm": plan["token"],
            "consent": True,
            "confirmProvider": "codex",
        },
    )
    app.projects.worker.join(timeout=18)
    assert plan["promptPreview"] == (tmp_path / "P01.stdin").read_text()
    assert search.verify(app.projects.folder(run["id"])) == {"verified": True}
