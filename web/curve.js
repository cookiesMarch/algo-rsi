import {h} from './ui.js'
import {nodeState,score} from './lineage.js'
import {isNativeStudy,studyScoreLabel} from './gh-results.js'

// One experiment is visible at a time. Store absolute endpoints, not fractions
// of an ever-growing timeline. A null range follows the full live experiment.
let viewport
const format=new Intl.NumberFormat('zh-CN',{maximumSignificantDigits:7})
const time=t=>[Math.floor(t/60),Math.floor(t%60)].map(n=>String(n).padStart(2,'0')).join(':')

function circleData(record,evaluation) {
  const direction=(record.config??record.inputs)?.direction
  if (record.study || !['min','max'].includes(direction) || evaluation?.valid!==true ||
      evaluation.searchGuard || evaluation.artifacts?.feasibility?.passed===false ||
      (evaluation.direction!=null && evaluation.direction!==direction)) return null
  const {radiusSum}=evaluation.metrics??{}
  const circles=evaluation.artifacts?.circles
  if (!Number.isFinite(radiusSum) || radiusSum<=0 || !Array.isArray(circles) || !circles.length ||
      circles.length!==record.baseline?.artifacts?.circles?.length ||
      (direction==='max' && evaluation.score!==radiusSum)) return null
  let sum=0
  for (const circle of circles) {
    if (!Array.isArray(circle) || circle.length!==3) return null
    const [x,y,r]=circle
    if (![x,y,r].every(Number.isFinite) || r<=0 || x<r || y<r || x>1-r || y>1-r) return null
    sum+=r
  }
  return Math.abs(sum-radiusSum)<=Math.max(32,circles.length)*Number.EPSILON*radiusSum?
    {circles,radiusSum,direction}:null
}

// Old judges recorded an exact signed difference independently from radius sum.
function legacyPackingGap(record,evaluation,layout) {
  if (!layout) return null
  const {bks,signedGapPct}=evaluation.metrics
  const gap=layout.direction==='max'?signedGapPct:evaluation.score
  if (![gap,bks].every(Number.isFinite) || bks<=0 || bks!==record.baseline?.metrics?.bks) return null
  const expected=100*(bks-layout.radiusSum)/bks
  return Math.abs(gap-expected)<=8*Number.EPSILON*Math.max(100,Math.abs(gap))?gap:null
}

export const packingGap=(record,evaluation)=>Object.hasOwn(record,'localBks')?null:
  legacyPackingGap(record,evaluation,circleData(record,evaluation))
export const signedPackingGap=record=>packingGap(record,record.baseline)!=null
export const legacyBenchmarkField=(record,key)=>Object.hasOwn(record,'localBks') &&
  (key==='bks'||key==='signedGapPct')

export function packingLayout(record,evaluation) {
  const layout=circleData(record,evaluation)
  if (!layout) return null
  if (legacyPackingGap(record,evaluation,layout)!=null) return layout
  const referenceFields=metrics=>metrics && ['bks','signedGapPct'].some(key=>metrics[key]!=null)
  if (layout.direction!=='max' || (!Object.hasOwn(record,'localBks') &&
    (referenceFields(record.baseline?.metrics)||referenceFields(evaluation.metrics)))) return null
  const {circles}=layout
  for (let i=0;i<circles.length;i++) {
    const [x,y,r]=circles[i]
    for (let j=0;j<i;j++) {
      const [u,v,s]=circles[j]
      if (Math.hypot(x-u,y-v)<(r+s)*(1-4*Number.EPSILON)) return null
    }
  }
  return layout
}

function benchmark(record) {
  const local=record.localBks
  return local && Number.isFinite(local.value) && ['manual','project','evaluator'].includes(local.source)?local:null
}

