import {details,h} from './ui.js'
import {nodeState,score} from './lineage.js'
import {displayObjective} from './curve.js'
import {solverConvergence,solverProfile} from './gh-results.js'

const tasks={parameter:'参数微调',formula:'策略与公式',operator:'算子改写',combination:'分支组合',
  structure:'搜索流程',free:'自由探索',deepen:'深入现有机制',innovation:'算子与结构创新',independent:'独立设计'}
const roles={global:'全局精英',neighbor:'岛内程序',behavior:'行为差异',crossIsland:'跨岛程序',native:'OpenEvolve 原生参考'}
const parentModes={newBestFollowup:'跟进新最佳',stagnationNovelty:'停滞时尝试较少使用的其他版本',
  exploration:'常规探索',elite:'精英利用',weighted:'加权采样',fallback:'回退亲本',
  native:'OpenEvolve 原生采样',adaptive:'自适应选择'}
const arms={native:'原生采样',elite:'深入最优分支',diverse:'探索不同分支'}
const levels={L1:'参数',L2:'策略',L3:'算子',L4:'搜索流程'}
const valid=row=>score(row)!=null
const percentage=x=>Number.isFinite(x)?+(x*100).toFixed(1)+'%':'—'
const show=x=>Number.isFinite(x)?x.toLocaleString('zh-CN',{maximumFractionDigits:3}):'—'
const cite=id=>`<button type="button" class="cite" data-pick="${h(id)}">${h(id)}</button>`
const title=row=>h(tasks[row.explorationType]??row.explorationType??'')
const components=row=>[...new Set(row.changedComponents?.length?row.changedComponents:row.changedFiles??[])]
const references=row=>(row.references??row.referenceIds?.map(id=>({id}))??[]).filter(r=>!r.promptWithheld)
const stepLink=(row,label=row.id)=>`<button type="button" class="cite" data-pick="${h(row.id)}" data-technical-diff data-story-step="${h(row.id)}">${h(label)}</button>`
const concept=row=>(row.hypothesis??row.receipt?.response?.hypothesis??'').replace(/\s+/g,' ').trim()
const shorten=(text,limit)=>text.length>limit?text.slice(0,limit-1)+'…':text
const resultChange=(before,after,direction)=>before!=null&&after!=null&&['min','max'].includes(direction)?
  (after-before)*(direction==='min'?-1:1):null

export function versionStory(record,row,parent,objective=displayObjective(record)) {
  const before=objective.read(parent), after=objective.read(row)
  const delta=resultChange(before,after,objective.direction)
  const editorial=record.technicalOverview
  const stage=editorial?.status==='ready'&&!record.showcase?null:
    editorial?.report?.stages?.find(stage=>stage.versions.includes(row.id) && stage.title!=='算法实现调整')
  const mechanism=stage?.versions.length===1?stage.mechanism:
    stage?.mechanism?.split(/[。！？]/).map(part=>part.trim())
      .find(part=>part.startsWith(row.id+' '))?.slice(row.id.length+1)
  const idea=concept(row)
  const scope=components(row)
  const code=codeChange(row.change)
  const area=scope.length?h(scope.slice(0,3).join('、')+(scope.length>3?' 等':'')):''
  const status=({baseline:'基线',promoted:'刷新最佳',tie:'同分',duplicate:'重复提案'})[row.verdict]??
    (row.phase==='incomplete'?'未完成':nodeState(row))
  const summary=(!row.parent?'原始算法':(mechanism?h(shorten(mechanism.replace(/[。！？]$/,''),100)):'') ||
    code ||
    (area?'修改 '+area:row.change?'已保存代码改动，查看 Diff':
      row.hasVersion===false?'未生成可查看版本':'查看父子 Diff'))
  const relative=before && delta && (100*delta/Math.abs(before))
  const rate=Math.abs(relative)>=0.005?'（'+(relative>0?'+':'')+relative.toFixed(2)+'%）':''
  const difference=delta==null?'—':delta===0?'持平':
    (delta>0?'改善 ':'退化 ')+h(objective.fmt(Math.abs(delta))===objective.fmt(0)?
      Math.abs(delta).toPrecision(3)+objective.unit:objective.fmt(Math.abs(delta)))+rate
  return {before,after,delta,summary,idea,status,difference,
    display:delta==null?'':`${h(objective.label)} ${h(objective.fmt(before))} → ${h(objective.fmt(after))}`}
}

