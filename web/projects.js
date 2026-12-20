import {featuredProjects} from './gallery.js'
import {reportProject,reportIssue,syncIntake,metricName,scoreRule,lockedExecution} from './intake.js'
import {mountTests,offerTests,resetTests,selftestGateMessage,testBeforePlan,testExamples,testReport,testsRunning} from './selftest.js'
import {closeCopilot,refreshCopilotState,openAssistant,checkMode,setCheckMode,loadDraft} from './assistant.js'
import {businessGuards, h, icon, option} from './ui.js'
import {sourceViewer,reuseNotice} from './frozen-source.js'
import {splitOptions,splitDataset,bindLaunch,setLaunchActivity,clearLaunch,authorized,budget,grant,preflightError,remember,showStep,steps,header,frozenDefinition,frozenBaseline} from './workbench.js'
import {configure,configureSolve,solveConfig} from './strategy.js'
import {revealSelection} from './lineage.js'
import {mountExploration,setExplorationTab} from './exploration.js'
import {versionStory} from './research.js'
import {ruleConflict} from './preflight.js'
import {mountStudy} from './gh-results.js'
import {
  choices, inspectionRow, planPage, fileTree, guard, ledger, outcome, readFolder,
  replayFor, sourcesList, versions, vehicleWarning
} from './project-views.js'

const $=s=>document.querySelector(s)
const form=$('#create')
const params=new URLSearchParams(location.search)
const run=params.get('run')
const renderSource=sourceViewer(api)
const ticket=params.get('draft')
if (ticket) history.replaceState(null,'','/projects')
const configFields=['title','description','goal','direction','entry','evaluator','development','test','constraints','soft']
const optionalProblemFields=['constraints','soft']
const state={meta:null,selected:new Set(),index:null,busy:false,plan:null,record:null,pick:null}
const interacting=()=>$('#curve [data-dragging], #lineage [data-dragging]')
let timeout

// Keep the uploaded files in this page only. Restoration rechecks the original
// source and never resubmits a test, a plan or an authorization.
async function api(path,body) {
  if (path==='inspect') {
    state.draftId??=crypto.randomUUID().replaceAll('-','')
    const meta=await request(path,{...body,draftId:state.draftId})
    if (!state.meta) {
      state.origin={source:body,stamp:meta.draftStamp}
      state.uploadItems=null
    }
    state.working=body
    return meta
  }
  if (!['plan','selftest','start'].includes(path) || !state.meta?.draftStamp)
    return request(path,body)
  const before=state.meta
  try {
    return await request(path,path==='start'?body:{...body,draftId:state.draftId})
  } catch (e) {
    if (e.status!==410 || state.meta!==before) throw e
    $('#trusted').checked=false
    state.plan=state.last=null
    clearLaunch()
    invalidateTests()
    let source=state.origin.source
    if (state.uploadItems) {
      try { source={files:(await readFolder(state.uploadItems)).files} }
      catch {
        const message='原目录的文件已变化或无法读取，请重新选择项目文件夹。'
        error(message)
        throw Error(message)
      }
    }
    let restored
    try {
      restored=await request('inspect',{...source,draftId:state.draftId,restore:state.origin.stamp})
      if (before.draftStamp!==state.origin.stamp) {
        restored=await request('inspect',{...state.working,draftId:state.draftId,restore:before.draftStamp})
      }
    } catch (issue) {
      error(issue.message)
      throw issue
    }
    if (state.meta!==before) throw Error('请核对当前项目')
    before.snapshot=restored.snapshot
    const message='已重新核对原项目并保留草稿。请重新授权本机运行，按需重做自测并预检。'
    error(message)
    throw Error(message)
  }
}

async function request(path,body) {
  let response
  try {
    response=await fetch('/api/projects/'+path,body ? {
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    } : {})
  } catch {
    throw Error('连接中断。若刚提交启动请求，请先核对实验记录。')
  }
  const result=await response.json()
  if (!response.ok) throw Object.assign(Error(result.error || '请求失败，请稍后重试'),{status:response.status})
  return result
}

function error(message) {
  $('#error').textContent=message
  $('#error').hidden=!message
  if (message) $('#error').scrollIntoView({block:'nearest'})
}

function notice(message) {
  clearTimeout(timeout)
  $('#notice').textContent=message
  $('#notice').hidden=!message
  timeout=setTimeout(()=>$('#notice').hidden=true,3200)
}

async function task(fn,...args) {
  if (state.busy) return
  state.busy=true
  error('')
  document.body.setAttribute('aria-busy','true')
  const controls=[$('#source'),$('#folder'),$('fieldset'),$('#trusted'),$('#plan')]
  for (const el of controls) el.disabled=true
  try {
    await fn(...args)
  } catch (e) {
    if (fn===plan) {
      if (/求解器?入口|评测集|测试集/.test(e.message)) $('#source-options').open=true
      if (/保护指标|指标名|guard/i.test(e.message) && !$('#guard-settings').hidden) openGuards()
      const mismatch=e.message.match(/评测器实际返回的(?:主分方向|优化方向)为 (min|max)，与实验定义冲突/)
      if (mismatch) e=new Error('优化方向冲突，评测器实际返回'+(mismatch[1]==='min'?'最小化':'最大化')+'。请核对实验定义与评测器。')
      preflightError(e)
      if (mismatch && state.meta && !(state.meta.reused || lockedExecution(state.meta) || state.meta.bound)) {
        invalidateTests()
        state.last=null
        showScoreRule(state.meta,false,mismatch[1])
      }
      if (state.meta) review(e.message)
    }
    else error(e.message)
  } finally {
    state.busy=false
    for (const el of controls) el.disabled=false
    $('#plan').disabled=!state.index?.available
    $('#plan').textContent='预检并评测基线'
    document.body.removeAttribute('aria-busy')
    syncReview()
    refreshCopilotState()
  }
}

function viewFile(path) {
  if (state.meta?.reused && !Object.hasOwn(state.meta.files,path)) return notice('该文件仅在本机用于评测。')
  state.file=path
  for (const el of $('#paths').querySelectorAll('[data-file]')) {
    el.setAttribute('aria-pressed',String(el.dataset.file===path))
  }
  $('#filename').textContent=path
  $('#source-text').textContent=state.meta.files[path]??''
  $('#source-text').scrollTop=0
  showTargets()
}

function targetLabel(id) {
  const [kind,name]=id.split('#')[1].split(':')
  return kind==='module'?'整个模块':(kind==='function'?'函数 ':'代码块 ')+name
}

function scopeLocked(meta) {
  return meta.bound || (lockedExecution(meta) && !Array.isArray(meta.allowedTargets))
}

