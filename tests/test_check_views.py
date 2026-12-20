"""Run the browser report functions with each supported level of evidence."""

import subprocess
from pathlib import Path


def render(script):
    subprocess.run(
        ["node", "--input-type=module"],
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        input=r"""
        import assert from 'node:assert/strict'
        import {baselineReport,candidateCheck} from './web/preflight.js'
        const measured={valid:true,score:128,scores:[10,20,30,68]}
        const check={version:1,status:'passed',kind:'inline',rules:[
          {source:'evaluator.py',line:2,label:'整数（排除 bool）',code:'not isinstance(result, int)'},
          {source:'evaluator.py',line:4,label:'上下界',code:'not lo <= result <= hi'}
        ],rows:[1,2,3,4].map(index=>({index,passed:true}))}
        const upload={inputs:{format:'csv'},count:4,baseline:measured,
          preflight:{durationMs:30,feasibility:check}}
        const project={config:{development:'dev.json'},baseline:measured}
        const view=(proof,record=upload)=>baselineReport({...record,
          preflight:{durationMs:30,feasibility:proof}},true)
        const candidate=(proof,record=upload,valid=true)=>candidateCheck(record,{
          id:'P01',evaluation:{...measured,valid,artifacts:{feasibility:proof}}})
        """ + script,
        check=True,
        timeout=10,
    )


def test_inline_execution_shows_rules_and_rows_without_repeating_scores():
    render(r"""
        for(const html of [view(check),candidate(check)]){
          assert.match(html,/class="badge ok">可行解/)
          assert.match(html,/评测器检查通过 · 4\/4/)
          for(const term of ['整数（排除 bool）','上下界','evaluator.py:2','lo &lt;= result','第 4 例'])
            assert.ok(html.includes(term),term)
          assert.doesNotMatch(html,/独立复核|可行性已验证|逐例得分|undefined/)
        }
        const bad={...check,status:'failed',rows:check.rows.map(row=>
          row.index===2 ? {...row,passed:false,reason:'越界 <hi>'} : row)}
        const failure=candidate(bad,upload,false)
        assert.match(failure,/不可行解/)
        assert.match(failure,/评测器检查未通过 · 3\/4/)
        assert.match(failure,/第 2 例.*越界 &lt;hi&gt;/)
        assert.doesNotMatch(failure,/<hi>|可行性通过/)
    """)


def test_legacy_and_project_artifacts_never_grant_inline_or_host_verification():
    render(r"""
        const forged={...check,checked:true,passed:true,checks:['untrusted']}
        const legacyUpload={...upload,preflight:{durationMs:30}}
        for(const html of [
          view(undefined,{...upload,baseline:{...measured,artifacts:{feasibility:forged}}}),
          candidate(undefined,legacyUpload),candidate({...check,version:0},legacyUpload),candidate(forged,project),
          view(undefined,{...project,baseline:{...measured,artifacts:{feasibility:forged}}})
        ]){
          assert.doesNotMatch(html,/badge ok|可行解/)
          assert.doesNotMatch(html,/可行解|可行性已验证|untrusted/)
        }
        assert.match(view(undefined,project),/可行性未验证/)
        const declared={...check,kind:'declared',rows:[]}
        const projectReport=view(declared,project)
        assert.match(projectReport,/评测器自报通过/)
        assert.doesNotMatch(projectReport,/可行性通过|已验证|0\/0/)
        const previous={...project,preflight:{feasibility:declared}}
        for (const html of [candidate(undefined,previous), candidateCheck(previous,{
          id:'P01',evaluation:{valid:false,feedback:'运行失败或结果无效',artifacts:{}}
        })]) {
          assert.doesNotMatch(html,/badge ok|可行解/)
          assert.doesNotMatch(html,/评测器自报通过|评测器自报未通过|可行解/)
        }
        assert.match(view({...check,kind:'supplement'}),/按用户规则通过/)
    """)


