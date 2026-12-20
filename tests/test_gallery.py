"""Check that the gallery highlights bundled evidence without hiding user runs."""

import subprocess
from pathlib import Path

import pytest

from algo_rsi.server import Problem, Workspace


def test_showcase_and_existing_links():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {header,historyList} from './web/workbench.js'
        import {examples,replayFor,sourcesList} from './web/project-views.js'
        const bar={querySelector:()=>({}),querySelectorAll:()=>[]}
        globalThis.document={querySelector:key=>key==='#bar'?bar:null}
        globalThis.location={pathname:'/examples'}
        header('history','历史回放')
        assert.equal(document.title,'Algo RSI · 历史回放')
        const source=(id,title)=>({id,title,demo:true,description:'sample'})
        const vrp=source('vrptw','VRPTW 配送路线')
        const gh400=source('gh400','PyVRP · GH400 R1_4_1')
        const forecast=source('forecast','SKU 需求预测')
        const row=(id,title,mode='codex',bundled=true)=>({id,title,mode,bundled,status:'completed'})
        const featured=row('32a8ed3cee64408787c85da44c5f2b09','真实 VRPTW')
        const old=row('9b3ff75ca0696cec62c8272047fe077c',vrp.title,'offline')
        const timed=row('63f752bca03c453db3e0aac6a1aa9a8a',gh400.title)
        const replay=row('fca3cf64a98b9ab99ad21557280a197b',forecast.title,'offline')
        const personal=row('personal',vrp.title,'offline',false)
        const sources=[gh400,forecast,vrp]
        const records=[personal,old,timed,replay,{...featured,attempts:10,scores:[158,140,170,144]}]
        const index={sources,records}
        assert.match(replayFor(index,vrp).url,new RegExp(featured.id))
        assert.equal(replayFor({records:[personal]},vrp),null)
        const circle=source('circle','圆形装填')
        const saved={...row('874af9a4775b4f4589d805552bf53d9b','仅 NumPy','codex',false),featuredRank:1}
        const local={demo:false,title:'本地',id:'local-1'}
        sources.push(circle,local)
        records.push(saved)
        assert.equal(replayFor(index,circle).entry.id,saved.id)
        assert.equal(replayFor({records:[{...saved,bundled:true,showcase:true}]},circle).entry.id,saved.id)
        assert.equal(replayFor({records:[old]},vrp),null)
        assert.equal(replayFor({records:[{...replay,id:'other'}]},forecast),null)
        assert.match(sourcesList(sources),/本地/)
        assert.doesNotMatch(sourcesList(sources),/示例|圆形|GH400/)
        const page=examples(index)
        assert.match(page,/真实 Codex · 10 轮 · 开发集 158 → 140 · 独立测试集 170 → 144/)
        assert.match(page,/预设提案/)
        assert.match(page,/仅 NumPy/)
        assert.ok(page.includes('/projects?source=vrptw'))
        assert.ok(page.includes('/projects?run='+saved.id))
        assert.equal(page.match(/查看实验/g).length,4)
        assert.doesNotMatch(page,/查看离线回放|查看真实回放|旧版示例|本地/)
        const registered={projects:[{id:'vrptw',title:'旧车辆路径'}],records:['demo','personal'],
          history:{demo:{runId:'ee2b14c40e544a08878181a7700909fb'},personal:{runId:'user-replay',scenario:'vrptw',mode:'codex'}}}
        const uploads={records:[],projectRecords:records}
        const visible=historyList(uploads,registered,{})
        assert.ok(visible.indexOf(featured.id)<visible.indexOf('/projects?run=personal'))
        assert.ok(visible.includes('/projects?run=personal'))
        assert.ok(visible.includes('/examples?record=personal'))
        assert.doesNotMatch(visible,/旧版示例|record=demo/)
        assert.doesNotMatch(visible,new RegExp(old.id))
        registered.history.demo={runId:'user-replay',scenario:'vrptw',mode:'codex'}
        const external=historyList(uploads,registered,{})
        assert.match(external,/examples\?record=demo/)
        assert.doesNotMatch(external,/data-manage="legacy:demo"/)
        const catalog={'example:circle':{title:'新名字<1>'},['project:'+saved.id]:{removed:true}}
        const renamed=examples({...index,catalog})
        assert.match(renamed,/新名字&lt;1&gt;/)
        assert.doesNotMatch(renamed,new RegExp(saved.id))
        assert.doesNotMatch(historyList({...uploads,catalog},registered,{}),new RegExp('run='+saved.id))
        catalog['example:circle'].removed=true
        assert.doesNotMatch(examples({...index,catalog}),/source=circle/)
        assert.match(examples({...index,catalog}),/data-restore="example:circle"/)
        assert.match(examples({...index,catalog}),/data-purge="example:circle"[^>]*>彻底删除/)
        assert.ok(historyList({...uploads,catalog},registered,{}).includes('data-purge="project:'+saved.id+'"'))
        catalog['example:circle'].purged=true
        catalog['project:'+saved.id].purged=true
        assert.doesNotMatch(examples({...index,catalog}),/source=circle|新名字|已删除/)
        assert.doesNotMatch(historyList({...uploads,catalog},registered,{}),new RegExp(saved.id+'|已删除'))
        """,
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        check=True,
        timeout=10,
    )


def test_catalog_is_local_reversible_and_cannot_delete_active(tmp_path):
    root = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    app = Workspace(root, data, None)
    run = "874af9a4775b4f4589d805552bf53d9b"
    key = "project:" + run

    def change(item, action, **kwargs):
        return app.write("/api/catalog", dict(key=item, action=action, **kwargs))

    original = app.read("/api/projects/run", {"id": [run]})
    change(key, "rename", title=" 新记录 ")
    change("example:circle", "rename", title="我的示例")
    change("example:circle", "delete")
    app.projects.active = run
    with pytest.raises(Problem, match="运行中"):
        change(key, "delete")
    app.projects.active = None
    change(key, "delete")
    app = Workspace(root, data, None)
    state = app.read("/api/projects/state", {})
    assert state["catalog"][key] == {"removed": True, "title": "新记录"}
    assert state["catalog"]["example:circle"] == {"removed": True, "title": "我的示例"}
    assert app.read("/api/custom/state", {})["catalog"] == state["catalog"]
    assert app.read("/api/projects/run", {"id": [run]}) == original | {
        "displayTitle": "新记录"
    }
    change(key, "restore")
    change("example:circle", "restore")
    assert app.read("/api/projects/state", {})["catalog"][key] == {"title": "新记录"}
    for bad in (
        "example:local-1",
        "example:../circle",
        "legacy:demo",
        "unknown",
        "project:bad",
    ):
        with pytest.raises(Problem):
            change(bad, "delete")
    for bad in ("  ", "x" * 121, "a\nb", 2):
        with pytest.raises(Problem):
            change(key, "rename", title=bad)


def test_purge_only_removes_trashed_entries_from_local_lists(tmp_path):
    root = Path(__file__).resolve().parents[1]
    data = tmp_path / "data"
    app = Workspace(root, data, None)
    run = "874af9a4775b4f4589d805552bf53d9b"
    record = app.read("/api/projects/run", {"id": [run]})
    for key in ("project:" + run, "example:circle"):
        purge = {"key": key, "action": "purge"}
        with pytest.raises(Problem, match="已删除"):
            app.write("/api/catalog", purge)
        app.write("/api/catalog", {"key": key, "action": "rename", "title": "临时名称"})
        app.write("/api/catalog", {"key": key, "action": "delete"})
        if key.startswith("project:"):
            app.projects.active = run
            with pytest.raises(Problem, match="运行中"):
                app.write("/api/catalog", purge)
            app.projects.active = None
        assert app.write("/api/catalog", purge) == {"ok": True}
        for action in ("restore", "delete", "purge"):
            with pytest.raises(Problem, match="彻底删除"):
                app.write("/api/catalog", {"key": key, "action": action})
    app.close()
    app = Workspace(root, data, None)
    try:
        for path in ("/api/projects/state", "/api/custom/state"):
            catalog = app.read(path, {})["catalog"]
            for key in ("project:" + run, "example:circle"):
                assert catalog[key] == {"removed": True, "purged": True}
        assert app.read("/api/projects/run", {"id": [run]}) == record
    finally:
        app.close()
