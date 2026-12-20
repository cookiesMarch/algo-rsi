import {bksSummary} from './exploration.js'
import {displayObjective,packingGap,signedPackingGap} from './curve.js'
import {businessGuards,details,h,icon} from './ui.js'
import {phasedSearch,summary} from './strategy.js'
import {isNativeStudy,studyAlgorithm,studyScoreLabel} from './gh-results.js'
import {selftestGateMessage,testRowText} from './selftest.js'

// Scores and static rule inventories alone are never a feasibility certificate.
function feasibility(record,evaluation,baseline=false,id='P00') {
  const artifact=evaluation?.artifacts?.feasibility
  const setup=record.preflight?.feasibility
  const proof=baseline?setup:record.inputs && !record.config ? artifact : null
  const badge=(label,tone='neutral')=>'<span class="badge '+tone+'">'+h(label)+'</span>'
  const verified=(passed,note,extra={})=>({
    passed,badge:badge(passed?'可行解':'不可行解',passed?'ok':'failed'),
    detail:checkDetails({...extra,note},passed?'passed':'failed',!baseline)
  })
  const host=record.developmentChecks?.[id]
  if (record.study) {
    const cases=evaluation?.artifacts?.instances??[]
    const excess=evaluation?.searchGuard?.failures
    if (excess?.length) {
      const note=excess.map(c=>c.instance+' 车次 '+c.baseline+' → '+c.value).join('，')
      return verified(false,'超过对应开发集基线。'+note)
    }
    const count=cases.filter(c=>c.valid===true).length
    const expected=record.study.stages.at(-1)
    const failed=cases.filter(c=>c.valid===false)
    if (failed.length) {
      const note=failed.map(c=>c.name+' · '+c.feedback).join('；')
      return verified(false,'未通过校验 '+failed.length+' 例。'+note)
    }
    if (count && count===expected && count===cases.length && evaluation.valid===true)
      return verified(true,'固定校验器逐例通过 · '+count+'/'+expected+'。检查解的观测时间、客户覆盖、车次、载重、时间窗与回仓。')
    return {badge:badge('通过校验 '+count+' / '+expected+' 例'),detail:''}
  }
  if (typeof host?.passed==='boolean') {
    const source=host.source+' · '+(host.passed?'可行性检查通过':host.reason)
    return verified(host.passed,source+'。'+(host.checks??[]).join('、'))
  }
  const checked=artifact?.checked===true && typeof artifact.passed==='boolean'
  const review=record.solutionReview
  if (checked && artifact.passed && evaluation.valid===true && !evaluation.searchGuard &&
      ['completed','stopped'].includes(record.status) && review && review.version===id &&
      id===record.best && typeof review.metric==='string' && review.metric &&
      [review.saved,review.recheck,review.rerun].every(Number.isFinite) &&
      review.saved===review.recheck && evaluation.metrics?.[review.metric]===review.saved)
    return verified(true,'保存解已独立复核，评测器检查通过。重跑结果见最终结果。')
  if (checked && (record.trustedBenchmark || record.userRules) && !evaluation.searchGuard &&
      (evaluation.valid || !artifact.passed) && proof?.version!==1) {
    const origin=record.trustedBenchmark?'固定校验器复核':'按用户规则'
    const rules=Array.isArray(artifact.checks)?artifact.checks.join('、'):''
    return verified(artifact.passed,origin+(artifact.passed?'通过':'未通过')+' · '+(rules||evaluation.feedback||'未记录逐项明细'))
  }
  if (proof?.version===1 && proof.kind!=='declared') {
    const {rules=[],rows=[],kind}=proof
    const total=rows.length, count=rows.filter(r=>r.passed===true).length
    const expected=record.config?null:record.count??evaluation.scores?.length
    const complete=total===count && rows.every((r,i)=>r.index===i+1) &&
      (expected==null || total===expected) && (kind!=='inline' || total>0 && rules.length>0)
    const suffix=total?' · '+count+'/'+total:''
    const origin=kind==='inline'?'评测器检查':'按用户规则'
    if (proof.status==='passed' && complete && evaluation.valid===true)
      return verified(true,origin+'通过'+suffix+'。'+(proof.note||''),proof)
    if (proof.status==='failed')
      return verified(false,origin+'未通过'+suffix+'。'+(evaluation.feedback||proof.note||''),proof)
  }
  const known=proof?.version===1?proof:setup?.version===1?setup:null
  const status=known?.status
  // A positive declaration describes this evaluation only. Keep it in
  // details, without granting the status of an independently verified result.
  if (record.config && known?.kind==='declared' && status==='passed' &&
      checked && artifact.passed && evaluation.valid===true && !evaluation.searchGuard) {
    const names=Array.isArray(artifact.checks)?artifact.checks.filter(v=>typeof v==='string'):[]
    const note='评测器检查通过。'+(names.length?names.join('、')+'。':'')+(baseline?'以上为评测器报告，未单独复核。':'')
    return {passed:true,badge:'',detail:checkDetails({note},'reported',!baseline)}
  }
  if (!baseline) {
    if (checked && !artifact.passed)
      return {passed:false,badge:badge('评测器检查未通过','failed'),detail:''}
    if (status==='waived') return {badge:'',detail:''}
    const missing=status==='missing'||status==='failed'||known?.kind==='supplement'||
      (status==='passed'&&!checked)
    return {badge:missing?badge('缺少本版约束检查证据'):'',detail:''}
  }
  const label=status==='waived'?'无需检查 · 已确认':status==='missing'?'未配置检查 · 可行性未验证':'可行性未验证'
  const declared=proof?.kind==='declared'||(!baseline && record.config && checked)
  const note=declared?'评测器自报'+((checked?artifact.passed:status==='passed')?'通过':'未通过')+'，尚未独立核实。':
    baseline||status==='missing'||status==='waived'?known?.note:
    known?'规则来源于冻结的评测配置。本版本缺少逐项执行证据。':''
  return {badge:badge(label),detail:checkDetails({
    ...known,rows:proof?.version===1?proof.rows:[],
    rules:(known?.rules??[]).map(r=>({...r,static:true})),
    note:(note||'此记录未保存可确认的检查执行证据。')+
      (known && !['waived','missing'].includes(status)?' 检查覆盖待确认。':'')
  },['waived','missing'].includes(status)?status:'review')}
}
function checkDetails({rules=[],rows=[],note,kind},status,inline=false) {
  const origin={inline:'评测器内置检查',supplement:'追加检查',generated:'用户规则',declared:'评测器自报'}
  const title=status==='passed' || status==='failed' ? origin[kind] :
    rows.some(row=>typeof row.passed==='boolean')?'部分执行记录':rules.length?'静态识别':''
  const guidance={
    review:'在实验助手中核对已识别规则与业务约束，并复用或补充可执行检查后重新预检。',
    missing:'可在实验助手中补充业务约束检查，或确认本任务无需检查。',
  }[status]
  const partial=rules.some(rule=>rule.static) || kind==='declared'
  const evidence=rules.map(rule=>{
    const staticOnly=rule.static || kind==='declared' || (status==='review' && !rows.length)
    const location=(staticOnly?'仅静态识别 · ':'')+rule.source+(rule.line?':'+rule.line:'')
    return '<li><b>'+h(rule.label)+'</b> <small>'+h(location)+'</small>'+
      (rule.code?'<code>'+h(rule.code)+'</code>':'')+'</li>'
  }).join('')
  const cases=rows.map(row=>{
    const label=row.passed===true?'通过':row.passed===false?'未通过':'未确认'
    const tone=row.passed===true?'ok':row.passed===false?'failed':'muted'
    return '<li class="'+tone+'">第 '+h(row.index)+' 例 · '+label+
      (row.reason?' · '+h(row.reason):'')+'</li>'
  }).join('')
  const body=(note?'<p class="note">'+h(note)+'</p>':'')+
    (evidence?'<ul>'+evidence+'</ul>':'')+
    (cases?'<ul class="check-cases" aria-label="逐例检查结果">'+cases+'</ul>':'')+
    (!inline&&(guidance || partial)?'<p class="note">'+h(guidance??'静态识别的规则仍待核对执行覆盖。')+'</p>':'')
  if (inline) return body
  return '<details class="check-detail"'+(status==='failed'?' open':'')+'>'+
    '<summary>可行性明细'+(title?' · '+title:'')+'</summary>'+body+'</details>'
}

