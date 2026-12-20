import {h} from './ui.js'
import {isNativeStudy,studyScoreLabel} from './gh-results.js'

const labels = {
  iterations:'有效迭代上限', patience:'连续未改善轮数', seconds:'运行时长上限（秒）',
  target:'目标值', islands:'岛屿数', population:'种群容量', archive:'精英容量',
  bins:'特征分箱', exploration:'探索 %', exploitation:'精英利用 %', weighted:'加权采样 %',
  migrationInterval:'迁移间隔（代）', migrationRate:'迁移比例 %', seed:'随机种子'
}
const phasedTasks='根据近期开发集反馈和剩余预算，在广泛探索、深入优化、突破停滞和精细收敛之间切换。调用上限不变。'
function modeLabel(s) {
  if (s.searchMode==='adaptive') return '自适应搜索'
  if (s.searchMode==='native') return 'OpenEvolve 原生采样'
  if (s.searchMode) return s.searchMode
  if (s.qualitySearch) return '质量搜索 · 含新最佳跟进'
  return s.followNewBest?'刷新最佳后优先跟进':'经典搜索'
}
const populationFields=['islands','population','archive','migrationInterval','migrationRate']
const reasons = {
  insufficient_time:'剩余预算不足以完成一轮提案与完整求解',
  calls:'达到调用上限', iterations:'达到有效迭代目标', patience:'连续未改善',
  target:'达到目标值', time:'达到时间上限', manual:'手动停止', quota:'模型额度不足',
  auth:'模型授权失败', timeout:'模型请求超时', engine_error:'本地调度失败',
  unavailable:'模型不可用', cli_error:'本机模型命令失败', invalid_events:'无法核实模型回执',
  tool_use:'模型请求了未授权的工具', output_limit:'输出超过限制'
}
const field = key=>document.querySelector('#'+key)
const projectModes=new WeakMap()
const adaptiveMode={qualitySearch:true,searchMode:'adaptive'}

function initialMode(strategy={}) {
  const flags=Object.fromEntries(['qualitySearch','followNewBest'].filter(key=>typeof strategy[key]==='boolean')
    .map(key=>[key,strategy[key]]))
  const {searchMode}=strategy
  const supported=['native','adaptive'].includes(searchMode) && flags.qualitySearch!==false && !flags.followNewBest
  if (supported) return {flags:{...flags,qualitySearch:true,searchMode},notice:''}
  const notice=searchMode!=null?'已保存的搜索方式与当前策略不兼容，已按支持的设置预填。':''
  return {flags:Object.keys(flags).length?flags:adaptiveMode,notice}
}

const comparison = direction => direction==='min'?'≤':direction==='max'?'≥':''

function effectiveIterations(cap) {
  const input=field('iterations')
  return input.value===''?Math.min(cap,Number(input.max)):input.valueAsNumber
}

function values() {
  const strategy=Object.fromEntries(Object.keys(labels).map(key=>{
    const input=field(key)
    return [key,input.valueAsNumber]
  }))
  strategy.iterations=effectiveIterations(field('limit').valueAsNumber)
  if (field('target').value==='') strategy.target=null
  if (field('patience').value==='') strategy.patience=0
  return strategy
}

export function strategyInput() {
  const s=values()
  if (s.exploration+s.exploitation+s.weighted!==100) {
    field('advanced').open=true
    throw Error('探索、精英利用和加权采样的比例之和应为 100%')
  }
  if (s.population<Math.max(s.islands,s.archive)) {
    field('advanced').open=true
    throw Error('种群容量不能小于岛屿数或精英容量')
  }
  // The historical file-only API accepts the original strategy fields only.
  const root=field('strategy')
  if (root.dataset?.qualitySearch!=null) return {...s,...(projectModes.get(root)?.flags??adaptiveMode)}
  return s
}

function entry(key, bounds) {
  const [low,high] = bounds[key] ?? []
  const note={
    seconds:'<span class="budget-unit" id="seconds-zero">0 不限</span>',
    target:'<span class="budget-unit" id="target-operator"></span>',
    patience:'<span class="budget-unit">0 关闭</span>',
  }[key]??''
  const options=key==='target'?'step="any" placeholder="选填"':
    `inputmode="numeric" min="${low}" max="${high}" step="1"${key==='iterations'?
      ' placeholder="跟随调用上限"':key==='patience'?'':' required'}`
  return `<label>${labels[key]}${note}<input type="number" id="${key}" ${options}></label>`
}

// The project sandbox permits 1–3 seconds unless a registered runner owns the limit.
const defaultSolveSeconds=3
export function configureSolve(fixedSeconds=null, seconds=null, maxSolverSeconds=null) {
  const control=field('solverSeconds')
  control.readOnly=fixedSeconds!=null && maxSolverSeconds==null
  control.value=control.readOnly?fixedSeconds:seconds??maxSolverSeconds??defaultSolveSeconds
  control.max=maxSolverSeconds??fixedSeconds??defaultSolveSeconds
  control.title=control.readOnly?'由项目运行环境固定':'可设置 1–'+control.max+' 秒'
  field('strategy')?.dispatchEvent(new Event('strategy:solve'))
}

export function solveConfig(meta) {
  if (meta.fixedSeconds!=null && meta.maxSolverSeconds==null) return {}
  const max=meta.maxSolverSeconds??defaultSolveSeconds
  const seconds=field('solverSeconds').valueAsNumber
  if (!Number.isInteger(seconds) || seconds<1 || seconds>max) {
    field('advanced').open=true
    throw Error('单次求解时间须为 1–'+max+' 秒的整数')
  }
  if (seconds===max && meta.config.solverSeconds==null) return {}
  return {solverSeconds:seconds}
}

function reservation(seconds,solve,warningOnly=false) {
  if (!seconds || !solve || (warningOnly && solve!==200 && Number(field('solverSeconds')?.max)!==200)) return ''
  const reserve=90+solve+20
  return seconds<reserve?`总时长不足 ${reserve} 秒，无法启动一轮完整求解。`:
    warningOnly?'':`每轮启动前需剩余至少 ${reserve} 秒（提案 90 秒、求解 ${solve} 秒、校验与调度 20 秒）。`
}

function usablePatience(strategy,max) {
  // The controller checks its iteration cap before patience.
  return strategy.patience>0 && strategy.patience<max
}

// Keep this calculation in step with custom.strategy.recommend_budget.
export function recommendBudget(s,limit,manual={}) {
  const rounds=Math.min(s.iterations,limit)
  const islands=manual.islands??Math.min(s.islands,Math.max(1,Math.floor(rounds/4)))
  const population=manual.population??Math.max(islands,manual.archive??1,Math.min(s.population,rounds+1))
  const archive=manual.archive??Math.min(s.archive,Math.ceil(rounds/4),population)
  const migrationRate=manual.migrationRate??(islands>1?s.migrationRate:0)
  const migrationInterval=manual.migrationInterval??(migrationRate
    ?Math.min(s.migrationInterval,Math.max(1,Math.floor(rounds/(2*islands)))):s.migrationInterval)
  return {islands,population,archive,migrationInterval,migrationRate}
}

function populationSummary(s) {
  const migration=s.islands>1 && s.migrationRate?`每 ${s.migrationInterval} 代迁移 ${s.migrationRate}%`:'迁移关闭'
  return `${s.islands} 岛、种群 ${s.population}、精英 ${s.archive}、${migration}`
}