function showTargets() {
  const {meta,file,selected}=state
  const original=initialTargets(meta)
  $('#reset-targets').hidden=scopeLocked(meta) || !original.length ||
    (selected.size===original.length && original.every(id=>selected.has(id)))
  if (scopeLocked(meta)) {
    const here=[...selected].filter(id=>id.split('#')[0]===file)
    $('#targets').textContent=here.length?'可修改 · '+here.map(targetLabel).join('、'):'只读'
    $('#selection').innerHTML=[...selected].map(id=>
      `<span>${h(id.split('#')[0])} · ${h(targetLabel(id))}</span>`
    ).join('')
    return
  }
  $('#targets').innerHTML=choices(meta,file,$('#evaluator').value,selected)
  if (!selected.size) $('#scope-options').open=true
  $('#selection').innerHTML=[...selected].map(t=>
    `<button type="button" data-remove-target="${h(t)}" aria-label="移除 ${h(t)}"><span>${h(t)}</span>${icon('close')}</button>`
  ).join('') || '<small>从文件中勾选允许修改的代码</small>'
}

function protectJudge() {
  const judge=$('#evaluator').value.split(':')[0]
  for (const id of state.selected) {
    if (id.split('#')[0]===judge) state.selected.delete(id)
  }
  showTargets()
}

function guardCount() {
  $('#guard-count').textContent=$('#guards').childElementCount || ''
}

function retry() {
  if (state.sourceId) return task(()=>inspect(state.sourceId))
  $('#folder').click()
}

const formConfig=()=>Object.fromEntries([
  ...configFields.map(k=>[k,$('#'+k).value.trim()]).filter(([key,value])=>value || !optionalProblemFields.includes(key)
    || Object.hasOwn(state.meta?.config??{},key) || $('#'+key).dataset.edited==='1'),
  ...['interface','restrictions'].filter(key=>Object.hasOwn(state.meta?.config??{},key))
    .map(key=>[key,state.meta.config[key]])
])

function syncVehicleRule(current) {
  const hint=$('#guard-hint')
  if (lockedExecution(state.meta)) {
    hint.hidden=true
    return
  }
  const row=[...$('#guards').children].find(el=>el.querySelector('input').value.trim()==='vehicles')
  const search=row?.querySelector('[data-guard-stage=search]').value
  const test=row?.querySelector('[data-guard-stage=test]').value
  const warning=vehicleWarning({...current,description:[current.description,current.constraints].filter(Boolean).join(' '),
    guards:{vehicles:test},searchGuards:{vehicles:search}})
  const key=JSON.stringify([current.goal,current.description,current.constraints,current.test,search,test])
  if (state.confirmedStage!==key) state.confirmedStage=null
  hint.hidden=!warning
  if (!warning) return
  hint.innerHTML=(state.confirmedStage?(search==='min'?'<p>已确认仅在搜索限制车次。</p>':'<p>已确认仅在独立复评限制车次。</p>'):`<p>${h(warning)}</p>`)+
    `<button type="button" data-act="guard-all">${current.test?'搜索与独立复评都限制':'限制搜索车次'}</button>`+
    (current.test&&!state.confirmedStage?'<button type="button" data-act="guard-final">仅独立复评限制</button><button type="button" data-act="guard-search">仅搜索限制</button>':'')
  return key
}

function openGuards() {
  $('#guard-settings').open=true
}

export function readGuards(meta,strict=false) {
  if (lockedExecution(meta)) {
    const {guards,searchGuards={}}=meta.config
    return {guards,searchGuards}
  }
  const guards=Object.create(null), searchGuards=Object.create(null)
  const names=new Set()
  for (const row of $('#guards').children) {
    const name=row.querySelector('input').value.trim()
    const search=row.querySelector('[data-guard-stage=search]').value
    const test=row.querySelector('[data-guard-stage=test]').value
    if (strict && (!name || names.has(name) || (!search&&!test))) {
      openGuards()
      throw Error(!name || names.has(name)?'指标名不能为空或重复':'请为保护指标选择生效阶段')
    }
    if (!name) continue
    names.add(name)
    if (search) searchGuards[name]=search
    if (test) guards[name]=test
  }
  return {guards,searchGuards}
}

const fixedSources=meta=>meta.reused || meta.bound || lockedExecution(meta)

export function datasetOptions(meta) {
  const {development,test}=meta.config
  if (fixedSources(meta)) {
    const count=meta.nativeSearch?.developmentCount
    const scale=Number.isInteger(count) && count>0?' · '+count+' 个实例':''
    return {
      development:[[development||'',development?development+scale:'请选择']],
      test:[[test||'',test||'无']],
    }
  }
  const files=Object.keys(meta.files).filter(name=>
    /\.(json|csv)$/i.test(name) && !/(^|\/)rsi(-checks|-budget)?\.json$/i.test(name) &&
    (name===development || name===test || !/(^|\/)(strategy|sources)\.json$/i.test(name))
  ).sort().map(name=>[name,name])
  return {development:[['','请选择'],...files],test:[['','无'],...files]}
}

function showDatasets(meta) {
  for (const [key,choices] of Object.entries(datasetOptions(meta)))
    $('#'+key).innerHTML=choices.map(([value,label])=>option(value,label)).join('')
}

export function needsSourceReview(meta,current) {
  const {entry,evaluator,development,test}=current
  if (!entry || !development || development===test || entry.split(':')[0]===evaluator?.split(':')[0]) return true
  const original=meta.inspectionConfig??meta.config
  return !!meta.intake?.issues?.some(({field})=>
    ['entry','development','test'].includes(field) && current[field]===original[field])
}

function bksInput() {
  const field=$('#bks')
  if (!field.validity.valid || Math.abs(field.valueAsNumber)>Number.MAX_SAFE_INTEGER) {
    $('#source-options').open=true
    throw Error('请核对已知最佳值 BKS')
  }
  return field.value===''?null:field.valueAsNumber
}

function syncBks() {
  const {meta}=state
  const field=$('#bks'), original=meta.localBks
  const initial=meta.inspectionConfig??meta.config
  const changed=initial.evaluator!==$('#evaluator').value || initial.development!==$('#development').value
  if (!field.dataset.edited) field.value=changed?'':original?.value??''
  const value=field.valueAsNumber
  const known=Number.isFinite(value)
  const hint=$('#bks-origin')
  const sources={manual:'手动填写',project:'项目配置',evaluator:'评测器声明'}
  const fromProject=original && !changed && original.value===value
  hint.hidden=!known
  hint.textContent=known?(fromProject?sources[original.source]:'手动填写')+' · 仅供本机对照':''
  $('#apply-bks').hidden=!known || $('#target').value!=='' || $('#target').validity.badInput
}

$('#apply-bks').addEventListener('click',()=>{
  const field=$('#target')
  if (field.value!=='' || field.validity.badInput || !Number.isFinite($('#bks').valueAsNumber)) return
  field.value=$('#bks').value
  field.dispatchEvent(new Event('input',{bubbles:true}))
  field.focus()
})

function syncReview() {
  if (!state.meta) return
  const current=formConfig()
  syncBks()
  if (needsSourceReview(state.meta,current)) $('#source-options').open=true
  syncVehicleRule(current)
  current.targets=[...state.selected]
  const seconds=$('#seconds').value
  const provider={codex:'Codex',qoder:'Qoder'}[state.index?.provider]??'待核对的供应商'
  $('#provider-limit').textContent=`${provider} 最多发起 ${$('#limit').value||'—'} 次请求`
  const summary=[
    seconds>0?'搜索总时限 '+seconds+' 秒':'搜索总时长不限',
    '调用上限 '+$('#limit').value+' 次',
  ]
  const meta=state.meta
  Object.assign(current,readGuards(meta))
  const rules=$('#business-guards')
  const markup=businessGuards(current,meta,{view:'warnings'})
  if (rules.dataset.rendered!==markup) {
    rules.innerHTML=markup
    rules.dataset.rendered=markup
    rules.hidden=!markup
  }
  const conflict=ruleConflict(meta,current)
  const note=$('#fixed-rule-note')
  note.hidden=!conflict
  note.textContent=conflict
  if ($('#intake-summary')) syncIntake(meta,current,summary.join(' · '))
}

function updateSelftestGate() {
  const node=$('#selftest-gate')
  const gate=testReport()?.selftestGate??state.plan?.selftestGate
  const needsTests=state.meta?.bound && gate?.status!=='passed'
  node.hidden=!gate?.blocked&&!needsTests
  node.textContent=node.hidden?'':selftestGateMessage(gate??{status:'required'})
}

function invalidateTests() {
  state.plan=null
  resetTests(true)
}

function setGuard(metric,mode,stage) {
  const existing=[...$('#guards').children].find(row=>row.querySelector('input').value.trim()===metric)
  const next=guard(metric,stage==='search'?'':mode,stage==='final'?'':mode)
  if(existing)existing.outerHTML=next
  else $('#guards').insertAdjacentHTML('beforeend',next)
  openGuards()
  guardCount()
  invalidateTests()
  if (metric==='vehicles' && mode==='min' && stage!=='both') {
    state.confirmedStage=syncVehicleRule(formConfig())
  }
  syncReview()
}

function useIntent(stage) {
  const status=$('#intent-status')
  if(stage!=='search' && !$('#test').value) {
    status.textContent='请先选择测试集，或仅限制搜索。'
    return
  }
  const metric=$('#intent-metric').value, mode=$('#intent-mode').value
  const goal=$('#goal'),intent=$('#intent-text').value.trim()
  if(intent && !goal.value.includes(intent) && (goal.value+intent).length<998)goal.value=(goal.value+'。'+intent).replace(/^。/,'')
  status.textContent='已更新 '+metric+' 的限制，原评测器保持不变。'
  setGuard(metric,mode,stage)
}

function review(problem='') {
  if (!state.meta) return reportIssue(state.failure||'请选择一个项目文件夹',state.localFiles,retry)
  reportProject(state.meta,key=>{
    if (key==='retry') return retry()
    if (['search','final','both'].includes(key)) return useIntent(key)
    if (key==='preflight') {
      if (!state.selected.size) return focusReviewField('scope')
      const control=$('#trusted').checked?$('#plan'):$('#trusted')
      control.scrollIntoView({block:'center'})
      control.focus({preventScroll:true})
      return
    }
    if (key==='entry'||key==='evaluator') {
      const path=$('#'+key).value.split(':')[0]
      if(path) {
        viewFile(path)
        if ($('#'+key).disabled) return focusReviewField('scope')
      }
    }
    if (key==='assist') return $('#open-assistant').click()
    focusReviewField(key)
  },problem)
  syncReview()
}

export function focusReviewField(key) {
  if (key==='direction' && $('#score-choice').hidden) key='score-rule'
  if (key==='scope') {
    if (state.meta && !state.selected.size && !$('#targets input')) {
      const judge=$('#evaluator').value.split(':')[0]
      const target=(state.meta.allowedTargets??state.meta.targets).find(id=>id.split('#')[0]!==judge)
      if (target) viewFile(target.split('#')[0])
    }
    const panel=$('#scope-options')
    panel.open=true
    const input=$('#targets input:not(:disabled)')??panel.querySelector('summary')
    input.scrollIntoView({block:'center'})
    input.focus({preventScroll:true})
    return
  }
  if (key==='dependencies') key='trusted'
  if (['guards','searchGuards','guard-settings'].includes(key)) {
    if ($('#guard-settings').hidden) key=$('#business-guards').hidden?'constraints':'business-guards'
    else {
      openGuards()
      key='guards'
    }
  }
  const el=document.getElementById(key)
  if (!el) return
  if (el.hidden) return
  const disclosure=el.closest?.('details')
  if (disclosure) disclosure.open=true
  if (['guards','business-guards','score-rule'].includes(el.id)||el.id.startsWith('locked-')) el.tabIndex=-1
  el.scrollIntoView({block:'center'})
  el.focus({preventScroll:true})
}

export function dependencyNotice(meta) {
  return meta.intake?.environment?.error || ''
}

function setupTrust(meta) {
  const error=dependencyNotice(meta)
  $('#trusted').checked=false
  $('#trusted').setCustomValidity(error)
  for (const box of [$('#dependencies'),$('#trial-dependencies')]) {
    box.hidden=!error
    box.textContent=error
    if (error) box.setAttribute('role','alert')
    else box.removeAttribute('role')
  }
  $('#trust-trial').disabled=!!error
}

function dependencies() {
  const env=state.meta.intake?.environment
  if (env?.error) throw Error(env.error)
  if (!env?.dependencies.length) return {}
  if (!$('#trusted').checked) throw Error('请先授权本机隔离运行')
  return {approvedDependencies:env.dependencies}
}

function syncDirection() {
  $('#strategy').dispatchEvent(new CustomEvent('strategy:direction',{detail:{direction:$('#direction').value}}))
}

function showScoreRule(meta,editing=false,actual=null) {
  const rule=actual?{value:'',message:`预检返回的优化方向为${actual==='min'?'最小化':'最大化'}，请核对后重新预检。`}:
    scoreRule(meta,$('#evaluator').value)
  const field=$('#direction')
  const manual=!rule.value
  $('#score-rule').hidden=!manual
  $('#score-rule').textContent=manual?rule.message:''
  $('#score-choice').hidden=!manual
  field.required=manual
  field.disabled=!manual
  if (!editing || !manual) field.value=rule.value
  syncDirection()
}

function setupChecks(meta) {
  setupTrust(meta)
  const data=meta.intake??{}
  const labels=(data.metrics??[]).map(metricName)
  $('#observed').hidden=!labels.length
  $('#observed').textContent=labels.length?'可用指标 · '+labels.join('、'):''
  const checks=data.examples?.length?{'rsi-checks.json':JSON.stringify(data.examples,null,1)}:meta.files
  mountTests($('#judge-tests'),checks,examples=>{
    if (!$('#trusted').checked) {
      $('#trusted').focus()
      throw Error('请先在下方授权本机隔离运行')
    }
    const config=configInput(true)
    if (!config.evaluator) throw Error('请先选择评测器')
    return api('selftest',{snapshot:state.meta.snapshot,config,trusted:true,examples,...dependencies()})
  },updateSelftestGate)
  if (meta.reuse?.checks) {
    $('#judge-tests [data-test-source]').hidden=true
    $('#judge-tests [data-run-tests]').textContent='使用本机原始样例重新自测'
  }
}

export function initialTargets(meta,editing=false) {
  if (!editing && !lockedExecution(meta) && !meta.intake?.configured?.includes('targets')) return []
  return meta.config.targets.filter(t=>(meta.allowedTargets??meta.targets).includes(t))
}

function setup(meta,{skipped,editing=false}={}) {
  state.confirmedStage=null
  setCheckMode('auto')
  const {config,files}=meta
  meta.inspectionConfig??=config
  const names=Object.keys(files).sort()
  const fill=(key,items,empty='请选择')=>{
    $('#'+key).innerHTML=option('',empty)+items.map(x=>option(x,x)).join('')
  }
  meta.bound=meta.bound || files['assistant_judge.py']?.startsWith('# Algo RSI user rules v1\n')===true
  const fixed=fixedSources(meta)
  for (const key of ['entry','evaluator']) {
    const items=fixed?[config[key]].filter(Boolean):meta.intake?.entryOptions?.[key]??[]
    if (fixed) $('#'+key).innerHTML=items.map(x=>option(x,x)).join('')
    else fill(key,items)
  }
  showDatasets(meta)
  for (const key of configFields) {
    const el=$('#'+key)
    el.value=meta.draft?.[key]??config[key]??''
    delete el.dataset.edited
  }
  if (!editing) {
    delete $('#bks').dataset.edited
    $('#constraint-options').open=false
    $('#source-options').open=false
  }
  if (!Array.isArray(config.targets) || !config.guards || typeof config.guards!=='object' ||
      Array.isArray(config.guards)) throw Error('请检查 rsi.json 的 targets 和 guards')
  const searchGuards=Object.hasOwn(config,'searchGuards')?config.searchGuards:{}
  if (!searchGuards || typeof searchGuards!=='object' || Array.isArray(searchGuards))
    throw Error('请检查 rsi.json 的 searchGuards')
  const metricNames=new Set([...Object.keys(config.guards),...Object.keys(searchGuards)])
  const mode=(guards,name)=>Object.hasOwn(guards,name)?guards[name]:''
  if ([...Object.values(config.guards),...Object.values(searchGuards)].some(value=>!['min','max'].includes(value)))
    throw Error('保护指标方向须为 min 或 max')
  const native=!!meta.nativeSearch
  const locked=lockedExecution(meta)
  $('#guards').innerHTML=locked?'':[...metricNames].map(name=>guard(name,mode(config.guards,name),mode(searchGuards,name))).join('')
  $('#guard-settings').open=false
  $('#guard-settings').hidden=locked
  $('#judge-tests').hidden=native
  $('#open-assistant').hidden=native || !!meta.reused
  $('#review-import').hidden=false
  $('#scope-options').open=false
  $('#scope-options summary').textContent=scopeLocked(meta)?'查看项目源码':'查看或修改范围'
  $('#scope-options small').hidden=scopeLocked(meta)
  guardCount()
  $('#paths').innerHTML=fileTree(files)
  $('#file-count').textContent=names.length+' 个文件'+(skipped?'，已跳过 '+skipped+' 项':'')
  state.meta=meta
  $('#reuse-note')?.remove()
  if (meta.reused || meta.designerLocal) form.insertAdjacentHTML('afterbegin',reuseNotice(meta))
  setupChecks(meta)
  showScoreRule(meta,editing)
  if (!editing) $('#advanced').open=false
  configureSolve(meta.fixedSeconds,config.solverSeconds,meta.maxSolverSeconds)
  const defaults=meta.nativeSearch??null
  const saved=meta.reused?meta.reuse:meta.quickstart
  const settings=saved?{
    ...defaults,strategy:saved.strategy??{},
    limit:saved.limit??defaults?.limit,reused:!!meta.reused,imported:true,registered:!!defaults
  }:defaults
  $('#strategy').dispatchEvent(new CustomEvent('strategy:project',{detail:{settings,editing}}))
  syncDirection()
  updateDatasets()
  state.selected=new Set(initialTargets(meta,editing))
  const first=[...state.selected][0]?.split('#')[0] ?? $('#entry').value.split(':')[0]
  viewFile(meta.assistant?'assistant_judge.py':first || names.find(name=>name.endsWith('.py')) || '')
  protectJudge()
  form.hidden=false
  if ($('#scope-options').open) revealFile()
}

function revealFile() {
  const file=$('#paths [aria-pressed=true]')
  if (file) $('#paths').scrollTop+=file.getBoundingClientRect().top-$('#paths').getBoundingClientRect().top-45
}

$('#scope-options').addEventListener('toggle',e=>{
  if (e.target.open) revealFile()
})

async function inspect(id,items) {
  closeCopilot()
  state.failure=''
  state.sourceId=id
  state.localFiles=null
  $('#import-location').hidden=true
  $('#review-import').hidden=true
  $('#open-assistant').hidden=false
  state.meta=null
  state.split=null
  state.last=null
  state.plan=null
  form.hidden=true
  $('#replay').hidden=true
  $('#source option[data-local]')?.remove()
  $('#source').hidden=$('#source').options.length===1 && !items && !id
  const source=state.index.sources.find(s=>s.id===id)
  if (id && !source) throw Error('没有找到此项目，请重新选择')
  $('#featured-projects').hidden=!!(id||items)
  if (!id && !items) return
  let upload, meta
  try {
    upload=items ? await readFolder(items) : null
    state.localFiles=upload?.files
    meta=await api('inspect',upload?{files:upload.files}:{id})
    state.uploadItems=items
    setup(meta,{skipped:upload?.skipped})
  } catch(e) {
    state.meta=null
    form.hidden=true
    state.failure=e.message
    $('#review-import').hidden=false
    return review()
  }
  if (!meta.nativeSearch || meta.intake?.environment?.error) review()
  if (upload) {
    const label=new Option(upload.root,'',false,true)
    label.dataset.local=''
    $('#source').add(label)
    label.selected=true
  } else {
    if (source.demo) {
      const name=state.index.catalog?.['example:'+id]?.title??source.title
      const label=new Option(name,id)
      label.dataset.local=''
      $('#source').add(label)
    }
    $('#source').value=id
    const replay=source.demo && replayFor(state.index,source)
    if (replay) {
      $('#replay').href=replay.url
      $('#replay').textContent=replay.label
      $('#replay').hidden=false
    }
  }
}

function configInput(assistant=false) {
  const config=formConfig()
  const conflict=ruleConflict(state.meta,config)
  if (conflict) throw Error(conflict)
  if (!config.direction) throw Error('请确认优化方向')
  if (!config.entry || !config.development) throw Error('请选择求解器入口和评测集')
  if (!assistant && (!config.title || !config.description || !config.goal)) throw Error('请填写名称、问题描述和优化目标')
  if (config.entry.split(':')[0]===config.evaluator.split(':')[0]) throw Error('求解入口和评测器须在不同文件中')
  if (config.development===config.test) throw Error('请选择与评测集不同的测试集')
  const targets=[...state.selected]
  if ((!assistant && !targets.length) || targets.length>16) {
    requestAnimationFrame(()=>focusReviewField('scope'))
    throw Error('请选择 1–16 个可进化范围')
  }
  const {guards,searchGuards}=readGuards(state.meta,true)
  return {...config,...solveConfig(state.meta),targets,guards,searchGuards}
}

function updateDatasets() {
  const config=state.meta
  const active=!!state.split
  $('#test').disabled=active
  $('#development').disabled=active
  const allowed=!fixedSources(config) && $('#development').value && !$('#test').value
  $('#dataset-options').innerHTML=(active || allowed)?splitOptions(state.split):''
}

async function changeSplit(undo) {
  if (state.meta?.reused) return
  const config=formConfig()
  const files={...state.meta.files}
  const name=config.development
  const format=name.split('.').at(-1).toLowerCase()
  let next=null
  if (undo) {
    files[name]=state.split.original
    delete files[state.split.name]
    config.test=''
  } else {
    if (!name || config.test || state.meta.bound || state.meta.fixedSeconds) throw Error('请先选择一个评测集')
    const {development,test,...counts}=await splitDataset(files[name],format,false)
    let index=0
    do { config.test='rsi_holdout_'+(++index)+'.'+format }
    while (Object.hasOwn(files,config.test))
    next={...counts,name:config.test,original:files[name]}
    files[name]=development
    files[config.test]=test
  }
  // Retain the current rules and edits; only the dataset binding changes.
  if (state.meta.bound) {
    // Keep the assistant's immutable manifest aligned with an explicit undo.
    const manifest=JSON.parse(files['rsi.json'])
    if (!undo || manifest.test!==state.split.name) throw Error('请重新导入项目再调整数据')
    files['rsi.json']=JSON.stringify({...manifest,test:''},null,2)
  }
  const meta=await api('inspect',{files})
  state.meta={...state.meta,...meta,bound:state.meta.bound}
  resetTests()
  state.split=next
  state.last=state.plan=null
  setupTrust(state.meta)
  showDatasets(state.meta)
  $('#development').value=name
  $('#test').value=config.test
  $('#paths').innerHTML=fileTree(files)
  $('#file-count').textContent=Object.keys(files).length+' 个文件'
  viewFile(name)
  updateDatasets()
}

document.addEventListener('limits-changed',({detail})=>{
  if (!run && state.index) updateActivity({...detail,active:detail.activeIds[0]??null})
})

function updateActivity(index) {
  const busy=!!(index.active || index.otherActive)
  const wasBusy=!!(state.index.active || state.index.otherActive)
  state.index.activeIds=index.activeIds
  state.index.limits=index.limits
  state.index.active=index.active
  state.index.otherActive=index.otherActive
  if (busy!==wasBusy) header('new',busy?'实验运行中':'')
  if (state.plan) setLaunchActivity(state.plan,index)
}

async function plan() {
  if (!state.meta || !$('#trusted').checked) return
  if (testsRunning()) throw Error('请等待评测器自测完成')
  state.plan=null
  const config=configInput()
  if (syncVehicleRule(config) && !state.confirmedStage) {
    setTimeout(()=>$('#guard-hint button')?.focus({preventScroll:true}),0)
    $('#guard-hint').scrollIntoView({block:'center'})
    return
  }
  const request={snapshot:state.meta.snapshot,bks:bksInput(),config,...dependencies(),...budget(),...(checkMode()==='waived'?{checkMode:'waived'}:{}),trusted:true}
  const examples=testExamples($('#judge-tests'))
  if (examples) request.examples=examples
  await testBeforePlan($('#judge-tests'),examples,state.meta.reuse?.checks)
  $('#plan').textContent='预检与评测中…'
  const result=await api('plan',{...request,inlineConsent:true})
  if ((result.localBks?.value??null)!==request.bks) throw Error('本机参考值已变化，请重新预检。')
  const current=await api('state')
  if (result.provider!==state.index.provider || result.provider!==current.provider) {
    state.index.provider=current.provider
    throw Error('模型供应商已变更，请核对发送范围和预算后重新预检。')
  }
  if (result.baseline.direction!==undefined && result.baseline.direction!==config.direction)
    throw Error(`评测器实际返回的优化方向为 ${result.baseline.direction}，与实验定义冲突`)
  if (!result.baseline.valid || !Number.isFinite(result.baseline.score)) throw Error('请检查基线评测结果')
  const originalStrategy=state.meta.reuse?.strategy??state.meta.quickstart?.strategy??state.meta.nativeSearch?.strategy
  state.plan={...request,...result,selftest:testReport(),originalStrategy}
  updateSelftestGate()
  state.last=remember(state.plan)
  closeCopilot()
  $('#page').hidden=true
  $('#run').replaceChildren()
  $('#studio').classList.add('baseline')
  $('#studio').hidden=false
  $('article').innerHTML=planPage(state.plan)
  bindLaunch(state.plan)
  updateActivity(current)
  showStep(1,[0,1])
  $('article').scrollTop=0
  window.scrollTo(0,0)
}

async function start(event) {
  if (!authorized(state.plan,event)) return
  const pending=state.plan
  const body=grant(pending,event)
  state.plan=null
  $('#plan').textContent='正在启动…'
  let id
  try {
    id=(await api('start',body)).id
  } catch (e) {
    if (e.status===409 && /并行实验上限|其他工作模式正在运行实验/.test(e.message)) {
      state.plan=pending
      $('article').innerHTML=planPage(pending)
      bindLaunch(pending)
      updateActivity(await api('state'))
      return
    }
    editDefinition()
    throw e
  }
  location.assign('/projects?run='+encodeURIComponent(id))
}

const availableRunStages=record=>record.status==='running'?[0,1,2]:[0,1,2,3]

function displayStage(stage) {
  if (stage===0 && state.record && !state.record.showcase) void renderSource($('article [data-frozen-source]'),state.record.id)
  state.stage=stage
  for (const section of $('article').querySelectorAll('[data-stage-content]')) {
    const shown=stage<2?String(stage):'run'
    section.hidden=section.dataset.stageContent!==shown
  }
  for (const button of $('article').querySelectorAll('.flow [data-stage]')) {
    if (Number(button.dataset.stage)===stage) button.parentElement.setAttribute('aria-current','step')
    else button.parentElement.removeAttribute('aria-current')
  }
}

function changeStage(stage) {
  if (!state.record) {
    if (stage===0 && state.plan) {
      editDefinition()
      $('#page .flow [data-stage="0"]')?.focus({preventScroll:true})
    }
    return
  }
  if (!availableRunStages(state.record).includes(stage)) return
  displayStage(stage)
  const tab=stage===2?'tree':stage===3?'results':null
  if (tab) $(`article [data-explore="${tab}"]`)?.click()
  $('article').scrollTop=0
  $(`article .flow [data-stage="${stage}"]`)?.focus({preventScroll:true})
}

function editDefinition() {
  clearLaunch()
  state.plan=null
  updateSelftestGate()
  $('#studio').hidden=true
  $('#studio').classList.remove('baseline')
  $('#page').hidden=false
  window.scrollTo(0,0)
}

function tabStage(tab,status) {
  return status==='running'||tab==='tree'||tab==='programs'?2:3
}