const hypothesis=(record,row)=>concept(row)?
  `<p><b>${record.mode==='offline'?'受控提案':'模型假设'}</b>　${h(concept(row))}</p>`:''

export function researchJournal(rows) {
  return rows.filter(({research})=>research?.claim)
    .map(({id,parent,research})=>({id,parent,research}))
}

export function researchOverview(record,rows) {
  const index=new Map(rows.map(row=>[row.id,row]))
  const chain=[],seen=new Set()
  const winner=index.get(record.best)??rows[0]
  for(let node=winner;node&&!seen.has(node.id);node=index.get(node.parent)) {
    chain.unshift(node)
    seen.add(node.id)
  }
  const objective=displayObjective(record)
  const label=winner.parent?'获胜路径记录不完整':record.status==='running'?'等待开发改善':'开发集保留基线'
  return `<div class="stories research">
    ${methodOverview(record,chain,objective)||`<section><h3>${label}</h3>
      <p>${cite(winner.id)} ${h(objective.fmt(objective.read(winner)))}</p></section>`}
  </div>`
}

// Use the whole winning path. The local report may only contain evenly spaced examples.
function localStages(record,stages,chain,objective) {
  if (stages.some(stage=>stage.versions.length!==1) || chain.length<2) return stages
  const known=new Map(stages.map(stage=>[stage.versions[0],stage]))
  const steps=chain.slice(1).map((row,i)=>({row,fact:versionStory(record,row,chain[i],objective)}))
  const ranked=steps.filter(step=>step.fact.delta!=null).sort((a,b)=>b.fact.delta-a.fact.delta)
  const picks=new Set([steps.at(-1)])
  if (ranked[0]?.fact.delta>0) picks.add(ranked[0])
  if (ranked.at(-1)?.fact.delta<0) picks.add(ranked.at(-1))
  for (const step of [...ranked,...steps]) {
    if (picks.size===4) break
    picks.add(step)
  }
  // Keep contiguous steps together. Attribute each measured change only to its own parent.
  const anchors=steps.filter(step=>picks.has(step))
  // Only merge adjacent revisions with evidence of work on the same component.
  for (let i=anchors.length-1;i>0 && anchors.length>2;i--) {
    const prev=anchors[i-1].row, next=anchors[i].row
    const shared=prev.changedComponents?.some(key=>next.changedComponents?.includes(key))
    if (next.parent===prev.id && shared && (!known.has(prev.id)||known.get(prev.id).title==='算法实现调整'))
      anchors.splice(i-1,1)
  }
  let offset=0
  return anchors.map(({row,fact})=>{
    const end=steps.findIndex(step=>step.row===row)+1
    const versions=steps.slice(offset,end).map(step=>step.row.id)
    offset=end
    const stage=known.get(row.id)
    if (stage && stage.title!=='算法实现调整') return {...stage,versions}
    const idea=fact.idea||row.research?.claim?.mechanism||''
    const first=idea.split(/[。；！？,;]/,1)[0]
    const title=first.split(/，(?=可|以|有望|能|减少|提高|降低|避免|预期)/)[0]
    return {
      title:title?shorten(title,42):'版本 '+row.id+' 的代码变化',
      localChange:row.id, versions,
    }
  })
}

function stageList(record,cards,chain,objective) {
  const index=new Map(chain.map(row=>[row.id,row]))
  const used=new Set()
  const body=cards.map(stage=>{
    const steps=chain.filter(row=>row.parent&&index.has(row.parent)&&stage.versions.includes(row.id)&&!used.has(row.id))
    if (!steps.length) return ''
    const local=index.get(stage.localChange)
    const claim=local?.research?.claim
    const motivation=claim?.observation||stage.bottleneck
    const idea=local?concept(local):''
    const plan=idea.startsWith(stage.title)?idea.slice(stage.title.length).replace(/^，/,''):''
    const mechanism=stage.mechanism||claim?.mechanism||(!plan&&idea!==stage.title?idea:'')
    const expected=stage.assumption||claim?.expected||plan.replace(/^预期/,'').trim().replace(/^[\s。；！？,;]+$/,'')
    const facts=steps.map(row=>{
      used.add(row.id)
      const fact=versionStory(record,row,index.get(row.parent),objective)
      const pair=row.parent+' → '+row.id
      const note=local&&row!==local?concept(row):''
      return `<span id="story-${h(row.id)}">${note?`<small>${h(row.id)} 思路 · ${h(note)}</small><br>`:''}
        ${stepLink(row,pair+' · 查看 Diff')}${fact.display?` <small>${fact.display} · ${fact.difference}</small>`:''}</span>`
    }).join('')
    const evidence=local?versionStory(record,local,index.get(local.parent),objective).summary:h(stage.evidence)
    return `<li><h3>${h(stage.title)}</h3>
      ${motivation?`<p>${local?'模型观察 · ':''}${h(motivation)}</p>`:''}
      ${mechanism&&mechanism!==stage.title?`<p>${local?'提案思路 · ':''}${h(mechanism)}</p>`:''}
      ${expected&&expected!==mechanism?`<p class="technical-tradeoff">预期 · ${h(expected)}</p>`:''}
      ${evidence&&!['已保存代码改动，查看 Diff','查看父子 Diff'].includes(evidence)?`<p><small>${evidence}</small></p>`:''}
      <div class="technical-cites">${facts}</div>
      ${stage.tradeoff?`<p class="technical-tradeoff">${h(stage.tradeoff)}</p>`:''}</li>`
  }).join('')
  return body?`<ol class="technical-stages">${body}</ol>`:''
}

