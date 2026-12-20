import {displayObjective,signedPackingGap} from './curve.js'
import {phasedSearch,strategyInput} from './strategy.js'
import {baselineReport,confirmation,launchIssue,problemPresentation} from './preflight.js'
import {studyBaseline} from './gh-results.js'
import {details, h, icon} from './ui.js'
import {management, trash, projectRecord, runLink} from './gallery.js'

const destinations = [
  ['new','新建实验'], ['history','实验记录']
]

async function globalSettings() {
  const dialog=document.createElement('dialog')
  dialog.id='global-limits'
  dialog.setAttribute('aria-labelledby','limits-heading')
  dialog.innerHTML=`<form>
    <h2 id="limits-heading">全局设置</h2>
    <div data-fields></div>
    <p role="status">正在读取…</p>
    <div class="actions"><button type="button" class="secondary">取消</button>
      <button type="submit" class="primary" disabled>保存</button></div>
  </form>`
  const form=dialog.querySelector('form')
  const status=dialog.querySelector('[role="status"]')
  const save=form.querySelector('[type="submit"]')
  form.querySelector('[type="button"]').onclick=()=>dialog.close()
  dialog.onclose=()=>dialog.remove()
  document.body.append(dialog)
  dialog.showModal()
  async function request(values) {
    const response=await fetch('/api/concurrency', values ? {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)
    } : {cache:'no-store'})
    if (!response.headers.get('content-type')?.includes('application/json')) throw Error('请检查工作台服务版本')
    const data=await response.json()
    if (!response.ok) throw Error(data.error||'无法读取并发设置')
    return data
  }
  const fields=[
    ['experiments','同时运行的实验数'],
    ['proposals','同时生成的提案数'],
    ['solves','同时求解的候选版本数']
  ]
  try {
    const {limits,maximum}=await request()
    if (!dialog.open) return
    form.querySelector('[data-fields]').innerHTML=fields.map(([key,label])=>
      `<label>${label}<input type="number" name="${key}" value="${h(limits[key])}" min="1" max="${h(maximum[key])}" required></label>`
    ).join('')
    status.textContent='所有实验共用这些上限。调低上限不会中断已开始的任务。'
    save.disabled=false
  } catch (e) { status.textContent=e.message }
  form.onsubmit=async event=>{
    event.preventDefault()
    if (save.disabled) return
    save.disabled=true
    try {
      const data=await request(Object.fromEntries(fields.map(([key])=>[key,form.elements[key].valueAsNumber])))
      document.dispatchEvent(new CustomEvent('limits-changed',{detail:data}))
      dialog.close()
    } catch (e) { status.textContent=e.message; save.disabled=false }
  }
}

export function header(section, status = '') {
  const bar = document.querySelector('#bar')
  if (!bar.querySelector('.primary-nav')) {
    bar.innerHTML = `<div class="brand">
      <svg viewBox="0 0 30 30" aria-hidden="true">
        <path d="M5 20 11 9l5 8 4-6 5 9M5 23h20" stroke="currentColor" fill="none" stroke-width="1.8"/>
        <circle cx="11" cy="9" r="2.5"/><circle cx="16" cy="17" r="2.5"/><circle cx="20" cy="11" r="2.5"/>
      </svg>Algo RSI</div>
      <div class="primary-nav" role="navigation" aria-label="主导航">
        ${destinations.map(([key,label])=>`<a href="${key==='new'?'/projects':'/#'+key}" data-page="${key}">${label}</a>`).join('')}
      </div><span class="mode"></span>
      <button type="button" id="concurrency-settings" aria-haspopup="dialog">全局设置</button>
      <button type="button" id="copilot-toggle" aria-expanded="true" aria-controls="run"></button>`
    bar.querySelector('#concurrency-settings')?.addEventListener('click',globalSettings)
  }
  const toggle=bar.querySelector('#copilot-toggle')
  const studio=document.querySelector('#studio')
  const sidebar=section==='history' && location.pathname==='/projects'?'侧栏':'助手'
  const syncToggle=folded=>{
    toggle.textContent=(folded?'展开':'收起')+sidebar
    toggle.setAttribute('aria-expanded',String(!folded))
  }
  toggle.hidden=!studio
  if (studio) {
    toggle.onclick=()=>syncToggle(studio.classList.toggle('folded'))
    syncToggle(studio.classList.contains('folded'))
  }
  for (const link of bar.querySelectorAll('[data-page]')) {
    if (link.dataset.page===section) link.setAttribute('aria-current','page')
    else link.removeAttribute('aria-current')
  }
  bar.querySelector('.mode').textContent = status
  document.title = 'Algo RSI · ' + (status || destinations.find(([key])=>key===section)[1])
}