// Project recorded scores only for display. Winner IDs, selection and replay still
// belong to the original journal, including older runs that minimize a signed gap.
export function displayObjective(record) {
  const packing=!record.displayObjective && packingLayout(record,record.baseline)
  const spec=record.displayObjective??(packing?{metric:'radiusSum',label:'半径总和',
    direction:'max',reference:signedPackingGap(record)?record.baseline.metrics.bks:null,
    referenceLabel:'BKS',digits:6}:null)
  const projected=spec && typeof spec.metric==='string' && spec.metric.length &&
    typeof spec.label==='string' && ['min','max'].includes(spec.direction)
  const metric=projected?spec.metric:null
  const rate=isNativeStudy(record.study) && record.study.objective!=='totalDistance'
  const unit=projected?String(spec.unit??''):rate?'%':''
  const digits=projected&&Number.isInteger(spec.digits)?Math.min(12,Math.max(0,spec.digits)):null
  const read=row=>{
    if (score(row)==null || (packing && !packingLayout(record,row.evaluation))) return null
    const v=metric?row.evaluation.metrics?.[metric]:score(row)
    return Number.isFinite(v)?v:null
  }
  const fmt=v=>!Number.isFinite(v)?'—':
    (digits!=null?v.toFixed(digits):rate?+v.toFixed(3):format.format(v))+unit
  const explicit=Object.hasOwn(record,'localBks')
  return {metric,read,fmt,unit,digits,label:projected?spec.label:studyScoreLabel(record.study,'开发集得分'),
    direction:projected?spec.direction:(record.config??record.inputs)?.direction,
    reference:explicit?benchmark(record)?.value??null:projected&&Number.isFinite(spec.reference)?spec.reference:null,
    referenceLabel:explicit?'BKS':projected?String(spec.referenceLabel??'参考值'):''}
}

export function bksComparison(record,evaluation) {
  const local=benchmark(record)
  if (!local || !Object.hasOwn(record,'localBks') || evaluation?.searchGuard) return null
  const objective=displayObjective(record), result=objective.read({evaluation})
  if (!Number.isFinite(result) || !['min','max'].includes(objective.direction)) return null
  const {value,source}=local
  const difference=objective.direction==='min'?result-value:value-result
  const gap=value===0?null:(difference/Math.abs(value))*100
  const status=result===value?'达到 BKS':(objective.direction==='min'?result<value:result>value)?'超过 BKS':'未达到 BKS'
  return {value,source,result,difference:Number.isFinite(difference)?difference:null,
    gap:Number.isFinite(gap)?gap:null,status,unit:objective.unit}
}

function series(rows,searchElapsed,objective) {
  const last=rows.at(-1)
  // An unfinished proposal can lack a timestamp. It has no timed mark yet.
  const timedRows=rows.length>1 && ['started','incomplete'].includes(last.phase) &&
    !Number.isFinite(last.elapsed)?rows.slice(0,-1):rows
  const elapsed=timedRows.map((r,i)=>i?r.elapsed:0)
  const end=Math.max(elapsed.at(-1),Number.isFinite(searchElapsed)?searchElapsed:0)
  const timed=end>0 && elapsed.every((t,i)=>Number.isFinite(t) && (!i||t>=elapsed[i-1]))
  const {read}=objective
  const scores=new Map()
  let best=read(rows[0])
  const points=(timed?timedRows:rows).map((row,i)=>{
    const value=read(row)
    scores.set(row.id,value)
    if (row.best!=null) best=scores.get(row.best)??null
    else if(row.verdict==='promoted') best=value
    return {row,value,best,t:timed?elapsed[i]:i}
  })
  return {points,timed,objective,end:timed?end:points.at(-1).t}
}

function steps(points,x,y) {
  let last
  const path=[]
  for(const p of points) {
    if(!Number.isFinite(p.best)) {
      if(last!==undefined) path.push('H'+x(p.t))
      last=undefined
      continue
    }
    if(p.best===last) continue
    if(last===undefined) path.push('M'+Math.max(0,x(p.t))+' '+y(p.best))
    else path.push('H'+x(p.t)+'V'+y(p.best))
    last=p.best
  }
  return path.join('')+(last===undefined?'':'H1000')
}

