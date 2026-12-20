"""Exercise the registered full-algorithm workspace against fixed journal fixtures."""

import subprocess


def render(script):
    subprocess.run(
        ["node", "--input-type=module"],
        input=FIXTURE + script,
        text=True,
        check=True,
        timeout=10,
    )


FIXTURE = """
import assert from 'node:assert/strict'
import {planPage,confirmation,versions,outcome,ledger} from './web/project-views.js'
import {studyResults,studySummary} from './web/gh-results.js'
import {researchDetail,researchOverview} from './web/research.js'
const study={kind:'alns',algorithmMode:'full',objective:'totalDistance',workers:6,
  stages:[6],seconds:5,seed:42,version:2}
const config={title:'ALNS',description:'test',direction:'min',entry:'solver.py:solve',
  evaluator:'judge.py:evaluate',development:'dev.json',test:'test.json',
  targets:['algorithm.py#module','operators.py#module','policy.py#module']}
const evaluation=(distance,name='dev')=>({valid:true,score:distance,metrics:{distance},
  artifacts:{complete:true,instances:[{name,distance,vehicles:2,routes:[[1],[2]],valid:true,
    observed:{distance:6.7,vehicles:3,elapsed_ns:4e9},
    observation:{trace:[[5e8,142,2],[3e9,Math.round(10*distance),2]]},
    elapsed_ns:3e9,runtime_ns:5e9,profile:{iterations:47,repair_seconds:2.05,repair_calls:48}}],
    stages:[{phase:'full',status:'passed',count:1,seconds:5}]}})
const base={study,config,baseline:evaluation(10),limit:4,preflight:{durationMs:5100},
  proposalContext:{interfaces:{'interfaces.py':'<contract>'}},promptPreview:'<preview>',
  preview:{'algorithm.py#module':'<source>','operators.py#module':'<ops>','policy.py#module':'<policy>'}}
const record={...base,id:'example',mode:'offline',status:'completed',best:'P02',selected:'P00',
  events:[
    {id:'P01',phase:'finished',verdict:'rejected',evaluation:evaluation(12),parent:'P00',
      hypothesis:'<integration>',explorationType:'operator'},
    {id:'P02',phase:'finished',verdict:'promoted',evaluation:evaluation(8),parent:'P00',
      hypothesis:'<rewrite>',island:2,explorationType:'structure',islandFocus:'<focus>',
      references:[{id:'P01',role:'crossIsland',island:1}],referenceIds:['P01'],
      behavior:{earlyGain:0,lastImprovement:.6},changedFiles:['operators.py','algorithm.py'],
      changedComponents:['<iterate>'],changeLevel:'L4'},
    {id:'P03',phase:'finished',verdict:'duplicate',parent:'P02',reason:'重复代码'},
    {id:'P04',phase:'finished',verdict:'invalid_candidate',parent:'P02',
      evaluation:{valid:false,score:null,artifacts:{stages:[{status:'guard',
        phase:'full',reason:'车次超限 <guard>',count:6}]}}}
  ],frozen:'P02',testReport:{baseline:evaluation(33,'held'),candidate:evaluation(34,'held'),
    passed:false,reason:'复评未改善'}}
const check=(html,texts)=>{
  for(const t of texts)assert.ok(html.includes(t),t)
  assert.doesNotMatch(html,/NaN|undefined|实验 C|<rewrite>|<guard>|<integration>|<focus>|<iterate>|<preview>|<contract>/)
}
"""


