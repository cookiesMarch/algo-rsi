import {bindCatalog} from './gallery.js'
import {closeCopilot,refreshCopilotState,openAssistant,checkMode,setCheckMode,uploadDraft} from './assistant.js'
import {button, h, icon} from './ui.js'
import {revealSelection} from './lineage.js'
import {baselineAside,mountExploration,setExplorationTab} from './exploration.js'
import {rows, planPage, singleDataset, recommendation, report, statuses, timeline} from './custom-results.js'
import {splitOptions,splitDataset,authorization,authorized,budget,grant,preflightError,remember,showStep,steps,header,historyList,catalogPage,frozenDefinition,frozenBaseline} from './workbench.js'
import {configure} from './strategy.js'

const $=s=>document.querySelector(s)
const files = {
  algorithm:['算法代码','.py','solve(case)'],
  data:['开发集','.json,.csv','JSON / CSV'],
  testData:['独立测试集','.json,.csv','可选 · JSON / CSV'],
  evaluator:['评测函数','.py','evaluate(case, result)']
}
const form=$('#create')
const dialog=$('#authorization')
dialog.addEventListener('close',()=>$('#summary').replaceChildren())
const state={page:'new',tab:'overview', uploads:{}, index:{records:[]}, record:null,
  plan:null, pick:null, busy:false, verified:false}
let timer, pendingRoute=false

function notice(message) {
  clearTimeout(timer)
  $('#notice').textContent=message
  $('#notice').hidden=!message
  timer=setTimeout(()=>$('#notice').hidden=true,3500)
}

function error(message) {
  $('#error').textContent=message
  $('#error').hidden=!message
  if (message) $('#error').scrollIntoView({block:'nearest'})
}

async function api(path, body) {
  let response
  try {
    response=await fetch('/api/custom/'+path, body ? {
      method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    } : {})
  } catch {
    throw Error('连接中断。若已提交，请先核对实验记录。')
  }
  const result=await response.json()
  if (!response.ok) throw Error(result.error ?? '请求失败，请重试')
  return result
}

function download(name, text) {
  const url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}))
  const link=document.createElement('a')
  link.download=name
  link.href=url
  link.click()
  setTimeout(()=> URL.revokeObjectURL(url),1000)
}

function fileForm() {
  $('#files').innerHTML=Object.entries(files).map(([id,[title,accept,hint]])=>{
    const name=state.uploads[id]?.name
    return `<div class="file-row">
      <label for="${id}">${title}</label>
      ${name ? `<div class="file-tools"><button type="button" data-preview="${id}">预览</button>
        <button type="button" data-remove="${id}" aria-label="移除${title}">移除</button></div>` : `<span>${hint}</span>`}
      <label class="drop ${name?'ready':''}">${icon(name?'check':'file')}
        <span>${h(name || (accept==='.py'?'拖入或选择 .py 文件':'拖入或选择数据文件'))}</span>
        ${name?'<b>替换</b>':''}
        <input id="${id}" type="file" accept="${accept}" aria-label="${title}">
      </label></div>`
  }).join('')
  if (state.split || (state.uploads.data && !state.uploads.testData)) {
    $('#testData').closest('.file-row').insertAdjacentHTML('afterend',splitOptions(state.split))
  }
}

async function changeSplit(undo) {
  const data=state.uploads.data
  if (undo) {
    state.uploads.data=state.split.original
    delete state.uploads.testData
    state.split=null
  } else {
    if (!data || state.uploads.testData) throw Error('请先选择一个开发集')
    const {format,text}=data
    const {development,test,...summary}=await splitDataset(text,format,true)
    state.split={...summary,original:data}
    state.uploads.data={name:'development.'+format,format,text:development}
    state.uploads.testData={name:'holdout.'+format,format,text:test}
  }
  invalidate()
  state.last=null
  fileForm()
}

function inputValues() {
  const {algorithm,data,testData,evaluator}=state.uploads
  return {
    description:$('#description').value.trim(),goal:$('#goal').value.trim(),
    direction:$('#direction').value,...budget(),policy:'search',...(checkMode()==='waived'?{checkMode:'waived'}:{}),
    ...(testData?{testFormat:testData.format,testText:testData.text}:{}),
    algorithm:algorithm?.text,evaluator:evaluator?.text,format:data?.format,text:data?.text
  }
}

function invalidate() {
  state.plan=null
  $('#consent').checked=false
  if (dialog.open) dialog.close()
}

async function upload(id,file) {
  invalidate()
  state.last=null
  setCheckMode('auto')
  if (id==='data'||id==='testData') state.split=null
  delete state.uploads[id]
  try {
    if (!file) throw Error('请选择单个文件')
    const format=file.name.split('.').at(-1).toLowerCase()
    const max=files[id][1]==='.py'?state.index.limits.sourceBytes:65536
    if (!file.name.includes('.') || !files[id][1].split(',').includes('.'+format)) {
      throw Error(files[id][0]+'仅支持 '+files[id][1])
    }
    if (!file.size || file.size>max) throw Error('文件不能为空，最大 '+max/1024+' KiB')
    let text
    try {
      text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())
    } catch {
      throw Error('无法读取文件，请使用 UTF-8 编码')
    }
    if (!text.trim()) throw Error('文件内容为空，请重新选择')
    state.uploads[id]={name:file.name,text,format}
  } finally {
    fileForm()
  }
}

function fileContent(id, inputs) {
  if (id==='testData') return {text:inputs.testText,name:'test.'+inputs.testFormat}
  if (id==='data') return {text:inputs.text,name:'data.'+inputs.format}
  return {text:inputs[id],name:id+'.py'}
}

function preview(tab, inputs) {
  const {text,name}=fileContent(tab,inputs)
  const title=files[tab][0]
  if (!text) return '<h1>'+title+'</h1><p>未提供文件。</p>'
  return `<div class="heading"><div><h1>${title}</h1>
    <small>${h(state.record?name:state.uploads[tab]?.name)}</small></div>
    ${button('download','下载文件',false,'secondary')}</div>${source(text)}`
}

function source(text) {
  const lines=text.trimEnd().split('\n')
  const visible=lines.slice(0,250).map((line,i)=>
    `<span><i>${i+1}</i>${h(line)}</span>`).join('')
  return `<pre class="source">${visible}</pre>${lines.length>250?'<small>仅预览前 250 行。</small>':''}`
}

function inspect(id) {
  $('#inspectTitle').textContent=id?state.uploads[id].name:'输入格式'
  $('#inspectBody').innerHTML=id?source(state.uploads[id].text):
    `<p>UTF-8 编码，每份文件最多 ${state.index.limits.sourceBytes/1024} KiB。</p>
    <h3>算法代码</h3><p><code>solve(case)</code> 接收一个实例，返回可用 JSON 表示的解。</p>
    <h3>开发集与独立测试集</h3><p>单个 JSON 对象、JSON 数组或带表头的 CSV，开发集可直接使用。独立测试集可另传或按顺序划分，每份 1–20 例，两组不能重合。</p>
    <h3>评测函数</h3><p><code>evaluate(case, result)</code> 返回数值，不可行时返回 None。</p>
    <details><summary>支持的 Python 语法</summary>
      <p>仅限单个无注解函数，可用赋值、分支、for、列表推导式和基本运算。禁止导入、递归、文件和网络访问。</p>
      <p>${h(state.index.rules)}</p></details>
    <h3>示例文件</h3><div class="downloads">
      ${['algorithm.py','data.csv','data.json','test.csv','evaluator.py'].map(name=>
        `<button class="secondary" data-sample="${name}">${name}</button>`).join('')}</div>`
  $('#inspect').showModal()
}

const runStages=record=>record.status==='running'?[0,1,2]:[0,1,2,3]
const tabStage=(tab,record)=>record.status==='running'||tab==='tree'||tab==='programs'?2:3

function displayStage(stage) {
  state.stage=stage
  const shown=stage<2?String(stage):'run'
  for (const section of $('article').querySelectorAll('[data-stage-content]'))
    section.hidden=section.dataset.stageContent!==shown
  for (const button of $('article').querySelectorAll('.flow [data-stage]')) {
    if (Number(button.dataset.stage)===stage) button.parentElement.setAttribute('aria-current','step')
    else button.parentElement.removeAttribute('aria-current')
  }
}