export function technicalOverview(record,rows,scoreLabel=displayObjective(record).label) {
  const objective=displayObjective(record)
  const {report,status,canGenerate,datasetRelation}=record.technicalOverview
  const index=new Map(rows.map(row=>[row.id,row]))
  const chain=[]
  const visited=new Set()
  for (let node=index.get(record.best);node&&!visited.has(node.id);node=index.get(node.parent)) {
    visited.add(node.id)
    chain.unshift(node)
  }
  const winner=chain.at(-1)
  const cards=record.showcase||status==='ready'?report.stages:localStages(record,report.stages,chain,objective)
  const baseline=chain[0]?.id==='P00'?chain[0]:null
  const lead=resultLead(record,baseline,winner,objective)
  const fallback=winner?.parent&&status!=='ready'&&!record.showcase&&
    report.stages.every(stage=>stage.title==='算法实现调整')
  const intro=fallback?'':h(report.summary)
  const stages=stageList(record,cards,chain,objective)
  const measured=chain.filter(valid)
  const iterations=row=>{
    const values=(row.evaluation?.artifacts?.instances??[]).map(item=>item.profile?.iterations)
    return values.length>0 && values.every(Number.isFinite)?values.reduce((sum,n)=>sum+n,0):null
  }
  const iterationDetails=measured.flatMap(row=>{
    const count=iterations(row)
    return count==null?[]:[`<li>${cite(row.id)} · ${show(count)} 次</li>`]
  }).join('')
  const stats=measured.map(row=>{
    const fact=versionStory(record,row,index.get(row.parent),objective)
    return `<tr><th scope="row">${cite(row.id)}</th><td>${h(objective.fmt(fact.after))}</td><td>${fact.difference}</td></tr>`
  }).join('')
  const devCount=record.baseline?.artifacts?.instances?.length
  const testCount=record.testReport?.baseline?.artifacts?.instances?.length
  const sample=[devCount?'开发集 '+devCount+' 例':'',testCount?'独立测试集 '+testCount+' 例':'',
    record.study?.seed!=null?'求解种子 '+record.study.seed:''].filter(Boolean).join(' · ')
  const source=record.showcase?'公开回放 · 依据代码差异与实测记录整理':status==='ready'?'AI 技术总结 · 版本与得分取自实验记录':
    status==='pending'?'本地事实概述 · AI 技术总结生成中':
    status==='failed'?'本地事实概述 · 本次 AI 技术总结未完成':'本地事实概述'
  return `<div class="technical-overview stories">
    <header><h2>${h(report.title)}</h2><p>${intro} ${lead}</p><small role="status">${source}</small></header>
    ${winner?.parent?`<p class="journey winning-path" aria-label="开发最佳路径">${chain.map(row=>row.parent?stepLink(row):cite(row.id)).join('<span class="arrow"> → </span>')}</p>`:''}
    ${stages?`<section><h2>开发最佳如何形成</h2>${stages}
      <small>实测比较整版程序。单项改动的贡献待对照验证。</small></section>`:''}
    <details class="measured-path"><summary>沿途实测与求解收敛</summary>
      ${stats?`<div class="scroll"><table><thead><tr><th>版本</th><th>${h(scoreLabel)}</th><th>相对父代</th></tr></thead><tbody>${stats}</tbody></table></div>`:''}
      ${solverConvergence(record,winner)}
      ${iterationDetails?`<details class="gh-profile"><summary>内部迭代 · 算法自报</summary>
        <p>仅展示各版本完整记录的逐例合计。</p><ul>${iterationDetails}</ul></details>`:''}
      ${sample?`<p class="technical-tradeoff">${h(sample)}。${testCount&&datasetRelation?h(datasetRelation):''}</p>`:''}
    </details>
    ${canGenerate?'<button type="button" class="secondary" data-act="overview-preview">预览并生成 AI 技术总结</button>':''}
  </div>`
}

