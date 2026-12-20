"""Render the import readout from actual local static inspection results."""

import json
import subprocess
from pathlib import Path

from algo_rsi.projects import intake, scope
from algo_rsi.server import Workspace


def test_import_readout_uses_current_fields_and_prioritizes_missing_rules(tmp_path):
    plain = intake.inspect(
        {
            "solver.py": "def solve(payload):\n    return payload['lo']\n",
            "dev.json": '[{"lo":0,"hi":4}]',
        }
    )
    vrp = intake.inspect(scope.directory(Path("examples/projects/vrptw")))
    app = Workspace(tmp_path / "repo", tmp_path / "data", None)
    alns = app.write(
        "/api/projects/inspect", {"files": scope.directory(Path("examples/gh1000-e"))}
    )
    assert alns["nativeSearch"]["algorithmMode"] == "full"
    assert app.projects.pending is app.projects.active is None
    payload = json.dumps([plain, vrp, alns], ensure_ascii=False)
    subprocess.run(
        ["node", "--input-type=module"],
        check=True,
        text=True,
        timeout=10,
        input=(
            "const [plain,vrp,alns]=" + payload + "\n" + r"""
        import assert from 'node:assert/strict'
        import {intakeSummary} from './web/intake.js'
        const missing=intakeSummary(plain,plain.config)
        assert.match(missing,/solver\.py:solve/)
        assert.match(missing,/dev\.json/)
        assert.match(missing,/怎样为输出计算主分？/)
        assert.match(missing,/哪些输出必须判为无效？/)
        assert.equal((missing.split('<details')[0].match(/<li>/g)||[]).length,2)
        assert.match(missing,/data-intake="assist">设计评测规则/)
        assert.match(missing,/<details id="intake-evidence"><summary>识别依据与当前配置/)

        const existing=intakeSummary(vrp,vrp.config)
        const readout=existing.split('<details')[0]
        assert.match(readout,/复用 <code>judge\.py:evaluate/)
        assert.match(readout,/车辆超载/)
        assert.match(readout,/前往预检/)
        assert.doesNotMatch(readout,/再确认|data-intake="assist"/)
        const update=intakeSummary(vrp,{...vrp.config,evaluator:'<new>:evaluate',
          goal:'<current>',guards:{distance:'min'},searchGuards:{vehicles:'min'}})
        const edited=update.split('<details')[0]
        assert.match(edited,/&lt;new&gt;:evaluate/)
        assert.match(edited,/&lt;current&gt;/)
        assert.match(edited,/仅搜索 车次 \(vehicles\)不增加；仅独立复评 路程 \(distance\)不增加/)
        assert.doesNotMatch(edited,/车辆超载|<current>/)
        assert.match(update,/当前表单/)

        const locked=intakeSummary(alns,alns.config).split('<details')[0]
        const {problemPresentation}=await import('./web/preflight.js')
        const business=problemPresentation(alns)
        assert.match(business.goal,/最小化六个实例的配送总距离/)
        assert.match(business.constraints,/客户恰好服务一次/)
        assert.doesNotMatch(locked,/最小化六|客户恰好服务一次|ALNS/)
        assert.match(locked,/搜索与独立复评均要求逐例车次/)
        assert.match(locked,/data-intake="preflight"/)
        assert.doesNotMatch(locked,/先确认|设计评测规则|data-intake="assist"/)
        """
        ),
    )


def test_score_rule_is_about_main_score_and_switches_with_judge():
    subprocess.run(
        ["node", "--input-type=module"],
        check=True,
        text=True,
        timeout=10,
        input=r"""
        import assert from 'node:assert/strict'
        import {scoreRule} from './web/intake.js'
        const config={goal:'最大化收益',direction:'min',evaluator:'j.py:gap'}
        const intake={configured:['direction'],scoreDirections:{
          'j.py:gap':['min'],'j.py:value':['max'],'j.py:variable':['min','max']
        }}
        const meta={config,intake}
        assert.equal(scoreRule(meta,'j.py:gap').value,'min')
        assert.match(scoreRule(meta,'j.py:gap').message,/主分越低越好/)
        assert.equal(scoreRule(meta,'j.py:value').value,'max')
        assert.equal(scoreRule(meta,'j.py:variable').value,'')
        assert.equal(scoreRule(meta,'j.py:unknown').value,'')
        const conflict={...meta,config:{...config,direction:'max'}}
        assert.equal(scoreRule(conflict,'j.py:gap').value,'')
        assert.match(scoreRule(conflict,'j.py:gap').message,/越高.*越低.*确认/)
        assert.equal(scoreRule({...meta,bound:true},'j.py:gap').value,'min')
        """,
    )
