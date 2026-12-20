import {researchJournal,methodOverview,researchMemory,researchOverview,technicalOverview,versionStory} from './research.js'
import {isNativeStudy,meanGainPct,studyScoreLabel} from './gh-results.js'
import {bksComparison,chart,displayObjective,legacyBenchmarkField,mountCurve,packingGap,packingLayout} from './curve.js'
import {sampleNote} from './gallery.js'
import {h, option} from './ui.js'
import {mountTree,revealSelection, score} from './lineage.js'

const fmt = v=>Number.isFinite(v)?Number(v.toPrecision(8)).toLocaleString('zh-CN',{maximumSignificantDigits:8}):'—'
const seconds = v=>Number.isFinite(v)&&v>=0?(v<.01 && v!==0?'<0.01':String(+v.toFixed(2)))+' 秒':'—'
const stamp = date=>{
  if (!date || !Number.isFinite(Date.parse(date))) return '—'
  const d=new Date(date)
  return d.toLocaleString('sv-SE',{hour12:false})+'.'+String(d.getMilliseconds()).padStart(3,'0')
}
const config = record=>record.config??record.inputs
const hypothesis = row=>row.hypothesis??row.receipt?.response?.hypothesis
const link = row=>`<button type="button" class="cite" data-pick="${h(row.id)}">${h(row.id)}</button>`
const trail = rows=>rows.map(link).join('<span class="arrow"> → </span>')
const pair = (before,after)=>[before,after].every(Number.isFinite)?fmt(before)+' → '+fmt(after):'—'
const value = entry=>typeof entry==='number'?entry:score({evaluation:entry})
const valid = row=>score(row)!=null
const improves = row=>valid(row)&&row.verdict==='promoted'
const intent = row=>hypothesis(row)?`<span class="intention">提案思路</span> ${h(hypothesis(row))}`:''
const unit = (record,key)=>record.routePoints||record.study?({distance:'路程',vehicles:'车次',waiting:'等待'})[key]??key:key

