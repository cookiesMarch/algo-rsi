import {h} from './ui.js'
import {isNativeStudy,studyScoreLabel} from './gh-results.js'

const names = {quick:'快速验证',standard:'常规探索',deep:'深度优化',research:'长期研究'}
const labels = {
  iterations:'有效迭代上限', patience:'连续未改善轮数', seconds:'搜索总时长（秒）',
  target:'目标分数', islands:'岛屿数', population:'种群容量', archive:'精英容量',
  bins:'特征分箱', exploration:'探索 %', exploitation:'精英利用 %', weighted:'加权采样 %',
  migrationInterval:'迁移间隔（代）', migrationRate:'迁移比例 %', seed:'随机种子'
}
const phasedTasks='根据近期开发集反馈和剩余预算，在广泛探索、深入优化、突破停滞和精细收敛之间切换。调用上限不变。'
const searchModes = {
  classic:['经典搜索','按当前岛屿与亲本采样比例搜索。'],
  native:['OpenEvolve 原生采样','由 OpenEvolve 选取亲本和参考程序。'],
  quality:['质量搜索','跟进新最佳，停滞时尝试较少使用的其他版本。'],
  adaptive:['自适应搜索',phasedTasks+'独立设计可在授权范围内重写算法。']
}
const manualFields = new Set(['target','seconds'])
const reasons = {
  insufficient_time:'剩余预算不足以完成一轮提案与完整求解',
  calls:'达到调用上限', iterations:'达到有效迭代目标', patience:'连续未改善',
  target:'达到目标分', time:'达到时间上限', manual:'手动停止', quota:'模型额度不足',
  auth:'模型授权失败', timeout:'模型请求超时', engine_error:'本地调度失败',
  unavailable:'模型不可用', cli_error:'本机模型命令失败', invalid_events:'无法核实模型回执',
  tool_use:'模型请求了未授权的工具', output_limit:'输出超过限制'
}
const field = key=>document.querySelector('#'+key)

function values() {
  return Object.fromEntries(Object.keys(labels).map(k=>
    [k,k==='target' && field(k).value==='' ? null : field(k).valueAsNumber]))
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
  const mode=field('searchMode')?.value
  if (mode && mode!=='classic') {
    s.qualitySearch=true
    if (mode!=='quality') s.searchMode=mode
  } else if (field('followNewBest')?.checked) s.followNewBest=true
  return s
}

function entry(key, bounds) {
  const [low,high] = bounds[key] ?? []
  return `<label>${labels[key]}${key==='seconds'?'<span class="budget-unit">0 不限</span>':''}<input type="number" id="${key}"
    ${key==='target'?'step="any" placeholder="选填"':
      `inputmode="numeric" min="${low}" max="${high}" step="1" required`}></label>`
}

// The evaluator or the sandbox sets this limit. Never use form data to raise it.
export function configureSolve(fixedSeconds=null, seconds=null) {
  field('solverSeconds').value=fixedSeconds??seconds??''
  field('solve-settings').hidden=fixedSeconds==null && seconds==null
  field('strategy')?.dispatchEvent(new Event('strategy:solve'))
}

function reservation(seconds,solve) {
  if (!seconds || solve!==200) return ''
  const reserve=90+solve+20
  return seconds<reserve?`总时长不足 ${reserve} 秒，无法启动一轮完整求解。`:
    `每轮启动前需剩余至少 ${reserve} 秒（提案 90 秒、求解 ${solve} 秒、校验与调度 20 秒）。`
}

function usablePatience(strategy,max) {
  // The controller checks its iteration cap before patience.
  return strategy.patience>0 && strategy.patience<max
}

function migrationHint(s,cap) {
  if (s.islands<2 || !s.migrationRate) return '迁移关闭'
  // Islands receive attempts in turn and advance only on valid evaluations.
  const first=(s.migrationInterval-1)*s.islands+1
  if (first>cap || s.migrationInterval>s.iterations) return '当前上限内无法触发迁移'
  return `最早第 ${first} 次尝试可触发迁移`
}