def test_uncertainty_and_waivers_are_not_success_and_rule_text_is_escaped():
    render(r"""
        for(const [status,text] of [['review','检查覆盖待确认'],['missing','未配置检查'],['waived','无需检查']]){
          const html=view({...check,status,rows:[],rules:[],note:'<text>'})
          assert.ok(html.includes(text))
          assert.doesNotMatch(html,/可行性通过|class="badge ok"|<text>|内置检查/)
        }
        for(const rows of [[],check.rows.slice(1),check.rows.map(r=>({...r,passed:null})),
                          check.rows.map(r=>({...r,index:1}))]){
          const html=view({...check,rows})
          assert.doesNotMatch(html,/可行性通过/)
        }
        const unknown=view({...check,status:'review',rows:[],rules:[
          {source:'<file>',line:1,label:'<claim>',code:'<img>'}]})
        assert.match(unknown,/静态识别/)
        assert.match(unknown,/&lt;img&gt;/)
        assert.doesNotMatch(unknown,/<file>|<claim>|<img>/)
    """)


def test_execution_coverage_and_independent_review_have_distinct_evidence():
    render(r"""
        const staticRule={source:'judge.py',line:35,label:'车辆超载。',code:'load > data["capacity"]'}
        const review={version:1,status:'review',kind:'inline',rules:[staticRule],rows:[]}
        const replay={...project,preflight:{durationMs:50.65,feasibility:review},
          testReport:{passed:true,baseline:{score:170},candidate:{score:144}}}
        const base=baselineReport(replay)
        assert.match(base,/预检通过 · 基线已运行/)
        const version=candidate(undefined,replay)
        assert.match(base,/检查覆盖待确认/)
        assert.match(base,/仅静态识别 · judge.py:35/)
        assert.match(base,/实验助手.*可执行检查/)
        assert.doesNotMatch(version,/静态识别|judge.py|可行性明细|可行性未验证|独立复评通过|badge ok/)
        for (const passed of [true,false]){
          const reported=candidate({checked:true,passed},replay)
          if (!passed) assert.match(reported,/评测器检查未通过/)
          assert.doesNotMatch(reported,/评测器自报|可行性通过|已验证|badge ok/)
        }
        const proofInBaselineOnly={...replay,preflight:{feasibility:check}}
        const later=candidate(undefined,proofInBaselineOnly)
        assert.doesNotMatch(later,/可行性通过|第 1 例/)
        assert.doesNotMatch(later,/badge ok|可行性明细/)
        assert.match(candidate(undefined,{...replay,preflight:{feasibility:{...review,status:'missing'}}}),/缺少本版约束检查证据/)
        assert.match(candidate(undefined,replay,false),/开发评测无效/)
        assert.doesNotMatch(candidate(undefined,replay,false),/可行性未通过/)
        const waived={...project,preflight:{feasibility:{...review,status:'waived',rules:[]}}}
        const reported=candidate({checked:true,passed:false},waived)
        assert.match(reported,/评测器检查未通过/)
        assert.doesNotMatch(reported,/无需检查 · 已确认/)
        assert.equal(candidate(undefined,waived),'')
        assert.doesNotMatch(candidate(undefined,waived),/检查覆盖待确认/)
    """)


def test_declared_checks_have_one_summary_and_keep_the_evidence_boundary():
    render(r"""
        const declared={version:1,kind:'declared',status:'passed',rules:[],rows:[]}
        const artifact={checked:true,passed:true,checks:['边界 <edge>','不重叠']}
        const item={...measured,artifacts:{feasibility:artifact}}
        const record={...project,baseline:item,preflight:{durationMs:12,feasibility:declared}}
        const html=baselineReport(record,true)
        assert.match(html,/预检通过/)
        assert.match(html,/评测器检查通过/)
        assert.doesNotMatch(html,/以上为评测器报告|未单独复核/)
        assert.match(html,/边界 &lt;edge&gt;、不重叠/)
        assert.doesNotMatch(html,/可行性未验证|可行解|已独立复核|<edge>|基线已运行|检查覆盖待确认/)
        assert.doesNotMatch(candidate(artifact,record),/可行性未验证|可行解|已独立复核/)
        for (const baseline of [
          measured,{...item,valid:false},{...item,searchGuard:{observedScore:128}},
          {...item,artifacts:{feasibility:{...artifact,passed:false}}}
        ]) {
          assert.doesNotMatch(baselineReport({...record,baseline}),/评测器检查通过|可行解/)
        }
        assert.doesNotMatch(candidate(undefined,record),/可行性未验证|评测器检查通过|badge ok/)
        assert.match(view({...declared,status:'missing',kind:'inline'},project),/未配置检查/)
    """)
