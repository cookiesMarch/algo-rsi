"""Check the saved project views and the controls they expose."""

import subprocess
from pathlib import Path


def test_stage_controls_and_frozen_views():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {readFileSync} from 'node:fs'
        import {steps, frozenDefinition, frozenBaseline} from './web/workbench.js'
        import {reuseNotice} from './web/frozen-source.js'

        const quiet=steps(0,[0])
        assert.doesNotMatch(quiet,/stage-availability/)
        assert.equal((quiet.match(/ disabled/g)||[]).length,3)
        assert.equal(reuseNotice({designerLocal:true}),'')
        assert.match(reuseNotice({designerLocal:true,localOnly:true}),/仅允许本地预检/)
        assert.match(reuseNotice({reused:true,reuse:{limit:40,review:true}}),/请仔细核对发送范围/)
        const draft=steps(0,[0],'需要导入')
        assert.match(draft,/aria-current="step"><button type="button" data-stage="0">/)
        assert.equal((draft.match(/ disabled /g)||[]).length,3)
        assert.match(draft,/id="stage-availability"[^>]*>需要导入/)
        const replay=steps(3,[0,1,2,3])
        assert.doesNotMatch(replay,/disabled/)
        assert.match(replay,/aria-current="step"><button type="button" data-stage="3">/)

        const record=JSON.parse(readFileSync(
          'evidence/projects/63f752bca03c453db3e0aac6a1aa9a8a/record.json','utf8'))
        const original=JSON.stringify(record)
        const config=frozenDefinition(record)
        const baseline=frozenBaseline(record)
        assert.match(config,/冻结记录/)
        assert.ok(config.includes(record.config.entry))
        assert.ok(config.includes(record.snapshot))
        assert.match(baseline,/基线报告 · P00/)
        assert.ok(baseline.includes(String(record.baseline.score)))
        for(const html of [config,baseline]) {
          assert.doesNotMatch(html,/<form|data-act=|<input|undefined|NaN/)
        }
        assert.equal(JSON.stringify(record),original)

        const legacy=JSON.parse(readFileSync('evidence/custom/record.json','utf8'))
        assert.equal(legacy.preflight,undefined)
        const definition=frozenDefinition(legacy)
        assert.match(definition,/冻结记录/)
        assert.match(frozenDefinition({...legacy,testCount:0}),/独立测试集<\/dt><dd>未配置/)
        assert.ok(definition.includes(legacy.datasetSha256))
        assert.doesNotMatch(definition,/undefined|def solve|def evaluate/)
        const baselineLegacy=frozenBaseline(legacy)
        assert.match(baselineLegacy,/基线报告 · P00/)
        assert.match(baselineLegacy,/没有保存预检计时/)
        assert.doesNotMatch(baselineLegacy,/预检通过|undefined/)
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )
