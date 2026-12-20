import {h,option} from './ui.js'

export const isNativeStudy=study=>['pyvrp','alns'].includes(study?.kind)

export function studyAlgorithm(study) {
  if (!study) return ''
  if (!isNativeStudy(study)) return '贪心构造'
  const name=study.kind==='alns'?'ALNS':'PyVRP'
  return study.algorithmMode==='full' && Number.isInteger(study.version)?name+' V'+study.version:name
}

export function studyScoreLabel(study,fallback='主分') {
  if (!isNativeStudy(study)) return fallback
  return study.objective==='totalDistance'?'配送总距离':'平均逐例距离改善率（%）'
}

export const meanGainPct=evaluation=>evaluation?.valid===true?
  evaluation.artifacts?.comparison?.meanGainPct:null

const instances=e=>e?.artifacts?.instances??[]
const phases={screen:'快速筛查',subset:'代表子集',full:'完整开发集',holdout:'独立测试集'}
const verdicts={passed:'通过',guard:'硬约束淘汰',performance:'性能筛退',invalid:'评测无效',execution_error:'执行失败'}
const duration=seconds=>Number.isFinite(seconds)?(seconds>0&&seconds<.001?'&lt;0.001':+seconds.toFixed(3))+' 秒':'—'
const seconds=ns=>Number.isFinite(ns)?duration(ns/1e9):'—'
const value=n=>Number.isFinite(n)?String(n):'—'

export function stageTrail(evaluation) {
  const stages=evaluation?.artifacts?.stages
  if (!stages?.length) return ''
  return '<ol class="gh-stages" aria-label="级联评测">'+stages.map(s=>
    `<li class="${s.status==='passed'?'ok':'warn'}"><b>${h(phases[s.phase]??s.phase)} · ${h(verdicts[s.status]??s.status)}</b>
      <small>累计 ${h(s.count)} 例 · 本阶段 ${duration(s.seconds)}</small>${s.reason&&s.status!=='passed'?`<span>${h(s.reason)}</span>`:''}</li>`
  ).join('')+'</ol>'
}

function solutions(record,rows,chosen,holdout) {
  const test=record.testReport
  const selected=['running','interrupted'].includes(record.status)?null:record.selected
  const best=record.frozen||record.best
  const entries=new Map()
  function add(id,label) {
    if (!id) return
    if (!entries.has(id)) {
      const evaluation=holdout?(id==='P00'?test.baseline:test.candidate):rows.find(r=>r.id===id)?.evaluation
      entries.set(id,{id,labels:[],cases:instances(evaluation)})
    }
    entries.get(id).labels.push(label)
  }
  add('P00','基线')
  if (best!=='P00') add(best,record.frozen?'冻结':'开发最佳')
  if (!holdout||selected==='P00'||selected===best) add(selected,'推荐')
  if (!holdout&&!entries.has(chosen.id)) add(chosen.id,'查看中')
  return [...entries.values()]
}

function resultCells(c,base) {
  const excess=Number.isFinite(base?.vehicles)&&c?.vehicles>base.vehicles
  const status=c?.error?'执行失败':c?.valid===true?excess?'车次超限':'可行解':c?.valid===false?'未通过':'—'
  return `<td>${value(c?.vehicles)}</td><td>${value(c?.distance)}</td>
    <td class="${status==='可行解'?'ok':c?'warn':''}">${status}</td>
    <td>${c?.elapsed_ns>0?seconds(c.elapsed_ns):'—'}</td><td>${seconds(c?.runtime_ns)}</td>`
}

const columns='<th>车次</th><th>距离</th><th>检查</th><th>观测到解</th><th>求解耗时</th>'

const phasesTimed={init:'初始化',construct:'构造',destroy:'破坏',repair:'修复',local:'局部搜索',accept:'接受'}
const pct=x=>Number.isFinite(x)?+(100*x).toFixed(1)+'%':'—'

