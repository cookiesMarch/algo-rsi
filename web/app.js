import { context, status } from './protocol.js'
import { button, h, icon, tabs } from './ui.js'
import { scenarioFor } from './scenarios.js'
import { plot, reviewable, workspace } from './views.js'
import { allowedAttempts, answer, attemptLimit, composer, conversation, setup } from './agent.js'
import { header as renderHeader } from './workbench.js'

const $ = selector => document.querySelector(selector)
const state = {
  index: {records:[]}, collapsed: false, busy: false,
  id: null, record: null, tab: 'Overview', inputs: new Map(),
  routeVersion: 0, formVersion: 0
}
const frame = new ResizeObserver(([entry]) => {
  if (state.record && entry.target.isConnected) plot(context(state), entry.target)
})
let noticeTimer
function notice(message, keep = false) {
  clearTimeout(noticeTimer)
  $('#notice').textContent = message
  $('#notice').hidden = !message
  if (!keep) noticeTimer = setTimeout(() => $('#notice').hidden = true, 4800)
}

async function api(path, body) {
  const response = await fetch('/api/' + path, body ? {
    method:'POST', body:JSON.stringify(body), headers:{'Content-Type':'application/json'}
  } : {})
  const value = await response.json()
  if (!response.ok) throw Error(value.error)
  return value
}

function header(ctx) {
  if (!state.record) return renderHeader('examples')
  const source = ctx.exp.mode === 'fixture' ? '工程样例' : '真实 Codex'
  const mode = ctx.live && !state.record.readOnly ? '实时运行' : '历史回放'
  renderHeader('history', source + ' · ' + mode)
}

function display(at = '', end = false) {
  frame.disconnect()
  const {record, tab, project, draft, collapsed} = state
  const ctx = record ? context(state) : {
    ...state, exp:draft, plan:draft?.plan, row:{}, draft:true
  }
  header(ctx)
  $('#split').classList.toggle('collapsed',collapsed)
  const toggle = `<button class="toggle" aria-label="${collapsed ? '展开' : '收起'} Agent" data-act="collapse">${icon('panel')}</button>`
  const showStop = record && ctx.live && !record.readOnly && !record.freeze
  $('.agentHead').innerHTML = `<strong>${icon(record ? 'agent' : 'plus')}${record ? '实验助手' : '实验设置'}</strong>
    ${showStop ? button('stop', record.stopRequested ? '已请求停止' : '停止实验', record.stopRequested,'link') : ''}${toggle}`
  $('#thread').innerHTML = record ? conversation(ctx) : state.spec ? setup(state) : ''
  $('#composer').hidden = !record
  $('#composer').innerHTML = record ? composer(ctx) : ''
  if (record) $('#question').value = state.inputs.get(ctx.row.id) ?? ''
  $('nav').innerHTML = (collapsed ? toggle : '') + Object.entries(tabs).map(([key,label]) => {
    const enabled = record || (key === 'Code' && project) || (key === 'Evaluation' && draft)
    return `<button title="${key}" data-tab="${key}" aria-current="${key === tab}" ${enabled ? '' : 'disabled'}>${icon(key)}${label}</button>`
  }).join('') + (record ? `<span class="runStatus">${h(status(record))}</span>` : '')
  $('article').dataset.view = tab
  $('article').innerHTML = record || project ? workspace(ctx) :
    `<section class="start"><h1>无法读取项目</h1>
      <p>请确认登记的 Python 源码、测试与运行配置和基线提交一致，或切换其他项目。</p>
      ${button('add','重新读取')}</section>`
  if ($('#probe')) $('#probe').checked = state.checkProbe
  if ($('#chart')) frame.observe($('#chart'))
  if (end) $('#thread').scrollTop = $('#thread').scrollHeight
  if (at) document.getElementById(at)?.scrollIntoView({block:'start'})
}

function reset(id) {
  state.formVersion++
  Object.assign(state, {
    id, record:null, pick:null, instance:null, holdout:null, file:null, metric:-1,
    tab:id ? 'Overview' : 'Code', verified:false, chats:[], inputs:new Map(), draft:null,
    project:null, spec:null, goal:'', description:'', limit:2, upload:null, dataError:null, mode:'fixture',
    limits:{}, checkProbe:true, collapsed:false
  })
  $('article').scrollTop = $('#thread').scrollTop = 0
}

async function selectProject(spec, current) {
  const project = await api('project',{scenario:spec.id})
  if (!current()) return
  reset(null)
  const scenario = scenarioFor(spec.id, spec.title)
  Object.assign(state, {
    spec, scenario, project, limit:scenario.fixtureLimit ?? 2,
    goal:spec.goal, description:spec.description
  })
  display()
}