def test_registered_scope_and_preview_are_visible_before_authorizing():
    render(r"""
    const authorization=confirmation(base)
    check(authorization,['可进化','只读','受保护','interfaces.py','operators.py',
      '原始数据','独立测试集','评测器','可信基线的算子汇总','候选求解时间'])
    assert.doesNotMatch(authorization,/&lt;preview&gt;/)
    const page=planPage(base)
    check(page,['ALNS V2','并行 6 例','只验证时间窗变化'])
    assert.doesNotMatch(page,/首轮发送预览|&lt;preview&gt;/)
    assert.doesNotMatch(page,/查看发送范围|&lt;contract&gt;/)
    check(confirmation({...base,candidateWorkers:2,solveSlots:1}),['2 份提案并行','1 个候选，批内 6 例并行'])
    check(confirmation({...base,study:null,candidateWorkers:2,solveSlots:2}),['可同时求解 2 个候选'])
    const rows=versions(record)
    const execution={modelStart:0,modelEnd:1,waitStart:1.2,slotStart:3.2,solveStart:4,solveEnd:9}
    check(outcome(record,rows,{...rows[1],execution},{}),['提案 1.000 秒','等待求解 2.000 秒','批量求解与校验 5.000 秒'])
    const old=studySummary({...base,study:{...study,algorithmMode:null}})
    assert.match(old,/实验 C/)
    assert.doesNotMatch(old,/只验证时间窗变化/)
    const missing=planPage({...base,promptPreview:null})
    assert.match(missing,/首轮请求校验失败/)
    assert.match(missing,/data-act="start" disabled/)
    """)



def test_solver_diagnostics_are_omitted_and_initial_algorithm_is_scoped():
    render(r"""
    const rows=versions(record)
    for (const html of [planPage(base),researchDetail(record,rows[2]),
      studyResults(record,rows,rows[2])]) {
      assert.doesNotMatch(html,/gh-profile|算法自报|性能诊断|内部迭代 47 次|修复 · 2.05 秒/)
    }
    const empty=evaluation(8)
    delete empty.artifacts.instances[0].profile
    const noProfile={...rows[2],evaluation:empty}
    assert.doesNotMatch(researchDetail(record,noProfile),/性能诊断/)
    assert.doesNotMatch(studyResults(record,rows.map(r=>r.id===noProfile.id?noProfile:r),noProfile),/性能诊断/)
    assert.doesNotMatch(planPage({...base,baseline:empty}),/性能诊断/)
    for (const [kind,label] of [['alns','ALNS V2'],['pyvrp','PyVRP V2']]) {
      const current={...base,study:{...study,kind}}
      assert.ok(studySummary(current).includes('初始算法 '+label))
      assert.ok(planPage(current).includes('<dt>初始算法</dt><dd>'+label+'</dd>'))
    }
    """)

def test_overview_distinguishes_task_parent_reference_measurement_and_verification():
    render(r"""
    const rows=versions(record)
    const html=outcome(record,rows,rows[2],{receipt:{prompt:'<exact prompt>'},
      sources:{'operators.py':'return 2'},diff:'-one\n+two'})
    check(html,['AI 概述','进化过程','最终结果','data-panel="results"','class="version-inspector"',
      'data-pick="P00"','data-pick="P01"','直接父代','跨岛','&lt;focus&gt;','&lt;iterate&gt;',
      'L4','静态','前半程','技术详情 · P02','是否采纳请核对代码差异','查看本版路线','0%','60%','&lt;rewrite&gt;','&lt;exact prompt&gt;',
      '静态','搜索流程','独立复评未通过','保留基线',
      'operators.py','return 2','-one','+two'])
    assert.equal(html.split('&lt;exact prompt&gt;').length,2)
    const invalid=outcome(record,rows,rows[4],null)
    check(invalid,['车次超限 &lt;guard&gt;','未入选'])
    const pending={...base,id:'pending',status:'running',best:'P00',events:[]}
    const only=versions(pending)
    const empty=outcome(pending,only,only[0],null)
    check(empty,['等待','P00'])
    assert.doesNotMatch(empty,/独立复评通过|已发送|NaN|0\/0/)
    const started={...pending,events:[{id:'P01',phase:'started',parent:'P00'}]}
    const live=versions(started)
    check(outcome(started,live,live[1],null),['运行中'])
    """)


def test_overview_focuses_on_winning_path_without_unrelated_components():
    render(r"""
    const best=record.events[1]
    const repeat={...best,id:'P05',parent:'P02',verdict:'rejected',
      evaluation:evaluation(9),explorationType:'operator'}
    const fallback={...best,id:'P06',parent:'P00',verdict:'rejected',evaluation:evaluation(9),
      changedComponents:[],changedFiles:['policy.py'],explorationType:'parameter'}
    const run={...record,events:[...record.events,repeat,fallback]}
    const html=researchOverview(run,versions(run))
    check(html,['开发最佳的算法演进</h2>','&lt;iterate&gt;','data-pick="P02"','总距离 10 → 8',
      '改善 2','P00 → P02 · 查看 Diff'])
    assert.doesNotMatch(html,/P05|P06|提案任务统计|policy.py|退化与淘汰/)
    assert.doesNotMatch(html,/最佳分支 · 搜索流程|<b>算子改写<\/b>|<b>搜索流程<\/b>/)
    """)


