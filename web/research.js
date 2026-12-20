import {details,h} from './ui.js'
import {score} from './lineage.js'
import {solverConvergence,solverProfile,studyScoreLabel} from './gh-results.js'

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
const citations=rows=>rows.map(r=>cite(r.id)).join('、')
const title=row=>h(tasks[row.explorationType]??row.explorationType??'')
const components=row=>[...new Set(row.changedComponents?.length?row.changedComponents:row.changedFiles??[])]
const references=row=>(row.references??row.referenceIds?.map(id=>({id}))??[]).filter(r=>!r.promptWithheld)
const gain=(parent,row,direction)=>valid(parent)&&valid(row)&&['min','max'].includes(direction)?
  (score(row)-score(parent))*(direction==='min'?-1:1):null
const gainLabel=n=>n==null?'—':n>0?'改善 '+show(n):n<0?'退化 '+show(-n):'持平'
const hypothesis=(record,row)=>row.hypothesis?
  `<p><b>${record.mode==='offline'?'受控提案':'模型假设'}</b>　${h(row.hypothesis)}</p>`:''

export function researchJournal(rows) {
  return rows.filter(({research})=>research?.claim)
    .map(({id,parent,research})=>({id,parent,research}))
}

export function researchMemory(record,rows,objective) {
  const journal=researchJournal(rows)
  if (!journal.length) return ''
  const index=new Map(rows.map(row=>[row.id,row]))
  const best=journal.find(({id})=>id===record.best)
  const recent=journal.findLast(({research})=>research.observation?.valid===true)
  const unscored=journal.filter(({id,research})=>index.get(id).phase==='finished'&&
    research.observation&&research.observation.valid!==true)
  const failure=unscored.findLast(({research})=>research.observation.valid===false)??unscored.at(-1)
  const evidence=(entry,label)=>{
    if (!entry) return ''
    const row=index.get(entry.id)
    const {claim,observation}=entry.research
    const parent=index.get(row.parent)
    const before=objective.read(parent), after=objective.read(row)
    const scoreText=observation?.valid===true && after!=null?
      `${h(objective.label)} ${before==null?'':h(objective.fmt(before))+' → '}${h(objective.fmt(after))}`:''
    const reason=row.evaluation?.artifacts?.stages?.at(-1)?.reason||row.reason||row.evaluation?.feedback
    const measured=scoreText||(observation?.valid===true?'评测有效':
      observation?.verdict==='duplicate'?'重复提案':row.phase==='finished'?'未计分':'待评测')
    const version=row.hasVersion===false?cite(row.id):
      `<button type="button" class="cite" data-pick="${h(row.id)}" data-technical-diff>${h(row.id)} · Diff</button>`
    return `<section class="research-memory-entry">
      <h3>${label}</h3>
      <p>${parent?cite(parent.id)+' → ':''}${version} · ${measured}${reason&&!scoreText?' · '+h(reason):''}</p>
      ${claim.mechanism?`<p><b>提案机制</b> ${h(claim.mechanism)}</p>`:''}
      <details><summary>假设与预期</summary>
        ${claim.observation?`<p><b>模型观察</b> ${h(claim.observation)}</p>`:''}
        ${hypothesis(record,row)}
        ${claim.expected?`<p><b>预期</b> ${h(claim.expected)}</p>`:''}
      </details>
    </section>`
  }
  const next=record.status==='running'||record.technicalOverview?.report?'':best?
    '在相同预算和约束下配对复测基线与开发最佳，再单独对照提案机制。':
    failure?'沿失败版本与直接父代复查评测原因，在同等条件下确认是否重现。':''
  return `<div class="stories direction-story"><h2>研究记忆</h2>
    <small>提案中的机制和预期是研究假设。实测来自整个版本，单项贡献待验证。</small>
    ${evidence(best??recent,best?'开发最佳':'最近一次有效尝试')}
    ${evidence(failure,'最近一次未计分')}
    ${(!best&&!recent&&!failure)?evidence(journal.at(-1),'最近一次提案'):''}
    ${next?`<p><b>下一步验证</b> ${next}</p>`:''}
  </div>`
}

export function researchOverview(record,rows) {
  const index=new Map(rows.map(row=>[row.id,row]))
  const completed=rows.filter(row=>row.phase==='finished')
  const winner=index.get(record.best)??rows[0]
  const duplicates=completed.filter(row=>row.verdict==='duplicate')
  const live=record.status==='running'
  const structural=completed.filter(row=>valid(row)&&['L3','L4'].includes(row.changeLevel))
  const spanning=completed.filter(row=>valid(row)&&row.changedFiles?.length>1)
  const cross=completed.filter(row=>references(row).some(ref=>ref.role==='crossIsland'))
  const delta=row=>gain(index.get(row.parent),row,record.config.direction)
  const observation=row=>{
    const change=delta(row)
    if (change==null) return ''
    const parent=index.get(row.parent)
    const distance=record.study?.objective==='totalDistance'
    const label=change===0?'持平':distance?(change>0?'缩短':'增加'):(change>0?'改善':'退化')
    const metric=distance?'总距离':studyScoreLabel(record.study)
    return `<p>${cite(parent.id)} → ${cite(row.id)}　${h(metric)} ${show(score(parent))} → ${show(score(row))}
      <strong class="${change>0?'ok':change<0?'warn':''}">${label}${change?' '+show(Math.abs(change)):''}</strong></p>`
  }
  const byComponent=new Map(), tasksUsed=new Map()
  for (const row of completed) {
    if (row.explorationType) {
      const counts=tasksUsed.get(row.explorationType)??{valid:0,total:0}
      counts.total++
      if (valid(row)) counts.valid++
      tasksUsed.set(row.explorationType,counts)
    }
    if (delta(row)==null) continue
    for (const component of components(row)) {
      const group=byComponent.get(component)??[]
      group.push(row)
      byComponent.set(component,group)
    }
  }
  const componentGroups=[...byComponent].map(([name,group])=>({
    name, count:group.length, sample:group.reduce((best,row)=>delta(row)>delta(best)?row:best),
  })).sort((a,b)=>delta(b.sample)-delta(a.sample))
  const evidence=(name,items)=>name+' '+items.length+' 次'+(items.length?'（如 '+cite(items[0].id)+'）':'')
  const tasksTable=[...tasksUsed].map(([type,counts])=>
    `<tr><td>${title({explorationType:type})}</td><td>${counts.valid} / ${counts.total}</td></tr>`
  ).join('')
  const regression=completed.filter(row=>delta(row)<0).sort((a,b)=>delta(a)-delta(b))[0]
  const failures=completed.filter(row=>!valid(row)&&row.verdict!=='duplicate')
  const groups=new Map()
  for (const row of failures) {
    const key=row.evaluation?.artifacts?.stages?.at(-1)?.status??row.verdict
    if (!groups.has(key)) groups.set(key,[])
    groups.get(key).push(row)
  }
  const failed=[...groups.values()].map(group=>{
    const sample=group[0]
    const reason=sample.evaluation?.artifacts?.stages?.at(-1)?.reason||sample.reason||'未获得有效分数'
    return `<p>${group.length} 次 · 首例 ${cite(sample.id)}　${h(reason)}</p>`
  }).join('')
  const chain=[],seen=new Set()
  for(let node=winner;node&&!seen.has(node.id);node=index.get(node.parent)) {
    chain.unshift(node)
    seen.add(node.id)
  }
  const origin=record.mode==='offline'?'受控提案':'提案记录'
  return `<div class="stories research">
    <small>根据${origin}和实测结果归纳。参考版本是否被采用，可对照实际 Diff。</small>
    <section><h3>${winner===rows[0]?(live?'等待开发改善':'开发集保留基线'):(live?'当前最佳':'最佳分支')}</h3>
      <p class="journey">${chain.map(r=>cite(r.id)).join(' → ')}</p>
      ${observation(winner)}
      ${winner.changedComponents?.length?`<p>改动　${h(winner.changedComponents.slice(0,4).join('、'))}${winner.changedComponents.length>4?' 等':''}</p>`:''}
      ${references(winner).length?`<p>参考　${citations(references(winner))}</p>`:''}
    </section>
    ${componentGroups.length||tasksTable||regression||failed||duplicates.length?
      '<details><summary>算法改动、搜索统计与淘汰记录</summary>':''}
    ${componentGroups.length?`<section><h3>算法改动</h3>
      <small>按 Diff 中的组件归纳。数值是整个版本相对父代的实测变化，同一版本可能同时改动多个组件。</small>
      ${componentGroups.slice(0,6).map(({name,count,sample})=>`
        <div><b>${h(name)}</b><small> · ${count} 个可比较版本</small>
          ${hypothesis(record,sample)}${observation(sample)}</div>`).join('')}
      ${componentGroups.length>6?`<small>按代表版本相对父代的表现展示前 6 个组件。完整改动见程序 Diff。</small>`:''}
    </section>`:''}
    ${tasksTable?`<section><h3>提案任务统计</h3>
      <p>${evidence('跨岛参考',cross)} · ${evidence('有效跨文件修改',spanning)} · ${evidence('有效 L3 / L4 修改（静态推断）',structural)}</p>
      <div class="scroll"><table>
      <thead><tr><th>分配的任务</th><th>有效 / 完成</th></tr></thead>
      <tbody>${tasksTable}</tbody></table></div></section>`:''}
    ${regression||failed||duplicates.length?`<section><h3>退化与淘汰</h3>
      ${regression?'<p>相对父代退化最多</p>'+observation(regression)+hypothesis(record,regression):''}
      ${duplicates.length?`<p>重复提案 ${duplicates.length} 次，占已完成尝试的 ${percentage(duplicates.length/completed.length)}。首例 ${cite(duplicates[0].id)}</p>`:''}
      ${failed}</section>`:''}
    ${componentGroups.length||tasksTable||regression||failed||duplicates.length?'</details>':''}
  </div>`
}

// Use the whole winning path. The local report may only contain evenly spaced examples.
function localStages(stages,chain,direction) {
  if (!stages.length || stages.some(stage=>stage.versions.length!==1) || chain.length<2) return stages
  const known=new Map(stages.map(stage=>[stage.versions[0],stage]))
  const steps=chain.slice(1).map((row,i)=>({row,delta:gain(chain[i],row,direction)}))
  const ranked=steps.filter(step=>step.delta!=null).sort((a,b)=>b.delta-a.delta)
  const picks=new Set([steps.at(-1)])
  if (ranked[0]?.delta>0) picks.add(ranked[0])
  if (ranked.at(-1)?.delta<0) picks.add(ranked.at(-1))
  for (const step of [...ranked,...steps]) {
    if (picks.size===4) break
    picks.add(step)
  }
  return steps.filter(step=>picks.has(step)).map(({row})=>{
    const stage=known.get(row.id)
    if (stage && stage.title!=='算法实现调整') return stage
    const idea=row.hypothesis?.replace(/\s+/g,' ').trim()
    const first=idea?.split(/[，。；！？,;]/,1)[0]
    const short=first?.length>28?first.slice(0,28)+'…':first
    const changes=components(row)
    const scope=changes.slice(0,3).join('、')+(changes.length>3?' 等':'')
    return {
      title:short?'提案假设 · '+short:'版本 '+row.id+' 的改动',
      mechanism:short===first && first?idea.slice(first.length).replace(/^[，。；！？,;]\s*/,''):idea,
      evidence:scope?'代码改动　'+scope:'',
      versions:[row.id],
    }
  })
}

export function technicalOverview(record,rows,scoreLabel) {
  const {report,status,canGenerate,datasetRelation}=record.technicalOverview
  const index=new Map(rows.map(row=>[row.id,row]))
  const chain=[]
  const visited=new Set()
  for (let node=index.get(record.best);node&&!visited.has(node.id);node=index.get(node.parent)) {
    visited.add(node.id)
    chain.unshift(node)
  }
  const direction=record.config?.direction
  const winner=chain.at(-1)
  const cards=record.showcase||status==='ready'?report.stages:localStages(report.stages,chain,direction)
  const stages=cards.map(stage=>{
    const diffs=stage.versions.map(id=>{
      const row=index.get(id)
      const pair=row?.parent && (row.parent+' → '+id)
      if (!pair || !visited.has(id)) return ''
      const before=index.get(row.parent)
      const observed=gain(before,row,direction)
      return `<span><button type="button" class="cite" data-pick="${h(id)}" data-technical-diff>${h(pair)} · 查看 Diff</button>${observed==null?'':` <small>${h(scoreLabel)} ${show(score(before))} → ${show(score(row))} · ${gainLabel(observed)}</small>`}</span>`
    }).filter(Boolean)
    return `<li><h3>${h(stage.title)}</h3>${stage.mechanism?`<p>${h(stage.mechanism)}</p>`:''}
      ${stage.evidence?`<small>${h(stage.evidence)}</small>`:''}
      <div class="technical-cites">${diffs.join('')}</div>
      ${stage.bottleneck||stage.tradeoff?`<details class="stage-rationale"><summary>瓶颈与取舍</summary>
        ${stage.bottleneck?`<p>${h(stage.bottleneck)}</p>`:''}
        ${stage.tradeoff?`<p>${h(stage.tradeoff)}</p>`:''}</details>`:''}</li>`
  }).join('')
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
    const delta=gainLabel(gain(index.get(row.parent),row,direction))
    return `<tr><th scope="row">${cite(row.id)}</th><td>${show(score(row))}</td><td>${delta}</td></tr>`
  }).join('')
  const attempts=rows.filter(row=>row.phase==='finished'&&row.id!=='P00')
  const branches=new Map()
  const compare=(left,right)=>(score(left)-score(right))*(direction==='min'?1:-1)
  if (['min','max'].includes(direction)) {
    for (const row of attempts) {
      if (!valid(row) || visited.has(row.id)) continue
      const key=row.explorationType??''
      const best=branches.get(key)
      if (!best || compare(row,best)<0) branches.set(key,row)
    }
  }
  const sideBranches=[...branches.values()].sort(compare).slice(0,3)
  const duplicates=attempts.filter(row=>row.verdict==='duplicate')
  const failures=attempts.filter(row=>!valid(row)&&row.verdict!=='duplicate')
  const rejected=new Map()
  for (const row of failures) {
    const stage=row.evaluation?.artifacts?.stages?.at(-1)
    const key=stage?.status??row.verdict
    const group=rejected.get(key)??{count:0,id:row.id,reason:stage?.reason||row.reason||'未获得有效分数'}
    group.count++
    rejected.set(key,group)
  }
  const failuresLabel=[duplicates.length?duplicates.length+' 次重复':'',
    failures.length?failures.length+' 次未计分':''].filter(Boolean).join(' · ')
  const attributed=chain.filter(row=>references(row).length || row.hypothesis)
  const devCount=record.baseline?.artifacts?.instances?.length
  const testCount=record.testReport?.baseline?.artifacts?.instances?.length
  const sample=[devCount?'开发集 '+devCount+' 例':'',testCount?'独立测试集 '+testCount+' 例':'',
    record.study?.seed!=null?'求解种子 '+record.study.seed:''].filter(Boolean).join(' · ')
  const recommendations=report.recommendations.map(item=>`<li><h3>${h(item.title)}</h3>
    <p>${h(item.mechanism)}</p><p class="technical-tradeoff">${h(item.basis)} ${item.versions.filter(id=>index.has(id)).map(cite).join('、')}</p>
    <p><b>验证方法</b>　${h(item.validation)}</p></li>`).join('')
  const source=record.showcase?'公开回放 · 依据代码差异与实测记录整理':status==='ready'?'AI 技术总结 · 版本与得分取自实验记录':
    status==='pending'?'本地事实概述 · AI 技术总结生成中':
    status==='failed'?'本地事实概述 · 本次 AI 技术总结未完成':'本地事实概述'
  return `<div class="technical-overview stories">
    <header><h2>${h(report.title)}</h2><p>${h(report.summary)}</p><small role="status">${source}</small></header>
    ${winner?.parent?`<p class="journey winning-path" aria-label="开发最佳路径">${chain.map(row=>cite(row.id)).join('<span class="arrow"> → </span>')}</p>`:''}
    ${stages?`<section><h2>开发最佳如何形成</h2><ol class="technical-stages">${stages}</ol>
      <small>实测比较整版程序。单项改动的贡献待对照验证。</small></section>`:''}
    <details class="measured-path"><summary>沿途实测与求解收敛</summary>
      ${stats?`<div class="scroll"><table><thead><tr><th>版本</th><th>${h(scoreLabel)}</th><th>相对父代</th></tr></thead><tbody>${stats}</tbody></table></div>`:''}
      ${solverConvergence(record,winner)}
      ${iterationDetails?`<details class="gh-profile"><summary>内部迭代 · 算法自报</summary>
        <p>仅展示各版本完整记录的逐例合计。</p><ul>${iterationDetails}</ul></details>`:''}
      ${sample?`<p class="technical-tradeoff">${h(sample)}。${testCount&&datasetRelation?h(datasetRelation):''}</p>`:''}
    </details>
    ${recommendations?`<details><summary>下一步验证</summary><ol class="technical-next">${recommendations}</ol></details>`:''}
    <details><summary>其他探索、失败与生成依据${failuresLabel?` <small>· ${failuresLabel}</small>`:''}</summary>
      ${sideBranches.length?`<div class="technical-branches"><h3>有效旁支</h3>
        ${sideBranches.map(row=>{
          const idea=row.hypothesis?.replace(/\s+/g,' ').trim()
          const excerpt=idea?.length>140?idea.slice(0,140)+'…':idea
          return `<p>${cite(row.id)}　${title(row)||'其他方向'} · ${h(scoreLabel)} ${show(score(row))}
            ${excerpt?' · 模型假设 '+h(excerpt):''}</p>`
        }).join('')}</div>`:''}
      <p>参考版本只证明代码或摘要曾进入提案上下文，是否复用以实际 Diff 为准。</p>
      ${duplicates.length?`<p>重复提案 ${duplicates.length} 次 · 首例 ${cite(duplicates[0].id)}</p>`:''}
      ${[...rejected.values()].map(group=>`<p>${group.count} 次 · 首例 ${cite(group.id)}　${h(group.reason)}</p>`).join('')}
      ${attributed.map(row=>`<div class="technical-source"><b>${cite(row.id)}</b>${hypothesis(record,row)}
        ${references(row).length?`<p>参考版本　${citations(references(row))}</p>`:''}</div>`).join('')}
    </details>
    ${canGenerate?'<button type="button" class="secondary" data-act="overview-preview">预览并生成 AI 技术总结</button>':''}
  </div>`
}

export function researchDetail(record,row,version) {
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
  const prompt=version?.receipt?.prompt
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
  return `<div class="research-detail">
    ${hypothesis(record,row)}
    <dl>
      ${entry('直接父代',row.parent?[cite(row.parent),h(cause),h(arm),h(note)].filter(Boolean).join(' · '):'')}
      ${entry('参考程序',refs.map(r=>cite(r.id)+' '+h(role(r))).join('　'))}
      ${entry('探索任务',[title(row),h(row.islandFocus)].filter(Boolean).join(' · '))}
      ${entry('改动范围',h(row.changedFiles?.join('、')))}
      ${entry('改动组件',h(row.changedComponents?.join('、')))}
      ${entry('静态推断',row.changeLevel?h(row.changeLevel)+' · '+h(levels[row.changeLevel])+' · 按改动范围标记':'')}
      ${entry('行为特征',features?'前半程改善占比 '+percentage(features.earlyGain)+' · 最佳解出现时间平均占预算 '+percentage(features.lastImprovement):'')}
    </dl>
    ${omitted.length?`<details><summary>参考内容省略明细</summary><p>${omitted.join('<br>')}</p></details>`:''}
    ${prompt?details(record.mode==='offline'?'离线提案上下文':'提案原文 · 回执中的请求',prompt):''}
    ${!prompt&&row.promptSha256?details('提案上下文摘要 · SHA-256',row.promptSha256):''}
    ${full?solverProfile(row.evaluation?.artifacts?.instances??[]):''}
  </div>`
}

// Summarize consecutive changes on the winner's own ancestry. These boundaries
// describe measured changes and are independent of the proposal scheduler.
export function methodOverview(record,chain,objective) {
  const {read,fmt,direction}=objective
  const winner=chain.at(-1), base=chain[0]
  if (!winner?.parent || base.id!=='P00' || chain.some(r=>read(r)==null)) return ''
  const steps=chain.slice(1).map((row,i)=>{
    const parent=chain[i]
    const idea=(row.hypothesis??row.receipt?.response?.hypothesis??'').replace(/\s+/g,' ').trim()
    const parts=idea.split(/[，。；]/).filter(Boolean)
    if(parts.length>1 && /(?:同时|基础上|前提下)$/.test(parts[0])) parts.shift()
    const first=parts.shift()??''
    const name=first.length>33?first.slice(0,32)+'…':first
    return {row,parent,name:name||'版本 '+row.id+' 的改动',i,idea,
      intent:name===first?parts.join('，'):idea,
      change:(read(row)-read(parent))*(direction==='min'?-1:1)}
  })
  // Always include the winner. Keep a large regression visible, even if its
  // descendants subsequently recover. Do not pick unrelated record breakers.
  const anchors=new Set([steps.at(-1)])
  for(const step of [...steps].sort((a,b)=>Math.abs(b.change)-Math.abs(a.change))) {
    if(anchors.size>=4) break
    anchors.add(step)
  }
  const sections=steps.filter(step=>anchors.has(step)).map(main=>({main,others:[]}))
  for(const step of steps) {
    if(anchors.has(step)) continue
    const next=sections.findIndex(s=>s.main.i>step.i)
    const idx=next===sections.length-1?next:Math.max(0,next-1)
    sections[idx].others.push(step)
  }
  const pair=step=>h(fmt(read(step.parent)))+' → '+h(fmt(read(step.row)))
  const diff=row=>`<button type="button" class="cite" data-pick="${h(row.id)}" data-technical-diff
    aria-label="查看 ${h(row.parent)} → ${h(row.id)} 的 Diff">${h(row.id)}</button>`
  const origin=record.mode==='offline'?'受控提案':'模型提案'
  const measured=step=>{
    const {row,parent,change}=step
    const status=change<0?'退化':change===0?'持平':'改善'
    const subprecision=change!==0 && fmt(read(parent))===fmt(read(row))
    return `${cite(parent.id)} → ${diff(row)} 实测<b>${pair(step)}</b>${change<=0||subprecision?
      '（'+status+(subprecision?' '+Math.abs(change).toPrecision(3):'')+'）':''}`
  }
  const section=({main,others})=>{
    const intent=main.intent?h(main.intent.replace(/^并/,'').replace(/^可/,'预期可'))+'。':''
    const before=others.filter(step=>step.i<main.i)
    const after=others.filter(step=>!before.includes(step))
    const follow=group=>group.length?`<p class="step-notes">${group.map(step=>
      `${diff(step.row)} ${h((step.idea || step.name).replace(/。$/,''))}`).join('。')}。${group.length>1?'这些版本合计':'这一步'}从
      ${h(fmt(read(group[0].parent)))} 变为 ${h(fmt(read(group.at(-1).row)))}。</p>`:''
    return `<section><h3>${h(main.name)}</h3>${follow(before)}
      <p>${intent}${codeChange(main.row.change)}${measured(main)}。</p>${follow(after)}</section>`
  }
  return `<div class="method-story">
    <p class="journey winning-path" aria-label="开发最佳路径">${[cite(base.id),...steps.map(s=>diff(s.row))].join('<span class="arrow"> → </span>')}</p>
    <small>方法与预期取自${origin}，点击版本查看 Diff。实测比较整个版本，单项贡献尚未验证。</small>
    ${sections.map(section).join('')}</div>`
}

// Only state changes visible in both literal diff excerpts. Other descriptions
// come from hypotheses, never from inferred code execution or reference IDs.
function codeChange(change) {
  if(!change?.before||!change.after) return ''
  const oldLines=change.before.split('\n')
  const newLines=change.after.split('\n')
  for(const line of newLines) {
    const rhs=line.match(/^(.*?\b([a-zA-Z_]\w*)\s*=\s*)(\d+(?:\.\d+)?)([,) ]*)$/)
    if (!rhs) continue
    const old=oldLines.find(s=>s.startsWith(rhs[1])&&s.endsWith(rhs[4]))
    const value=old?.slice(rhs[1].length,old.length-rhs[4].length)
    if (!value || !/^\d+(?:\.\d+)?$/.test(value) || value===rhs[3]) continue
    return `<code>${h(rhs[2])}</code> 从 ${h(value)} 调至 ${h(rhs[3])}。`
  }
  const choice=/^(\w+) = ([\d.]+) if (.+) else ([\d.]+)$/m
  const prior=change.before.match(choice), next=change.after.match(choice)
  if(prior && next && prior[1]===next[1] && prior[3]===next[3]) {
    return `<code>${h(prior[1])}</code> 的两档取值从 ${prior[2]} 和 ${prior[4]} 改为 ${next[2]} 和 ${next[4]}。`
  }
  const count=change.before.match(/^for (\w+) in range\((\d+)\):$/m)
  const loop=change.after.match(/^while [\w.]+\(\) < (\w+):$/m)
  if(count && loop) return `循环由固定 ${h(count[2])} 次改为按 <code>${h(loop[1])}</code> 截止。`
  const imported=change.after.match(/^from ([\w.]+) import (\w+)$/m)
  return imported?`代码引入 <code>${h(imported[1]+'.'+imported[2])}</code>。`:''
}