function sidebarControlKey(control) {
  return control.dataset.act??control.dataset.pick??control.getAttribute('href')??
    [...control.childNodes].filter(node=>node.nodeType===3).map(node=>node.textContent).join('').trim()
}

// A poll can add rows above the reader. Preserve the visible row and its offset.
function readingPosition(article) {
  const host=article.scrollHeight>article.clientHeight?article:document.scrollingElement
  const top=host===article?article.getBoundingClientRect().top:0
  const offset=host.scrollTop
  const listOffset=article.querySelector('.program-table')?.scrollTop??0
  if (!offset && !listOffset) return ()=>{}
  const key=node=>node.id||node.dataset.row||node.dataset.detailKey||node.className
  const selector='[data-row],.technical-stages [id^="story-"],#lineage,#chart,.detail-head,.version-inspector,#version-diff,[data-detail-key],.explore-tabs'
  const anchors=()=>Array.from(article.querySelectorAll(selector)).filter(el=>el.getClientRects().length)
  const visible=anchors().filter(el=>{
    const rect=el.getBoundingClientRect()
    const table=el.closest('.program-table')?.getBoundingClientRect()
    return rect.bottom>Math.max(top,table?.top??0) && rect.top<Math.min(innerHeight,table?.bottom??innerHeight)
  })
  const first=visible.sort((a,b)=>Math.abs(a.getBoundingClientRect().top-top)-Math.abs(b.getBoundingClientRect().top-top))[0]
  const y=first?.getBoundingClientRect().top
  return ()=>{
    host.scrollTop=offset
    const list=article.querySelector('.program-table')
    if (list) list.scrollTop=listOffset
    const anchor=first && anchors().find(el=>key(el)===key(first))
    if (anchor) {
      const table=anchor.closest('.program-table')
      if (table) table.scrollTop+=anchor.getBoundingClientRect().top-y
      host.scrollTop+=anchor.getBoundingClientRect().top-y
    }
  }
}

function drawRun(poll=false) {
  const {record,pick,version,verified,stopping}=state
  const rows=versions(record)
  const row=inspectionRow(record,rows,pick)
  const article=$('article'), left=$('.ledger')?.scrollTop??0
  const wasOpen=$('#curve')?.open
  const priorTab=$('article [data-explore][aria-pressed=true]')?.dataset.explore
  const inspectorOpen=$('.version-inspector')?.open
  const detailKey=d=>d.dataset.detailKey??d.querySelector('summary').textContent
  const expanded=new Set(Array.from(article.querySelectorAll('details[open]'),detailKey))
  const scrollTop=article.scrollTop
  const restore=poll?readingPosition(article):null
  const codeScroll=poll?Array.from(article.querySelectorAll('pre'),el=>[el.scrollLeft,el.scrollTop]):[]
  const active=document.activeElement
  const sidebar=$('#run')
  const sidebarControls='summary,button[data-act],button[data-pick],a[href]'
  const focusSidebar=sidebar.contains(active)?sidebarControlKey(active):null
  const openedSidebar=new Set(Array.from(sidebar.querySelectorAll('details[open] > summary'),sidebarControlKey))
  const focusStage=active.closest('.flow [data-stage]')?.dataset.stage
  const origin=active.closest('#lineage,#chart,.ledger,.elites')
  const area=origin?.id ? '#'+origin.id : origin?'.'+origin.classList[0]:null
  header('history',record.status==='running'?(stopping || record.stopRequested?'正在停止':'实验运行中'):'')
  $('#studio').hidden=false
  sidebar.innerHTML=ledger(record,rows,row,state.index.available,verified,stopping)
  for (const summary of sidebar.querySelectorAll('details > summary'))
    summary.parentElement.open=openedSidebar.has(sidebarControlKey(summary))
  if (record.study && state.study?.pick!==row.id) state.study={pick:row.id,name:state.study?.name}
  article.innerHTML=`<section data-stage-content="0" class="frozen-stage" hidden>${frozenDefinition(record)}</section>
    <section data-stage-content="1" class="frozen-stage" hidden>${frozenBaseline(record)}</section>
    <div data-stage-content="run">${outcome(record,rows,row,version,state.study)}</div>`
  if (record.study) mountStudy(article,record,rows,row,state.study)
  mountExploration(article,record,rows,row)
  const current=tabStage($('article [data-explore][aria-pressed=true]')?.dataset.explore,record.status)
  const stage=state.stage<2?state.stage:current
  showStep(stage,availableRunStages(record),record.status==='running'?'实验结束后可查看最终结果。':'')
  displayStage(stage)
  const tab=$('article [data-explore][aria-pressed=true]')?.dataset.explore
  if (tab===priorTab && $('#curve') && wasOpen!==undefined) $('#curve').open=wasOpen
  const inspector=$('.version-inspector')
  if (inspector && state.story===row.id) {
    const fact=versionStory(record,row,rows.find(item=>item.id===row.parent))
    const diff=inspector.querySelector('#version-diff')
    const insert=diff??inspector.querySelector('summary')
    insert.insertAdjacentHTML(diff?'beforebegin':'afterend',
      `<div class="story-return"><button type="button" class="link" data-act="back-story">← 返回 AI 概述 · ${h(row.id)}</button>
      <p>${fact.summary}　${fact.display} · ${fact.difference}</p></div>`)
  }
  if ($('.ledger')) $('.ledger').scrollTop=left
  for (const d of article.querySelectorAll('details')) {
    if (d.id!=='curve' && expanded.has(detailKey(d))) d.open=true
  }
  if (inspectorOpen && $('.version-inspector')) $('.version-inspector').open=true
  if (tab===priorTab && stage>=2) {
    article.scrollTop=scrollTop
    if (restore) {
      restore()
      article.querySelectorAll('pre').forEach((el,i)=>{
        if(codeScroll[i]) [el.scrollLeft,el.scrollTop]=codeScroll[i]
      })
    }
  }
  if (area && active.hasAttribute('data-pick')) $(area+' [aria-pressed=true]')?.focus({preventScroll:true})
  if (focusSidebar!=null)
    Array.from(sidebar.querySelectorAll(sidebarControls)).find(el=>sidebarControlKey(el)===focusSidebar)?.focus({preventScroll:true})
  if (focusStage!=null) $(`article .flow [data-stage="${focusStage}"]`)?.focus({preventScroll:true})
}

async function select(record,pick,previous=null) {
  const rows=versions(record)
  const row=inspectionRow(record,rows,pick)
  const pending=row.id==='P00' && !record.initial && !record.events.length
  const version=pending || ['started','incomplete'].includes(row.phase)?null:
    await api('version?id='+encodeURIComponent(record.id)+'&pick='+encodeURIComponent(row.id))
  // A foreground selection takes priority over an in-flight poll.
  if (previous && (state.busy || interacting() || state.record!==previous || state.pick!==pick)) return
  Object.assign(state,{record,pick,version,versionId:row.id})
  drawRun(!!previous)
}

