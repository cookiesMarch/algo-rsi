"""Check that the gallery highlights bundled evidence without hiding user runs."""

import subprocess
from pathlib import Path


def test_showcase_and_existing_links():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {historyList,exampleList} from './web/workbench.js'
        import {examples,replayFor,sourcesList} from './web/project-views.js'
        const source=(id,title)=>({id,title,demo:true,description:'sample'})
        const vrp=source('vrptw','VRPTW 配送路线')
        const gh400=source('gh400','PyVRP · GH400 R1_4_1')
        const forecast=source('forecast','SKU 需求预测')
        const row=(id,title,mode='codex',bundled=true)=>({id,title,mode,bundled,status:'completed'})
        const featured=row('32a8ed3cee64408787c85da44c5f2b09','真实 VRPTW')
        const old=row('9b3ff75ca0696cec62c8272047fe077c',vrp.title,'offline')
        const timed=row('63f752bca03c453db3e0aac6a1aa9a8a',gh400.title)
        const replay=row('sku',forecast.title,'offline')
        const personal=row('personal',vrp.title,'offline',false)
        const sources=[gh400,forecast,vrp]
        const records=[personal,old,timed,replay,{...featured,attempts:10,scores:[158,140,170,144]}]
        const index={sources,records}
        assert.match(replayFor(index,vrp).url,new RegExp(featured.id))
        assert.equal(replayFor({records:[personal]},vrp),null)
        assert.match(sourcesList(sources),/限时求解.*GH400/)
        const registered={projects:[{id:'vrptw',title:'旧车辆路径'}],records:['demo'],
          history:{demo:{runId:'user-replay',scenario:'vrptw',mode:'codex'}}}
        const global=exampleList(registered,sources,records)
        for(const page of [global,examples(index)]){
          assert.match(page,/真实 Codex · 10 轮 · 开发集 158 → 140 · 独立测试集 170 → 144/)
          assert.match(page,/受控提案 · 离线回放/)
          assert.match(page,/限时求解 · 5 秒 PyVRP/)
          assert.ok(page.includes('/projects?source=vrptw'))
          assert.ok(page.includes('/projects?run='+featured.id))
          assert.doesNotMatch(page,new RegExp(old.id))
        }
        assert.doesNotMatch(global,/双文件|填入示例|data-act="sample"/)
        assert.ok(global.includes('/examples?project=vrptw'))
        const history=historyList({records:[],projectRecords:records},registered,{})
        const [visible,archived]=history.split('<details class="gallery-archive">')
        assert.ok(visible.indexOf(featured.id)<visible.indexOf('personal'))
        assert.ok(visible.includes('/projects?run=personal'))
        assert.ok(visible.includes('/examples?record=demo'))
        assert.doesNotMatch(visible,new RegExp(old.id))
        assert.match(archived,new RegExp(old.id))
        assert.ok(!archived.includes('/projects?run=personal'))
        """,
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        check=True,
        timeout=10,
    )