// Keep this calculation in step with custom.strategy.recommend_budget.
export function recommendBudget(s,limit) {
  const rounds=Math.min(s.iterations,limit)
  const islands=Math.min(s.islands,Math.max(1,Math.floor(rounds/4)))
  const population=Math.min(s.population,rounds+1)
  const archive=Math.min(s.archive,Math.ceil(rounds/4),population)
  const migrationRate=islands>1?s.migrationRate:0
  const migrationInterval=migrationRate
    ?Math.min(s.migrationInterval,Math.floor(rounds/(2*islands))):s.migrationInterval
  return {islands,population,archive,migrationInterval,migrationRate}
}

function budgetAdvice(s,max) {
  const fields=['islands','population','archive','migrationInterval','migrationRate']
  if (!Number.isInteger(max) || max<1 || fields.some(key=>!field(key).validity.valid) ||
      s.population<Math.max(s.islands,s.archive)) return null
  const advice=recommendBudget(s,max)
  if (fields.every(key=>s[key]===advice[key])) return null
  return advice
}

export function configure({presets,bounds,maxCalls}) {
  const el=field('strategy')
  const entries = keys=>keys.map(key=>entry(key,bounds)).join('')
  el.innerHTML = `<div class="strategy-head"><h2>搜索预算</h2></div>
    <div class="strategy-row" id="budget-fields">
      ${entry('seconds',bounds)}
      <label>模型调用上限（次）<input id="limit" type="number" required min="1" max="${maxCalls}" value="2" step="1" inputmode="numeric" aria-describedby="attempt-hint"></label>
    </div>
    <div id="attempt-hint" role="status"></div>
    <details id="advanced"><summary>高级配置</summary>
    <small id="preview"></small>
    <div class="presets" role="group" aria-label="搜索强度">${Object.entries(names).map(([key,label])=>
      `<button type="button" data-preset="${key}">${label}</button>`).join('')}</div>
    ${el.dataset?.qualitySearch!=null?`<div class="quality-settings">
      <label>搜索方式 <select id="searchMode" aria-describedby="search-mode-help">
        ${Object.entries(searchModes).map(([key,[label]])=>`<option value="${key}"${key==='adaptive'?' selected':''}>${label}</option>`).join('')}
      </select></label>
      <small id="search-mode-help"></small>
      <div class="migration-advice">
        <span id="budget-advice" role="status"></span>
        <button type="button" class="secondary" id="apply-budget-advice" aria-describedby="budget-advice" hidden>采用预算建议</button>
      </div>
    </div>`:''}
      <h3>停止条件</h3>
      <div class="strategy-grid">${entries(['target','iterations','patience'])}</div>
      <small>连续未改善轮数填 0 表示关闭早停。无效提案不计入有效迭代。</small>
      <h3>种群与精英</h3><div class="strategy-grid">${entries(['islands','population','archive','bins'])}</div>
      <h3>亲本采样<span id="proportions"></span></h3><div class="strategy-grid">${entries(['exploration','exploitation','weighted'])}</div>
      ${el.dataset?.followNewBest!=null?'<div><label><input type="checkbox" id="followNewBest"> 刷新最佳后优先跟进</label></div><small id="followup-help">用一次提案继续探索最新最佳。两次跟进之间至少安排两次常规采样。</small>':''}
      <h3>迁移与复现</h3><div class="strategy-grid">${entries(['migrationInterval','migrationRate','seed'])}</div>
      <small>迁移比例填 0 表示关闭。种子控制本地采样，模型返回的代码可能不同。</small>
    </details>`
  let selected='quick', project=null, advice=null
  const overrides=new Set()
  function derive(cap) {
    const p=presets[selected]
    if (!p) return
    const set=(key,value)=>{ if (!overrides.has(key)) field(key).value=value }
    set('iterations',Math.min(cap,p.iterations,project?.maxIterations??bounds.iterations[1]))
    const rounds=Math.min(cap,field('iterations').valueAsNumber)
    if (!Number.isInteger(rounds) || rounds<1) return
    set('patience',Math.min(p.patience,Math.floor(rounds*0.6)))
    set('islands',Math.min(p.islands,rounds))
    const islands=field('islands').valueAsNumber
    if (!Number.isInteger(islands) || islands<1) return
    const available=Math.ceil((rounds-1)/islands)
    set('migrationInterval',available>=2?Math.min(p.migrationInterval,available):p.migrationInterval)
    const interval=field('migrationInterval').valueAsNumber
    set('migrationRate',islands>1 && interval<=available?p.migrationRate:0)
  }
  function update(event) {
    const cap=field('limit').valueAsNumber
    const automatic=['iterations','patience','islands','migrationInterval','migrationRate']
    if (automatic.includes(event?.target?.id)) overrides.add(event.target.id)
    const capLimit=project?.maxCalls??maxCalls
    const valid=cap>=1 && cap<=capLimit && Number.isInteger(cap)
    if (valid && event?.target?.id!=='searchMode') derive(cap)
    const s=values()
    for (const node of el.querySelectorAll('[data-preset]')) {
      node.setAttribute('aria-pressed',String(node.dataset.preset===selected))
    }
    const total=s.exploration+s.exploitation+s.weighted
    field('proportions').textContent = '合计 '+(Number.isFinite(total)?total+'%':'—')
    field('proportions').classList.toggle('warn',total!==100)
    const hint=field('attempt-hint')
    hint.classList.toggle('budget-limited',!valid || cap<s.iterations)
    const max=Math.min(cap,s.iterations)
    const rounds=valid && Number.isInteger(s.iterations) && s.iterations>0
      ? cap<s.iterations ? `目标 ${s.iterations} 轮，受调用上限限制，最多 ${max} 轮。` :
        `最多 ${max} 轮。` : ''
    const solve=Number(field('solverSeconds')?.value)
    const details=[
      '失败也计次。',
      usablePatience(s,max)?`连续 ${s.patience} 轮未改善即早停。`:'',
      reservation(s.seconds,solve)||(s.seconds>0?(project||['native','adaptive'].includes(field('searchMode')?.value)?'限制在搜索时限内。':'到时完成当前轮后停止。'):''),
      s.target!=null?`达标分 ${s.target}。`:'',
    ]
    hint.textContent=valid ? rounds+details.join('') :
      '调用上限请输入 1–'+capLimit+' 的整数'
    const mode=field('searchMode')
    if (mode) {
      const follow=field('followNewBest')
      if (follow) {
        follow.disabled=mode.value!=='classic'
        field('followup-help').textContent=follow.disabled?'所选搜索方式自行决定何时跟进最佳。':
          '用一次提案继续探索最新最佳。两次跟进之间至少安排两次常规采样。'
      }
      field('search-mode-help').textContent=searchModes[mode.value][1]
      advice=valid?budgetAdvice(s,max):null
      const migration=advice?.migrationRate
        ?`每 ${advice.migrationInterval} 代迁移 ${advice.migrationRate}%`:'关闭迁移'
      field('budget-advice').textContent=advice
        ?`按最多 ${max} 轮建议 ${advice.islands} 岛、种群 ${advice.population}、精英 ${advice.archive}、${migration}。调用上限与时限不变。`:''
      field('apply-budget-advice').hidden=!advice
    }
    field('preview').textContent = [`${s.islands||'—'} 岛`, `种群 ${s.population||'—'}`,
      `精英 ${s.archive||'—'}`, valid?migrationHint(s,cap):''].filter(Boolean).join(' · ')
  }
  function apply(key,initial=false) {
    selected=key
    overrides.clear()
    for (const [k,v] of Object.entries(presets[key])) {
      if (initial || !manualFields.has(k)) field(k).value = v ?? ''
    }
    el.dispatchEvent(new Event('input',{bubbles:true}))
  }
  el.addEventListener('click',e=>{
    const key=e.target.closest('[data-preset]')?.dataset.preset
    if (key) apply(key)
    if (e.target.id==='apply-budget-advice' && advice) {
      for (const [key,value] of Object.entries(advice)) {
        field(key).value=value
        overrides.add(key)
      }
      field('advanced').open=true
      field('islands').focus()
      el.dispatchEvent(new Event('input',{bubbles:true}))
    }
  })
  el.addEventListener('strategy:project',({detail:{settings=null,editing=false}})=>{
    if (editing && JSON.stringify(settings)===JSON.stringify(project)) return
    const follow=field('followNewBest')
    if (follow) follow.checked=settings?.strategy?.followNewBest===true
    const mode=field('searchMode')
    if (mode) mode.value=settings?.strategy?.qualitySearch===true
      ?settings.strategy.searchMode??'quality':settings?.strategy?'classic':'adaptive'
    if (!project && !settings) {
      if (mode) update()
      return
    }
    project=settings??null
    const target=field('target')
    const targetLabel=target.parentElement?.firstChild
    if (targetLabel) targetLabel.textContent=project?.objective==='totalDistance'?'目标配送总距离':labels.target
    field('limit').max=settings?.maxCalls??maxCalls
    field('iterations').max=settings?.maxIterations??bounds.iterations[1]
    field('seconds').max=settings&&!settings.reused?3600:bounds.seconds[1]
    field('seconds').min=settings&&!settings.reused?1:bounds.seconds[0]
    if (!settings) {
      field('limit').value=2
      apply('quick',true)
      return
    }
    selected=null
    overrides.clear()
    field('limit').value=settings.limit??''
    for (const [key,value] of Object.entries(settings.strategy)) {
      if (!Object.hasOwn(labels,key)) continue
      overrides.add(key)
      field(key).value=value??''
    }
    update()
  })
  el.addEventListener('input',update)
  el.addEventListener('strategy:solve',update)
  el.addEventListener('invalid',e=>{
    if (field('advanced').contains(e.target)) field('advanced').open=true
  },true)
  apply('quick',true)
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
  if (hasGoal) early.push(studyScoreLabel(plan.study,'得分')+' '+(direction==='min'?'≤':'≥')+' '+s.target)
  if (usablePatience(s,max)) early.push('连续 '+s.patience+' 轮未改善')
  const earlyStop=early.length?early.join(' 或 ')+'即早停。':''
  const limits=limit<s.iterations
    ? `目标 ${s.iterations} 轮，受调用上限限制，最多 ${max} 轮。`
    : `按迭代上限最多 ${max} 轮。`
  // Search checks time between proposals. An admitted round can run past the budget.
  const reserve=reservation(s.seconds,plan.config?.environment?.solverSeconds)
  const ms=isNativeStudy(plan.study)||reserve?null:plan.preflight?.durationMs
  let forecast=''
  if (!reached && s.seconds>0 && Number.isFinite(ms) && ms>0) {
    const count=Math.min(max,Math.ceil(s.seconds*1000/ms))
    const cost=ms<1000?ms+' ms':Number((ms/1000).toFixed(2))+' 秒'
    forecast=`按基线耗时 ${cost} 估计可启动 ${count} 轮，未计模型耗时。`
  }
  const overview=reached?`基线已达标（${direction==='min'?'≤':'≥'} ${s.target}），预计 0 轮，不发起提案。`:limits
  const timing=reserve||(s.seconds?(isNativeStudy(plan.study)?'搜索时限内完成提案与开发集评测。':'到时完成当前轮后停止。'):'')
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
  if (s.searchMode) limits.push(searchModes[s.searchMode]?.[0]??s.searchMode)
  else if (s.qualitySearch) limits.push('质量搜索 · 含新最佳跟进')
  else if (s.followNewBest) limits.push('刷新最佳后优先跟进')
  else if (config) limits.push(searchModes.classic[0])
  if (!plan) limits.push('目标 '+s.iterations+' 轮',s.islands+' 岛','精英 '+s.archive)
  const allocation=phasedSearch(context)?phasedTasks:
    s.searchMode==='adaptive' && context.qualityContext?.version===3?
      '每 20 次尝试分配深入 8 次、创新 5 次、分支组合 3 次、独立设计 4 次。':''
  return `<div class="search-info">
    <p>${h(limits.join(' · '))}</p>
    ${allocation?`<p>${allocation}</p>`:''}
    ${plan?estimate(inputs,plan):''}
    <details><summary>策略参数</summary>
    <dl>${Object.entries(labels).map(([key,label])=>`<div><dt>${key==='target'&&context.study?.objective==='totalDistance'?'目标配送总距离':label}</dt><dd>${h(displayValue(key,s[key]))}</dd></div>`).join('')}</dl>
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