function changeStage(stage) {
  if (!state.record || !runStages(state.record).includes(stage)) return
  if (state.tab!=='overview') {
    state.tab='overview'
    draw()
  }
  displayStage(stage)
  const tab=stage===2?'tree':stage===3?'results':null
  if (tab) $(`article [data-explore="${tab}"]`)?.click()
  $('article').scrollTop=0
  $(`article .flow [data-stage="${stage}"]`)?.focus({preventScroll:true})
}

function draw() {
  const {record,tab,pick,page}=state
  const catalog=!record && page!=='new'
  const workspace=!catalog && !!(record || state.plan)
  header(page,state.index.active||state.index.otherActive?'实验运行中':'')
  $('#page').hidden=workspace
  $('#catalog').hidden=!catalog
  form.hidden=catalog || workspace
  $('#studio').hidden=!workspace
  if (catalog) {
    $('#catalog').innerHTML=historyList(state.index,state.registered,statuses)
    if (!state.registered) $('#catalog').insertAdjacentHTML('beforeend','<p>部分历史记录读取失败，请刷新重试。</p>')
  }
  if (!workspace) return
  $('#studio').classList.toggle('baseline',!record)
  $('#run').hidden=false
  if (!record) $('#run').innerHTML=baselineAside(state.plan)
  if (record) {
    const scroll = $('.ledger')?.scrollTop
    $('#run').innerHTML=timeline(record,pick,state.verified,state.verifying)
    if (pick && scroll!=null) $('.ledger').scrollTop=scroll
    else if (record.status==='running') {
      const last=$('.entry[aria-pressed=true]')
      if (last) $('.ledger').scrollTop=Math.max(0,last.offsetTop-$('.ledger').clientHeight+64)
    }
  }
  const inputs=record?.inputs ?? state.plan.inputs
  const labels={overview:record?'进化结果':'概览',algorithm:'算法代码',data:'开发集',testData:'独立测试集',evaluator:'评测函数'}
  if (!inputs.testText) delete labels.testData
  $('nav').innerHTML=Object.entries(labels).map(([id,label]) =>
    `<button data-tab="${id}" aria-current="${id===tab}">${icon(({overview:'Evolution',algorithm:'Code',data:'Overview',testData:'lock',evaluator:'Evaluation'})[id])}${label}</button>`
  ).join('')
  const article=$('article')
  const left=article.querySelector('#chart')?.scrollLeft
  const wasOpen=$('#curve')?.open
  const inspectorOpen=article.querySelector('.version-inspector')?.open
  const focusStage=document.activeElement.closest('.flow [data-stage]')?.dataset.stage
  const expanded=new Set(Array.from(article.querySelectorAll('details[open]'),d=>d.querySelector('summary').textContent))
  article.innerHTML=tab!=='overview'?preview(tab,inputs):record?
    `<section data-stage-content="0" class="frozen-stage" hidden>${frozenDefinition(record)}</section>
    <section data-stage-content="1" class="frozen-stage" hidden>${frozenBaseline(record)}</section>
    <div data-stage-content="run">${report(record,pick)}</div>`:
    planPage(state.plan,!!(state.index.active||state.index.otherActive))
  if ($('#curve') && wasOpen!==undefined) $('#curve').open=wasOpen
  if ($('#chart')) $('#chart').scrollLeft=pick?left??0:$('#chart').scrollWidth
  if (record) {
    const all=rows(record)
    mountExploration(article,record,all,all.find(r=>r.id===pick)??all.at(-1))
    const current=tabStage(article.querySelector('[data-explore][aria-pressed=true]')?.dataset.explore,record)
    const stage=tab!=='overview'?0:(state.stage===0||state.stage===1)?state.stage:current
    showStep(stage,runStages(record),record.status==='running'?'实验结束后可查看最终结果。':'')
    displayStage(stage)
    for (const d of article.querySelectorAll('details')) {
      if (expanded.has(d.querySelector('summary').textContent)) d.open=true
    }
    if (inspectorOpen && article.querySelector('.version-inspector')) article.querySelector('.version-inspector').open=true
    if (focusStage!=null) article.querySelector(`.flow [data-stage="${focusStage}"]`)?.focus({preventScroll:true})
    revealSelection()
  } else if (tab==='overview') showStep(1)
}