async function open(id, current) {
  const record = await api('run?id=' + encodeURIComponent(id))
  if (!current()) return
  reset(id)
  state.record = record
  display()
}

async function route(address) {
  if (address && address !== location.pathname + location.search) {
    history.pushState(null, '', address)
  }
  if ($('dialog').open) $('dialog').close()
  const version = ++state.routeVersion
  const current = () => version === state.routeVersion
  const params = new URLSearchParams(location.search)
  const id = params.get('record')
  const requested = params.get('project') || 'scheduling'
  const spec = state.index.projects.find(p => p.id === requested)
  try {
    if (id) await open(id, current)
    else if (spec) await selectProject(spec, current)
    else throw Error('找不到示例项目')
  } catch (error) {
    if (!current()) return
    reset(null)
    if (!id && spec) {
      const scenario = scenarioFor(spec.id, spec.title)
      Object.assign(state, {spec, scenario, limit:scenario.fixtureLimit ?? 2,
        goal:spec.goal, description:spec.description})
    }
    display()
    notice(error.message)
  }
}

function updateData(upload, dataError = null) {
  state.formVersion++
  Object.assign(state, {upload, dataError, draft:null, tab:'Code', file:null})
  display()
}

async function readDataset(file) {
  if (!file) return
  const routeVersion = state.routeVersion
  const format = file.name.split('.').at(-1).toLowerCase()
  if (!file.name.includes('.') || !state.spec.datasetFormats.includes(format)) {
    return updateData(null, '请选择 ' + state.spec.datasetFormats.join(' / ') + ' 文件')
  }
  if (file.size > 65536) return updateData(null, '输入文件上限为 64 KiB')
  if (!file.size) return updateData(null, '输入文件为空')
  try {
    const bytes = await file.arrayBuffer()
    const text = new TextDecoder('utf-8',{fatal:true, ignoreBOM:true}).decode(bytes)
    if (routeVersion === state.routeVersion) updateData({name:file.name, format, text})
  } catch {
    if (routeVersion === state.routeVersion) updateData(null, '无法读取文件，请使用 UTF-8 编码')
  }
}

async function plan() {
  const {goal, description, mode, checkProbe, spec, upload, routeVersion, formVersion} = state
  const limit = attemptLimit(state)
  if (limit === null) return
  invalidate()
  const current = () => routeVersion === state.routeVersion && formVersion === state.formVersion
  let draft
  try {
    const dataset = upload ? {format:upload.format, text:upload.text} : undefined
    const policy = mode === 'codex' ? 'attempts' : undefined
    draft = await api('plan',{goal, description, mode, checkProbe, limit, scenario:spec.id, dataset, policy})
  } catch (error) {
    if (!current()) return
    if (upload && error.message.startsWith('输入数据错误')) return updateData(upload,error.message)
    state.tab = 'Code'
    display()
    throw error
  }
  if (!current()) return
  state.project = draft.project
  state.file = null
  state.draft = draft
  state.tab = 'Evaluation'
  $('article').scrollTop = 0
  display('',true)
  if (!checkProbe) $('.probe.warn')?.scrollIntoView({block:'center'})
}

function confirmDialog(title, message, action) {
  const dialog = $('dialog')
  dialog.innerHTML = `<h2 id="confirm-title">${h(title)}</h2><p>${h(message)}</p>
    <div class="actions">${button('cancel','取消',false,'secondary')}${button(action, title)}</div>`
  dialog.showModal()
}

async function start() {
  if (!state.draft?.plan.valid || state.index.active || state.index.otherActive) return
  const {ticket, token, limit} = state.draft
  const {routeVersion} = state
  const {id} = await api('start', {ticket, confirm:token, ...(limit>4?{confirmLimit:limit}:{})})
  if (routeVersion !== state.routeVersion) return
  state.draft = null
  notice('正在准备实验，核对基线…',true)
  while (true) {
    state.index = await api('state')
    if (routeVersion !== state.routeVersion) return
    if (state.index.records.includes(id)) break
    if (state.index.active !== id) throw Error(state.index.errors[id] ?? '无法读取实验')
    await new Promise(resolve => setTimeout(resolve,350))
  }
  if (routeVersion === state.routeVersion) await route('/examples?record=' + encodeURIComponent(id))
  notice('')
}

async function ask(ctx, suggest) {
  const question = $('#question').value.trim()
  if (!question) return $('#question').focus()
  const id = ctx.row.id
  if (suggest) {
    const text = id + '，' + question
    await api('suggest', {id:state.id, text})
    state.chats.push({question, pick:id, title:'已提交搜索建议',
      text:'下一次尚未组装的请求将采用最新建议。可在实际请求中核对。'})
  } else state.chats.push({question, ...answer(ctx,question)})
  state.inputs.delete(id)
  display('',true)
  $('#question').focus()
}