function plot(data,start,end,chosen,mini) {
  const {points,timed}=data
  const visible=points.filter(p=>p.t>=start && p.t<=end)
  // Carry the prior incumbent across the left edge, even in a failed-only range.
  const before=points.findLast(p=>p.t<=start)
  const line=before && before.t<start?[before,...visible]:visible
  const values=[...visible.map(p=>p.value),...line.map(p=>p.best)].filter(Number.isFinite)
  const {fmt,reference,label,metric,unit,digits}=data.objective
  // Do not squash a magnified interval against a distant benchmark.
  const span=Math.max(...values)-Math.min(...values)
  const guide=values.length && reference!=null && (mini || (start===0&&end===data.end) ||
    (reference>=Math.min(...values)-span && reference<=Math.max(...values)+span))
  if(guide) values.push(reference)
  const low=values.length?Math.min(...values):null, high=values.length?Math.max(...values):null
  const narrow=digits!=null && low!==high && high-low<2*10**(-digits)
  const tick=v=>narrow?v.toFixed(Math.min(12,Math.ceil(-Math.log10(high-low))+1))+unit:fmt(v)
  const scale=Math.max(Math.abs(low),Math.abs(high),1)
  const height=mini?42:164
  const x=t=>end===start?0:1000*(t-start)/(end-start)
  const y=v=>low===high?(mini?12:66):(mini?20:113)-(mini?16:99)*(v/scale-low/scale)/(high/scale-low/scale)
  const stamp=t=>timed?time(t):points[Math.round(t)].row.id
  const path=steps(line,x,y)
  // A compact activity histogram keeps the full time window visible while zoomed.
  const activity=()=>{
    if(points.length<2) return ''
    const bins=Array(Math.min(48,points.length-1)).fill(0)
    for(const p of points.slice(1)) bins[Math.min(bins.length-1,Math.floor(p.t/end*bins.length))]++
    const size=1000/bins.length, max=Math.max(...bins)
    return bins.map((n,i)=>`<rect x="${i*size+1}" y="${42-19*n/max}" width="${size-2}" height="${19*n/max}" rx="1.5" fill="#799cd3"/>`).join('')
  }
  const trace=`<svg width="100%" height="${height}" viewBox="0 0 1000 ${height}" preserveAspectRatio="none" aria-hidden="true">
    ${mini?activity():''}${guide?`<line x2="100%" y1="${y(reference)}" y2="${y(reference)}" stroke="#16806b" stroke-dasharray="5 4"/>`:''}<path d="${path}" fill="none" stroke="var(--accent)" stroke-width="${mini?1.6:2.4}" vector-effect="non-scaling-stroke"/></svg>`
  if(mini) return trace
  const ticks=!values.length?[]:low===high?[low]:[high,high/2+low/2,low]
  const count=timed?Math.min(4,Math.floor(end-start)):Math.min(4,end-start)
  const labels=Array.from({length:count+1},(_,i)=>{
    const t=start+(end-start)*i/(count||1)
    return `<text class="time-tick" x="${x(t)/10}%" y="159" text-anchor="middle">${h(stamp(t))}</text>`
  }).join('')
  return `<svg width="100%" height="${height}" aria-hidden="true">${ticks.map(v=>
      `<line y1="${y(v)}" y2="${y(v)}" x2="100%" stroke="#dce0eb"/>
       <text x="-9" y="${y(v)+4}" text-anchor="end">${h(tick(v))}</text>`).join('')}
      ${visible.some(p=>p.value===null)?'<text x="-9" y="137" text-anchor="end">未计分</text>':''}
      <g>${labels}</g></svg>
    <div class="best-line">${trace}</div>
    <svg class="marks" width="100%" height="${height}" role="group" aria-label="实测值与历史最佳">
    ${visible.map(({row,value,t})=>{
      const valid=Number.isFinite(value), status=nodeState(row)
      const detail=valid?(metric?label+' ':'')+tick(value):score(row)!=null?'缺少'+label:status
      const tooltip=[row.id,timed?time(t):'',detail].filter(Boolean).join(' · ')
      const cx=x(t)/10+'%', cy=valid?y(value):133
      const pressed=chosen.id===row.id
      const fill=pressed?'#ab500b':valid?'#6484ad':status==='失败'?'#b4495c':status==='无效'?'#bd873b':'#a8b0c4'
      return `<g data-pick="${h(row.id)}" role="button" tabindex="0" aria-pressed="${pressed}" aria-label="${h(tooltip)}">
        <title>${h(tooltip)}</title>
        <circle cx="${cx}" cy="${cy}" r="${pressed?5.5:valid?3.5:2.5}" fill="${fill}" stroke="white" stroke-width="1"/>
      </g>`
    }).join('')}</svg>`
}

function draw(data,chosen,range) {
  const {end,timed,points}=data
  const [a,b]=range??[0,end]
  const label=t=>timed?time(t):points[t].row.id
  const detail=`${label(a)} – ${label(b)}`
  const left=end?100*a/end:0, right=end?100*(end-b)/end:0
  return `<div class="curve-bar"><span>${timed?'搜索用时':'版本'}　${h(detail)}</span>
    <output aria-live="polite"></output>
    <button type="button" class="link" data-full ${range?'':'disabled'}>查看全程</button></div>
    <div class="curve-body">
      <div class="plot" data-plot="main">${plot(data,a,b,chosen,false)}<i hidden></i></div>
      ${end?`<div class="plot overview-strip" data-plot="overview" tabindex="0" role="group"
        aria-label="全程缩略图，拖动下方时间带放大，按加减键缩放，左右键移动，Esc 恢复全程">
        <span class="strip-label">全程<br>提案数</span>
        ${plot(data,0,end,chosen,true)}
        <svg class="range-band" width="100%" height="42" aria-hidden="true">
          <rect width="${left}%" height="42" fill="#dce2f1aa"/>
          <rect x="${100-right}%" width="${right}%" height="42" fill="#dce2f1aa"/>
          <rect x="${left}%" width="${100-left-right}%" height="42" fill="#655ac714" stroke="#7165d0" stroke-width="2" rx="4"/>
        </svg><i hidden></i>
      </div>`:''}
    </div>`
}