export function configure({bounds,maxCalls}) {
  const el=field('strategy')
  const entries = keys=>keys.map(key=>entry(key,bounds)).join('')
  el.innerHTML = `<div class="strategy-head"><h2>停止条件</h2><small>任一满足即停</small></div>
    <div class="strategy-row" id="budget-fields">
      ${entry('seconds',bounds)}
      <label>模型调用上限（含失败）<input id="limit" type="number" required min="1" max="${maxCalls}" value="2" step="1" inputmode="numeric" aria-describedby="attempt-hint"></label>
      ${entry('target',bounds)}
      ${entry('patience',bounds)}
    </div>
    <div id="attempt-hint" role="status"></div>
    <details id="advanced"><summary>高级配置</summary>
      <div class="strategy-grid" id="iteration-setting">
        ${entry('iterations',bounds)}
        ${el.dataset?.qualitySearch!=null?'<label>单次求解时间（秒）<input type="number" id="solverSeconds" min="1" step="1" required></label>':''}
      </div>
      <h3>种群与精英</h3><div class="strategy-grid">${entries(['islands','population','archive','bins'])}</div>
      <h3>亲本采样<span id="proportions"></span></h3><div class="strategy-grid">${entries(['exploration','exploitation','weighted'])}</div>
      <h3>迁移与复现</h3><div class="strategy-grid">${entries(['migrationInterval','migrationRate','seed'])}</div>
      <small>迁移比例填 0 表示关闭。种子控制本地采样，模型返回的代码可能不同。</small>
    </details>`
  let project=null
  field('iterations').max=bounds.iterations[1]
  const overrides=new Set()
  const defaults={seconds:0,target:null,bins:10,exploration:25,exploitation:65,weighted:10,seed:42}
  function reset() {
    overrides.clear()
    for (const [key,value] of Object.entries(defaults)) {
      field(key).value=(project?.strategy??defaults)[key]??value??''
    }
    // Imported strategies are input to a new draft, never an authorization.
    const fresh=!project || (project.imported && !project.reused && project.limit===undefined)
    field('limit').value=fresh?2:(project.limit??'')
    const initial=project?.imported || project?.quickstart || project?.reused?project.strategy:null
    projectModes.set(el,initialMode(initial??{}))
    field('patience').value=initial?.patience??0
    field('iterations').value=initial?.iterations??''
    for (const key of populationFields) {
      field(key).value=initial?.[key]??''
      if (initial?.[key]!=null) overrides.add(key)
    }
    update()
  }
  function derive(cap) {
    const iterations=effectiveIterations(cap)
    const rounds=Math.min(cap,iterations)
    if (!Number.isInteger(rounds) || rounds<1) return
    const manual=Object.fromEntries([...overrides].map(k=>[k,field(k).valueAsNumber]))
    if (Object.values(manual).some(v=>!Number.isFinite(v))) return
    // No preset ceilings. Allocate roughly four rounds per island at small
    // budgets, scaling more slowly for longer searches.
    const advice=recommendBudget({
      iterations,islands:Math.min(8,Math.ceil(Math.sqrt(rounds/2)),manual.population??Infinity),
      population:bounds.population[1],archive:bounds.archive[1],
      migrationInterval:Math.min(rounds,bounds.migrationInterval[1]),migrationRate:10
    },cap,manual)
    for (const [key,value] of Object.entries(advice)) {
      if (!overrides.has(key)) field(key).value=value
    }
  }
  function update(event) {
    const cap=field('limit').valueAsNumber
    const id=event?.target?.id
    if (populationFields.includes(id)) overrides.add(id)
    const capLimit=project?.maxCalls??maxCalls
    const valid=cap>=1 && cap<=capLimit && Number.isInteger(cap)
    if (valid) derive(cap)
    const s=values()
    const total=s.exploration+s.exploitation+s.weighted
    field('proportions').textContent = '合计 '+(Number.isFinite(total)?total+'%':'—')
    field('proportions').classList.toggle('warn',total!==100)
    const hint=field('attempt-hint')
    const iterationLimit=Number(field('iterations').max)
    const validIterations=Number.isInteger(s.iterations) && s.iterations>=1 && s.iterations<=iterationLimit
    hint.classList.toggle('budget-limited',!valid || !validIterations || cap!==s.iterations)
    const max=Math.min(cap,s.iterations)
    const explicit=field('iterations').value!==''
    const iterationNote=explicit?`单独设置 ${s.iterations} 轮，`:cap>s.iterations?'受有效迭代硬上限限制，':''
    const rounds=validIterations?`${iterationNote}最多 ${max} 轮有效迭代。`:
      `有效迭代上限请输入 1–${iterationLimit} 的整数。`
    const solve=Number(field('solverSeconds')?.value)
    const warning=reservation(s.seconds,solve,true)
    const details=[
      usablePatience(s,max)?`连续 ${s.patience} 轮有效迭代未改善即停。`:
        s.patience>0?'当前上限内不会触发连续未改善早停。':'',
      warning||(s.seconds>0?(el.dataset?.qualitySearch!=null?'限制在搜索时限内。':'到时完成当前轮后停止。'):''),
    ]
    const modeNotice=projectModes.get(el)?.notice??''
    hint.hidden=el.dataset?.qualitySearch!=null && valid && validIterations && !explicit &&
      cap===s.iterations && !warning && !modeNotice && !s.patience
    hint.textContent=(valid ? rounds+details.join('') :
      '调用上限请输入 1–'+capLimit+' 的整数')+modeNotice
  }
  el.addEventListener('strategy:project',({detail:{settings=null,editing=false}})=>{
    // Applying a designer edit re-inspects the same project without its local
    // budget file. Preserve all typed fields while refreshing execution caps.
    project=settings??null
    field('limit').max=settings?.maxCalls??maxCalls
    field('iterations').max=settings?.maxIterations??bounds.iterations[1]
    const registered=!!settings?.registered || !!settings && !settings.reused && !settings.imported
    field('seconds').max=registered?3600:bounds.seconds[1]
    field('seconds').min=registered?1:bounds.seconds[0]
    if (editing) update()
    else reset()
  })
  el.addEventListener('strategy:direction',({detail})=>{
    field('target-operator').textContent=comparison(detail?.direction)
  })
  el.addEventListener('input',update)
  el.addEventListener('strategy:solve',update)
  el.addEventListener('invalid',e=>{
    if (field('advanced').contains(e.target)) field('advanced').open=true
  },true)
  reset()
}

function displayValue(key,value) {
  if ((key==='seconds' && value===0) || (key==='target' && value===null)) return '不限'
  if (key==='patience' && value===0) return '关闭'
  return value??'—'
}

function estimate(inputs,plan) {
  const {limit,strategy:s}=inputs
  const max=Math.min(limit,s.iterations)
  const score=plan.baseline?.score
  const direction=plan.config?.direction??inputs.direction
  const hasGoal=Number.isFinite(s.target)
  const reached=hasGoal && Number.isFinite(score) &&
    (direction==='min'?score<=s.target:direction==='max' && score>=s.target)
  const early=[]
  if (hasGoal) early.push([studyScoreLabel(plan.study,'目标值'),comparison(direction),s.target].filter(value=>value!=='').join(' '))
  if (usablePatience(s,max)) early.push('连续 '+s.patience+' 轮未改善')
  const earlyStop=early.length?early.join(' 或 ')+'即早停。':''
  const limits=limit<s.iterations
    ? `目标 ${s.iterations} 轮，受调用上限限制，最多 ${max} 轮。`
    : `最多 ${max} 轮有效迭代，不超过实际请求次数。`
  // The legacy controller checks time between proposals.
  const reserve=reservation(s.seconds,plan.config?.environment?.solverSeconds)
  const ms=isNativeStudy(plan.study)||reserve?null:plan.preflight?.durationMs
  let forecast=''
  if (!reached && s.seconds>0 && Number.isFinite(ms) && ms>0) {
    const count=Math.min(max,Math.ceil(s.seconds*1000/ms))
    const cost=ms<1000?ms+' ms':Number((ms/1000).toFixed(2))+' 秒'
    forecast=`按基线耗时 ${cost} 估计可启动 ${count} 轮，未计模型耗时。`
  }
  const overview=reached?`基线已达标（${comparison(direction)} ${s.target}），预计 0 轮，不发起提案。`:limits
  const runsToDeadline=isNativeStudy(plan.study) || ['native','adaptive'].includes(s.searchMode)
  const timing=reserve||(s.seconds?(runsToDeadline?'超时未完成的提案不参与选优。':'到时完成当前轮后停止。'):'')
  const notes=reached?'':forecast+earlyStop+timing+
    (s.patience && !usablePatience(s,max)?'当前上限内不会触发连续未改善早停。':'')
  return `<p><b class="${!reached && limit<s.iterations?'budget-limited':'budget-count'}">${h(overview)}</b>${h(notes)}</p>`
}

export function phasedSearch(context) {
  const policy=context.qualityContext
  return context.strategy?.qualitySearch===true && context.strategy.searchMode==='adaptive' &&
    [4,5].includes(policy?.version) && policy.referenceLimit===4 && policy.referenceFormat==='mechanisms'
}

