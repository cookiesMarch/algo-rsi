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
        import {replayFor,sourcesList} from './web/project-views.js'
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
        const {readFileSync}=await import('node:fs')
        const page=readFileSync('web/projects.html','utf8')
        assert.doesNotMatch(page,/id="examples"|示例项目|example-row/)
        assert.match(page,/id="folder"/)
        const {featuredProjects}=await import('./web/gallery.js')
        assert.equal(featuredProjects(index),'')
        const featuredRun={...saved,canFeature:true,showcase:true}
        const examplesFor=(change={},meta={})=>featuredProjects({records:[{...featuredRun,...change}],
          catalog:{['project:'+saved.id]:meta}})
        assert.match(examplesFor(),new RegExp('/projects[?]reuse='+saved.id))
        assert.match(examplesFor(),new RegExp('/projects[?]run='+saved.id))
        assert.equal(examplesFor({}, {featured:false}),'')
        assert.match(examplesFor({showcase:false}),/基于此项目新建/)
        assert.doesNotMatch(examplesFor({showcase:false}),/公开精简回放/)
        assert.equal(examplesFor({showcase:false,featuredRank:null}),'')
        assert.match(examplesFor({showcase:false},{featured:true,title:'<local>'}),/&lt;local&gt;/)
        for(const status of ['running','stopped','blocked','failed'])
          assert.equal(examplesFor({status},{featured:true}),'')
        assert.equal(examplesFor({canFeature:false},{featured:true}),'')
        assert.equal(examplesFor({},{removed:true,featured:true}),'')
        const registered={projects:[{id:'vrptw',title:'旧车辆路径'}],records:['demo','personal'],
          history:{demo:{runId:'ee2b14c40e544a08878181a7700909fb'},personal:{runId:'user-replay',scenario:'vrptw',mode:'codex'}}}
        const uploads={records:[],projectRecords:records}
        const visible=historyList(uploads,registered,{})
        const sorted=historyList({records:[
          {id:'old-run',goal:'A',createdAt:'2025-01-01T12:12:00Z'},
          {id:'new-run',goal:'B',createdAt:'2026-01-01T11:11:00Z'}]},null,{})
        assert.ok(sorted.indexOf('new-run')<sorted.indexOf('old-run'))
        assert.doesNotMatch(visible+sorted,/<time|2025-01-01|2026-01-01/)
        const hidden=Object.fromEntries(sources.filter(s=>s.demo).map(s=>['example:'+s.id,{removed:true,purged:true}]))
        assert.equal(historyList({...uploads,catalog:hidden},registered,{}),visible)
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
        assert.doesNotMatch(historyList({...uploads,catalog},registered,{}),new RegExp('run='+saved.id))
        catalog['example:circle'].removed=true
        assert.doesNotMatch(historyList({...uploads,catalog},registered,{}),/example:circle|新名字/)
        assert.ok(historyList({...uploads,catalog},registered,{}).includes('data-purge="project:'+saved.id+'"'))
        catalog['example:circle'].purged=true
        catalog['project:'+saved.id].purged=true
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