async function focusBest(record, pick=null) {
  if (pick || record.status!=='completed' || !singleDataset(record)) return {record,pick}
  const best=record.best
  if (best!=='P00' && best!==record.events.at(-1)?.id)
    record=await api('run?id='+encodeURIComponent(record.id)+'&pick='+encodeURIComponent(best))
  return {record,pick:best}
}

async function route() {
  const page=catalogPage(location.hash)
  if (!page) return location.replace('/projects')
  invalidate()
  $('#inspect').close()
  closeCopilot()
  const part=location.hash.slice(1)
  if (/^run\/[a-f0-9]{32}$/.test(part)) {
    try {
      const record=await api('run?id='+part.slice(4)+'&pick=latest')
      Object.assign(state,{page:'history',...await focusBest(record),tab:'overview',stage:null,verified:false})
      draw()
      $('article').scrollTop=0
      window.scrollTo(0,0)
      return
    } catch {
      error('无法读取这份记录，请检查本地实验文件。')
    }
  }
  Object.assign(state,{page,record:null,pick:null,tab:'overview'})
  const [index,registered]=await Promise.all([
    api('state'),fetch('/api/state').then(r=>r.ok?r.json():null).catch(()=>null)
  ])
  Object.assign(state,{index,registered})
  draw()
  window.scrollTo(0,0)
}

async function plan() {
  invalidate()
  const inputs=inputValues()
  for (const [id,[name]] of Object.entries(files)) {
    if (id!=='testData' && !state.uploads[id]) throw Error('请上传'+name)
  }
  if (!inputs.description || !inputs.goal) throw Error('请填写问题描述和优化目标')
  const draft=await api('plan',inputs)
  if (!draft.baseline.valid || !Number.isFinite(draft.baseline.score)) throw Error('请修正基线中的不可行解')
  state.plan={...draft,inputs}
  state.last=remember(state.plan)
  state.tab='overview'
  draw()
  $('article').scrollTop=0
  window.scrollTo(0,0)
}

async function start() {
  if (!authorized(state.plan)) return
  const body=grant(state.plan)
  invalidate()
  draw()
  const {id}=await api('start',body)
  state.index=await api('state')
  location.hash='run/'+id
}

async function refresh() {
  if (state.busy || dialog.open) return
  const {record,index} = state
  const next = await api('state')
  const registered = !record && state.page==='history' ?
    await fetch('/api/state').then(r=>r.ok?r.json():null).catch(()=>null) : state.registered
  const changed = JSON.stringify(next.catalog)!==JSON.stringify(index.catalog) || registered?.active!==state.registered?.active ||
    JSON.stringify(registered?.records)!==JSON.stringify(state.registered?.records)
  const revision = data=>data.records.find(row=>row.id===record?.id)?.revision
  const dirty = record?.status==='running' &&
    (next.active!==record.id || !revision(index) || revision(index)!==revision(next))
  const update = dirty ? await focusBest(await api('run?id='+encodeURIComponent(record.id)+'&pick='+(state.pick??'latest')),state.pick) : null
  if (state.busy || record!==state.record || index!==state.index || dialog.open) return
  state.index = next
  state.registered = registered
  if (update) {
    Object.assign(state,update)
    draw()
  } else if (changed || next.otherActive!==index.otherActive || next.active!==index.active || JSON.stringify(index.records)!==JSON.stringify(next.records) ||
      JSON.stringify(index.projectRecords)!==JSON.stringify(next.projectRecords)) {
    draw()
  }
}