def test_route_detail_separates_observed_from_admissible_and_preserves_dataset():
    render(r"""
    const rows=versions(record)
    const render=state=>studyResults(record,rows,rows[2],state)
    const html=render({})
    assert.doesNotMatch(html,/复核|gh-trace/)
    check(html,['观测最短','6.7','3 车','合规最佳','车次上限','合规最佳 <b>8 · 2 车'])
    const held=render({dataset:'holdout'})
    assert.match(held,/held/)
    const saved=page=>JSON.parse(decodeURIComponent(page.match(/application\/json[^,]*,([^"]*)/)[1]))
    assert.equal(saved(held).version,'P00')
    assert.equal(saved(held).instance.distance,33)
    assert.equal(saved(html).instance.distance,8)
    assert.equal(saved(html).instance.observed.vehicles,3)
    const excess=evaluation(7)
    excess.artifacts.instances[0].vehicles=3
    const bad={id:'P05',evaluation:excess}
    const result=studyResults(record,[...rows,bad],bad)
    assert.match(result,/车次超限/)
    assert.doesNotMatch(result,/合规最佳/)
    """)


def test_terminal_technical_overview_keeps_results_local_and_links_exact_parent_diff():
    render(r"""
    const report={title:'<技术主题>',summary:'结构化技术摘要',stages:[
      {title:'算法阶段',bottleneck:'原始瓶颈',mechanism:'具体机制',tradeoff:'技术取舍',versions:['P02','P01']}
    ],recommendations:[{title:'下一步',basis:'候选依据',mechanism:'尝试方法',validation:'配对复测',versions:['P02']}]}
    const run={...record,mode:'codex',technicalOverview:{status:'local',report,canGenerate:true}}
    const rows=versions(run)
    const html=outcome(run,rows,rows[2],{diff:'-one\n+two'})
    assert.doesNotMatch(html,/技术主题|结构化技术摘要|开发最佳如何形成|本地事实概述/)
    check(html,['开发最佳的算法演进</h2>','原始瓶颈','具体机制','技术取舍',
      'data-pick="P02" data-technical-diff','P00 → P02 · 查看 Diff','id="version-diff"',
      'data-act="overview-preview"','独立复评未通过','保留基线 P00',
      '+20.00%','−3.03%','+23.03 个百分点',
      '车次 2 → 2 ·','1/1 例距离缩短且未增车','0/1 例距离缩短且未增车'])
    assert.ok(html.indexOf('保留基线 P00')<html.indexOf('具体机制'))
    assert.equal((html.match(/保留基线 P00/g)||[]).length,1)
    assert.doesNotMatch(html,/其他探索|下一步验证|配对复测|独立复评证据|原始复评记录/)
    assert.match(html,/<details class="measured-path"><summary>沿途实测与求解收敛/)
    assert.doesNotMatch(html,/算法自报|gh-profile|性能诊断/)
    assert.doesNotMatch(html,/<th>内部迭代|<details[^>]*gh-profile[^>]*open/)
    const summary=ledger({...run,elapsed:129.4,strategy:{seconds:180,iterations:40}},
      rows,rows[2],true,false,false)
    check(summary,['搜索耗时','2 分 9 秒','有效迭代','总预算 180 秒','预算与运行记录','实验统计'])
    assert.doesNotMatch(summary,/class="entry"/)
    const partial={...run,testReport:{...run.testReport,candidate:evaluation(34,'other')}}
    assert.equal((outcome(partial,versions(partial),rows[2]).match(/车次 2 → 2 ·/g)||[]).length,1)

    assert.doesNotMatch(html,/P00 → P01 · 查看 Diff|id="curve" open|同规模时间窗变化/)
    const known={...run,technicalOverview:{...run.technicalOverview,datasetRelation:'同规模时间窗变化'}}
    assert.match(outcome(known,rows,rows[2]),/同规模时间窗变化/)
    const noHoldout={...known,testReport:null}
    assert.doesNotMatch(outcome(noHoldout,rows,rows[2]),/同规模时间窗变化/)
    const alternate={...run,events:[...run.events,{...run.events[0],id:'P05',
      evaluation:evaluation(9),hypothesis:'另一方向的最优程序'}]}
    const story=outcome(alternate,versions(alternate),rows[2]).split('data-panel="overview"')[1].split('data-panel="tree"')[0]
    assert.doesNotMatch(story,/P05|另一方向的最优程序|有效旁支/)
    for(const [status,expected] of [['ready','具体机制'],['pending','生成中'],['failed','未完成']]) {
      const terminal={...run,technicalOverview:{status,report,canGenerate:false}}
      const view=outcome(terminal,rows,rows[2])
      check(view,[expected,'开发最佳的算法演进</h2>'])
      assert.doesNotMatch(view,/技术主题|结构化技术摘要|开发最佳如何形成/)
      assert.doesNotMatch(view,/data-act="overview-preview"/)
    }
    const showcase=outcome({...run,showcase:true},rows,rows[2])
    check(showcase,['开发最佳的算法演进</h2>','+20.00%','具体机制','P00 → P02 · 查看 Diff'])
    assert.doesNotMatch(showcase,/技术主题|结构化技术摘要|依据代码差异与实测记录整理|开发最佳如何形成/)
    const baseline={...run,best:'P00',frozen:null,testReport:null,events:[],
      technicalOverview:{status:'local',report:{...report,summary:'没有开发改善',stages:[]},canGenerate:true}}
    const only=versions(baseline)
    const view=outcome(baseline,only,only[0])
    check(view,['没有可确认的开发改善，保留基线','独立测试集未开封'])
    assert.doesNotMatch(view,/开发最佳如何形成|泛化差距|查看 Diff/)
    """)