// Never infer timings or missing counters from the solver's deadline.
export function solverProfile(rows) {
  const profiles=rows.map(row=>row.profile).filter(p=>p&&Object.keys(p).length)
  if (!profiles.length) return ''
  const mean=key=>{
    const values=profiles.map(p=>p[key])
    return values.every(Number.isFinite)?values.reduce((a,b)=>a+b,0)/profiles.length:null
  }
  const counter=n=>+n.toFixed(1)+' 次'
  const iters=mean('iterations')
  const stale=mean('stale_iterations')
  const moves=mean('accepted_moves')
  const worse=mean('accepted_worse')
  const facts=[
    iters!=null?'内部迭代 '+counter(iters):'',
    stale!=null?'末尾连续 '+counter(stale)+'未改善':'',
    moves>0&&worse!=null?'接受的移动中，劣解占 '+pct(worse/moves):''
  ].filter(Boolean)
  const timing=Object.entries(phasesTimed).flatMap(([key,name])=>{
    const time=mean(key+'_seconds'), calls=mean(key+'_calls')
    return time!=null || calls!=null?
      [`<li>${name} · ${[time!=null?duration(time):'',calls!=null?counter(calls):''].filter(Boolean).join(' · ')}</li>`]:[]
  })
  const raw=rows.length===1?`<details><summary>计数与诊断原值</summary><pre>${h(JSON.stringify(profiles[0],null,2))}</pre></details>`:''
  if (!facts.length && !timing.length && !raw) return ''
  return `<details class="gh-profile"><summary>性能诊断 · 算法自报</summary>
    ${rows.length>1?`<p>逐例均值（${profiles.length}/${rows.length} 例）</p>`:''}
    ${facts.length?`<p>${facts.join(' · ')}</p>`:''}
    ${timing.length?`<ul>${timing.join('')}</ul>`:''}
    ${raw}
    <small>仅用于诊断，不参与评分。</small>
  </details>`
}

function traceDetail(row,baseline) {
  if (!row) return ''
  const observed=row.observed
  const cap=baseline?.vehicles
  const compliant=row.valid===true && Number.isFinite(cap) && row.vehicles<=cap
  const trace=row.observation?.trace??[]
  return `${observed?`<p>观测最短 <b>${value(observed.distance)} · ${value(observed.vehicles)} 车</b>（${seconds(observed.elapsed_ns)}）
    · 车次上限 ${value(cap)} · ${compliant?'合规最佳 <b>'+value(row.distance)+' · '+value(row.vehicles)+' 车</b>':'没有已核验的合规解'}</p>`:''}
    ${trace.length?`<details class="gh-trace"><summary>外部复核轨迹 · ${trace.length} 个时间点</summary>
      <div class="scroll"><table><thead><tr><th>观测时间</th><th>距离</th><th>车次</th></tr></thead><tbody>
      ${trace.map(([time,d,v])=>`<tr><td>${seconds(time)}</td><td>${value(d/10)}</td><td>${value(v)}</td></tr>`).join('')}
      </tbody></table></div></details>`:''}
    ${solverProfile([row])}`
}

const recordedDistance=n=>Number.isFinite(n)?n.toLocaleString('zh-CN',{
  minimumFractionDigits:1,maximumFractionDigits:1,
}):'—'
const percent=(n,unit='%')=>Number.isFinite(n)?(n>0?'+':'')+n.toFixed(2)+unit:'—'

function convergenceSeries(baseline,result,end) {
  const base=instances(baseline), candidate=instances(result)
  if (!baseline?.artifacts?.complete || !result?.artifacts?.complete ||
      !base.length || candidate.length!==base.length) return []
  const byName=new Map(candidate.map(row=>[row.name,row]))
  if (byName.size!==base.length || new Set(base.map(row=>row.name)).size!==base.length) return []
  const traces=base.map(original=>{
    const row=byName.get(original.name)
    if (row?.valid!==true || original.valid!==true || !Number.isInteger(original.vehicles)) return []
    return (row.observation?.trace??[]).filter(([time,distance,vehicles])=>
      Number.isFinite(time)&&time>=0&&time<=end&&Number.isFinite(distance)&&distance>=0&&
      Number.isInteger(vehicles)&&vehicles>=0&&vehicles<=original.vehicles)
      .sort((a,b)=>a[0]-b[0])
  })
  if (traces.some(trace=>!trace.length)) return []
  const times=[...new Set([end,...traces.flatMap(trace=>trace.map(point=>point[0]))])].sort((a,b)=>a-b)
  const cursors=traces.map(()=>0), best=traces.map(()=>Infinity)
  return times.flatMap(time=>{
    traces.forEach((trace,index)=>{
      while (cursors[index]<trace.length && trace[cursors[index]][0]<=time) {
        best[index]=Math.min(best[index],trace[cursors[index]++][1])
      }
    })
    return best.every(Number.isFinite)?[[time,best.reduce((sum,d)=>sum+d,0)/10]]:[]
  })
}