function facts(rows) {
  return '<dl class="check-facts">'+rows.filter(([,v])=>v!=null && v!=='').map(([label,value])=>
    '<div><dt>'+h(label)+'</dt><dd>'+h(value)+'</dd></div>').join('')+'</dl>'
}

function elapsed(value) {
  return Number.isFinite(value) && value>0 ? Number(value.toFixed(4))+' 秒' : null
}

export function targetResult(record,winner) {
  const result=winner?.evaluation
  const bench=record.trustedBenchmark===true ? record.baseline.artifacts?.benchmark : null
  const proof=result?.artifacts?.feasibility
  const target=(record.inputs??record).strategy?.target
  if (!Number.isFinite(result?.score) || result.valid!==true) return ''
  if (bench && (proof?.checked!==true || proof.passed!==true)) return ''
  const smaller=(record.config??record.inputs).direction==='min'
  function comparison(value,label) {
    if (!Number.isFinite(value)) return ''
    // The displayed radius may round to BKS while the exact judge still sees a shortfall.
    const againstBks=!smaller && packing && value===result.metrics.bks
    const gap=againstBks?signedGap:(result.score-value)*(smaller?1:-1)
    const verdict=gap>0?'未达标，差 '+Number(gap.toPrecision(10))+(againstBks?'%':''):'已达标'
    return '<p class="target-result"><b>'+h(winner.id)+' · '+verdict+'</b>'+
      '<span>'+h(label)+' '+(smaller?'≤':'≥')+' '+h(value)+'</span></p>'
  }
  const packing=signedPackingGap(record)
  const signedGap=packing?packingGap(record,result):null
  if (packing && signedGap==null) return ''
  const label=record.study?.objective==='totalDistance'?'开发目标配送总距离':
    displayObjective(record).metric==='radiusSum'?(smaller?'BKS 差距（%）':'目标半径总和'):'开发目标分'
  return comparison(target,label)+(bench && bench.target!==target?
    comparison(bench.target,bench.seconds+' 秒目标 · 固定对照'):'')
}