async function refresh() {
  const old=state.record
  const record=await api('run?id='+encodeURIComponent(run))
  if (old && (state.busy || interacting() || old!==state.record || JSON.stringify(old)===JSON.stringify(record))) return
  const pick=state.pick
  // Avoid fetching full immutable sources again on every poll.
  const row=inspectionRow(record,versions(record),pick)
  if (state.version && row.id===state.versionId) {
    state.record=record
    drawRun(true)
  } else {
    await select(record,pick,old)
  }
}

async function verify() {
  if (state.verified || !state.index.available) return
  state.verified='busy'
  drawRun()
  try {
    const saved=!state.record.config?.test && state.record.config?.environment?.protocol==='uv-numeric-v1' && state.record.baseline?.artifacts?.circles
    const result=await api('verify',saved?{id:run,scope:'savedOutputs'}:{id:run})
    state.verified=result.verified===true && (!saved || result.scope==='savedOutputs')
    const missing=result.missingInvalidOutputs??[]
    const note=missing.length?'未保存解的失败版本只核对记录（'+missing.join('、')+'）。':''
    notice(!state.verified?'未通过复算':saved?'已核对提案、版本与保存解评分。'+note+'未重新运行求解器。':'复算一致')
  } catch(e) {
    state.verified=false
    error(e.message)
  } finally {
    drawRun()
  }
}

const technicalReview=$('#technical-review')
const technicalConsent=$('#technical-consent')
const generateOverview=$('[data-act="overview-generate"]')
let technicalPreview
technicalConsent.addEventListener('change',()=>{generateOverview.disabled=!technicalConsent.checked})
technicalReview.addEventListener('close',()=>{
  technicalPreview=null
  technicalConsent.checked=false
  generateOverview.disabled=true
  $('#technical-prompt').textContent=''
})

async function previewOverview() {
  if (!state.record?.technicalOverview?.canGenerate) return
  const id=state.record.id
  const preview=await api('overview-preview',{id})
  if (!preview.prompt || !preview.token) throw Error('缺少技术总结发送预览，请先核对实验记录。')
  technicalPreview={id,token:preview.token}
  $('#technical-provider').textContent=(preview.provider==='qoder'?'Qoder':'Codex')+' · '+preview.model
  $('#technical-prompt').textContent=preview.prompt
  technicalReview.showModal()
}

async function requestOverview() {
  if (!technicalReview.open || !technicalConsent.checked || technicalPreview?.id!==state.record?.id) return
  const preview=technicalPreview
  technicalReview.close()
  state.record={...state.record,technicalOverview:{
    ...state.record.technicalOverview,status:'pending',canGenerate:false,
  }}
  drawRun()
  try {
    const result=await api('overview',{...preview,consent:true})
    state.record={...state.record,technicalOverview:result}
  } catch (err) {
    // A lost response may still have consumed the run's single authorization.
    const record=await api('run?id='+encodeURIComponent(preview.id)).catch(()=>null)
    if (record) state.record=record
    throw err
  } finally {
    drawRun()
    $('.technical-overview header')?.scrollIntoView({block:'nearest'})
  }
}

async function action(el,event) {
  const {act,file,pick,removeTarget}=el.dataset
  if (act==='back-story') {
    const step=state.story
    state.story=null
    setExplorationTab('overview',state.record.id)
    drawRun()
    const destination=document.getElementById('story-'+step)??$('[data-panel="overview"]')
    const focus=destination?.querySelector('[data-story-step]')??destination
    if (focus) {
      if (!focus.matches('button')) focus.tabIndex=-1
      focus.focus({preventScroll:true})
      focus.scrollIntoView({block:'center'})
    }
    return
  }
  if (pick) {
    state.story=el.dataset.storyStep??null
    if (state.story) setExplorationTab('programs',state.record.id)
    await select(state.record,pick)
    if (state.stage<2) changeStage(2)
    const inspector=$('article .version-inspector')
    if (inspector) inspector.open=true
    const detail=(el.hasAttribute('data-technical-diff')&&$('#version-diff'))||
      (state.story&&inspector?.querySelector('[data-act="back-story"]'))||
      inspector?.querySelector('summary')||$('.detail-head')
    if (detail) {
      if (!detail.matches('summary,button')) detail.tabIndex=-1
      detail.focus({preventScroll:true})
      detail.scrollIntoView({block:'start'})
    }
    return
  }
  if (file) return viewFile(file)
  if (removeTarget || act==='reset-targets') {
    if (scopeLocked(state.meta)) return
    if (removeTarget) state.selected.delete(removeTarget)
    else state.selected=new Set(initialTargets(state.meta))
    protectJudge()
    invalidateTests()
    syncReview()
    return
  }
  switch(act) {
    case 'guard-all': return setGuard('vehicles','min',$('#test').value?'both':'search')
    case 'guard-search': return setGuard('vehicles','min','search')
    case 'guard-final': return setGuard('vehicles','min','final')
    case 'add':
      $('#guards').insertAdjacentHTML('beforeend',guard('','','min'))
      guardCount()
      invalidateTests()
      return
    case 'remove':
      el.parentElement.remove()
      guardCount()
      invalidateTests()
      return
    case 'edit': return editDefinition()
    case 'start': return start(event)
    case 'overview-preview': return previewOverview()
    case 'overview-cancel': return technicalReview.close()
    case 'overview-generate': return requestOverview()
    case 'verify': return void verify()
    case 'stop':
      await api('stop',{id:run})
      state.stopping=true
      drawRun()
      setTimeout(()=>refresh().catch(e=>error(e.message)),250)
      return
  }
}

document.addEventListener('click',e=>{
  if (e.target.closest('button[data-frozen-reuse]') && state.record && !state.busy) {
    location.assign('/projects?reuse='+encodeURIComponent(state.record.id))
    return
  }
  const stage=e.target.closest('button[data-stage]')
  if (stage) {
    if (!stage.disabled && !state.busy) changeStage(Number(stage.dataset.stage))
    return
  }
  const tab=e.target.closest('[data-explore]')
  if (tab && state.record) displayStage(tabStage(tab.dataset.explore,state.record.status))
  const control=e.target.closest('[data-pick],[data-act],[data-file],[data-remove-target]')
  if (control) task(()=>action(control,e))
})
document.addEventListener('keydown',e=>{
  if (e.target.matches('g[data-pick]') && ['Enter',' '].includes(e.key)) {
    e.preventDefault()
    task(()=>action(e.target))
  }
})
globalThis.addEventListener?.('pageshow',event=>{
  if (event.persisted && state.plan) editDefinition()
})