export function solverConvergence(record,winner) {
  const {study,baseline}=record
  const limit=study?.seconds
  if (study?.algorithmMode!=='full'||study.objective!=='totalDistance'||
      winner?.id==='P00'||!winner?.evaluation?.valid||!Number.isFinite(limit)||limit<=0) return ''
  const end=limit*1e9
  const curves=[convergenceSeries(baseline,baseline,end),convergenceSeries(baseline,winner.evaluation,end)]
  if (curves.some(curve=>!curve.length)) return ''
  const minimum=Math.min(...curves.map(curve=>curve.at(-1)[1]))
  const maximum=Math.max(...curves.map(curve=>curve[0][1]))
  const maxRange=maximum-minimum||1
  const x=time=>111+610*time/end
  const y=distance=>16+151*(maximum-distance)/maxRange
  const steps=curve=>curve.map(([time,distance],i)=>
    (i?'H':'M')+x(time).toFixed(2)+(i?'V':',')+y(distance).toFixed(2)).join('')
  const divisions=Number.isInteger(limit)&&limit<=10?limit:5
  const ticks=Array.from({length:divisions+1},(_,i)=>limit*i/divisions)
  const count=instances(baseline).length
  return `<figure class="solver-convergence">
    <figcaption><h3>求解收敛 · 原版 P00 与开发最佳 ${h(winner.id)}</h3>
      <p>横轴为单例求解时间。各时点汇总开发集 ${count} 例截至当时的合规最短距离，各例均有已记录的合规距离后才绘制。原版只保存刷新距离纪录的点，空白处表示记录不足。</p></figcaption>
    <div class="scroll"><svg viewBox="0 0 742 198" role="img" aria-label="按求解时间比较 P00 和 ${h(winner.id)} 的合规总距离">
    ${[maximum,(minimum+maximum)/2,minimum].map(d=>`<line x1="111" x2="721" y1="${y(d)}" y2="${y(d)}"/>
      <text x="103" y="${y(d)+4}" text-anchor="end">${recordedDistance(d)}</text>`).join('')}
    ${ticks.map(second=>`<text x="${x(second*1e9)}" y="188" text-anchor="middle">${Number(second.toFixed(2))} 秒</text>`).join('')}
    ${curves.map((curve,i)=>`<path data-solver-version="${h(i?winner.id:'P00')}" d="${steps(curve)}"/>`).join('')}
    </svg></div>
    <div class="solver-convergence-legend"><span>原版 P00 · ${recordedDistance(curves[0].at(-1)[1])}</span>
      <span>开发最佳 ${h(winner.id)} · ${recordedDistance(curves[1].at(-1)[1])}</span></div>
    </figure>`
}

export function parentVehicleChanges(baseline,before,after) {
  const counts=rows=>new Map(instances(rows).map(row=>[row.name,row.vehicles]))
  const cap=counts(baseline), original=counts(before)
  const changes=instances(after).filter(row=>row.valid===true&&Number.isInteger(row.vehicles)&&
    Number.isInteger(original.get(row.name))&&Number.isInteger(cap.get(row.name))&&row.vehicles>original.get(row.name))
  return changes.map(row=>`<p class="parent-vehicle-change">
    ${h(row.name)} · 车次 ${original.get(row.name)} → ${row.vehicles}，原始基线上限 ${cap.get(row.name)} 车，
    ${row.vehicles<=cap.get(row.name)?'符合车次约束':'超过车次上限'}。</p>`).join('')
}