export function candidateCheck(record,row) {
  if (!row.evaluation || row.id==='P00') return ''
  const b=record.trustedBenchmark===true && row.evaluation.artifacts?.benchmark
  const check=feasibility(record,row.evaluation,false,row.id)
  const stopped=record.study && row.evaluation.artifacts?.stages?.at(-1)?.status
  const execution=stopped==='execution_error'?'执行失败，未入选':stopped==='guard'?'车次超限，未入选':stopped==='performance'?'性能筛退，未入选':
    row.evaluation.valid===true?'':
    row.evaluation.feedback==='运行失败或结果无效'?'运行失败或结果无效':row.evaluation.valid===false?'开发评测无效':'开发评测状态未知'
  const content=(execution?'<span class="badge neutral">'+execution+'</span>':'')+check.badge+check.detail+
    (elapsed(b?.elapsed)?'<small>解首次出现于 '+h(elapsed(b.elapsed))+'</small>':'')
  return content?'<div class="candidate-check">'+content+'</div>':''
}

export function baselineReport(record,open=false,detail='',solution='',live=null) {
  const {preflight,baseline,config,count,experiment}=record
  const params=record.inputs??record
  const bench=record.trustedBenchmark===true ? baseline.artifacts?.benchmark : null
  const pins=config?.environment?.dependencies??record.approvedDependencies
  const native=isNativeStudy(record.study)
  const packing=signedPackingGap(record)
  const runtime=record.study?.kind==='alns'?'Python 标准库':'PyVRP 0.14.0'
  const scope=native?'隔离本机运行器 · '+runtime:pins?.length?'uv · '+pins.join('、'):config?'标准库与仓内模块':'受限 Python'
  const instance=bench?.instance??config?.development??[params.format?.toUpperCase(),count!=null?count+' 例':''].filter(Boolean).join(' · ')
  const check=feasibility(record,baseline,true)
  const measured=Number.isFinite(preflight?.durationMs)
  const time=measured?(preflight.durationMs<1000?preflight.durationMs+' ms':(preflight.durationMs/1000).toFixed(2)+' 秒'):null
  const definition=experiment??config
  const entries=definition?[definition.entry,definition.evaluator]:['solve(case)','evaluate(case, result)']
  const checks=native?['本机运行环境','锁定文件','开发数据','原版路线复核']:
    ['依赖','入口','编译','求解','开发数据','评测器试跑']
  const runLabel=record.study?.kind==='pyvrp'?'预检通过 · 已复用原版 5 秒基线':
    native?'预检通过 · 已实测原版 5 秒基线':check.badge?'预检通过 · 基线已运行':'预检通过'
  const ran=measured && baseline.valid===true
  const status=ran
    ? '<ul class="preflight-steps" aria-label="运行预检">'+checks.map(k=>'<li>'+icon('check')+h(k)+'</li>').join('')+'</ul>'
    : baseline.valid===false?'<p class="warn">基线评测未通过。</p>':'<p class="note">这份记录没有保存预检计时。</p>'
  const objective=displayObjective(record)
  const scoreLabel=packing?'基线半径总和':objective.metric?objective.label:studyScoreLabel(record.study,'基线得分')
  const score=objective.fmt(objective.read({evaluation:baseline}))
  const direction=objective.direction==='min'?'越低越好':objective.direction==='max'?'越高越好':''
  const runStatus=ran?'<span class="ok">'+runLabel+'</span>':''
  const evidence=`${status}${facts([
      ['实例',instance],
      ['距 BKS（%）',packing?packingGap(record,baseline):null],
      ['预检总耗时',time],
      ['初始算法',studyAlgorithm(record.study)],
      ['运行环境',[preflight?.python?'Python '+preflight.python:'',bench?.dependency??scope].filter(Boolean).join(' · ')],
      ['求解入口',entries[0]],['评测器',entries[1]],
      ['检查器',experiment?.checker],
      ['单次求解时限',record.study?record.study.seconds+' 秒':Number.isFinite(bench?.seconds)?bench.seconds+' 秒':config?(config.environment?.solverSeconds??config.solverSeconds??3)+' 秒':null],
      ['求解种子',record.study?.seed??bench?.seed],
      ['解首次出现',elapsed(bench?.elapsed)],
      ['达标即停',params.strategy?.target],['固定对照',bench?.target],
      ['搜索种子',params.strategy?.seed],
      [record.mode==='offline'?'受控提案':'调用上限',params.limit!=null?params.limit+' 次':null],
    ])}${detail}`
  if (live) {
    const goal=problemPresentation(record).goal.trim().replace(/。$/,'')
    const businessName=record.business?.goal?.match(/^最[大小]化([^，。；]{1,32})。?$/)?.[1]
    const label=objective.metric?objective.label:studyScoreLabel(record.study,businessName||'目标函数值')
    const passed=ran && !live.issue && (check.passed || preflight.feasibility?.status==='waived')
    return `<section class="baseline-result" aria-label="基线报告 · P00">
      <h1>目标：${h(goal||label)}</h1>
      ${passed?'<span class="ok">'+icon('check')+'预检通过</span>':!live.issue?check.badge:''}
      <div class="baseline-value"><small>原版 · ${h(label)}</small><strong>${h(score)}</strong></div>
      ${bksSummary(record,baseline)}${solution}
      <details class="baseline-evidence"><summary>评测详情</summary>
        ${passed||live.issue?check.badge:''}${check.detail}${live.details}${evidence}
      </details>
    </section>`
  }
  return `<details class="preflight"${open?' open':''}><summary>基线报告 · P00</summary>
    <div class="baseline-overview"><div><small>${h(scoreLabel)}</small><strong>${h(score)}</strong><small>${direction}</small></div>
    <div>${runStatus}${check.badge}${!ran&&baseline.valid===false?'<p class="warn">基线评测未通过。</p>':''}</div></div>
    ${!ran&&baseline.valid===false&&baseline.feedback?`<p class="warn">${h(baseline.feedback)}</p>`:''}
    ${Object.hasOwn(record,'localBks')?bksSummary(record,baseline):''}${solution}${check.detail}
    <details class="baseline-evidence"><summary>运行环境与评测明细</summary>${evidence}</details></details>`
}