export function summary(inputs,plan=null) {
  const s=inputs.strategy
  if (!s) return ''
  const context=plan??inputs
  const config=context.config
  const fixed=context.study?.seconds??(context.trustedBenchmark===true?
    context.baseline?.artifacts?.benchmark?.seconds:null)
  const solve=fixed??config?.environment?.solverSeconds??config?.solverSeconds??context.solverSeconds??3
  const limits=[
    s.seconds?`总预算 ${s.seconds} 秒`:'总时长不限',
    `${inputs.mode==='offline'?'受控提案':'调用上限'} ${inputs.limit} 次`
  ]
  if (config && Number.isFinite(solve)) limits.push('单次求解 ≤ '+solve+' 秒')
  if (config || s.searchMode || s.qualitySearch || s.followNewBest) {
    const original=plan?.originalStrategy
    const previous=original && modeLabel(original)!==modeLabel(s)?modeLabel(original)+' → ':''
    limits.push(previous+modeLabel(s))
  }
  if (plan && config && s.searchMode==='adaptive') {
    const original=plan.originalStrategy
    if (Number.isInteger(original?.iterations) && original.iterations!==s.iterations) {
      limits.push(`有效迭代上限 ${original.iterations} → ${s.iterations}`)
    }
    if (original?.patience && !s.patience) limits.push('已关闭连续未改善早停')
    limits.push(populationSummary(s))
  }
  if (!plan) limits.push('目标 '+s.iterations+' 轮',s.islands+' 岛','精英 '+s.archive)
  const allocation=phasedSearch(context)?phasedTasks:
    s.searchMode==='adaptive' && context.qualityContext?.version===3?
      '每 20 次尝试分配深入 8 次、创新 5 次、分支组合 3 次、独立设计 4 次。':''
  return `<div class="search-info">
    <p>${h(limits.join(' · '))}</p>
    ${allocation?`<p>${allocation}</p>`:''}
    ${plan?estimate(inputs,plan):''}
    <details><summary>策略参数</summary>
    <dl>${Object.entries(labels).map(([key,label])=>`<div><dt>${label}</dt><dd>${h(displayValue(key,s[key]))}</dd></div>`).join('')}</dl>
    </details></div>`
}

export function progress(record,rows) {
  const s=record.inputs.strategy
  if (!s) return ''
  const valid=rows.filter(r=>r.id!=='P00' && r.evaluation?.valid).length
  const reason=record.stopReason
  let stop=reasons[reason]??''
  if (reason==='calls') {
    const skipped=rows.filter(r=>r.id!=='P00' && !r.evaluation?.valid).length
    if (record.mode==='offline') stop='已完成受控提案'
    if (skipped) stop+='，'+skipped+' 次未形成有效迭代'
  }
  if (reason==='patience') stop='连续 '+s.patience+' 轮未改善'
  if (reason==='time') stop='达到 '+s.seconds+' 秒时间上限'
  if (reason==='target' && !valid) stop='基线已达标'
  const elapsed=reason && Number.isFinite(record.elapsed)?'搜索耗时 '+Number(record.elapsed.toFixed(2))+' 秒':''
  return `<div class="progress"><b>有效迭代 ${valid} / ${h(s.iterations)}</b>
    ${[stop,elapsed].filter(Boolean).map(text=>`<span>${h(text)}</span>`).join('')}</div>`
}

export function elitePanel(record,rows,pick) {
  if (!record.inputs.strategy) return ''
  const chosen=rows.find(row=>row.id===pick) ?? rows.at(-1)
  const elites=record.elites ?? rows.at(-1)?.elites ?? []
  return `<section class="elite-panel"><h2>精英档案</h2>
    <div class="elites">${elites.map(id=>{
      const row=rows.find(r=>r.id===id)
      return `<button data-pick="${h(id)}" aria-pressed="${id===chosen.id}">${h(id)}
        <strong>${h(row?.evaluation?.score??'—')}</strong>${id===record.best?' · 最佳':''}</button>`
    }).join('')}</div>
    ${chosen.parent ? `<p>${h(chosen.id)}　岛 ${h(chosen.island)}　亲本 ${h(chosen.parent)}${chosen.parentSelection==='newBestFollowup'?'（刷新最佳后跟进）':''}　当轮最佳 ${h(chosen.best ?? '待评测')}${chosen.elites ? (chosen.elites.includes(chosen.id)?'　入选当轮精英':'　未入选当轮精英'):''}</p>`:''}
    ${summary(record.inputs)}</section>`
}