// The old hash URLs still own the catalog and saved upload records.
export function catalogPage(hash) {
  if (hash==='#history' || hash.startsWith('#run/')) return 'history'
  return null
}

export function historyList(uploads, registered, statuses) {
  const rows = uploads.records.map(row=>({
    key:"upload:"+row.id, active:row.id===uploads.active, title:row.goal, id:row.id, date:row.createdAt, source:row.baselineOnly?'仅基线':row.mode==='qoder'?'Qoder':'Codex',
    state:row.id===uploads.active?'运行中':statuses[row.status] ?? row.status,
    link:'#run/'+encodeURIComponent(row.id)
  }))
  for (const run of uploads.projectRecords ?? []) {
    rows.push({
      key:"project:"+run.id, active:run.id===uploads.otherActive || run.status==="running",
      canFeature:run.status==='completed' && run.canFeature, published:!!run.featuredRank,
      ...projectRecord(run), rank:run.featuredRank, id:run.id, date:run.createdAt,
      state:statuses[run.status] ?? run.status,
      link:runLink(run.id)
    })
  }
  for (const key of registered?.records ?? []) {
    const meta=registered.history[key]
    if (key==='demo' && meta.runId==='ee2b14c40e544a08878181a7700909fb') continue
    const project=registered.projects.find(p=>p.id===meta.scenario)
    rows.push({
      key:key==='demo'?null:'legacy:'+key, active:key===registered.active, title:project?.title ?? meta.scenario ?? '本地项目', id:meta.runId, date:meta.createdAt,
      source:meta.mode==='fixture'?'固定样例':'Codex',
      state:key===registered.active?'运行中':'历史记录',
      link:'/examples?record='+encodeURIComponent(key)
    })
  }
  rows.sort((a,b)=>(a.rank??Infinity)-(b.rank??Infinity) || Number(Boolean(b.feature))-Number(Boolean(a.feature)) ||
    (Date.parse(b.date)||0)-(Date.parse(a.date)||0))
  const removed=[]
  const visible=rows.filter(row=>!row.archive).map(row=>{
    const meta=row.key && uploads.catalog?.[row.key]
    const title=meta?.title??row.title
    if (meta?.removed && !row.active) {
      if (!meta.purged) removed.push({key:row.key,title})
      return ''
    }
    const featured=row.canFeature&&!row.active?(meta?.featured??row.published):undefined
    return `<div class="record-item${row.feature?' gallery-feature':''}">
      <a class="record-row" href="${h(row.link)}">
        <span><b>${h(title)}</b><small>${h(row.source)}${row.result?' · '+h(row.result):' · '+h(row.id.slice(0,8))}</small></span>
        <span class="record-status">${h(row.state)}</span>${icon('jump')}</a>
      ${row.key?management(row.key,title,row.active,featured):''}</div>`
  }).join('')
  return `<div class="page-title"><h1>实验记录</h1></div>
    <div class="sheet catalog-list">${visible||'<p>还没有实验记录。</p>'}${trash(removed)}</div>`
}

// Both import forms use one explicit confirmation for the measured plan.
const $=id=>document.getElementById(id)

export function budget() {
  return {strategy:strategyInput(),limit:$('limit').valueAsNumber}
}

export function remember(plan) {
  const view=plan.experiment
  const base=plan.baseline
  return {view,baseline:{score:base.score,metrics:base.metrics??{}}}
}

export function steps(stage, available, reason='') {
  const names=['实验定义','预检与基线','进化过程','实验结果']
  return '<ol class="flow" aria-label="实验步骤">'+names.map((name,i)=>{
    const current=i===stage?' aria-current="step"':''
    if (!available) return '<li'+current+'>'+name+'</li>'
    const disabled=available.includes(i)?'':reason?' disabled aria-describedby="stage-availability"':' disabled'
    return `<li${current}><button type="button" data-stage="${i}"${disabled}>${name}</button></li>`
  }).join('')+'</ol>'+(reason?`<p id="stage-availability" class="note">${h(reason)}</p>`:'')
}

export function showStep(stage,available,reason) {
  const host=document.querySelector('article')
  host.querySelector('.flow')?.remove()
  host.querySelector('#stage-availability')?.remove()
  host.insertAdjacentHTML('afterbegin',steps(stage,available,reason))
}