export function stabilityReview(record) {
  const data=record.stability
  if (!data) return ''
  const group=(title,g)=>{
    const pairs=g.rows.flatMap(row=>row.instances.filter(x=>x.passed &&
      Number.isFinite(x.baseline)&&Number.isFinite(x.candidate)).map(x=>({...x,seed:row.seed})))
    const losses=pairs.filter(x=>x.candidate>x.baseline)
    const wins=pairs.filter(x=>x.candidate<x.baseline).length
    const invalid=g.invalid>0
    return `<div>
    <h3>${title}</h3>
    <p>平均改善 ${percent(g.mean)} · 中位数 ${percent(g.median)} · 标准差 ${Number.isFinite(g.std)?g.std.toFixed(2)+' 个百分点':'—'}</p>
    <p>按种子　${h(g.wins)} 胜 · ${h(g.ties)} 平 · ${h(g.losses)} 负 · ${h(g.invalid)} 未通过
      <br>按实例　${h(g.passed)}/${h(g.total)} 通过约束${pairs.length?' · '+wins+' 胜 · '+(pairs.length-wins-losses.length)+' 平 · '+losses.length+' 负':''}</p>
    <details><summary>${title}逐种子结果</summary>
      <div class="scroll"><table><thead><tr><th>种子</th><th>基线距离</th><th>冻结版距离</th><th>改善率</th><th>通过实例</th>${invalid?'<th>备注</th>':''}</tr></thead>
      <tbody>${g.rows.map(row=>`<tr><th scope="row">${h(row.seed)}</th><td>${recordedDistance(row.baseline)}</td>
        <td>${recordedDistance(row.candidate)}</td><td>${percent(row.gain)}</td><td>${h(row.passed)}/${h(row.total)}</td>
        ${invalid?'<td>':''}${row.instances.some(x=>!x.passed&&row.reason?.includes(x.name+' · '+x.reason))?'':h(row.reason??'')}${row.instances.filter(x=>!x.passed).map(x=>`<p>${h(x.name)} · ${h(x.reason)}
        ${Number.isInteger(x.vehicles)&&Number.isInteger(x.cap)?' · '+x.vehicles+' / '+x.cap+' 车':''}</p>`).join('')}${invalid?'</td>':''}
      </tr>`).join('')}</tbody></table></div>
      ${losses.length?'<h4>距离增加的实例</h4>'+losses.map(x=>
        `<p>种子 ${h(x.seed)} · ${h(x.name)}　${recordedDistance(x.baseline)} → ${recordedDistance(x.candidate)}</p>`).join(''):''}
    </details></div>`
  }
  return `<section class="stability-review"><h2>多种子配对复测</h2>
    <p>${h(data.baseline)} 对 ${h(data.winner)} · ${h(data.seeds.length)} 个配对种子 · 单例 ${h(data.seconds)} 秒 · ${h(data.workers)} 例并行。</p>
    <p class="note">每个种子比较六例总距离。任一例无效或增车，该种子单列，统计量仅取通过组。</p>
    <div class="stability-review-sets">${group('开发集',data.development)}${group('独立测试集',data.holdout)}</div>
    <p class="note">复用原有实例，衡量冻结代码的求解稳定性。未重复进化，也未引入新客户。复测不改变原实验推荐。</p>
    <details><summary>如何复现车次上限</summary>
      <p>每个实例先用同一种子运行原版，再把原版的实际车次作为 <code>vehicle_cap</code> 传给冻结版。平台在隔离进程调用 <code>algorithm.search</code>，独立校验路线与计时。</p>
      <p>多种子复测由平台执行。下载项目的独立入口固定使用种子 42。调用 <code>solver.solve(payload)</code> 时，在输入中传入 <code>payload["vehicle_cap"]</code>。无合规解时可能返回超限路线，须核验实际车次后再采用。</p>
    </details>
    <a class="link" download href="/api/projects/stability?id=${encodeURIComponent(record.id)}">下载复测记录 JSON</a>
    </section>`
}

export function studyBaseline(plan) {
  const rows=instances(plan.baseline)
  return `<div class="scroll"><table><thead><tr><th>开发集实例</th>${columns}</tr></thead>
    <tbody>${rows.map(c=>`<tr><td>${h(c.name)}</td>${resultCells(c)}</tr>`).join('')}</tbody></table></div>
    ${solverProfile(rows)}
    ${studySummary(plan)}`
}