export function researchDetail(record,row,version,diagnostics='') {
  const refs=references(row)
  const full=record.study?.algorithmMode==='full'
  const features=full&&valid(row)&&row.behavior
  const evidence=row.selectionEvidence
  const cause=Object.hasOwn(parentModes,row.parentSelection)?parentModes[row.parentSelection]:''
  const note=[
    Number.isInteger(evidence?.sampledAfter)?(evidence.sampledAfter===0?'初始批次采样':`完成第${evidence.sampledAfter}次请求后采样`):'',
    Number.isInteger(evidence?.parentUses)?`亲本此前使用 ${evidence.parentUses} 次`:'',
    Number.isInteger(evidence?.attemptsSinceBest)?`距上次刷新 ${evidence.attemptsSinceBest} 次尝试`:''
  ].filter(Boolean).join(' · ')
  const arm=Object.hasOwn(arms,evidence?.arm)?arms[evidence.arm]:''
  const {prompt,response,...metadata}=version?.receipt??row.receipt??{}
  const referenceRole=ref=>evidence?.exchangeReference===ref.id?'跨分支补充参考':
    ref.role==='behavior'&&record.strategy?.qualitySearch?
    (full?'结构与行为参考':'结构差异参考'):roles[ref.role]
  const role=ref=>[referenceRole(ref),ref.island!=null?'岛 '+ref.island:''].filter(Boolean).join(' · ')
  const omitted=refs.flatMap(ref=>{
    const counts=[[ref.omittedGroups,'组改动'],[ref.omittedUnits,'个代码单元'],[ref.omittedHunks,'个差异片段']]
      .filter(([count])=>Number.isInteger(count)&&count>0)
      .map(([count,unit])=>count+' '+unit)
    return counts.length?[cite(ref.id)+' '+h(counts.join('、'))]:[]
  })
  const entry=(label,html)=>html?`<div><dt>${label}</dt><dd>${html}</dd></div>`:''
  return `<details class="research-detail" data-detail-key="technical-${h(row.id)}"><summary>技术详情 · ${h(row.id)}</summary>
    ${hypothesis(record,row)}
    <dl>
      ${entry('直接父代',row.parent?[cite(row.parent),h(cause),h(arm),h(note)].filter(Boolean).join(' · '):'')}
      ${entry('参考程序',refs.map(r=>cite(r.id)+' '+h(role(r))).join('　'))}
      ${entry('发送时补充',row.dispatchReference?cite(row.dispatchReference.id)+' 相对 '+cite(row.dispatchReference.parent)+' 的授权改动（仅表示提供参考）':'')}
      ${entry('探索任务',[title(row),h(row.islandFocus)].filter(Boolean).join(' · '))}
      ${entry('改动范围',h(row.changedFiles?.join('、')))}
      ${entry('改动组件',h(row.changedComponents?.join('、')))}
      ${entry('静态推断',row.changeLevel?h(row.changeLevel)+' · '+h(levels[row.changeLevel])+' · 按改动范围标记':'')}
      ${entry('行为特征',features?'前半程改善占比 '+percentage(features.earlyGain)+' · 最佳解出现时间平均占预算 '+percentage(features.lastImprovement):'')}
    </dl>
    ${refs.length?'<p>参考仅说明提供了上下文，是否采纳请核对代码差异。</p>':''}
    ${row.research?details('研究记录',row.research):''}
    ${diagnostics}
    ${omitted.length?`<details><summary>参考内容省略明细</summary><p>${omitted.join('<br>')}</p></details>`:''}
    ${prompt?details(record.mode==='offline'?'离线提案上下文':'提案原文 · 回执中的请求',prompt):''}
    ${response!=null?details('结构化响应',response):''}
    ${Object.keys(metadata).length?details('提案回执 · 调用记录',metadata):''}
    ${!prompt&&row.promptSha256?details('提案上下文摘要 · SHA-256',row.promptSha256):''}
    ${full?solverProfile(row.evaluation?.artifacts?.instances??[]):''}
  </details>`
}

function resultLead(record,baseline,winner,objective) {
  if (!winner || !baseline) return ''
  if (winner.id===baseline.id) return record.status==='running'?'等待有效改善。':'没有可确认的开发改善，保留基线。'
  const fact=versionStory(record,winner,baseline,objective)
  if (!fact.display) return '开发最佳缺少可比的目标原值。'
  const rate=fact.before!==0&&fact.delta!==0?(fact.delta/Math.abs(fact.before)*100):null
  const percentage=Number.isFinite(rate)?'（'+(rate>0?'+':'')+rate.toFixed(2)+'%）':''
  return `开发集 ${cite(baseline.id)} → ${cite(winner.id)}，${fact.display}${percentage}。`
}

export function methodOverview(record,chain,objective) {
  const winner=chain.at(-1), base=chain[0]
  if (!winner?.parent || base.id!=='P00') return ''
  const stages=localStages(record,[],chain,objective)
  return `<div class="method-story">
    <header><h2>开发最佳的算法演进</h2><p>${resultLead(record,base,winner,objective)}</p></header>
    <p class="journey winning-path" aria-label="开发最佳路径">${chain.map(row=>row.parent?stepLink(row):cite(row.id)).join('<span class="arrow"> → </span>')}</p>
    ${stageList(record,stages,chain,objective)}
    <small>提案记录描述改进思路。实测来自整版比较，单项改动的贡献待对照验证。</small></div>`
}

// Only state changes visible in both literal diff excerpts. Other descriptions
// come from hypotheses, never from inferred code execution or reference IDs.
function codeChange(change) {
  if(typeof change?.before!=='string'||!change.after) return ''
  const oldLines=change.before.split('\n')
  const newLines=change.after.split('\n')
  for(const line of newLines) {
    const rhs=line.match(/^(.*?\b([a-zA-Z_]\w*)\s*=\s*)(\d+(?:\.\d+)?)([,) ]*)$/)
    if (!rhs) continue
    const old=oldLines.find(s=>s.startsWith(rhs[1])&&s.endsWith(rhs[4]))
    const value=old?.slice(rhs[1].length,old.length-rhs[4].length)
    if (!value || !/^\d+(?:\.\d+)?$/.test(value) || value===rhs[3]) continue
    return `<code>${h(rhs[2])}</code> 从 ${h(value)} 调至 ${h(rhs[3])}`
  }
  const choice=/^(\w+) = ([\d.]+) if (.+) else ([\d.]+)$/m
  const prior=change.before.match(choice), next=change.after.match(choice)
  if(prior && next && prior[1]===next[1] && prior[3]===next[3]) {
    return `<code>${h(prior[1])}</code> 的两档取值从 ${prior[2]} 和 ${prior[4]} 改为 ${next[2]} 和 ${next[4]}`
  }
  const count=change.before.match(/^for (\w+) in range\((\d+)\):$/m)
  const loop=change.after.match(/^while [\w.]+\(\) < (\w+):$/m)
  if(count && loop) return `循环由固定 ${h(count[2])} 次改为按 <code>${h(loop[1])}</code> 截止`
  const declared=/^\s*(?:def|class) ([A-Za-z_]\w*)\s*[(.:]/gm
  const removed=new Set([...change.before.matchAll(declared)].map(match=>match[1]))
  const added=[...change.after.matchAll(declared)].map(match=>match[1]).filter(name=>!removed.has(name))
  if (added.length) return `Diff 涉及定义 <code>${h([...new Set(added)].slice(0,3).join('、'))}</code>`
  const fixed=/^for (\w+) in range\((\d+)\):$/gm
  const previousLoops=[...change.before.matchAll(fixed)],loops=[...change.after.matchAll(fixed)]
  if(previousLoops.length===1&&loops.length===1&&previousLoops[0][1]===loops[0][1]&&previousLoops[0][2]!==loops[0][2])
    return `Diff 中循环上限从 ${h(previousLoops[0][2])} 调至 ${h(loops[0][2])}`
  const imported=change.after.match(/^from ([\w.]+) import (\w+)$/m)
  return imported&&!change.before.includes(imported[0])?`Diff 涉及导入 <code>${h(imported[1]+'.'+imported[2])}</code>`:''
}