// A read-only projection. Never use live preset values or render raw input objects.
function frozenFacts(rows) {
  return `<dl class="check-facts">${rows.filter(Boolean).map(([label,value,wide])=>
    `<div${wide?' class="wide"':''}><dt>${h(label)}</dt><dd>${h(value==null||value===''?'未记录':value)}</dd></div>`).join('')}</dl>`
}

function frozenTasks(record) {
  const q=record.qualityContext
  if (phasedSearch(record)) {
    return '按进展和剩余预算调整。深入 / 创新 / 组合 / 独立设计的各阶段初始权重（%）\n'+
      '广泛探索 20 / 30 / 15 / 35　深入优化 50 / 20 / 20 / 10\n'+
      '突破停滞 15 / 30 / 20 / 35　精细收敛 70 / 10 / 15 / 5'
  }
  if (record.strategy?.searchMode==='adaptive' && q?.version===3 &&
      q.referenceLimit===4 && q.referenceFormat==='mechanisms') {
    return '每 20 次尝试分配深入 8 次、创新 5 次、分支组合 3 次、独立设计 4 次'
  }
}

function frozenSearch(record,s) {
  const q=record.qualityContext
  const mode={adaptive:'自适应搜索',native:'OpenEvolve 原生采样'}[s.searchMode]??
    (s.searchMode || (s.qualitySearch?'质量搜索':s.iterations?'经典搜索':null))
  const pct=v=>Number.isFinite(v)?v+'%':null
  return frozenFacts([
    ['搜索方式',mode],['搜索种子',s.seed],['岛屿数',s.islands],['种群容量',s.population],
    ['精英档案容量',s.archive],['特征分箱',s.bins],['探索',pct(s.exploration)],
    ['精英利用',pct(s.exploitation)],['加权采样',pct(s.weighted)],
    ['迁移间隔（代）',s.migrationInterval],['迁移比例',pct(s.migrationRate)],
    record.dispatchPolicy===1 && s.islands>1 && s.migrationRate>0 && ['迁移时机','按周期迁移，刷新最佳后可提前',true],
    record.dispatchPolicy===1 && s.islands>2?['选岛','优先覆盖各岛，允许跟进新最佳后补位']:['单独跟进新最佳',s.followNewBest?'开启':s.iterations?'关闭':null],
    q && ['参考程序上限',q.referenceLimit],q && ['上下文版本',q.version],
    q?.referenceFormat && ['参考形式',q.referenceFormat==='mechanisms'?'算法机制':q.referenceFormat],
    ['设计任务分配',frozenTasks(record),true]
  ])
}

