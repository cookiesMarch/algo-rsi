import {displayObjective,legacyBenchmarkField,packingGap,packingLayout,signedPackingGap} from './curve.js'
import {researchDetail} from './research.js'
import {exploration,observations,statistics,versionSolution} from './exploration.js'
import {candidateCheck,prepared,rules} from './preflight.js'
import {button, details, h, icon, option} from './ui.js'
import {delivery,diff,evolution,number,singleDataset,statuses,stopReason} from './custom-results.js'
import {elitePanel, phasedSearch, summary as searchSettings} from './strategy.js'
import {nodeState, score} from './lineage.js'
import {studySummary,studyResults,studyBaseline,baselineRoutes,stageTrail,studyScoreLabel,meanGainPct,parentVehicleChanges,stabilityReview} from './gh-results.js'

export {replayFor} from './gallery.js'

const skip=new Set(['__pycache__','node_modules','venv','env','build','dist'])
const supported=/\.(py|json|csv|toml|md|txt|lock|yaml|yml|ini|cfg)$/i

// Check the entire selection before reading any file. Never send an absolute path.
export async function readFolder(items) {
  const chosen=new Map()
  let total=0, root
  for (const file of items) {
    const [folder,...parts]=file.webkitRelativePath.split('/')
    root ??= folder
    if (!folder || folder.startsWith('.') || skip.has(folder) || folder!==root || !parts.length || [folder,...parts].some(
      p=>!p || p==='..' || p==='.' || /[\\:\0]/.test(p))) throw Error('请选择单个项目根目录')
    const name=parts.at(-1)
    if (parts.some(p=>p.startsWith('.') || skip.has(p)) || !supported.test(name)) continue
    if (/^(credentials|secrets|id_rsa|auth|passwords)\.[^.]+$/i.test(name)) {
      throw Error('请先从项目中移除可能的凭据文件')
    }
    const path=parts.join('/')
    if (chosen.has(path)) throw Error('项目中有重复文件')
    total+=file.size
    if (!/\.py$/i.test(name) && file.size>1048576) {
      throw Error('非 Python 文件每份不能超过 1 MiB')
    }
    if (total>4194304 || chosen.size>=256) {
      throw Error('请选择更小的项目，最多 256 个文件，合计 4 MiB')
    }
    chosen.set(path,file)
  }
  if (!chosen.size) throw Error('没有可导入的文件，请检查项目格式')
  const decoder=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true})
  const files=Object.create(null)
  for (const [path,file] of chosen) {
    try {
      files[path]=decoder.decode(await file.arrayBuffer())
      if (files[path].includes('\0')) throw Error()
    } catch {
      throw Error('请检查 UTF-8 文本文件 '+path)
    }
  }
  return {files,root,skipped:items.length-chosen.size}
}

export function sourcesList(sources) {
  return option('','选择已登记的本地项目','')+
    sources.filter(s=>!s.demo).map(s=>option(s.id,s.title)).join('')
}

export function fileTree(files) {
  const tree=new Map()
  for (const path of Object.keys(files).sort()) {
    let level=tree
    const parts=path.split('/'), name=parts.pop()
    for (const folder of parts) {
      if (!level.has(folder)) level.set(folder,new Map())
      level=level.get(folder)
    }
    level.set(name,path)
  }
  const list=level=>Array.from(level,([name,child])=>child instanceof Map ?
    `<details open><summary>${h(name)}</summary><div>${list(child)}</div></details>` :
    `<button type="button" data-file="${h(child)}" title="${h(child)}">${icon('file')}${h(name)}</button>`
  ).join('')
  return list(tree)
}

export function choices(meta, file, evaluator, chosen) {
  if (file===evaluator.split(':')[0]) return '固定评测器'
  const choices=(meta.allowedTargets??meta.targets).filter(t=>t.split('#')[0]===file)
  if (!choices.length && meta.allowedTargets) return '只读'
  return choices.map(t=>{
    const [kind,name]=t.split('#')[1].split(':')
    const label=kind==='module'?'整个模块':(kind==='function'?'函数 ':'代码块 ')+name
    return `<label><input type="checkbox" name="target" value="${h(t)}" ${chosen.has(t)?'checked':''}>${h(label)}</label>`
  }).join('')
}

export function vehicleWarning(config) {
  const text=[config.description,config.goal].join(' ').replace(/\s+/g,'')
  if (!/(车次|车辆数|用车数|车辆数量|vehicles)(均|都|也)?(不[得能可许应]?|禁止)(增加|增多|上升|提高|超过|高于)/i.test(text)) return ''
  const search=config.searchGuards?.vehicles==='min'
  const holdout=config.guards?.vehicles==='min'
  if (search) {
    if (config.test && !holdout && !/仅(限制)?搜索|只(在)?搜索(阶段)?限制/.test(text))
      return '文字要求车次不增加，目前仅搜索限制车次，独立复评未限制。请确认适用阶段。'
    return ''
  }
  if (config.test && config.guards?.vehicles==='min' && !config.searchGuards?.vehicles)
    return '文字要求车次不增加，目前仅独立复评限制车次。搜索中更多车次的方案仍可能成为亲本。'
  return '文字要求车次不增加，但搜索未设置 vehicles 不增加。请核对保护指标或修改要求。'
}

export function guard(name='',mode='',search='') {
  const directions=value=>option('','不限',value)+option('min','不增加',value)+option('max','不减少',value)
  return `<div class="guard-row"><label>指标<input type="text" placeholder="评测指标名" maxlength="64" required value="${h(name)}"></label>
    <label>搜索<select data-guard-stage="search">${directions(search)}</select></label>
    <label>独立复评<select data-guard-stage="test">${directions(mode)}</select></label>
    <button type="button" aria-label="移除指标" data-act="remove">${icon('close')}</button></div>`
}

function info(record,evaluation,version,check='') {
  if (!evaluation) return ''
  const artifacts=Object.hasOwn(record,'localBks')?
    JSON.parse(JSON.stringify(evaluation.artifacts??{},(key,value)=>legacyBenchmarkField(record,key)?undefined:value)):
    evaluation.artifacts
  const feedback=evaluation.feedback?`<p class="detail-copy">评测反馈　${h(evaluation.feedback)}</p>`:''
  const raw=Object.keys(artifacts??{}).length?h(JSON.stringify(artifacts,null,2)):''
  if (!raw&&!check) return feedback
  const failed=evaluation.valid===false||evaluation.searchGuard||artifacts?.feasibility?.passed===false
  return feedback+`<details data-detail-key="evaluation"${failed?' open':''}>
    <summary>求解结果与约束检查 · ${h(version)}</summary>${check}${raw?`<pre>${raw}</pre>`:''}</details>`
}

function comparison(before,after,previous,current,study,record) {
  if (!after) return ''
  const keys=new Set([...Object.keys(before?.metrics??{}),...Object.keys(after.metrics??{})])
  if (study?.objective==='totalDistance') keys.delete('distance')
  const row=(label,a,b)=>`<tr><td>${h(label)}</td>${before?`<td>${number(a)}</td>`:''}
    <td>${number(b)}</td>${before?`<td>${Number.isFinite(a)&&Number.isFinite(b)?(b>a?'+':'')+number(b-a):'—'}</td>`:''}</tr>`
  const packing=record && packingLayout(record,record.baseline)
  const primary=packing?
    row('半径总和',packingLayout(record,before)?.radiusSum,packingLayout(record,after)?.radiusSum)+
    (signedPackingGap(record)?row('距 BKS（%）',packingGap(record,before),packingGap(record,after)):''):
    row(studyScoreLabel(study),before?.valid?before.score:null,after.valid?after.score:null)
  if(packing) for(const key of ['radiusSum','signedGapPct','bks']) keys.delete(key)
  if(record) for(const key of keys) if(legacyBenchmarkField(record,key)) keys.delete(key)
  return `<div class="scroll comparison"><table><thead><tr><th>指标</th>
    ${before?`<th>${h(previous)}</th>`:''}<th>${h(current)}</th>${before?'<th>变化</th>':''}</tr></thead><tbody>
    ${primary}
    ${study?.objective==='totalDistance'&&Number.isFinite(meanGainPct(after))?
      row('辅助 · 平均逐例距离改善率（%）',meanGainPct(before),meanGainPct(after)):''}
    ${[...keys].map(k=>row(k,before?.metrics?.[k],after.metrics[k])).join('')}</tbody></table></div>`
}