function matrix(entries,names,choice) {
  if (names.length<2) return ''
  return `<details class="gh-matrix"><summary>${names.length} 例对照 · 车次 / 距离</summary>
    <div class="scroll"><table><thead><tr><th>选择实例</th>
    ${entries.map(e=>`<th>${h(e.id)} · ${e.labels.join(' · ')}</th>`).join('')}</tr></thead>
    <tbody>${names.map(name=>{
      const cases=entries.map(e=>e.cases.find(c=>c.name===name))
      return `<tr class="${name===choice?'gh-chosen':''}">
        <td><button type="button" data-gh-case="${h(name)}" aria-pressed="${name===choice}">${h(name)}</button></td>
        ${cases.map(c=>{
          if (!c?.valid) return `<td>${c?.error?'执行失败':c?'未通过':'—'}</td>`
          const excess=cases[0]?.valid&&c.vehicles>cases[0].vehicles
          return `<td class="${excess?'warn':''}">${value(c.vehicles)} / ${value(c.distance)}${excess?' · 车次超限':''}</td>`
        }).join('')}</tr>`
    }).join('')}</tbody></table></div></details>`
}

function routeList(record,dataset,version,instance) {
  if (!instance) return '<p class="note">此版本没有该实例的求解记录。</p>'
  const {name,routes,feedback}=instance
  if (!Array.isArray(routes)||!routes.length||!routes.every(Array.isArray))
    return `<p class="warn">${h(feedback||'未保存路线。')}</p>`
  const data=encodeURIComponent(JSON.stringify({run:record.id,dataset,version,instance},null,2))
  const filename=[record.id,dataset,name,version].join('-')+'.json'
  return `<div class="line"><b>${h(version)} · ${h(name)}</b>
    <a class="secondary" download="${h(filename)}" href="data:application/json;charset=utf-8,${data}">下载当次解 JSON</a></div>
    ${feedback?`<p class="note">${h(feedback)}</p>`:''}
    <details class="gh-routes"><summary>查看 ${routes.length} 条路线 · 客户访问顺序</summary>
      <ol>${routes.map(route=>`<li>${h(route.join(' → '))}</li>`).join('')}</ol></details>`
}

export function baselineRoutes(plan) {
  const rows=instances(plan.baseline).filter(c=>c.valid && Array.isArray(c.routes) && c.routes.length)
  if (!rows.length) return ''
  return `<div class="baseline-routes">${rows.map(c=>`<details>
    <summary>${h(c.name)} · ${value(c.vehicles)} 车 · 距离 ${value(c.distance)}</summary>
    ${routeList({id:'baseline'},'development','P00',c)}
  </details>`).join('')}</div>`
}

export function studyResults(record,rows,chosen,state={}) {
  if (!record.study) return ''
  const opened=record.frozen && instances(record.testReport?.baseline).length>0
  const holdout=opened && state.dataset==='holdout'
  const dataset=holdout?'holdout':'development'
  const entries=solutions(record,rows,chosen,holdout)
  const names=[...new Set(entries.flatMap(e=>e.cases.map(c=>c.name)))]
  const name=names.includes(state.name)?state.name:names[0]
  const byName=e=>e.cases.find(c=>c.name===name)
  const wanted=state.version??(holdout?record.selected??record.frozen:chosen.id)
  const active=entries.find(e=>e.id===wanted)??entries[0]
  const row=e=>`<tr class="${e===active?'gh-chosen':''}">
    <td><button type="button" data-gh-version="${h(e.id)}" aria-pressed="${e===active}">${h(e.id)}</button>${e.labels.join(' · ')}</td>
    ${resultCells(byName(e),byName(entries[0]))}</tr>`
  return `<div class="line"><h2>逐例求解方案</h2>
    <select aria-label="查看数据集" data-gh="dataset">${option('development','开发集',dataset)}
      ${opened?option('holdout','独立测试集',dataset):''}</select>
    <select aria-label="查看实例" data-gh="name">${names.map(n=>option(n,n,name)).join('')}</select>
    </div>
    ${holdout?stageTrail(record.testReport.candidate):''}
    ${matrix(entries,names,name)}
    <div class="scroll"><table><thead><tr><th>选择版本</th>${columns}</tr></thead><tbody>${entries.map(row).join('')}</tbody></table></div>
    ${routeList(record,dataset,active.id,byName(active))}
    ${record.study.algorithmMode==='full'?traceDetail(byName(active),byName(entries[0])):''}`
}