async function verify(id, runId) {
  state.verifying = id
  state.verified = false
  display()
  const current = () => state.id === id && state.record?.experiment.runId === runId
  try {
    const checked = await api('verify',{id})
    if (checked.runId !== runId) throw Error('记录已变化，请重新打开后复算')
    if (current()) {
      state.verified = true
      notice('复算一致')
    }
  } catch (error) {
    if (current()) notice(error.message)
  } finally {
    state.verifying = null
    if (state.record && state.tab === 'Delivery') display()
  }
}

async function act(action) {
  const {id, draft, record} = state
  const ctx = record && context(state)
  if ($('dialog').open) $('dialog').close()
  switch (action) {
    case 'cancel': return
    case 'collapse':
      state.collapsed = !state.collapsed
      display()
      $(state.collapsed ? 'nav .toggle' : 'aside .toggle').focus()
      return
    case 'builtin': return updateData(null)
    case 'sample': return updateData(state.scenario.sample)
    case 'add': return route()
    case 'clarify': state.goal = state.spec.goal; return plan()
    case 'plan': return plan()
    case 'confirm':
      if (!draft?.plan.valid || state.index.active || state.index.otherActive) return
      return confirmDialog(draft.limit > 4 ? '核对实验预算' : '确认并启动',
        (draft.mode === 'codex' ? '每次尝试调用本机 Codex，会使用账户额度。' : '固定提案在本机运行。') +
        `最多 ${draft.limit} 次，失败计次。${draft.mode === 'codex' ? `单次最多 ${draft.timeoutSeconds} 秒。` : ''}\n\n` +
        (draft.dataset ? `${state.upload.name} · ${draft.dataset.length} 例开发数据 · ${draft.datasetSha256.slice(0,12)}\n仅在独立合成实例上复评。\n\n` : '') +
        `目标为「${draft.plan.goal}」。\n\n${draft.project.target.path}\n${state.spec.evaluator}\n基线 ${draft.project.sha.slice(0,10)}`,
        draft.limit > 4 ? 'confirm-budget' : 'start')
    case 'confirm-budget':
      if (!draft?.plan.valid || state.index.active || state.index.otherActive) return
      return confirmDialog('确认额度并启动',
        `本次允许最多 ${draft.limit} 次 Codex 尝试。确认账户额度足够后启动。`,'start')
    case 'start':
      try { await start() }
      catch (error) {
        state.draft = null
        state.tab = 'Code'
        display()
        throw error
      }
      return
    case 'ask': return ask(ctx,false)
    case 'suggest': return ask(ctx,true)
    case 'stop': return confirmDialog('确认停止','已授权的尝试继续完成，随后停止。','halt')
    case 'halt':
      await api('stop',{id})
      record.stopRequested = true
      break
    case 'verify':
      // Keep switching records and live controls available during a slow replay.
      if (!state.verifying) void verify(id, record.experiment.runId)
      return
    case 'review': {
      const current = await api('run?id=' + id)
      if (!reviewable({record:current}) || current.decision.patchSha256 !== record.decision.patchSha256) {
        state.record = current
        state.verified = false
        display()
        return notice(current.reviewBlocked || '记录已变化，请重新核对交付结果')
      }
      return confirmDialog('确认创建评审分支',
        `将从原始基线应用 ${ctx.winner.id} 的完整补丁，重跑回归和门禁。不会合并。补丁 SHA-256 为 ${record.decision.patchSha256}。`,'retain')
    }
    case 'retain':
      notice('正在验包并执行回归和门禁…',true)
      try {
        await api('review',{id, confirm:record.decision.patchSha256})
      } catch (error) {
        state.record = await api('run?id=' + id)
        display()
        throw error
      }
      state.record = await api('run?id=' + id)
      state.tab = 'Delivery'
      notice('已创建本地评审分支')
      break
  }
  display()
}

async function task(fn) {
  if (state.busy) return
  state.busy = true
  document.body.setAttribute('aria-busy','true')
  const selectors = document.querySelectorAll('select:not(:disabled), #probe, #dataset')
  for (const select of selectors) select.disabled = true
  try {
    await fn()
  } catch (error) {
    notice(error.message)
  } finally {
    for (const select of selectors) select.disabled = false
    document.body.removeAttribute('aria-busy')
    state.busy = false
  }
}

function navigate(element) {
  const {act:action,tab,pick,metric,file,at} = element.dataset
  if (action) return act(action)
  if (tab) {
    state.tab = tab
    $('article').scrollTop = 0
  }
  if (pick) {
    state.pick = pick
    state.instance = state.file = null
    $('#thread').scrollTop = 0
  }
  if (metric != null) state.metric = +metric
  if (file) state.file = file
  display(at)
  if (file) $('.source .highlight')?.scrollIntoView({block:'center'})
}