form.addEventListener('click',e=>{
  if (e.target.closest('[data-split],[data-unsplit]')) task(()=>changeSplit(e.target.hasAttribute('data-unsplit')))
})
form.addEventListener('submit',e=>{
  e.preventDefault()
  task(plan)
})
form.addEventListener('input',({target})=>{
  if (state.plan) editDefinition()
  if (target.id==='bks') target.dataset.edited='1'
  if (optionalProblemFields.includes(target.id)) target.dataset.edited='1'
  const checkInput=target.id==='solverSeconds' || (configFields.includes(target.id) && target.id!=='title')
  if (checkInput || target.id==='trusted' ||
      $('#guards').contains(target)) invalidateTests()
  if (target.id==='evaluator') $('#observed').hidden=target.value!==state.meta?.config.evaluator || !$('#observed').textContent
  queueMicrotask(syncReview)
  if (checkInput) {
    state.last=null
    setCheckMode('auto')
  }
})
form.addEventListener('change',({target})=>{
  if (['entry','direction','development','evaluator','test'].includes(target.id)) state.last=null
  if (['development','test'].includes(target.id)) updateDatasets()
  if (target.id==='direction') syncDirection()
  if (target.id==='entry'||target.id==='evaluator') {
    if (target.id==='evaluator') showScoreRule(state.meta)
    else syncDirection()
    protectJudge()
    syncReview()
  }
  if (target.name==='target') {
    if (target.checked) {
      // A whole module and any of its members are mutually exclusive.
      const module=state.file+'#module'
      if (target.value===module) {
        for (const id of state.selected) if (id.split('#')[0]===state.file) state.selected.delete(id)
      } else state.selected.delete(module)
      state.selected.add(target.value)
    } else state.selected.delete(target.value)
    showTargets()
    invalidateTests()
    syncReview()
    Array.from($('#targets').querySelectorAll('input')).find(t=>t.value===target.value)?.focus({preventScroll:true})
  }
})
form.addEventListener('invalid',e=>{
  const panel=e.target.closest('details')
  if (panel) panel.open=true
},true)
async function applyDraft(result,trial) {
  let ready=false
  await task(async()=>{
    const {files,config}=result
    const identical=JSON.stringify(files)===JSON.stringify(state.meta.files)
    const trusted=identical && $('#trusted').checked
    const examples=$('#judge-tests [data-test-json]')?.value
    const meta=identical?state.meta:await api('inspect',{files})
    if (!identical) state.last=null
    state.plan=null
    const draft=Object.fromEntries(['title','description','goal','constraints','soft']
      .map(key=>[key,config[key]??'']))
    setup({...meta,inspectionConfig:meta.inspectionConfig??meta.config,config,draft},{editing:true})
    setCheckMode(result.checkMode)
    offerTests($('#judge-tests'),result.suggestedTests,examples,result.reviewFixtures)
    $('#trusted').checked=trusted
    if (!identical) viewFile(config.evaluator.split(':')[0])
    review()
    ready=true
    if (result.suggestedTests?.length) {
      notice('评测器已应用。请确认可信项目、核对正反例并运行自测。')
      $('#judge-tests').scrollIntoView({block:'center'})
      $('#judge-tests summary')?.focus({preventScroll:true})
    } else if (!trial) notice('已更新实验定义')
  })
  if (!ready || !trial || result.suggestedTests?.length) return
  if (state.meta.intake?.environment?.error) return focusReviewField('dependencies')
  if ($('#trusted').checked) await task(plan)
  else $('#trust-review').showModal()
}

$('#trust-trial').addEventListener('click',()=>{
  $('#trust-review').close()
  $('#trusted').checked=true
  task(plan)
})
function readDraft() {
  return {files:state.meta.files,config:configInput(true),...budget(),checkMode:checkMode(),baseline:state.last?.baseline}
}

function acceptDefinition(definition) {
  for (const key of ['description','goal','direction',...optionalProblemFields])
    if (Object.hasOwn(definition,key) && !$('#'+key).readOnly) {
      if ($('#'+key).value!==definition[key]) $('#'+key).dataset.edited='1'
      $('#'+key).value=definition[key]
    }
  if (definition.soft) $('#constraint-options').open=true
  syncDirection()
  state.selected=new Set(definition.targets)
  showTargets()
  state.last=null
  invalidateTests()
  syncReview()
}

$('#review-import').addEventListener('click',()=>review())
$('#open-assistant').addEventListener('click',()=>task(async()=>{
  if (state.meta?.designerLocal) return review('为保护评测规则，实验设计师仅在本机分析，不向模型发送内容。')
  if (!state.meta || state.meta.reused || state.meta.nativeSearch?.algorithmMode==='full') return review()
  let input
  try { input=readDraft() } catch(e) { return review(e.message) }
  return openAssistant(input,null,applyDraft,readDraft,acceptDefinition)
}))
$('#source').addEventListener('change',e=>{
  const id=e.target.value
  history.replaceState(null,'',id?'/projects?source='+encodeURIComponent(id):'/projects')
  task(()=>inspect(id))
})
$('#folder').addEventListener('change',e=>{
  const items=[...e.target.files]
  e.target.value=''
  if (!items.length) return
  history.replaceState(null,'','/projects')
  $('#source').value=''
  task(()=>inspect(null,items))
})
document.addEventListener('toggle',e=>{
  if (e.target.id==='curve' && e.target.open) revealSelection()
},true)

header(run?'history':'new')
task(async()=>{
  const index=state.index=await api('state')
  if (run) {
    await refresh()
    window.scrollTo(0,0)
    return
  }
  header('new',index.active||index.otherActive?'实验运行中':'')
  $('.page-title').insertAdjacentHTML('afterend',steps(0,[0]))
  $('#source').innerHTML=sourcesList(index.sources)
  $('#featured-projects').innerHTML=featuredProjects(index)
  $('#environment').hidden=index.available
  configure(index.search)
  $('#page').hidden=false
  if (params.has('reuse')||ticket) $('#featured-projects').hidden=true
  if (params.has('reuse')) {
    const meta=await api('inspect',{reuse:params.get('reuse')})
    setup(meta)
    const label=new Option(meta.config.title+' · P00 草稿','',false,true)
    label.dataset.local=''
    $('#source').add(label)
    label.selected=true
    if (!meta.nativeSearch) review()
  } else if (ticket) {
    const draft=await loadDraft(ticket)
    const meta=await api('inspect',{files:draft.files})
    setup({...meta,assistant:draft.assistant},{editing:true})
    const label=new Option(meta.config.title+' · 设计草稿','',false,true)
    label.dataset.local=''
    $('#source').add(label)
    label.selected=true
    notice('请核对检查与评分代码，再预检并评测基线')
  } else await inspect(params.get('source'))
})

// Only update availability. A status refresh must never recreate a plan or reauthorize a changed draft.
let checkingActivity=false
async function refreshActivity(){
  const {plan,index}=state
  if (run || !index || state.busy || checkingActivity || document.hidden ||
      (!plan && !index.active && !index.otherActive)) return
  checkingActivity=true
  try {
    const current=await api('state')
    if (!state.busy && state.plan===plan && state.index===index) updateActivity(current)
  } catch {
    // Keep the last known state until the next check. Start always rechecks the lock server-side.
  } finally { checkingActivity=false }
}
setInterval(refreshActivity,4000)
document.addEventListener('visibilitychange',refreshActivity)

let polling=false
setInterval(async()=>{
  const {record}=state
  if (polling || state.busy || interacting() ||
    (record?.status!=='running' && record?.technicalOverview?.status!=='pending')) return
  polling=true
  try { await refresh() } catch(e) { error(e.message) } finally { polling=false }
},1400)