export function rules(config,plan) {
  if (plan) {
    const review=config.test?`独立测试集 ${h(config.test)}。冻结后主分须严格改善。`:'没有独立测试集，泛化能力未验证。'
    return businessGuards(config,plan)+review
  }
  // Historical result pages don't carry inspection metadata.
  const directions=guards=>Object.entries(guards??{}).map(([name,d])=>h(name)+(d==='min'?' 不增加':' 不减少'))
  const search=directions(config.searchGuards), holdout=directions(config.guards)
  const review=config.test ? `独立测试集 ${h(config.test)}。冻结后主分须严格改善${holdout.length?'，且 '+holdout.join('、'):''}。` :
    '没有独立测试集，泛化能力未验证。'
  return search.length ? '搜索相对开发基线要求 '+search.join('、')+'。'+review : review
}

function holdoutReuse({holdoutReuse: use}) {
  if (!use) return ''
  const matching=use.scope==='project'?'按测试文件内容匹配':'按已解析的测试实例匹配'
  return `<p class="${use.count?'warn':'note'}">本机可见历史中，同一独立测试集已用于 ${h(use.count)} 个实验的复评（${matching}）。${use.count?'反复依据复评结果调参会削弱独立性，最终验收可换一份新的独立测试集。':''}</p>`
}