def test_solver_convergence_uses_only_per_case_compliant_time_points():
    render(r"""
    const recorded=(end,trace,vehicles=2)=>{
      const out=evaluation(end)
      out.artifacts.instances[0].vehicles=vehicles
      out.artifacts.instances[0].observation.trace=trace
      return out
    }
    const original=recorded(10,[[1e8,250,3],[1e9,175,2],[4e9,100,2]])
    const better=recorded(8,[[5e8,220,2],[2e9,140,2],[4e9,80,2]])
    const row={id:'P02',evaluation:better}
    const {solverConvergence,parentVehicleChanges,stabilityReview}=await import('./web/gh-results.js')
    const html=solverConvergence({...record,baseline:original},row)
    check(html,['求解收敛','0 秒','5 秒','data-solver-version="P00" d="M233.00,',
      'data-solver-version="P02" d="M172.00,','原版 P00 · 10.0','开发最佳 P02 · 8.0'])
    assert.equal(solverConvergence({...record,baseline:original},
      {id:'P02',evaluation:recorded(8,[[5e8,220,3]])}), '')
    const previous=recorded(9,[[2e9,90,1]],1)
    check(parentVehicleChanges(original,previous,better),['车次 1 → 2','原始基线上限 2 车','符合车次约束'])
    const group={mean:4.46,median:4.46,std:null,wins:1,ties:0,losses:0,invalid:1,passed:1,total:2,
      rows:[{seed:101,baseline:10,candidate:9,gain:4.46,passed:1,total:1,instances:[]},
      {seed:202,baseline:10,candidate:null,gain:null,passed:0,total:1,reason:'超车次',instances:[
        {name:'C2',reason:'超限',vehicles:3,cap:2,passed:false}]}]}
    const stability={baseline:'P00',winner:'P02',seeds:[101,202],seconds:5,workers:6,
      development:group,holdout:group}
    check(stabilityReview({...record,stability}),['多种子配对复测','+4.46%','202','超车次','3 / 2 车',
      '标准差 —','1/2 通过','/api/projects/stability?id=example'])
    """)