async function action(el) {
  const {act,tab,pick,sample,preview,remove} = el.dataset
  if (preview) return inspect(preview)
  if (remove) {
    invalidate()
    state.last=null
    setCheckMode('auto')
    if (remove==='testData' && state.split) return changeSplit(true)
    if (remove==='data') state.split=null
    delete state.uploads[remove]
    fileForm()
    return
  }
  if (act==='back-story') {
    setExplorationTab('overview',state.record.id)
    draw()
    const target=document.getElementById('story-'+state.pick)?.querySelector('[data-story-step]')??
      $('article [data-explore="overview"]')
    target?.focus({preventScroll:true})
    target?.scrollIntoView({block:'center'})
    return
  }
  if (tab || pick) {
    if (pick && state.record?.events.some(e=>e.id===pick && e.detailHash)) {
      state.record=await api('run?id='+encodeURIComponent(state.record.id)+'&pick='+encodeURIComponent(pick))
    }
    state.tab = tab ?? 'overview'
    if (tab==='overview' || pick) state.stage=null
    if (pick) state.pick = pick
    draw()
    if (pick) {
      const inspector=$('article .version-inspector')
      if (inspector) {
        inspector.open=true
        const anchor=inspector.querySelector('summary')
        if (el.hasAttribute('data-technical-diff')) {
          const diff=inspector.querySelector('#version-diff')
          const insert=diff??anchor
          insert.insertAdjacentHTML(diff?'beforebegin':'afterend',
            '<button type="button" class="link" data-act="back-story">← 返回 AI 概述</button>')
        }
        const target=inspector.querySelector('[data-act="back-story"]')??anchor
        target.focus({preventScroll:true})
        target.scrollIntoView({block:'start'})
      }
    }
    if (tab) $('article').scrollTop = 0
    return
  }
  if (sample) {
    const {algorithm,evaluator,text} = state.index.sample
    return download(sample,({'algorithm.py':algorithm,'evaluator.py':evaluator,
      'data.csv':text,'data.json':state.index.sampleJson,'test.csv':state.index.sample.testText})[sample])
  }
  const {record} = state
  switch(act) {
    case 'edit':
      invalidate()
      state.tab='overview'
      draw()
      return
    case 'guide': return inspect()
    case 'close': return $('#inspect').close()
    case 'download': {
      const inputs = record?.inputs ?? state.plan.inputs
      const file = fileContent(state.tab,inputs)
      const {name,text} = file.text ? file : fileContent(state.tab,state.index.sample)
      return download(name,text)
    }
    case 'version': {
      const versions=rows(record)
      const chosen=versions.find(row=>row.id===state.pick) ?? versions.at(-1)
      if (chosen.source) download('algorithm-'+chosen.id+'.py',chosen.source)
      return
    }
    case 'selected': {
      const selected = recommendation(record)
      if (selected) download('recommended-'+selected.id+'.py',selected.source)
      return
    }
    case 'best': return download('best-'+record.best+'.py',record.bestSource)
    case 'confirm': return authorization(state.plan)
    case 'start': return start()
    case 'cancel': return dialog.close()
    case 'stop':
      await api('stop',{id:record.id})
      record.stopRequested = true
      draw()
      return
    case 'verify':
      if (!state.verifying) void verify(record.id)
      return
  }
}

async function verify(id) {
  // Returning to an active experiment must remain possible during verification.
  state.verifying = id
  draw()
  try {
    const result = await api('verify',{id})
    if (state.record?.id === id) {
      state.verified = result.verified === true
      notice(state.verified ? '复算一致' : '未通过复算')
    }
  } catch (e) {
    if (state.record?.id === id) error(e.message)
  } finally {
    state.verifying = null
    if (state.record && state.record.status !== 'running') draw()
  }
}

async function task(fn, message) {
  if (state.busy) return
  state.busy = true
  document.body.setAttribute('aria-busy','true')
  $('fieldset').disabled = true
  error('')
  const control = $('[data-act="plan"]')
  control.disabled = true
  if (message) {
    control.textContent = message
    if (state.record) notice(message)
  }
  try {
    await fn()
  } catch (e) {
    if (dialog.open) dialog.close()
    if (fn===plan) preflightError(e)
    else error(e.message)
  } finally {
    state.busy = false
    document.body.removeAttribute('aria-busy')
    $('fieldset').disabled = false
    control.disabled = false
    control.textContent = '预检并评测基线'
    refreshCopilotState()
    if (pendingRoute) { pendingRoute=false; queueMicrotask(()=>task(route)) }
  }
}