function holdout(plan) {
  const {config,testCount,testHash,testSha256}=plan
  if (!(config?config.test:testCount)) {
    if (config && (Object.keys(config.searchGuards??{}).length || Object.keys(config.guards??{}).length))
      return `<div class="note">${rules(config,plan)}</div>`
    if (signedPackingGap(plan)) return '<p class="note">仅验证本次固定实例。</p>'
    return '<p class="note">单数据集 · 可下载实验最佳，泛化未验证。</p>'
  }
  const text=config?rules(config,plan):`独立测试集 ${h(testCount)} 例。总分须严格改善，任一例退化就保留基线。`
  return `<div class="holdout">${text}
    <p>${isNativeStudy(plan.study)?'搜索完成后，若出现开发赢家则冻结该版本再复评。':'至少两轮有效迭代且出现开发赢家后，冻结赢家再复评。'}</p>
    ${holdoutReuse(plan)}
    ${plan.study?.holdoutReusedFrom==='B'?'<p>独立测试集与实验 B 共用，C 冻结前保持封存。</p>':''}
    ${testHash||testSha256?details('独立测试集 SHA-256',testHash??testSha256):''}</div>`
}

function selection(plan) {
  return plan.config ? Object.entries(plan.preview??{}).map(([id,text])=>details(id,text)).join('') :
    details('algorithm.py · solve(case)',plan.inputs.algorithm)
}

function proposalPreview(plan) {
  if (!plan.proposalContext) return ''
  return details('只读提案上下文',JSON.stringify(plan.proposalContext,null,2))
}

function qualityEnabled(plan) {
  return plan.config && plan.strategy?.qualitySearch===true
}

function missingProposalPreview(plan) {
  const context=plan.qualityContext
  if ([4,5].includes(context?.version)) return !qualityEnabled(plan) || !phasedSearch(plan) || !plan.promptPreview
  if (qualityEnabled(plan)) {
    const adaptive=plan.strategy.searchMode==='adaptive'
    return context?.version!==(adaptive?3:1) ||
      (adaptive && context?.referenceFormat!=='mechanisms') || !plan.promptPreview
  }
  return plan.study?.algorithmMode==='full' && !plan.promptPreview
}

