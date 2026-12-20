"""Check the preflight, live summary, and delivery rendering contracts."""

import subprocess
from pathlib import Path


def test_compact_preflight_live_progress_and_delivery():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {confirmation,ledger,planPage,versions,inspectionRow,outcome} from './web/project-views.js'
        import {delivery} from './web/custom-results.js'
        const baseline={valid:true,score:7}
        const plan={id:'run',config:{direction:'min',targets:['solver.py#solve'],test:'test.json'},
          preflight:{durationMs:9},baseline,limit:4,strategy:{iterations:4,seconds:120,islands:1,archive:3},
          promptPreview:'approved prompt',preview:{'solver.py#solve':'approved code'}}
        const preflight=planPage(plan)
        assert.match(preflight,/目标函数值<\/small><strong>7/)
        assert.match(preflight,/<details class="baseline-evidence">/)
        assert.match(preflight,/<details class="launch-preview">[\s\S]*approved code/)
        const grant=confirmation(plan)
        assert.doesNotMatch(preflight+grant,/approved prompt/)
        assert.match(grant,/approved code/)
        assert.match(grant,/不含敏感信息/)
        const events=[{id:'P01',phase:'finished',evaluation:{valid:true,score:5}},
          {id:'P02',phase:'finished',evaluation:{valid:true,score:6}}]
        const run={...plan,status:'running',best:'P01',elapsed:17.5,events}
        const reported={...run,baseline:{...baseline,artifacts:{proof:'initial'}},
          events:events.map(e=>({...e,parent:'P00',evaluation:{...e.evaluation,artifacts:{proof:e.id}}}))}
        const rows=versions(reported)
        const pick=(record,id)=>inspectionRow(record,versions(record),id)
        assert.equal(pick(reported).id,'P01')
        assert.equal(pick({...reported,best:'P02'}).id,'P02')
        assert.equal(pick({...reported,best:'P02'},'P01').id,'P01')
        assert.equal(pick(reported,'P00').id,'P00')
        assert.equal(pick({...reported,best:undefined,events:[]}).id,'P00')
        assert.equal(pick({...reported,events:[...reported.events,{id:'P03',phase:'started'}]}).id,'P01')
        assert.match(planPage(reported),/求解结果与约束检查 · P00/)
        for(const version of [undefined,'P00','P02']){
          const row=pick(reported,version)
          const html=outcome(reported,rows,row,{})
          assert.ok(html.includes('求解结果与约束检查 · '+row.id))
          assert.doesNotMatch(html,/评测明细/)
        }
        const sidebar=ledger(run,versions(run),versions(run).at(-1),true)
        assert.match(sidebar,/当前最佳 P01<small>开发集得分<\/small><\/dt><dd>5/)
        assert.match(sidebar,/17\.5 秒 <small>\/ 2 分 0 秒/)
        assert.match(sidebar,/模型请求<\/dt><dd>2 <small>\/ 4/)
        assert.match(sidebar,/data-act="stop"/)
        assert.doesNotMatch(sidebar,/百分比|完成率/)
        const completed={...run,status:'completed',selected:'P00',testReport:{passed:false,reason:'退化'}}
        const downloads='<a>download baseline</a>'
        const lead=delivery(completed,versions(completed),'P00',downloads,'lead')
        const result=delivery(completed,versions(completed),'P00',downloads,'results')
        assert.match(lead,/独立复评未通过，保留基线 P00。[\s\S]*开发最佳 P01[\s\S]*download baseline/)
        assert.match(result,/开发集[\s\S]*独立测试集[\s\S]*download baseline[\s\S]*下载实测结果 JSON/)
        assert.doesNotMatch(result,/保留基线 P00/)
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )
