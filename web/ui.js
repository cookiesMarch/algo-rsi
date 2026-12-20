export const tabs = {
  Overview: '概览', Code: '代码', Evaluation: '评测', Evolution: '进化', Delivery: '交付'
}
const paths = {
  Overview: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  Code: 'm7 6-5 6 5 6m10-12 5 6-5 6M14 3l-4 18',
  Evaluation: 'M8 5H5v16h14V5h-3M8 3h8v4H8zM8 14l3 3 5-6',
  Evolution: 'M3 4v16h18M6 15l5-6 4 4 6-8m-4 0h4v4',
  Delivery: 'M12 2 2 7v10l10 5 10-5V7zM2 7l10 5 10-5M12 12v10M7 4.5l10 5',
  agent: 'M12 2 15 9 22 12 15 15 12 22 9 15 2 12 9 9Z',
  panel: 'M3 4h18v16H3zM9 4v16', jump: 'M4 12h16m-6-6 6 6-6 6',
  plus: 'M5 12h14M12 5v14', send: 'M12 20V4m-7 7 7-7 7 7',
  file: 'M5 3h9l5 5v13H5zM14 3v5h5M9 12h6m-6 4h6',
  lock: 'M4 10h16v11H4zM8 10V7a4 4 0 0 1 8 0v3M12 14v3',
  check: 'M4 12l5 5L20 6', close: 'M5 5l14 14M5 19 19 5'
}
export const icon = name => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[name]}"/></svg>`
export const h = text => String(text ?? '').replace(/[&<>"']/g, c => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[c])
export const option = (value, label, current) =>
  `<option value="${h(value)}" ${current === value ? 'selected' : ''}>${h(label)}</option>`
export const jump = (label, tab, pick = '', at = '') =>
  `<button class="link" data-tab="${tab}" data-pick="${h(pick)}" data-at="${at}">${h(label)}${icon('jump')}</button>`
export const details = (label, value, key) =>
  `<details${key?` data-detail-key="${h(key)}"`:''}><summary>${h(label)}</summary><pre>${h(typeof value === 'string' ? value : JSON.stringify(value, null, 2))}</pre></details>`
export const button = (action, label, disabled = false, cls = 'primary') =>
  `<button class="${cls}" data-act="${action}" ${disabled ? 'disabled' : ''}>${h(label)}</button>`
export const hash = id => `<code title="${h(id)}">${h(id?.slice(0, 9))}</code>`

export function format(value) {
  if (!Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', { minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2 })
}

export function delta(current, prior) {
  if (![current, prior].every(Number.isFinite)) return '—'
  const d = current - prior
  if (Math.abs(d) < 1e-7) return '持平'
  return (d > 0 ? '+' : '−') + (Math.abs(d) < .005 ? '<0.005' : format(Math.abs(d)))
}

export function change(metrics, before, after) {
  return metrics.map(m => m.label + ' ' + delta(after?.[m.key], before?.[m.key])).join('，')
}

export const metricLabels={vehicles:'车次',distance:'路程',waiting:'等待',cost:'成本',time:'时间'}
export const metricName=k=>Object.hasOwn(metricLabels,k)?metricLabels[k]+' ('+k+')':k

// Only the inspector can establish a per-instance mapping. A suffix is not evidence.
export function guardGroups(config,meta={}) {
  const original=meta.inspectionConfig?.evaluator??meta.config?.evaluator
  const defs=original && config.evaluator!==original?{}:meta.guardDefinitions??{}
  const search=config.searchGuards??{}, test=config.guards??{}
  const groups=new Map()
  for(const key of new Set([...Object.keys(search),...Object.keys(test)])) {
    const def=Object.hasOwn(defs,key)?defs[key]:null
    const instance=def?.scope==='instance' && def.label && def.group && Number.isSafeInteger(def.index) &&
      Number.isSafeInteger(def.count) && def.index>0 && def.index<=def.count
    const mapped=!!(def?.label && def.group && (instance || def.scope==='metric'))
    const label=mapped?def.label:metricName(key)
    const scope=mapped?def.scope:'unknown'
    const group=mapped?def.group:key
    const count=instance?def.count:null
    const a=Object.hasOwn(search,key)?search[key]:null
    const b=Object.hasOwn(test,key)?test[key]:null
    const phases=config.test && a===b?[['both',a]]:[['search',a],[config.test?'test':'inactive',b]]
    for(const [stage,direction] of phases) {
      if (!direction) continue
      // Both stages compare with the original algorithm on their own dataset.
      const id=JSON.stringify([scope,group,label,count,stage,direction,instance?null:key])
      if (!groups.has(id)) groups.set(id,{scope,group,label,count,stage,direction,items:[]})
      groups.get(id).items.push({key,index:instance?def.index:null,source:mapped?def.source:''})
    }
  }
  return [...groups.values()]
}

const stages={both:'搜索与独立复评',search:'仅搜索',test:'仅独立复评',inactive:'未选择测试集，复评保护未生效'}
const limit=mode=>mode==='min'?'不增加':mode==='max'?'不减少':'方向待确认'

function guardText({scope,label,count,stage,direction,items}) {
  if (scope==='unknown') return stages[stage]+' '+label+(label===items[0].key?' ':'')+limit(direction)
  const byCase=scope==='instance'
  const numbers=items.map(row=>row.index).sort((a,b)=>a-b)
  const all=byCase && numbers.length===count && numbers.every((n,i)=>n===i+1)
  const subject=all?'逐例':byCase?'实例 '+numbers.join('、')+' 的':''
  const rule=direction==='min'?'不得超过原始算法':direction==='max'?'不得低于原始算法':'方向待确认'
  const prefix=stage==='both'?stages.both+'均要求':stage==='inactive'?stages.inactive+'，':stages[stage]+'生效，'
  return prefix+subject+label+rule+(all?'（共 '+count+' 例）':'')
}

export function businessGuards(config,meta,{view='detail'}={}) {
  const groups=guardGroups(config,meta)
  if (!groups.length) return ''
  const has=stage=>groups.some(g=>g.stage===stage)
  const search=has('search')||has('both'), test=has('test')||has('both')
  const note=search&&test?'搜索对比评测集原版，独立复评对比测试集原版。':
    test?'搜索阶段不限制这些指标，复评对比测试集原版。':
    search?'搜索对比评测集原版。':''
  const pending=[...new Set(groups.filter(g=>g.scope==='unknown').map(g=>g.items[0].key))]
  if (view==='warnings' && !pending.length && !has('inactive')) return ''
  const summary='<p>'+h(groups.map(guardText).join('；'))+'。'+note+
    (pending.length?(pending.length===groups.length?'业务名称待确认。':'业务名称待确认 · '+h(pending.join('、'))+'。'):'')+'</p>'
  if (view!=='detail') return summary
  const lines=groups.flatMap(g=>g.items.map(item=>{
    const name=g.scope==='unknown'?'业务名待确认':h(g.label)
    const instance=item.index?' · 实例 '+item.index:''
    const source=item.source?' · '+h(item.source):''
    return `<li><code>${h(item.key)}</code> · ${name}${instance} · ${stages[g.stage]} · ${limit(g.direction)} (${h(g.direction)})${source}</li>`
  }))
  const mapping='<details><summary>保护指标映射</summary><ul>'+lines.join('')+'</ul></details>'
  return summary+mapping
}