function qualityPreview(plan) {
  if (!qualityEnabled(plan)) return ''
  const count=plan.qualityContext?.referenceLimit
  const research=plan.researchPolicy===1?
    '<p>提案可记录研究假设和预期，后续结合已完成的开发评测回顾。独立设计不带研究记忆。</p>':''
  const autonomy=plan.qualityContext?.version===5?
    '<p>独立设计仅提供任务契约和必要上下文。其他任务可使用已授权的开发集约束余量与违反量，不发送原始解。</p>':''
  const archived=Number.isInteger(count)?`最多 ${count} 份参考版本`:'参考版本'
  const sync=plan.dispatchPolicy===1?'发送前可在上述名额内补入开发最佳相对父代的代码改动，并附匿名分例失败与首次合规提交耗时。':''
  const spread=plan.dispatchPolicy===1&&plan.strategy.islands>1&&plan.strategy.migrationRate>0?'刷新最佳后可提前迁移。':''
  const source=`后续提案可发送${archived}的授权选区改动、版本来源、开发评分与精简历史反馈。${sync}${spread}`
  const adaptive=plan.strategy.searchMode==='adaptive'
    ?'<p>独立设计可重写授权范围内的算法，仍须遵守接口、资源和硬约束。搜索记忆只引用本实验既往获准的开发集评测、重复和失败摘要。</p>':''
  return `<p>${h(source)}首轮以原版为亲本，后续参考由搜索选择。</p>`+adaptive+autonomy+research+
    '<p>固定评测器、原始数据、独立测试集、原始评测反馈及未授权代码留在本机。</p>'
}

function studyFeedback(plan) {
  if (!plan.study) return ''
  const objective=plan.study.objective==='totalDistance'?
    ' 主分为配送总距离，开发反馈可包含平均逐例距离改善率。':''
  return '<p>登记项目的开发反馈可包含匿名分例的车次、距离、筛选阶段、状态、已评数量和错误代码。路线留在本机。'+objective+'</p>'
}

function scopePreview(plan) {
  const {targets}=plan.config
  const modules=targets.every(id=>id.endsWith('#module'))
  const interfaces=Object.keys(plan.proposalContext?.interfaces??{})
  return facts([
    modules?['可进化 · 整个模块',targets.map(t=>t.split('#')[0]).join('、')]:['可进化范围',targets.join('、')],
    ['只读接口',interfaces.join('、')],
    ['受保护 · 不发送','固定入口、计时器、评测器、原始数据、独立测试集和路线']
  ])+`<p>后续提案还可使用父代和参考版本、历史改动与假设、开发集逐例车次与距离、平台复核的候选求解时间和收敛轨迹、可信基线的算子汇总及失败原因。候选算法自报的运行统计仅在本地展示。</p>
    ${qualityPreview(plan)}
    ${selection(plan)}${proposalPreview(plan)}`
}

export function ruleConflict(meta,config) {
  const fixed=meta.fixedRules??(meta.nativeSearch || meta.reused || meta.bound || meta.designerLocal)
  if (!fixed) return ''
  const expected=meta.draft??meta.config
  const changed=[['goal','优化目标'],['constraints','硬约束']]
    .filter(([key])=>(key!=='goal'||expected.goal) && (config[key]??'').trim()!==(expected[key]??'').trim())
  return changed.length?changed.map(([,label])=>label).join('和')+'已修改，与固定评测规则不一致。请恢复原规则，或在项目中同步修改评测器后重新导入。':''
}

export function problemPresentation(record) {
  const definition=record.experiment??record.config??record.inputs??{}
  const config=record.config??definition
  const business=record.business??{}
  return Object.fromEntries(['description','goal','constraints','soft','interface','restrictions'].map(key=>[
    key,[business[key],definition[key],config[key]].find(value=>typeof value==='string')??''
  ]))
}