export function improvement(a,b,direction) {
  if (![a,b].every(Number.isFinite) || a===0 || !['min','max'].includes(direction)) return null
  const change=(direction==='min'?a-b:b-a)/Math.abs(a)*100
  return Number.isFinite(change)?change:null
}
const sign=v=>Number.isFinite(v)?(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(2):'—'

function pairedRoutes(baseline,final) {
  const before=baseline?.artifacts, after=final?.artifacts
  const original=before?.instances, candidate=after?.instances
  if (!before?.complete || !after?.complete || !original?.length || original.length!==candidate?.length) return ''
  const validRow=row=>row?.valid===true && typeof row.name==='string' && row.name &&
    Number.isInteger(row.vehicles) && row.vehicles>=0 && Number.isFinite(row.distance)
  if (![...original,...candidate].every(validRow)) return ''
  const byName=new Map(candidate.map(row=>[row.name,row]))
  if (byName.size!==candidate.length || new Set(original.map(row=>row.name)).size!==original.length ||
      original.some(row=>!byName.has(row.name))) return ''
  const vehicles=rows=>rows.reduce((sum,row)=>sum+row.vehicles,0)
  const success=original.filter(row=>{
    const result=byName.get(row.name)
    return result.distance<row.distance && result.vehicles<=row.vehicles
  }).length
  return `<p class="note route-change">车次 ${fmt(vehicles(original))} → ${fmt(vehicles(candidate))} ·
    ${success}/${original.length} 例距离缩短且未增车</p>`
}

const radiusSum=e=>e?.metrics?.radiusSum
const reference=e=>e?.metrics?.bks
const gapText=(gap,digits=9)=>{
  const fixed=gap.toFixed(digits)
  return (gap!==0 && Number(fixed)===0?gap.toExponential(3):fixed)+'%'
}

const bksSources={manual:'手动录入',project:'项目配置',evaluator:'评测器'}
const bksDifference=reference=>reference.gap!=null?gapText(reference.gap,4):
  Number.isFinite(reference.difference)?String(+reference.difference.toPrecision(10))+reference.unit:''

export function bksSummary(record,evaluation) {
  const comparison=bksComparison(record,evaluation)
  if (!comparison) return ''
  const {value,unit,source,status}=comparison
  const difference=bksDifference(comparison)
  return `<p class="note bks-summary">BKS ${h(String(value)+unit)}（${bksSources[source]}） · ${status}${difference?' · 差距 '+h(difference):''}</p>`
}

function sixPlaceGap(bks) {
  // Compute the difference in integer trillionths before converting to a percentage.
  const exact=Math.round(bks*1e12)
  if (!Number.isSafeInteger(exact) || exact<=0) return null
  const sixPlaceLowerBound=Math.round(exact/1e6)*1e6-5e5
  return 100*(exact-sixPlaceLowerBound)/exact
}

function circleLayout(row,circles) {
  const ordered=[...circles].sort((a,b)=>b[2]-a[2])
  return `<svg viewBox="-.01 -.01 1.02 1.02" class="packing-layout" role="img" aria-label="${h(row.id)} · 单位正方形内的 ${circles.length} 个圆">
    <rect width="1" height="1" rx=".006" fill="#f3f6fa" stroke="#a5b2c5" stroke-width=".005"/>
    ${ordered.map(([x,y,r],i)=>`<circle cx="${x}" cy="${1-y}" r="${r}" fill="hsl(${(i*137.5+198)%360} 56% 56%)"
      stroke="#fff" stroke-width=".003"/>`).join('')}
  </svg>`
}

// The incumbent comparison is independent of the version inspector.
function circleComparison(record,rows) {
  if (!packingLayout(record,record.baseline)) return ''
  const winner=rows.find(row=>row.id===record.best)
  const panel=(row,title)=>{
    const layout=packingLayout(record,row.evaluation)
    return `<figure><figcaption>${title} ${h(row.id)}</figcaption>
      ${layout?circleLayout(row,layout.circles)+'<b>'+layout.radiusSum.toFixed(6)+'</b>':
        '<p class="packing-empty">无已验证的布局</p>'}</figure>`
  }
  return `<section class="packing-comparison" aria-label="圆填充布局对比">
    <div class="packing-pair">${panel(rows[0],'基线')}
      ${winner&&winner.id!==rows[0].id?panel(winner,record.status==='running'?'当前最佳':'开发最佳'):''}</div>
  </section>`
}

// Only the inspected version supplies this image and its exact downloadable output.
export function versionSolution(record,row) {
  if (!record.id && record.study) return ''
  const e=row.evaluation
  const packing=packingLayout(record,record.baseline)
  const circles=packing?packingLayout(record,e)?.circles:null
  if (packing && !circles) return '<p class="note">本版无已验证的布局。</p>'
  const graphics=circles?circleLayout(row,circles):route(record.routePoints,row)
  if (!graphics) {
    const objective=displayObjective(record), value=objective.read(row)
    return (record.id && objective.metric && Number.isFinite(value))?
      `<p class="note">${h(objective.label)} ${h(objective.fmt(value))}</p>`:''
  }
  const gap=circles?packingGap(record,e):null
  const local=bksComparison(record,e)
  // Preserve existing route and reviewed layout receipts. A newly recognized
  // generic layout exposes the verified geometry only, not unrelated artifacts.
  const evaluation=circles && gap==null?
    {valid:e.valid,score:e.score,direction:e.direction,metrics:{radiusSum:radiusSum(e)},artifacts:{circles}}:e
  const exported=Object.hasOwn(record,'localBks')?
    JSON.parse(JSON.stringify(evaluation,(k,v)=>legacyBenchmarkField(record,k)?undefined:v)):evaluation
  const data=encodeURIComponent(JSON.stringify({run:record.id,version:row.id,dataset:'development',
    evaluation:exported,...(local?{localBks:{value:local.value,source:local.source}}:{})},null,2))
  const preflight=!record.id && row.id==='P00'
  const gapLabel=gap==null?'':'距 BKS '+gapText(gap,preflight?4:9)
  const metrics=circles?(preflight?gapLabel:`${h(row.id)} · 半径总和 ${radiusSum(e).toFixed(9)}${gapLabel?' · '+gapLabel:''}`):
    `${h(row.id)} · 客户访问顺序`
  return `<figure class="version-solution">${graphics}<figcaption>
    ${metrics?`<b>${metrics}</b>`:''}
    ${preflight?'':bksSummary(record,e)}
    <a class="secondary" download="${h(record.id??'baseline')}-${h(row.id)}.json"
      href="data:application/json;charset=utf-8,${data}">下载${preflight?'':'本版'}${circles?'布局':'路线'} JSON</a>
  </figcaption></figure>`
}

export function solutionReview(record,winner) {
  const review=record.solutionReview
  if (!review) return ''
  const {read,label,metric}=displayObjective(record)
  if (review.version!==winner.id || review.metric!==metric || review.saved!==read(winner) ||
      ![review.saved,review.recheck,review.rerun].every(Number.isFinite)) return ''
  return `<section class="solution-check"><h3>保存结果与限时重跑</h3>
    <p>${link(winner)} 原始${h(label)} ${h(review.saved)}，独立复核保存的解得到 <b>${h(review.recheck)}</b>。
    同版代码限时重跑得到 <b>${h(review.rerun)}</b>。</p>
    <p class="note">${review.rerun!==review.saved?'重跑结果与原记录不同。':''}保存解复核仅检验该解，限时重跑无法保证得到同样的结果。${record.showcase?'公开回放未包含完整复算所需的原始材料。':'完整实验的复算状态请查看离线复算。'}</p></section>`
}

function datasetComparison(record,winner) {
  const test=record.testReport??record.generalization
  const comparable=!record.supplement&&record.frozen===winner.id&&test &&
    !['failed','invalid','sealed','not_provided'].includes(test.reason)
  const dev=[score({evaluation:record.baseline}),score(winner)]
  const held=comparable?[value(test.baseline),value(test.candidate)]:[null,null]
  const totalDistance=record.study?.objective==='totalDistance'
  const alreadyRate=isNativeStudy(record.study)&&!totalDistance
  const rate=pair=>alreadyRate?(pair.every(Number.isFinite)?pair[1]-pair[0]:null):
    improvement(...pair,config(record).direction)
  return {test,comparable,dev,held,totalDistance,alreadyRate,rate}
}

export function runHighlights(record,rows) {
  const validCount=rows.slice(1).filter(valid).length
  const total=(Date.parse(record.completedAt)-Date.parse(record.createdAt))/1000
  const finished=Number.isFinite(total)&&total>=0
  const seconds=finished?total:record.elapsed
  const time=Number.isFinite(seconds)&&seconds>=0?seconds<60?+seconds.toFixed(1)+' 秒':
    Math.floor(seconds/60)+' 分 '+Math.floor(seconds%60)+' 秒':null
  return `<span><b>${validCount}</b><small>有效迭代</small></span>
    ${time?`<span><b>${time}</b><small>${finished?'总历时':'搜索耗时'}</small></span>`:''}`
}

export function datasetHighlights(record,winner) {
  const baseline=packingLayout(record,record.baseline)
  if (baseline) {
    const e=winner.evaluation, layout=packingLayout(record,e)
    if (!layout) return ''
    const gap=packingGap(record,e), gain=improvement(baseline.radiusSum,layout.radiusSum,'max')
    return `<span><b>${layout.radiusSum.toFixed(6)}</b><small>半径总和</small></span>
      ${gain==null?'':`<span><b class="${gain>0?'gain':gain<0?'loss':''}">${sign(gain)}%</b><small>相对基线</small></span>`}
      ${gap==null?'':`<span><b>${gapText(gap,4)}</b><small>距 BKS</small></span>`}`
  }
  const {test,dev,held,alreadyRate,rate}=datasetComparison(record,winner)
  const caseCount=e=>e?.artifacts?.instances?.length || e?.scores?.length
  const highlight=(label,data,count)=>{
    const gain=rate(data)
    if (gain==null) return ''
    return `<span><b class="${gain>0?'gain':gain<0?'loss':''}">${sign(gain)}${alreadyRate?' 个百分点':'%'}</b>
      <small>${label}${alreadyRate?'改善量':'改善率'}${count>0?' · '+count+' 例':''}</small></span>`
  }
  return highlight('开发集',dev,caseCount(record.baseline)??record.count)+
    highlight('独立测试集',held,caseCount(test?.baseline)??test?.count??record.testCount)
}

export function datasetResults(record,winner,label,status,compact=false) {
  if (packingLayout(record,record.baseline) && !config(record).test) {
    const e=winner.evaluation, bks=reference(record.baseline)
    const layout=packingLayout(record,e)
    const gap=packingGap(record,e)
    const threshold=gap==null?null:sixPlaceGap(bks)
    const sum=layout?.radiusSum
    const precise=Number.isFinite(sum) && Number(sum.toFixed(9))===sum?sum.toFixed(9):sum
    const attainment=gap==null?(layout?'':'无已验证的布局'):gap<0?'超过 BKS':gap===0?'达到 BKS':
      threshold!=null && gap<=threshold?'与 BKS 按六位小数显示一致，未达标':'未达到 BKS'
    const kept=record.status!=='running' && record.selected && record.selected!==winner.id
    return `<h3>开发最佳 ${h(winner.id)}${attainment?' · '+attainment:''}</h3>
      ${layout?`<p>半径总和 <b>${h(precise)}</b>${gap!=null?`，距已知最佳值 ${bks.toFixed(12)} 的差距为 ${gapText(gap)}。BKS 尚无最优性证明。`:'。'}</p>`:''}
      ${bksSummary(record,e)}
      <p class="note">${kept?'原记录保留 '+h(record.selected)+'，开发最佳未作为正式推荐。':''}结论仅适用于本次固定实例。</p>`
  }
  const {test,comparable,dev,held,totalDistance,alreadyRate,rate}=datasetComparison(record,winner)
  const name=studyScoreLabel(record.study,'')
  const unit=alreadyRate?'%':''
  const statusNote=alreadyRate?'历史口径 · ':''
  const a=rate(dev),b=rate(held)
  const column=(title,data,final,note,baseline,evaluation)=>{
    const valid=data.every(Number.isFinite), pct=rate(data)
    const auxiliary=totalDistance&&!compact?meanGainPct(evaluation):null
    return `<div class="set-col">
      <h3>${title}</h3>
      ${name?`<p class="note">${statusNote}${name}</p>`:''}
      ${valid?`<div class="set-scores">
        <div><small>基线 P00</small><b>${fmt(data[0])}${unit}</b></div>
        <div><small>${h(final)}</small><b>${fmt(data[1])}${unit}</b></div>
        <div><small>${alreadyRate?'改善量':'改善率'}</small><b class="${pct>0?'gain':pct<0?'loss':''}">${pct==null?'—':sign(pct)+(alreadyRate?' 个百分点':'%')}</b></div>
        </div>${!alreadyRate&&data[0]===0?'<small>基线为零，改善率不适用。</small>':''}`:
        `<p>${h(note)}</p>`}
      ${valid&&totalDistance&&compact?pairedRoutes(baseline,evaluation):''}
      ${Number.isFinite(auxiliary)?`<p class="note">辅助 · 平均逐例距离改善率 ${sign(auxiliary)}%</p>`:''}
    </div>`
  }
  const gap=a!=null&&b!=null?a-b:null
  const noScore=comparable?'缺少有效的同版本复评得分。':status
  const note=sampleNote(record) || (record.count===1&&record.testCount===1?'两组各 1 例，结果仅适用于本次数据。':'')
  return `<div class="set-results">
    ${column('开发集',dev,label+' '+winner.id,'尚无有效开发得分。',record.baseline,winner.evaluation)}
    ${column('独立测试集',held,'冻结版 '+winner.id,noScore,comparable?test.baseline:null,comparable?test.candidate:null)}
  </div>
  ${gap==null?'':`<p class="gap-note"><strong>泛化差距 ${sign(gap)} 个百分点</strong>
    <span>${alreadyRate?'开发集与独立测试集的平均距离改善率之差。':'开发集改善率减去独立测试集改善率。'}</span></p>`}
  ${bksSummary(record,winner.evaluation)}
  ${note?`<p class="note">${h(note)}</p>`:''}`
}

export function statistics(record,rows) {
  const attempts=rows.slice(1)
  const finished=attempts.filter(r=>r.phase==='finished')
  const accepted=finished.filter(valid)
  const updates=accepted.filter(improves)
  const total=(Date.parse(record.completedAt)-Date.parse(record.confirmedAt??record.createdAt))/1000
  const strategy=record.strategy??record.inputs?.strategy
  const winner=updates.find(r=>r.id===record.best)
  const off=record.mode==='offline'
  const count=attempts.length
  const rate=finished.length?(100*accepted.length/finished.length).toFixed(1).replace(/\.0$/,'')+'%':'—'
  const metric=(k,v)=>`<div><dt>${h(k)}</dt><dd>${h(v)}</dd></div>`
  const brief=[
    [off?'受控提案':'请求次数',count],
    ['有效 / 失败',accepted.length+' / '+(finished.length-accepted.length)],
    ['有效率',rate],['刷新最佳',updates.length+' 次'],['搜索耗时',seconds(record.elapsed)],['总历时',seconds(total)]]
  const detail=[
    ['开始时间',stamp(record.confirmedAt??record.createdAt)],['结束时间',stamp(record.completedAt)],
    ['首次改善',updates.length?updates[0].id+' · '+seconds(updates[0].elapsed):'—'],
    ['首次达到最佳',winner?winner.id+' · '+seconds(winner.elapsed):'—'],
    ['岛屿数',strategy?.islands??'—'],['有效轮数上限',strategy?.iterations??'—']]
  return `<section class="run-stats" aria-label="实验统计">
    <dl>${brief.map(p=>metric(...p)).join('')}</dl>
    <details><summary>时间与统计 <span>${h(stamp(record.confirmedAt??record.createdAt))}${record.completedAt?' 至 '+h(stamp(record.completedAt)):''}</span></summary>
    <dl>${detail.map(p=>metric(...p)).join('')}</dl>
    <small>用时从搜索开始计算。有效率按已完成尝试统计。时间为浏览器本地时间。</small></details>
  </section>`
}

function changes(record,parent,row) {
  const a=parent?.evaluation?.metrics??{}, b=row.evaluation?.metrics??{}
  const totalDistance=record.study?.objective==='totalDistance'
  if (packingLayout(record,record.baseline)) {
    const objective=displayObjective(record)
    return '半径总和 '+pair(objective.read(parent),objective.read(row))
  }
  return [studyScoreLabel(record.study)+' '+pair(score(parent),score(row)),...Object.keys(b)
    .filter(k=>!legacyBenchmarkField(record,k))
    .filter(k=>!totalDistance || k!=='distance')
    .filter(k=>[a[k],b[k]].every(Number.isFinite)).slice(0,10)
    .map(k=>unit(record,k)+' '+(a[k]===b[k]?'保持 '+fmt(b[k]):pair(a[k],b[k])))].join('，')
}

// Only ordered customer visits are plotted. No inferred depot, road geometry or solver cost.
function route(points,row,mini=false) {
  const paths=row.evaluation?.artifacts?.routes
  if (!points?.length || !Array.isArray(paths) || !paths.length ||
      !paths.every(p=>Array.isArray(p)&&p.length&&p.every(i=>Number.isInteger(i)&&points[i]))) return ''
  const stops=paths.flat()
  if (stops.length!==points.length || new Set(stops).size!==points.length) return ''
  const xs=points.map(x=>x[0]), ys=points.map(x=>x[1])
  const x0=Math.min(...xs),y0=Math.min(...ys)
  const project=i=>[16+240*(xs[i]-x0)/(Math.max(...xs)-x0||1),88-68*(ys[i]-y0)/(Math.max(...ys)-y0||1)]
  return `<svg viewBox="0 0 272 108" class="visits" role="img" aria-label="${h(row.id)} 客户访问顺序">
    ${paths.map((path,index)=>{
      const color=['#1965cb','#d5782b','#129780','#8159c4'][index%4]
      return `<g fill="${color}"><polyline points="${path.map(project).join(' ')}" fill="none" stroke="${color}" stroke-width="${mini?5:2.4}"/>
        ${path.map((id,j)=>{
          const [x,y]=project(id)
          return `<circle cx="${x}" cy="${y}" r="${mini?8:9}" stroke="white" stroke-width="1.5"/>${mini?'':`<text x="${x}" y="${y+3.5}" text-anchor="middle">${j+1}</text>`}`
        }).join('')}</g>`
    }).join('')}</svg>`
}
function visual(record,parent,row) {
  if (!parent) return ''
  const a=route(record.routePoints,parent),b=route(record.routePoints,row)
  if (!a||!b) return ''
  return `<figure class="routes"><div>${[parent,row].map((n,i)=>`<div><b>${h(n.id)}</b> · ${fmt(score(n))}${i?b:a}</div>`).join('')}</div>
    <figcaption>客户访问顺序 · 颜色区分车辆，数字表示车内顺序，连线仅示意先后。</figcaption></figure>`
}

function directionTitle(row) {
  const text=hypothesis(row)?.split(/[，。、；:：\n]/)[0]?.trim()
  return text ? h(text.length>31?text.slice(0,30)+'…':text) : '探索记录'
}

function observed(record,parent,row) {
  if (!parent || !valid(row)) return ''
  const diff=row.change
  return `<p>${link(parent)} → ${link(row)}　${h(changes(record,parent,row))}。</p>
    ${diff?.after?`<div class="formula"><span>改动摘录</span><code>${h(diff.after)}</code></div>`:''}`
}

function overview(record,rows) {
  const index=new Map(rows.map(r=>[r.id,r]))
  const winner=index.get(record.best)??rows[0], parent=index.get(winner.parent)
  const chain=[], seen=new Set()
  for(let node=winner;node&&!seen.has(node.id);node=index.get(node.parent)) {
    chain.unshift(node)
    seen.add(node.id)
  }
  const first=rows.find(improves)
  const same=rows.filter(r=>r!==winner&&valid(r)&&score(r)===score(winner))
  const failures=rows.filter(r=>r.phase==='finished'&&!valid(r))
  const regressions=rows.filter(r=>{
    const p=index.get(r.parent)
    return p&&valid(p)&&valid(r)&&(score(r)-score(p))*(config(record).direction==='min'?1:-1)>0
  })
  const list=items=>items.slice(0,6).map(link).join('、')+(items.length>6?' 等 '+items.length+' 个版本':'')
  const bestChain=chain.length>9?trail(chain.slice(0,2))+' → … → '+trail(chain.slice(-6)):trail(chain)
  const summary=record.status==='running'?'当前最佳':'最佳分支'
  const guards=config(record).guards??{}
  const guardsOnly=Object.keys(guards).filter(k=>!Object.hasOwn(config(record).searchGuards??{},k))
  const guardNote=guardsOnly.length&&config(record).test?`<p>仅独立复评限制${guardsOnly.map(k=>' '+h(unit(record,k))+(guards[k]==='min'?'不增加':'不减少')).join('、')}。开发阶段按当时的搜索规则计分。${guardsOnly.includes('vehicles')?'车次增加的候选仍可参与搜索和选亲。':''}</p>`:''
  const branches=same.length?same.slice(0,3).map(r=>{
    const prev=index.get(r.parent)
    return prev?trail([prev,r]):link(r)
  }).join('、'):''
  const worst=regressions.sort((a,b)=>Math.abs(score(b)-score(index.get(b.parent)))-Math.abs(score(a)-score(index.get(a.parent))))[0]
  const objective=displayObjective(record)
  const shownScore=row=>objective.metric?h(objective.label)+' '+h(objective.fmt(objective.read(row))):
    studyScoreLabel(record.study)+' '+fmt(score(row))
  const methods=methodOverview(record,chain,objective)
  const secondary=(!methods&&first&&first!==winner)||same.length||worst||failures.length||guardNote
  return `<div class="stories">
    ${methods || (parent?`<section><h3>${summary} · ${directionTitle(winner)}</h3>
      <p class="journey">${bestChain}</p>
      ${hypothesis(winner)?`<p>${intent(winner)}</p>`:''}
      ${observed(record,parent,winner)}
      ${visual(record,rows[0],winner)}
      </section>`:`<section><h3>${record.status==='running'?'等待有效改善':'保留基线'}</h3>
         <p>${link(rows[0])} ${shownScore(rows[0])}，${rows.length>1?'尚无已验证的开发改善。':'没有已完成的候选。'}</p></section>`)}
    ${methods?visual(record,rows[0],winner):''}
    ${methods&&winner.change?.after?`<details><summary>最佳版本改动摘录</summary>${observed(record,parent,winner)}</details>`:''}
    ${secondary?'<details><summary>其他探索与失败</summary>':''}
    ${!methods&&first&&first!==winner?`<section><h3>首次改善 · ${directionTitle(first)}</h3>
      ${observed(record,index.get(first.parent),first)}</section>`:''}
    ${same.length?`<section><h3>同分方案</h3><p>${branches} 同为${shownScore(winner)}，${same.length>3?'另有 '+(same.length-3)+' 个同分版本。':''}保留先达到该结果的 ${link(winner)}。</p></section>`:''}
    ${worst||failures.length||guardNote?`<section><h3>退化与限制</h3>
      ${worst?`<p>相对亲本退化最多的一次</p>${observed(record,index.get(worst.parent),worst)}`:''}
      ${failures.length?`<p>${list(failures)} 未计分。${h(failures[0].evaluation?.searchGuard?failures[0].evaluation.feedback:'可查看各版本失败原因。')}</p>`:''}
      ${record.study?['guard','performance','invalid','execution_error'].map((key,i)=>{
        const group=failures.filter(r=>r.evaluation?.artifacts?.stages?.at(-1)?.status===key)
        if (!group.length) return ''
        return `<p>${['硬约束淘汰','性能筛退','评测无效','执行失败'][i]} · ${list(group)}。首例 ${h(group[0].evaluation.artifacts.stages.at(-1).reason)}</p>`
      }).join(''):''}
      ${guardNote}</section>`:''}
    ${secondary?'</details>':''}
    ${!methods&&rows.length>1?'<small>提案思路来自原始记录。分数和指标均为实测，单项改动的独立作用尚未验证。</small>':''}
  </div>`
}

const sorts={best:'主分最优优先',latest:'最新优先',earliest:'最早优先'}
const filters={all:'全部版本',best:'刷新最佳',valid:'有效候选',failed:'无效或失败',branch:'最佳分支'}
export function programList(record,rows,chosen,sort='best',filter='all') {
  const index=new Map(rows.map(r=>[r.id,r]))
  const path=new Set()
  for(let r=index.get(record.best);r&&!path.has(r.id);r=index.get(r.parent)) path.add(r.id)
  const tests={all:()=>true,best:improves,valid:r=>r.id!=='P00'&&valid(r),
    failed:r=>r.phase==='finished'&&!valid(r),branch:r=>path.has(r.id)}
  const objective=displayObjective(record)
  const sorted=rows.filter(tests[filter]??tests.all)
  if (sort==='latest') sorted.reverse()
  if (sort==='best') sorted.sort((a,b)=>{
    const left=objective.read(a),right=objective.read(b)
    if (left==null||right==null) return Number(right!=null)-Number(left!=null)
    return (objective.direction==='min'?1:-1)*(left-right)
  })
  const points=record.routePoints
  const ordering=objective.metric?{...sorts,best:objective.label+'最优优先'}:sorts
  const controls=(key,label,values,current)=>`<select data-list="${key}" aria-label="${label}">
    ${Object.entries(values).map(([k,v])=>option(k,v,current)).join('')}</select>`
  return `<div class="program-tools"><span>${sorted.length} 个版本</span>
      ${controls('sort','排序',ordering,sort)}${controls('filter','筛选',filters,filter)}</div>
    ${sorted.length?`<div class="program-table"><table><thead><tr><th>版本与时间</th><th>${h(objective.metric?objective.label:studyScoreLabel(record.study))}</th>${points?'<th>访问顺序</th>':''}<th>相对父代</th><th>代码改动</th><th>状态</th></tr></thead>
    <tbody>${sorted.map(r=>{
      const at=stamp(r.at??(r.id==='P00'?record.confirmedAt??record.createdAt:null))
      const fact=versionStory(record,r,index.get(r.parent),objective)
      return `<tr data-row="${h(r.id)}" class="${r.id===chosen.id?'chosen':''}"><td>${link(r)}
        <time>${h(at)}</time></td><td>${h(objective.fmt(fact.after))}</td>
        ${points?`<td>${route(points,r,true)}</td>`:''}
        <td>${r.parent?`<small>${h(r.parent)}</small> ${fact.difference}`:'—'}</td>
        <td>${fact.summary}</td><td><span class="value-chip ${improves(r)?'better':valid(r)?'':'miss'}">${h(fact.status)}</span></td></tr>`
      }).join('')}</tbody></table></div>`:'<p>没有符合条件的版本。</p>'}`
}

const panels={overview:'探索概述',tree:'进化',programs:'程序'}
export function exploration(record,rows,chosen,tree,results='',technicalDetails=null) {
  const tabs=results?{overview:'AI 概述',tree:'进化过程',programs:'程序版本',results:record.status==='running'?'当前结果':'最终结果'}:panels
  const story=technicalDetails?technicalOverview(record,rows):record.study?.algorithmMode==='full'?researchOverview(record,rows):overview(record,rows)
  const memory=researchMemory(record,rows,displayObjective(record))
  return `${circleComparison(record,rows)}${chart(rows,chosen,record,record.status==='running')}<div class="explore">
    <div class="explore-tabs" role="group" aria-label="探索视图">
      ${Object.entries(tabs).map(([key,title])=>`<button type="button" data-explore="${key}">${title}</button>`).join('')}
    </div>
    <div data-panel="overview">${story}${memory?'<details><summary>研究记忆</summary>'+memory+'</details>':''}</div>
    <div data-panel="tree" hidden>${tree}</div>
    <div data-panel="programs" hidden></div>
    ${results?`<div data-panel="results" hidden>${results}</div>`:''}
  </div>`
}

function reportEvidence(record,rows,selected) {
  const winner=rows.find(row=>row.id===record.best)??rows[0]
  const supplemental=record.supplement
  const research=researchJournal(rows)
  const benchmark=bksComparison(record,winner.evaluation)
  return {
    run:record.id,
    status:record.status,
    reason:record.reason??null,
    ...(research.length?{research}:{}),
    ...(benchmark?{localBks:{value:benchmark.value,source:benchmark.source}}:{}),
    direction:config(record).direction,
    development:{
      baseline:{version:'P00',evaluation:record.baseline},
      best:{version:winner.id,evaluation:winner.evaluation??null}
    },
    holdout:record.testReport??record.generalization??null,
    frozen:record.frozen??null,
    selected:selected||null,
    recordedSelection:record.selected??null,
    solutionReview:record.solutionReview??null,
    supplemental:supplemental?{version:supplemental.candidate,assessment:supplemental.assessment}:null
  }
}

// Preserve the current view across version fetches and live updates. Never mutate the journal.
let view
export function setExplorationTab(tab,runId) {
  if (view?.id!==runId) view={id:runId,sort:'best',filter:'all'}
  view.tab=tab
  if (tab==='programs') view.filter='all'
}
export function mountExploration(article,record,rows,chosen) {
  mountCurve(article,rows,chosen,record)
  const group=article.querySelector('.explore')
  if (!group) return
  if (view?.id!==record.id || (view.status==='running' && record.status!=='running' && view.tab==='tree')) {
    setExplorationTab(record.status==='running'?'tree':'overview',record.id)
  }
  view.status=record.status
  const showTree=mountTree(group,record.id,chosen.id)
  const list=group.querySelector('[data-panel="programs"]')
  const drawList=()=>{list.innerHTML=programList(record,rows,chosen,view.sort,view.filter)}
  const show=()=>{
    for(const b of group.querySelectorAll('[data-explore]')) b.setAttribute('aria-pressed',String(b.dataset.explore===view.tab))
    for(const el of group.querySelectorAll('[data-panel]')) el.hidden=el.dataset.panel!==view.tab
    const treeActive=view.tab==='tree'
    article.querySelector('#curve')?.toggleAttribute('open',treeActive)
    if(view.tab==='programs') drawList()
    if(treeActive) { showTree(); revealSelection() }
  }
  group.addEventListener('click',e=>{
    const download=e.target.closest('[data-report-download]')
    if (download) {
      const data=reportEvidence(record,rows,download.dataset.reportDownload)
      const masked=JSON.stringify(data,(key,value)=>legacyBenchmarkField(record,key)?undefined:value,2)
      const url=URL.createObjectURL(new Blob([masked],{type:'application/json'}))
      const link=document.createElement('a')
      link.href=url
      link.download=record.id+'-results.json'
      link.click()
      setTimeout(()=>URL.revokeObjectURL(url),1000)
      return
    }
    const target=e.target.closest('[data-explore]')
    if(target) {
      view.tab=target.dataset.explore
      show()
    }
    const tr=e.target.closest('[data-row]')
    if(tr&&!e.target.closest('button,a,select')) tr.querySelector('.cite').click()
  })
  list.addEventListener('change',e=>{
    const key=e.target.dataset.list
    if(key!=='sort'&&key!=='filter') return
    view[key]=e.target.value
    drawList()
    list.querySelector('[data-list="'+key+'"]').focus({preventScroll:true})
  })
  show()
}

export function revealDetail(el) {
  if (!el.closest('.stories,.program-table,.ledger,.elites,.research-detail')) return
  const heading=document.querySelector('.detail-head')
  if (heading) {
    heading.tabIndex=-1
    heading.focus({preventScroll:true})
    heading.scrollIntoView({block:'start'})
  }
}

// Important events are computed only from recorded parent/child comparisons.
export function observations(record,rows) {
  const first=rows.find(improves)
  const byId=new Map(rows.map(r=>[r.id,r]))
  const best=byId.get(record.best)
  const lower=config(record).direction==='min'
  const delta=r=>{
    const p=byId.get(r.parent)
    return valid(r)&&p&&valid(p)?(score(r)-score(p))*(lower?1:-1):0
  }
  const worst=rows.filter(r=>delta(r)>0).sort((a,b)=>delta(b)-delta(a))[0]
  const tie=best&&rows.find(r=>r!==best&&valid(r)&&score(r)===score(best))
  const event=(label,row)=>{
    const p=byId.get(row?.parent)
    return p?`<p>${link(row)} ${label} · ${h(changes(record,p,row))}</p>`:''
  }
  return `<section class="observer">
    <b>AI 实验设计师 · ${record.status==='running'?'运行观察':'实验回顾'}</b>
    ${event('首次改善',first)}
    ${event('退化最多',worst)}
    ${best!==first?event('开发最佳',best):''}
    ${tie?`<p>${link(tie)} 同分，保留 ${link(best)}。</p>`:''}
    ${!first&&!worst?'<p>尚无有效改善。</p>':''}
  </section>`
}

export function baselineAside(plan) {
  const failed=plan.selftest?.status==='failed'||plan.selftest?.status==='error'
  return `<div class="ledger copilot-plan">
    <p>${failed?'修正评测器并重新自测后，可继续核对启动条件。':
      '确认基线和启动条件后，即可核对预算与授权。'}</p>
    <button type="button" class="secondary" data-act="edit">调整实验定义</button>
  </div>`
}