export function studySummary(record) {
  const s=record.study
  if (!s) return ''
  const native=isNativeStudy(s)
  const distance=s.objective==='totalDistance'
  const alns=s.kind==='alns'
  const full=s.algorithmMode==='full'
  const dataset=native?'GH1000':'GH400'
  const experiment=full?' · 完整算法进化':native && !record.displayTitle?' · 实验 '+(alns?'C':'B'):''
  const title=dataset+experiment+' · 初始算法 '+studyAlgorithm(s)
  const objective=distance?'主分为六例配送总距离（DIMACS，越低越好），平均逐例距离改善率用于辅助观察。':
    '历史口径 · 主分为六例相对原版的距离改善率均值（%，越高越好）。'
  return `<div class="gh-summary">
    <div class="line"><b>${title}</b>
    <span>单例 ${h(s.seconds)} 秒 · 并行 ${h(s.workers)} 例 · 种子 ${h(s.seed)}</span>
    </div>
    <p>${native?objective:'开发集按 '+h(s.stages.join(' → '))+' 例筛选，仅完整评测参与选优。'}搜索和独立复评均要求每例车次不超过对应基线。</p>
    ${full?'<p>计时含初始化与预处理。完整评测后比较，早期距离不触发筛退。只采纳时限内经外部校验的合规最佳路线。</p>':''}
    ${s.maxPercent?.length?`<p>提前筛退条件 · ${s.maxPercent.map((cap,i)=>'前 '+h(s.stages[i])+' 例总距离超过原版的 '+h(cap)+'%').join('，或')}。</p>`:''}
    ${record.technicalOverview?'':`<p>${full?'开发集和独立测试集各含六个 1,000 客户实例。同族实例的客户坐标和需求全部相同，只验证时间窗变化。':native?'开发集和独立测试集各含六个 1,000 客户实例。部分实例共用客户与需求，主要检验不同时间窗下的表现。':'两组均为 400 位客户，同类实例沿用相同客户与需求，时间窗不同。结果不能说明换一批客户时的表现。'}</p>`}
    ${s.holdoutReusedFrom==='B'?'<p>独立测试集与实验 B 共用，两组结果验证的是同一批测试实例。</p>':''}
  </div>`
}

export function mountStudy(article,record,rows,chosen,state) {
  const panel=article.querySelector('#gh-results')
  if (!panel) return
  const jump=()=>{
    article.querySelector('[data-explore="results"]')?.click()
    panel.focus({preventScroll:true})
    panel.scrollIntoView({block:'start'})
  }
  const update=target=>{
    const expanded=Array.from(panel.querySelectorAll('details[open]'),d=>d.className)
    panel.innerHTML=studyResults(record,rows,chosen,state)
    for (const d of panel.querySelectorAll('details')) d.open=expanded.includes(d.className)
    panel.querySelector(target)?.focus({preventScroll:true})
  }
  const inspect=article.querySelector('[data-gh-selected]')
  if (inspect) inspect.onclick=()=>{
    state.dataset='development'
    state.version=chosen.id
    update('[data-gh="name"]')
    jump()
  }
  panel.onchange=({target})=>{
    if (target.dataset.gh==='dataset') {
      state.dataset=target.value
      state.name=state.version=null
      update('[data-gh="dataset"]')
    } else if (target.dataset.gh==='name') {
      state.name=target.value
      update('[data-gh="name"]')
    }
  }
  panel.onclick=e=>{
    const entry=e.target.closest('[data-gh-case]')
    if (entry) {
      state.name=entry.dataset.ghCase
      update('[data-gh-case][aria-pressed="true"]')
      return
    }
    const button=e.target.closest('[data-gh-version]')
    if (!button) return
    state.version=button.dataset.ghVersion
    update('[data-gh-version][aria-pressed="true"]')
  }
}