function definitionSummary(plan) {
  const view=problemPresentation(plan)
  const rows=[['问题',view.description],['硬约束',view.constraints],['软约束',view.soft]]
  const raw=plan.experiment??plan.config??plan.inputs
  const original=[['问题',raw.description],['目标',raw.goal],['硬约束',raw.constraints],['软约束',raw.soft]]
  const entries=items=>items.filter(([,value])=>value).map(([label,value])=>`<p><b>${label}</b> ${h(value)}</p>`).join('')
  return `<details class="plan-definition"${view.constraints?' open':''}><summary>问题与约束</summary>
    ${entries(rows)}
    ${plan.business?`<details><summary>原始项目定义</summary>${entries(original)}</details>`:''}
  </details>`
}

function selftestSummary({config,selftestGate:gate,selftest}) {
  if (!config && !gate) return ''
  if (!gate || gate.status==='untested') return '<p class="note">评测器正反例自测尚未运行。</p>'
  const rows=gate.status===selftest?.status?selftest.rows:[]
  return `<details class="check-detail" ${gate.blocked?'open':''}>
    <summary>评测器自测 · ${h(gate.status==='passed'?'通过':'待处理')}</summary>
    <p>${h(gate.status==='passed'?'当前实验的正反例自测已通过。':selftestGateMessage(gate))}</p>
    ${rows?.length?`<ul>${rows.map(row=>`<li>${h(testRowText(row))}</li>`).join('')}</ul>`:''}
  </details>`
}

function concurrency(plan) {
  if (plan.candidateWorkers!==2) return ''
  const solve=plan.solveSlots===2?'可同时求解 2 个候选。':
    plan.solveSlots===1&&plan.study?.workers?`每次求解 1 个候选，批内 ${h(plan.study.workers)} 例并行。`:
    plan.solveSlots===1 || plan.config?.solverSeconds || plan.config?.environment || plan.trustedBenchmark?'限时求解依次执行。':''
  return `<p>最多 2 份提案并行，先完成先入库。${solve}已发请求均计次。</p>`
}

export function launchIssue(plan) {
  if (plan.selftestGate?.status==='restricted') return '旧版仅支持本地预检'
  if (plan.selftestGate?.blocked) return '自测通过后才能启动'
  if (!plan.baseline?.valid || !Number.isFinite(plan.baseline.score)) return '请先通过基线评测'
  const b=plan.baseline
  if (b.searchGuard?.failures?.length || plan.developmentChecks?.P00?.passed===false ||
      plan.preflight?.feasibility?.status==='failed' || b.artifacts?.feasibility?.passed===false ||
      (plan.study && b.artifacts?.instances?.some(c=>c.valid===false)))
    return '基线未通过业务约束检查，请查看评测详情。'
  if (missingProposalPreview(plan) || typeof plan.promptPreview!=='string' || !plan.promptPreview.trim())
    return '首轮请求校验失败，请重新预检。'
  if (!Object.keys(plan.preview??{}).length ||
      plan.config.targets?.some(key=>typeof plan.preview[key]!=='string')) return '可改代码预览不完整，请重新预检。'
  if (!plan.ticket || !plan.token || !['codex','qoder'].includes(plan.provider) ||
      !Number.isInteger(plan.limit) || plan.limit<1 ||
      !Number.isInteger(plan.strategy?.seconds) || plan.strategy.seconds<0) return '启动计划不完整，请重新预检。'
  return ''
}

function launchPreview(plan) {
  const provider={codex:'Codex',qoder:'Qoder'}[plan.provider]??'供应商待确认'
  const seconds=plan.strategy?.seconds
  const duration=seconds===0?'不限':seconds && seconds%60===0?seconds/60+' 分钟':seconds?seconds+' 秒':'待确认'
  const references=plan.qualityContext?.referenceLimit
  const feedback=plan.study?.algorithmMode==='full'?
    '可包含匿名分例指标、约束余量、求解耗时、收敛轨迹与失败原因。':
    '可包含开发分、约束余量、求解耗时和失败原因。'
  return `<details class="launch-preview"><summary>查看发送范围</summary>
      <p><b>${h(provider)}</b> · 搜索上限 ${h(duration)} · 最多请求 ${h(plan.limit??'—')} 次（失败计次）</p>
      <p>请确认代码和反馈不含敏感信息。后续请求可引用本次实验的授权改动、假设和评测摘要${Number.isInteger(references)?'，每次最多参考 '+references+' 个版本':''}。${feedback}</p>
      <h3>可修改代码</h3>${selection(plan)}
      ${proposalPreview(plan)}
    </details>`
}