form.addEventListener('submit',e=>{
  e.preventDefault()
  task(plan,'预检与评测中…')
})
document.addEventListener('input',({target})=>{
  if (target.id==='consent'||target.id==='confirm-limit') {
    $('[data-act="start"]').disabled=!authorized(state.plan)
  }
})
document.addEventListener('change',({target})=>{
  if (target.type==='file' && target.closest('#files')) task(()=>upload(target.id,target.files[0]))
})
document.addEventListener('click',e=>{
  const stage=e.target.closest('button[data-stage]')
  if (stage) {
    if (!stage.disabled && !state.busy) changeStage(Number(stage.dataset.stage))
    return
  }
  const tab=e.target.closest('[data-explore]')
  if (tab && state.record) displayStage(tabStage(tab.dataset.explore,state.record))
  if (e.target.closest('[data-split],[data-unsplit]')) return task(()=>changeSplit(e.target.hasAttribute('data-unsplit')))
  const el = e.target.closest('[data-act],[data-tab],[data-sample],[data-pick],[data-preview],[data-remove]')
  if (!el || el.dataset.act==='plan') return
  const message = {start:'正在启动…',stop:'正在请求停止…'}[el.dataset.act]
  task(()=>action(el),message)
})
document.addEventListener('keydown',e=>{
  if (e.target.matches('g[data-pick]') && ['Enter',' '].includes(e.key)) {
    e.preventDefault()
    task(()=>action(e.target))
  }
})
for (const name of ['dragover','drop']) {
  document.addEventListener(name,e=>{
    e.preventDefault()
    const input = e.target.closest('.drop')?.querySelector('input')
    if (input && !input.disabled && name==='drop') task(()=>upload(input.id,e.dataTransfer.files.length===1 && e.dataTransfer.files[0]))
  })
}

async function applyDraft(result,trial) {
  await task(async()=>{
    const {config,files}=result
    setCheckMode(result.checkMode)
    const source=files['evaluator.py']
    if (state.uploads.evaluator?.text!==source) {
      state.uploads.evaluator={name:'evaluator.py',format:'py',text:source}
      state.last=null
    }
    for (const key of ['description','goal','direction']) $('#'+key).value=config[key]
    invalidate()
    fileForm()
    if (!trial) notice('已更新实验定义')
  })
  if (trial) await task(plan,'预检与评测中…')
}

function readDraft(){return uploadDraft(state.uploads,{
  description:$('#description').value.trim(),goal:$('#goal').value.trim(),direction:$('#direction').value,
  ...budget(),checkMode:checkMode(),baseline:state.last?.baseline
})}
$('#open-assistant').addEventListener('click',()=>task(()=>openAssistant(readDraft(),null,applyDraft,readDraft)))
form.addEventListener('input',e=>{
  if (e.target.id==='direction') state.last=null
  if (['description','goal','direction'].includes(e.target.id)) setCheckMode('auto')
})
document.addEventListener('toggle',e=>{if(e.target.id==='curve' && e.target.open)revealSelection()},true)
$('.page-title').insertAdjacentHTML('afterend',steps(0))
fileForm()
bindCatalog($('#catalog'))
if (!catalogPage(location.hash)) location.replace('/projects')
else task(async()=>{
  state.index = await api('state')
  configure(state.index.search)
  await route()
})
window.addEventListener('hashchange',()=>{
  if (state.busy) pendingRoute=true
  else task(route)
})
document.addEventListener('click',e=>{
  if (e.target.closest('a[data-page="new"]') && state.plan && !state.record) {
    invalidate()
    draw()
  }
})
setInterval(()=>{
  if (state.record?.status==='running' || state.index.active || state.index.otherActive || state.registered?.active) refresh().catch(e=>error(e.message))
},1200)
window.addEventListener('focus',()=>refresh().catch(e=>error(e.message)))
