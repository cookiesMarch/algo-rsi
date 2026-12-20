"""Verify the UI projection leaves the original experiment configuration intact."""

import subprocess
from pathlib import Path


def test_business_projection_and_original_definition_are_both_readable():
    subprocess.run(
        ["node", "--input-type=module"],
        input=r"""
        import assert from 'node:assert/strict'
        import {confirmation,problemPresentation,ruleConflict} from './web/preflight.js'
        import {frozenDefinition} from './web/workbench.js'
        const config={title:'任务',description:'Original solver contract',goal:'raw score',
          interface:'raw interface',restrictions:'raw execution rules',constraints:'original constraints',
          soft:'soft preference',direction:'min',entry:'solve.py:solve',evaluator:'judge.py:evaluate',
          development:'dev.json',targets:['solve.py#module']}
        const business={description:'业务问题<script>',goal:'业务目标',constraints:'硬规则',
          interface:'业务输入输出',restrictions:'运行限制'}
        const record={config,business,baseline:{score:3,valid:true},limit:2}
        const saved=JSON.stringify(record)
        assert.equal(problemPresentation(record).goal,'业务目标')
        assert.equal(problemPresentation({config}).interface,'raw interface')
        assert.equal(problemPresentation({config,experiment:{}}).constraints,'original constraints')
        const page=frozenDefinition(record)
        assert.match(page,/业务问题&lt;script&gt;/)
        assert.match(page,/业务目标/)
        assert.match(page,/评分、接口与运行条件[\s\S]*业务输入输出[\s\S]*运行限制/)
        assert.match(page,/原始项目定义[\s\S]*Original solver contract[\s\S]*raw score/)
        assert.doesNotMatch(page,/<script>/)
        const auth=confirmation({...record,promptPreview:'actual prompt with raw score'})
        assert.match(auth,/业务目标/)
        assert.doesNotMatch(auth,/首轮发送预览|actual prompt with raw score/)
        assert.match(auth,/原始项目定义[\s\S]*original constraints/)
        assert.equal(JSON.stringify(record),saved)
        const draft={...business,title:'新草稿',soft:'准时优先'}
        const registered={config,draft,fixedRules:true}
        assert.equal(ruleConflict(registered,{...draft,title:'重命名',description:'我的问题说明',soft:''}),'')
        assert.equal(ruleConflict(registered,{...draft,goal:'  业务目标  '}),'')
        assert.match(ruleConflict(registered,{...draft,goal:'新评分规则'}),/优化目标.*固定评测/)
        assert.match(ruleConflict(registered,{...draft,constraints:''}),/硬约束.*固定评测/)
        assert.equal(ruleConflict({...registered,fixedRules:false},{...draft,constraints:'用户编辑'}),'')
        const html=(await import('node:fs')).readFileSync('web/projects.html','utf8')
        assert.doesNotMatch(html,/business-summary|business-source|原始项目定义/)
        assert.match(html,/<textarea id="constraints"[\s\S]*<details id="constraint-options"><summary>软约束/)
        """,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=10,
    )