export function prepared(plan,busy,detail='',solution='') {
  const {config}=plan
  const params=plan.inputs??plan
  const warning=!isNativeStudy(plan.study) && (config?.test || plan.testCount) && (params.limit<2 || params.strategy?.iterations<2)
    ?'<p class="warn">当前预算或迭代上限不足两轮，无法独立复评。</p>':''
  const blocked=plan.selftestGate?.blocked===true
  if (!config) return `<section class="plan-page">
    <div class="heading"><h1>预检与基线</h1><button type="button" class="secondary" data-act="edit">修改输入</button></div>
    ${selftestSummary(plan)}${baselineReport(plan,true,detail,solution)}${warning}
    <section class="authorization">
      <button type="button" class="primary" data-act="confirm" ${busy||blocked?'disabled':''}>${busy?'已有实验运行中':'核对并启动进化'}</button>
    </section>
  </section>`
  const issue=launchIssue(plan)
  const details=(blocked?'':selftestSummary(plan))+businessGuards(config,plan)+launchPreview(plan)
  return `<section class="plan-page">
    ${baselineReport(plan,true,detail,solution,{issue,details})}
    ${config.test && plan.holdoutReuse?.count?holdoutReuse(plan):''}${warning}
    ${blocked?selftestSummary(plan):''}
    ${issue?`<p role="alert" class="warn">${h(issue)} 请返回「实验定义」核对并修正。</p>`:
      `<p role="status" data-launch-busy class="warn"${busy?'':' hidden'}>已有实验运行中，结束后可开始进化。</p>`}
    <div class="plan-start"><button type="button" class="primary" data-act="start"${issue||busy?' disabled':''}>开始进化</button></div>
  </section>`
}

export function confirmation(plan) {
  const config=plan.config??plan.inputs
  const params=plan.inputs??plan
  const view=problemPresentation(plan)
  const full=plan.study?.algorithmMode==='full'
  const feedback=qualityEnabled(plan)?'状态和分数。触发搜索硬约束时可含违规标记和观测分数':
    plan.proposalContext?'状态和分数。触发搜索硬约束时可含指标名、实测值与限值':
    '状态、分数和评测反馈前 240 字'
  const scope=plan.config ?
    `入口 ${h(config.entry)}、方向、提案与亲本编号、亲本选区名称和源码、开发分，以及最近最多 8 条开发反馈（${feedback}）。` :
    '方向、提案与亲本编号、剩余次数、亲本算法源码与得分，以及最近最多 8 条反馈（状态、分数和改进思路）。'
  const protectedData=full?'' : plan.study?
    '评测器、数据文件和其他评测产物留在本机。':'评测器、数据文件和评测产物留在本机。'
  const provider=plan.provider==='qoder'?'Qoder':'Codex'
  return `<p>主分${config.direction==='min'?'越低越好':'越高越好'}。模型请求失败计次。</p>
    ${summary(params,plan)||`<p>最多调用 ${provider} ${h(params.limit)} 次。</p>`}${concurrency(plan)}${holdout(plan)}
    ${plan.datasetSha256?details('开发集 SHA-256',plan.datasetSha256):''}
    <h2>发送给 ${provider}</h2><p>${h(view.goal)}</p>
    ${view.constraints || view.soft || plan.business?definitionSummary(plan):`<p>${h(view.description)}</p>`}
    ${full?scopePreview(plan):`<p>${scope}</p>${studyFeedback(plan)}${qualityPreview(plan)}${selection(plan)}${proposalPreview(plan)}`}
    <p class="warn">${protectedData}请确认源码和反馈不含敏感信息。</p>`
}