document.addEventListener('click',e => {
  const target = e.target.closest('[data-act],[data-pick],[data-tab],[data-metric],[data-file]')
  if (target) task(() => navigate(target))
})
document.addEventListener('input',({target}) => {
  if (target.id === 'question') {
    state.pick = context(state).row.id
    state.inputs.set(state.pick, target.value)
  }
  if (['goal','description','limit'].includes(target.id)) {
    state.formVersion++
    state[target.id] = target.value
    invalidate()
    if (target.id === 'limit') {
      state.limits[state.mode] = target.value
      const valid = attemptLimit(state) !== null
      target.setAttribute('aria-invalid', !valid)
      $('#limit-message').hidden = valid
      $('[data-act="plan"]').disabled = !valid || !state.project || !!state.dataError
    }
  }
})
function invalidate() {
  if (!state.draft) return
  state.draft = null
  state.tab = 'Code'
  $('[data-act="confirm"]').disabled = true
  $('nav [data-tab="Evaluation"]').disabled = true
  $('#thread > .event')?.remove()
  for (const tab of document.querySelectorAll('nav button[data-tab]')) tab.setAttribute('aria-current', tab.dataset.tab === 'Code')
  $('article').dataset.view = 'Code'
  $('article').innerHTML = workspace({...state, row:{}, draft:true})
}

document.addEventListener('change',({target}) => {
  if (target.id === 'limit') return
  task(async () => {
    const {id,value} = target
    if (id === 'dataset') return readDataset(target.files[0])
    if (id === 'candidate') return navigate({dataset:{pick:value}})
    if (id === 'registered') return route('/examples?project=' + encodeURIComponent(value))
    if (id === 'probe') {
      state.formVersion++
      state.checkProbe = target.checked
      return plan()
    }
    if (id === 'mode') {
      state.formVersion++
      state.mode = value
      state.limit = state.limits[value] ?? (value === 'fixture' ? allowedAttempts(state) : 2)
      state.draft = null
      state.tab = 'Code'
    } else if (id === 'instance' || id === 'holdout') state[id] = value
    else return
    display()
  })
})

const divider = $('#divider')
function resize(percent) {
  const width = Math.min(48,Math.max(23,percent))
  $('#split').style.setProperty('--agent',width + '%')
  divider.setAttribute('aria-valuenow', Math.round(width))
}
divider.addEventListener('pointerdown',e => divider.setPointerCapture(e.pointerId))
divider.addEventListener('pointermove', e => {
  if (divider.hasPointerCapture(e.pointerId)) resize(100 * e.clientX / innerWidth)
})
document.addEventListener('keydown',e => {
  if (e.isComposing) return
  if (e.target === divider && ['ArrowLeft','ArrowRight'].includes(e.key)) {
    e.preventDefault()
    resize(+divider.getAttribute('aria-valuenow') + (e.key === 'ArrowRight' ? 2 : -2))
  }
  if (e.target.id === 'question' && e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    task(() => act('ask'))
  }
  if (e.target.matches('g[data-pick]') && ['Enter',' '].includes(e.key)) {
    e.preventDefault()
    task(() => navigate(e.target))
  }
})

async function poll(onFocus = false) {
  const {id, record, index:previous, routeVersion} = state
  if (state.busy || $('dialog').open || (!previous.active && !previous.otherActive && !onFocus)) return
  const index = await api('state')
  const recheck = onFocus && record?.decision?.eligible && !record.readOnly
  const next = id && (id === previous.active || recheck) ? await api('run?id=' + id) : null
  if (state.busy || state.routeVersion !== routeVersion || state.id !== id ||
      record !== state.record || state.index !== previous) return
  state.index = index
  if (next && (next.events.length !== record.events.length || next.status !== record.status ||
      next.stopRequested !== record.stopRequested || next.reviewBlocked !== record.reviewBlocked ||
      next.review?.digest !== record.review?.digest)) {
    const editing = document.activeElement === $('#question')
    state.record = next
    display()
    if (editing) $('#question').focus()
  } else if (previous.active !== index.active || previous.otherActive !== index.otherActive || previous.records.join() !== index.records.join()) {
    // A run started in another tab. Keep the current form and its caret intact.
    header(record ? context(state) : {plan:state.draft?.plan})
    if (!record && state.spec) {
      $('[data-act="confirm"]').disabled = !state.draft?.plan.valid || !!index.active || !!index.otherActive
      $('#waiting').hidden = !index.active && !index.otherActive
    }
  }
}

task(async () => {
  renderHeader('examples')
  state.index = await api('state')
  await route()
})
window.addEventListener('popstate', () => route())
setInterval(() => poll().catch(error => notice(error.message)),1200)
window.addEventListener('focus', () => poll(true).catch(error => notice(error.message)))