export function frozenDefinition(record) {
  const upload=!record.config && record.inputs
  const cfg=record.experiment??record.config??record.inputs
  const problem=problemPresentation(record)
  const s=record.strategy??upload?.strategy??{}
  const study=record.study, env=cfg.environment, base=record.baseline?.artifacts
  const benchmark=base?.benchmark
  const dataset=(name,count)=>[name,Number.isInteger(count)?`${count} 例`:null].filter(Boolean).join(' · ')
  const holdout=upload?(record.testCount===0?'未配置':dataset(upload.testFormat?.toUpperCase(),record.testCount)):
    cfg.test===''?'未配置':dataset(cfg.test,record.testReport?.baseline?.artifacts?.instances?.length)
  const directions={min:'越低越好',max:'越高越好'}
  const objective=displayObjective(record)
  const packing=signedPackingGap(record)
  const score=packing?(cfg.direction==='min'?'带符号 GAP（%）':'半径总和'):objective.metric?'主分':objective.label
  const guards=values=>values && (Object.entries(values).map(([metric,d])=>
    metric+(d==='min'?' 不增加':' 不减少')).join('、')||'未配置')
  const checks=Array.isArray(base?.feasibility?.checks)?base.feasibility.checks.filter(v=>typeof v==='string').join('、'):null
  const title=record.displayTitle??cfg.title
  const limit=study?.seconds??env?.solverSeconds??cfg.solverSeconds??benchmark?.seconds
  const legacyClock=packing && cfg.description?.match(/\d+ CPU 秒、\d+ 墙钟秒/)?.[0]
  const target=s.target===null?'未设置':Number.isFinite(s.target)?
    (cfg.direction==='min'?'≤ ':cfg.direction==='max'?'≥ ':'')+s.target:null
  const weights=Object.entries(record.modelPolicy?.weights??{})
  const total=weights.reduce((sum,[,v])=>sum+v,0)
  const policy=weights.map(([name,v])=>name+' '+v+(total===100?'%':' 权重')).join(' · ')
  const hashes=[['快照 SHA-256',record.snapshot],['开发集 SHA-256',record.datasetSha256],
    ['独立测试集 SHA-256',record.testSha256??record.testHash],['依赖文件 SHA-256',env?.wheelFilesSha256]]
  return `<div class="frozen-definition">
    <div class="page-title"><div><h1>实验定义</h1>${title?h(title)+' · ':''}冻结记录</div>
      ${upload||record.showcase?'':'<button type="button" class="secondary" data-frozen-reuse>基于此配置新建实验</button>'}</div>
    <h2>问题与目标</h2>
    ${frozenFacts([
      ['问题描述',problem.description,true],
      ['优化目标',problem.goal,true],
      (problem.constraints||checks) && ['硬约束',problem.constraints||checks,true],
      problem.soft && ['软约束',problem.soft,true],
      !upload && ['搜索保护 · 相对开发集基线',guards(cfg.searchGuards)],
      cfg.test && ['复评保护 · 相对独立测试集基线',guards(cfg.guards)],
      cfg.test && ['独立复评',upload?'冻结后逐例无退化且总分严格改善':'冻结后主分须严格改善']
    ])}
    <h2>输入与可进化范围</h2>
    ${frozenFacts([
      ['开发集',upload?dataset(upload.format?.toUpperCase(),record.count):
        dataset(cfg.development,base?.instances?.length)],['独立测试集',holdout],
      ['可进化范围',cfg.targets?.join('、'),true]
    ])}
    <details><summary>评分、接口与运行条件</summary>${frozenFacts([
      ['主分',[score,directions[cfg.direction]].filter(Boolean).join(' · ')],
      objective.metric && ['业务指标',[objective.label,directions[objective.direction]].filter(Boolean).join(' · ')],
      record.localBks?['本地参考值 BKS',record.localBks.value]:
        !Object.hasOwn(record,'localBks') && packing && ['本地参考值 BKS',record.baseline.metrics.bks],
      problem.interface && ['输入与输出',problem.interface,true],
      problem.restrictions && ['运行条件',problem.restrictions,true],
      ['求解入口',cfg.entry],['评测器',upload?record.experiment?.evaluator:cfg.evaluator],
      cfg.checker && ['检查器',cfg.checker]
    ])}</details>
    ${record.business?`<details><summary>原始项目定义</summary>${frozenFacts([
      ['问题描述',cfg.description,true],['优化目标',cfg.goal,true],
      cfg.constraints && ['硬约束',cfg.constraints,true],cfg.soft && ['软约束',cfg.soft,true],
      cfg.interface && ['输入与输出',cfg.interface,true],cfg.restrictions && ['运行条件',cfg.restrictions,true],
    ])}</details>`:''}
    <h2>预算与停止条件</h2>
    ${frozenFacts([
      ['单次求解时限',Number.isFinite(limit)?limit+' 秒':legacyClock||null],
      ['搜索总时长',s.seconds===0?'不限':Number.isFinite(s.seconds)?s.seconds+' 秒':null],
      [record.mode==='offline'?'受控提案上限':'调用上限（含失败）',record.limit??upload?.limit],
      ['有效迭代上限',s.iterations],['连续未改善早停',s.patience===0?'关闭':s.patience?s.patience+' 轮':null],
      ['达标停止 · 主分',target]
    ])}
    <h2>进化策略</h2>${frozenSearch(record,s)}
    <h2>模型与运行环境</h2>
    ${frozenFacts([
      ['模型供应商',record.mode==='qoder'?'Qoder':record.mode==='codex'?'Codex':null],['请求模型策略',policy||record.model,true],['模型采样种子',record.modelPolicy?.seed],
      ['求解种子',study?.seed??benchmark?.seed],['Python',env?.python??record.preflight?.python],
      record.candidateWorkers && ['提案并发上限',record.candidateWorkers],
      record.solveSlots && ['同时求解的候选上限',record.solveSlots],
      study && ['批内并行实例数',study.workers],study && ['各阶段累计实例数',study.stages?.join(' → ')],
      env && ['环境协议',env.protocol],env?.threads && ['数值库线程数',env.threads],
      ['依赖声明',cfg.dependencies?.join('、')],['冻结依赖',env?.dependencies?.join('、')||benchmark?.dependency]
    ])}
    ${hashes.some(([,value])=>value)?`<details><summary>核对内容摘要</summary>${frozenFacts(hashes.filter(([,v])=>v))}</details>`:''}
    ${upload||record.showcase?'':'<div data-frozen-source></div>'}</div>`
}

export function frozenBaseline(record) {
  const base=record.baseline
  const detail=record.study ? studyBaseline(record) :
    (base.scores?.length?details('开发集逐例得分',base.scores):'')+
    (Object.keys(base.metrics??{}).length?details('开发集指标',base.metrics):'')
  return `<h1>预检与基线</h1><p>启动时保存的评测证据</p>${baselineReport(record,true,detail)}`
}