export {confirmation} from './preflight.js'

export function planPage(plan,busy=false) {
  const {baseline}=plan
  const detail=plan.study?studyBaseline(plan):comparison(null,baseline,null,'基线',plan.study,plan)+info(plan,baseline,'P00')
  const solution=plan.study?baselineRoutes(plan):versionSolution(plan,{id:'P00',evaluation:baseline})
  return prepared(plan,busy,detail,solution)
}

// A null pick follows the recorded best, independent of submission or completion order.
export function inspectionRow(record,rows,pick) {
  return rows.find(row=>row.id===pick) ?? rows.find(row=>row.id===record.best) ?? rows[0]
}

export function versions(record) {
  return [{id:'P00',best:'P00',evaluation:record.baseline,hasVersion:true,verdict:'baseline'},
    ...record.events.slice().sort((a,b)=>(a.commitOrder??Infinity)-(b.commitOrder??Infinity)).map(e=>e.phase==='started' && record.status!=='running' ?
      {...e,phase:'incomplete',reason:'本次提案未取得完整回执。'} : e)]
}

const label=r=> r.phase==='started'?'运行中':
  ({baseline:'基线',promoted:'刷新最佳',rejected:'未刷新最佳',tie:'与最佳同分'})[r.verdict] ??
    nodeState(r)

export function ledger(record,rows,_pick,available,verified,stopping) {
  const live=record.status==='running', offline=record.mode==='offline'
  const stop=stopping || record.stopRequested
  const reason=stopReason(record)
  const strategy=record.strategy
  const valid=rows.filter(r=>r.id!=='P00'&&r.evaluation?.valid).length
  const lastKnown=live&&!Number.isFinite(record.elapsed)?
    rows.findLast(event=>Number.isFinite(event.elapsed))?.elapsed:null
  const spent=lastKnown??record.elapsed
  const timeLabel=lastKnown==null?'搜索耗时':'已记录用时'
  const duration=value=>!Number.isFinite(value)?'—':value<60?+value.toFixed(1)+' 秒':
    Math.floor(value/60)+' 分 '+Math.floor(value%60)+' 秒'
  const time=duration(spent)
  const timeLimit=Number.isFinite(strategy?.seconds)?strategy.seconds>0?duration(strategy.seconds):'不限':null
  const objective=displayObjective(record)
  const best=rows.find(row=>row.id===record.best)??rows[0]
  const bestValue=objective.fmt(objective.read(best))
  const limit=record.limit??'—'
  const clock=`<div><dt>${timeLabel}</dt><dd>${h(time)}${timeLimit?` <small>/ ${h(timeLimit)}</small>`:''}</dd></div>`
  const iterations=`<div><dt>有效迭代</dt><dd>${valid}${strategy?.iterations!=null?` <small>/ ${h(strategy.iterations)}</small>`:''}</dd></div>`
  const saved=!record.config?.test && record.config?.environment?.protocol==='uv-numeric-v1' && record.baseline?.artifacts?.circles
  const verifyLabel=saved?(verified?'保存解复算一致':'复算保存解'):(verified?'复算一致':'离线复算')
  const visibleReason=!live && singleDataset(record)?reason.replace(/未提供独立测试集[。.]?$/,'').trim():reason
  return `<div class="agentHead"><strong>${h(statuses[record.status]??record.status)}</strong>
    ${live ? record.frozen?'':button('stop',stop?'已请求停止':'停止实验',stop,'link') :
      record.showcase?'公开回放':record.status==='interrupted'?'':button('verify',verified==='busy'?'复算中…':verifyLabel,!!verified||!available,'link')}</div>
    <div class="ledger run-summary">
      <dl class="run-facts">
        ${live?`<div class="run-best"><dt>当前最佳 ${h(best.id)}<small>${h(objective.label)}</small></dt><dd>${h(bestValue)}</dd></div>${clock}`:''}
        <div><dt>${offline?'受控提案':'模型请求'}</dt><dd>${rows.length-1} <small>/ ${h(limit)}</small></dd></div>
      </dl>
      ${live?record.frozen?`<p class="run-reason">正在复评 ${h(record.frozen)}</p>`:stop?'<p class="run-reason">正在停止</p>':'':
        visibleReason || !reason?`<p class="run-reason">${h(visibleReason || '未保存停止原因。')}</p>`:''}
      ${record.showcase?'<p>可下载算法源码与保存结果。公开版省略输入和模型回执，不支持完整复算。</p>':!available?'<p>本机缺少 macOS sandbox-exec，无法复算。</p>':''}
      <details class="run-extra"><summary>预算与运行记录</summary>
        <dl class="run-facts">${live?'':clock}${iterations}</dl>
        ${strategy?searchSettings({...record,limit,strategy:{iterations:'—',islands:'—',archive:'—',...strategy}}):''}
        ${studySummary(record)}
        ${statistics(record,rows)}
        ${observations(record,rows)}
        ${details('冻结配置',{id:record.id,createdAt:record.createdAt,...record.config})}
      </details>
    </div>`
}

function zip(record,id,label,style='secondary') {
  return `<a class="${style}" download href="/api/projects/download?id=${encodeURIComponent(record.id)}&amp;pick=${encodeURIComponent(id)}">${h(label)} ${h(id)}</a>`
}

function assessment(record) {
  const {config,testReport:test,frozen}=record
  const live=record.status==='running'
  const note=test?.reason || (!config.test ? '未提供独立测试集，泛化能力未验证。' :
    live ? (record.frozen?'正在复评 '+record.frozen+'。':'等待冻结开发赢家。'):'独立测试集未验证。')
  if (!config.test && !test) return ''
  return `<details id="generalization"><summary>独立复评证据</summary>
    <p>${test&&frozen?'冻结 '+h(frozen)+'。':h(note)}</p>
    ${test ? comparison(test.baseline,test.candidate,'基线',frozen?'冻结版 '+frozen:'候选',record.study) : ''}
    ${config.test?`<p class="note">${rules(config)}</p>`:''}
    ${test&&!record.study?details('原始复评记录',test):''}</details>`
}

function phaseNote(record,row) {
  const phases={explore:'广泛探索',deepen:'深入优化',breakthrough:'突破停滞',refine:'精细收敛'}
  const reasons={initial:'初期试探',recent_gain:'近期有改善',failures:'近期重复或无效提案较多',
    constraint_pressure:'反复接近或超出约束',measurable_fine_gain:'近期有可测的微小改善',
    concentration:'近期探索集中',stall:'近期未见明显改善',limited_budget:'剩余预算有限'}
  const decision=row.phaseDecision
  if (!phasedSearch(record) || !decision || !Object.hasOwn(phases,decision.phase)) return ''
  const {phase,reason,remaining}=decision
  const basis=Object.hasOwn(reasons,reason)?' · '+reasons[reason]:''
  const estimate=Number.isInteger(remaining) && remaining>0?` · 预计剩余 ${remaining} 次请求（含本轮）`:''
  return `<p class="detail-copy">搜索阶段　${phases[phase]}${basis}${estimate}</p>`
}

function executionNote(trace,study) {
  if (!trace) return ''
  const duration=(a,b)=>(b-a).toFixed(3)+' 秒'
  const parts=['提案 '+duration(trace.modelStart,trace.modelEnd)]
  if (trace.slotStart!=null) parts.push('等待求解 '+duration(trace.waitStart,trace.slotStart))
  if (trace.solveStart!=null) parts.push((study?'批量求解与校验 ':'求解 ')+duration(trace.solveStart,trace.solveEnd))
  return `<p class="detail-copy">${h(parts.join(' · '))}</p>`
}

export function outcome(record,rows,row,version,studyState={}) {
  const {best}=record
  const winner=rows.find(r=>r.id===best), parent=rows.find(r=>r.id===row.parent)
  const selected=['running','interrupted'].includes(record.status)?null:record.selected
  const available=id=>rows.some(r=>r.id===id && r.hasVersion) && (id!=='P00' || record.initial || rows.length>1)
  const downloads=singleDataset(record) ?
    (winner && available(best)?zip(record,best,'下载实验最佳','primary'):'') :
    (selected && available(selected)?zip(record,selected,'下载推荐版本','primary'):'')+
    (best!==selected && winner && available(best)?zip(record,best,'下载开发最佳'):'')
  const canDownload=row.hasVersion && version?.sha
  const objective=displayObjective(record)
  const current=objective.metric?objective.label+' '+objective.fmt(objective.read(row)):number(score(row))
  const reason=record.mode==='offline' && row.verdict==='invalid_response' ?
    '受控提案格式无效，未生成代码。' : row.reason
  const origin=parent?`${parent.id} → ${row.id}`:row.id
  const movement=row.migrant?`迁移亲本，岛 ${row.fromIsland} → 岛 ${row.island}`:row.island?'岛 '+row.island:''
  const full=record.study?.algorithmMode==='full'
  const routes=record.study?`<section id="gh-results" tabindex="-1">${studyResults(record,rows,row,studyState)}</section>`:''
  const technical=full&&record.technicalOverview?.report
  const results=delivery(record,rows,selected,downloads,'results')+
    stabilityReview(record)+routes+assessment(record)
  return `${delivery(record,rows,selected,downloads,'lead')}
    ${exploration(record,rows,row,evolution(record,rows,row),results,technical)}
    <details class="version-inspector">
    <summary>版本详情 · ${h(row.id)}</summary>
    <div class="line detail-head"><h2>${h(origin)}${version?.diff?' · Diff':''}</h2>
      <strong>${h(current)}</strong><small>${h(movement)}</small><span class="badge ${row.verdict==='promoted'?'ok':''}">${label(row)}</span>
      ${record.study&&row.evaluation?.artifacts?.instances?.length?'<button class="link" data-gh-selected>查看本版路线</button>':''}
      ${canDownload?zip(record,row.id,'下载版本'):''}</div>
    ${versionSolution(record,row)}
    ${!record.study&&row.evaluation?.searchGuard?`<p class="warn">搜索硬约束未通过，实测主分 ${number(row.evaluation.searchGuard.observedScore)} 不参与选优。</p>`:''}
    ${reason&&(!record.study||reason!==row.evaluation?.artifacts?.stages?.at(-1)?.reason)?`<p class="detail-copy">${h(reason)}</p>`:''}
    ${record.study?stageTrail(row.evaluation):''}
    ${record.study?candidateCheck(record,row):''}
    ${!record.study||row.evaluation?.valid?comparison(parent?.evaluation,row.evaluation,parent?.id,row.id,record.study,record):''}${record.study?'':info(record,row.evaluation,row.id,candidateCheck(record,row))}
    ${full&&parent?parentVehicleChanges(record.baseline,parent.evaluation,row.evaluation):''}
    ${version?.diff?`<div id="version-diff" tabindex="-1" aria-label="${h(origin)} · Diff">${diff(version.diff)}</div>`:''}
    ${Object.entries(version?.sources??{}).map(([name,text])=>details('源码　'+name,text)).join('')}
    ${row.parent||version?.receipt||version?.sha||row.reason||row.execution?
      researchDetail(record,row,version,phaseNote(record,row)+executionNote(row.execution,record.study)+
        (version?.sha?details('版本 SHA',version.sha):'')):''}
    </details>
    ${record.strategy?`<details class="archive-inspector"><summary>精英档案</summary>
      ${elitePanel({...record,inputs:record},rows,row.id)}</details>`:''}`
}