export function chart(rows,chosen,record,open=true) {
  const objective=displayObjective(record)
  if(!rows.some(r=>objective.read(r)!=null)) return ''
  const data=series(rows,record.elapsed,objective)
  const {direction:dir,label,unit,reference,referenceLabel,fmt}=objective
  const guide=reference==null?'':`<span class="curve-guide">${h(referenceLabel)} ${h(fmt(reference))}</span>`
  const key=record.id
  if(!viewport || viewport.key!==key || viewport.timed!==data.timed || viewport.range?.[1]>data.end)
    viewport={key,timed:data.timed,range:null}
  return `<details id="curve"${open?' open':''}><summary>进化曲线 · ${h(label)} · ${dir==='min'?'越低越好':'越高越好'}
      ${guide}<small>点为实测，折线为历史最佳 · 拖动下方时间带放大</small></summary>
    <div id="chart" data-unit="${h(unit)}">${draw(data,chosen,viewport.range)}</div></details>`
}

export function mountCurve(article,rows,chosen,record) {
  const root=article.querySelector('#curve #chart')
  if(!root) return
  const data=series(rows,record.elapsed,displayObjective(record))
  const state=viewport
  const {end,timed}=data
  function zoom(a=0,b=end) {
    if(!timed) { a=Math.floor(a); b=Math.ceil(b) }
    state.range=a<=0 && b>=end?null:[a,b]
    root.innerHTML=draw(data,chosen,state.range)
  }
  root.addEventListener('click',e=>{
    if(e.target.closest('[data-full]')) zoom()
  })
  root.addEventListener('keydown',e=>{
    if(e.key!=='Escape' && !e.target.matches('.overview-strip')) return
    const [a,b]=state.range??[0,end]
    const span=b-a
    const minSpan=timed?Math.min(1,end):1
    let width=span, mid=(a+b)/2
    switch(e.key) {
      case 'Escape':width=end;break
      case '+':case '=':width=Math.max(minSpan,span/2);break
      case '-':width=Math.min(end,span*2);break
      case 'ArrowLeft':mid-=Math.max(minSpan,span/4);break
      case 'ArrowRight':mid+=Math.max(minSpan,span/4);break
      default:return
    }
    e.preventDefault()
    const start=Math.max(0,Math.min(end-width,mid-width/2))
    zoom(start,start+width)
    root.querySelector('.overview-strip')?.focus({preventScroll:true})
  })
  const show=e=>{
    const label=e.target.closest('[data-pick]')?.getAttribute('aria-label')
    if(label) root.querySelector('output').textContent=label
  }
  root.addEventListener('pointerover',show)
  root.addEventListener('focusin',show)
  root.addEventListener('pointerdown',e=>{
    const plot=e.target.closest('[data-plot]')
    if(!plot || !end || e.button!==0 || !e.isPrimary) return
    const {left,width}=plot.getBoundingClientRect()
    const fraction=x=>Math.max(0,Math.min(1,(x-left)/width))
    const [a,b]=plot.dataset.plot==='main' && state.range?state.range:[0,end]
    const start=fraction(e.clientX)
    const band=plot.querySelector('i')
    // Capture on the actual hit target to keep ordinary node clicks intact.
    const target=e.target
    target.setPointerCapture(e.pointerId)
    target.dataset.dragging=''
    const drag=event=>{
      const stop=fraction(event.clientX)
      const l=Math.min(start,stop), r=Math.max(start,stop)
      band.hidden=(r-l)*width<6
      band.style.left=l*100+'%'
      band.style.right=(1-r)*100+'%'
      return [a+(b-a)*l,a+(b-a)*r]
    }
    target.onpointermove=drag
    target.onlostpointercapture=()=>{
      delete target.dataset.dragging
      band.hidden=true
      target.onpointermove=target.onpointerup=null
    }
    target.onpointerup=event=>{
      const [from,to]=drag(event)
      if(!band.hidden) zoom(from,to)
    }
  })
}