export function authorization(plan) {
  if (!plan) throw Error('请先预检并评测基线')
  if (plan.selftestGate?.blocked) throw Error('请修正并通过当前实验的评测器自测')
  const limit=plan.inputs?.limit??plan.limit
  $('consent').checked=false
  $('confirm-limit').value=''
  $('large').hidden=limit<=4
  document.querySelector('[data-act="start"]').disabled=true
  $('summary').innerHTML=confirmation(plan)
  $('authorization').showModal()
  $('summary').scrollTop=0
}

// Rendering a plan authorizes nothing. Only its own start button can consume it.
let launch=null
function launchKey(plan) {
  const {ticket,token,provider,limit,strategy,config,promptPreview,preview,proposalContext}=plan
  return JSON.stringify([ticket,token,provider,limit,plan.localBks,strategy,config,promptPreview,preview,proposalContext])
}

export function clearLaunch() {
  if (launch) launch.button.disabled=true
  launch=null
}

export function bindLaunch(plan) {
  clearLaunch()
  const button=document.querySelector('[data-act="start"]')
  if (button && !button.disabled && !launchIssue(plan)) launch={plan,button,key:launchKey(plan)}
}

export function setLaunchActivity(plan,index) {
  if (!launch || launch.plan!==plan || launch.key!==launchKey(plan) || launchIssue(plan)) return
  const cap=index.limits?.experiments
  const count=index.activeIds?.length
  const busy=!!index.otherActive || (cap && count!=null ? count>=cap : !!index.active)
  launch.busy=busy
  launch.button.disabled=busy
  const warning=document.querySelector('[data-launch-busy]')
  if (warning) {
    warning.hidden=!busy
    if (busy && cap) warning.textContent=index.otherActive?'其他工作模式正在运行实验。':
      '并行实验已达上限（'+count+'/'+cap+'），可在全局设置调整。'
  }
}

export function authorized(plan,event) {
  const limit=plan?.inputs?.limit??plan?.limit
  if (plan?.config) return !!launch && !launch.busy && launch.plan===plan && !launchIssue(plan) &&
    event?.isTrusted===true && event.type==='click' && event.target===launch.button &&
    launch.button===document.querySelector('[data-act="start"]') && !launch.button.disabled &&
    launch.key===launchKey(plan)
  return !!limit && !plan.selftestGate?.blocked && $('authorization').open && $('consent').checked &&
    (limit<=4 || $('confirm-limit').valueAsNumber===limit)
}

export function grant(plan,event) {
  if (!authorized(plan,event)) {
    if (plan?.config) clearLaunch()
    throw Error('请核对本次调用上限并授权')
  }
  if (plan.config) clearLaunch()
  const {ticket,token}=plan, limit=plan.inputs?.limit??plan.limit
  return {ticket,confirm:token,consent:true,...(plan.config?{confirmProvider:plan.provider}:{}),...(limit>4?{confirmLimit:limit}:{})}
}

export function preflightError(error) {
  const node=$('error')
  node.innerHTML='<strong>预检未通过</strong>　'+h(error.message.replace(/^预检未通过\s*·\s*/,''))+
    ' <button type="button" class="link">修改输入</button>'
  node.querySelector('button').onclick=()=>{
    node.hidden=true
    $('create').scrollIntoView({block:'start'})
  }
  node.hidden=false
  node.scrollIntoView({block:'nearest'})
}

export function splitOptions(split) {
  if (split) return `<div class="set-options">评测集 ${h(split.developmentCount)} 例 · 测试集 ${h(split.testCount)} 例
    <button type="button" class="link" data-unsplit>撤销划分</button></div>`
  return `<details class="set-options"><summary>从评测集划分测试集</summary>
    <div><label>留出末尾 <input id="reserve-count" type="text" inputmode="numeric" value="1" maxlength="7" autocomplete="off"> 例</label>
      <button type="button" class="secondary" data-split>划分</button></div>
    <small>按原顺序划分。单实例可直接预检。</small></details>`
}

export async function splitDataset(text,format,upload) {
  const value=$('reserve-count').value.trim()
  if (!/^[1-9]\d*$/.test(value)) throw Error('请输入要留出的实例数')
  const response=await fetch('/api/datasets/split',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({text,format,count:Number(value),upload})})
  const result=await response.json()
  if (!response.ok) throw Error(result.error || '无法划分，请检查数据')
  return result
}
