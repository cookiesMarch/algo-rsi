"""The read-only record view must never inherit today's plan defaults."""

import subprocess
from pathlib import Path


def test_frozen_definition():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {frozenDefinition} from './web/workbench.js'

        const circles=Array.from({length:26},(_,i)=>[(i+1)/27,0.5,0.01])
        const metrics={radiusSum:0.26,bks:1}
        const baseline={valid:true,score:74,metrics,artifacts:{circles}}
        const config={goal:'<unsafe>',description:'限 2 CPU 秒、3 墙钟秒。',direction:'min',test:''}
        const modelPolicy={seed:980,weights:{A:90,B:10}}
        const strategy={seconds:1020,iterations:40,patience:0,seed:42,target:0,
          searchMode:'adaptive',qualitySearch:true,exploration:35,exploitation:55,weighted:10}
        const qualityContext={referenceLimit:4,referenceFormat:'mechanisms',version:3}
        const record={config,baseline,strategy,modelPolicy,qualityContext,limit:40,
          token:'secret',promptPreview:'secret',events:[{receipt:'secret'}]}
        const html=frozenDefinition(record)
        for (const text of ['带符号 GAP（%） · 越低越好','半径总和 · 越高越好',
            '2 CPU 秒、3 墙钟秒','1020 秒','≤ 0','A 90% · B 10%','独立设计 4 次',
            'data-frozen-source','data-frozen-reuse','&lt;unsafe&gt;','35%','55%','10%']) {
          assert.ok(html.includes(text),text)
        }
        assert.doesNotMatch(html,/secret|<unsafe>|广泛探索|200 秒/)
        const current=frozenDefinition({...record,candidateWorkers:2,solveSlots:2,qualityContext:{...qualityContext,version:4},
          baseline:{...baseline,score:0.26,metrics:{...metrics,signedGapPct:74}},
          config:{...config,direction:'max',description:'',environment:{
            solverSeconds:200,threads:1,dependencies:['numpy==2.5.5']}}})
        assert.match(current,/200 秒/)
        assert.match(current,/提案并发上限<\/dt><dd>2/)
        assert.match(current,/同时求解的候选上限<\/dt><dd>2/)
        assert.doesNotMatch(html,/同时求解的候选上限/)
        assert.match(current,/广泛探索/)
        assert.match(current,/numpy==2.5.5/)
        assert.match(current,/主分<\/dt><dd>半径总和 · 越高越好/)
        assert.doesNotMatch(current,/带符号 GAP|2 CPU 秒|每 20 次/)
        const historical=frozenDefinition({config:{goal:'cost',direction:'min'},baseline:{}})
        assert.match(historical,/单次求解时限<\/dt><dd>未记录/)
        assert.doesNotMatch(historical,/200 秒|3 秒|Terra|独立设计|undefined|NaN/)
        const gh=frozenDefinition({config:{direction:'min',searchGuards:{vehicles:'min'},
          guards:{distance:'max'},test:'test.json'},study:{seconds:5,kind:'alns',
          objective:'totalDistance',workers:6,stages:[6]},baseline:{}})
        assert.match(gh,/5 秒/)
        assert.match(gh,/配送总距离/)
        assert.match(gh,/搜索保护[^<]*<\/dt><dd>vehicles 不增加/)
        assert.match(gh,/复评保护[^<]*<\/dt><dd>distance 不减少/)
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )
