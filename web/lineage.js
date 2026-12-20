import {h} from './ui.js'

export const score = row => row?.evaluation?.valid && Number.isFinite(row.evaluation.score)
  ? row.evaluation.score : null

export function nodeState(row) {
  if (row.phase==='started') return '进行中'
  if (score(row)!=null) return '有效'
  return row.evaluation?.valid===false || row.verdict==='invalid_candidate' ? '无效' : '失败'
}

// A parent must already exist. Incomplete records become separate roots.
function layout(rows) {
  const indexed=new Map(), roots=[]
  for (const row of rows) {
    const parent=indexed.get(row.parent)
    const node={row,parent,children:[],depth:parent ? parent.depth+1 : 0}
    indexed.set(row.id,node)
    if (parent) parent.children.push(node)
    else roots.push(node)
  }
  let leaves=0, depth=0
  function place(node) {
    const children=node.children
    children.forEach(place)
    node.x=38+node.depth*145
    node.y=children.length ? (children[0].y+children.at(-1).y)/2 : 35+leaves++*66
    depth=Math.max(depth,node.depth)
  }
  roots.forEach(place)
  return {nodes:[...indexed.values()],width:160+145*depth,height:Math.max(70,leaves*66+4)}
}

function edge({parent,row,x,y,active}) {
  if (!parent) return ''
  const link=(from,to)=>{
    const half=(from+to)/2
    return `M${from} ${parent.y} C${half} ${parent.y} ${half} ${y} ${to} ${y}`
  }
  const dash=row.migrant?'stroke-dasharray="5 4"':''
  const color=row.migrant?'#7951bc':active?'#596987':'#b9c4d7'
  return `<path d="${link(parent.x+92,x-16)}" data-small="${link(parent.x,x)}"
    stroke="${color}" stroke-width="${active?2.5:1.6}" ${dash} fill="none"><title>${h(parent.row.id)} → ${h(row.id)}${row.migrant?' · 迁移':''}</title></path>`
}

function glyph(row,tint) {
  switch(nodeState(row)) {
    case '进行中': return '<circle r="9" fill="white" stroke="#6d7290" stroke-width="2" stroke-dasharray="3 3"/>'
    case '无效': return '<path d="M0 -11 11 0 0 11 -11 0Z" fill="#fff2de" stroke="#a65722" stroke-width="2"/>'
    case '失败': return '<path d="M-7 -7 7 7M7 -7 -7 7" stroke="#b03449" stroke-width="3"/>'
    default: return `<circle r="10" fill="${tint}"/>`
  }
}

export function lineage(rows,chosen,direction,objective=null) {
  const read=objective?.read??score
  if (!rows.length) return ''
  const {nodes,width,height}=layout(rows)
  for (let n=nodes.find(n=>n.row.id===chosen.id); n; n=n.parent) n.active=true
  // Rank only observed valid scores, so ties share a color and outliers don't flatten the scale.
  const ranks=new Map([...new Set(rows.map(read).filter(s=>s!=null))]
    .sort((a,b)=>direction==='min'?b-a:a-b).map((value,i)=>[value,i]))
  const palette=['#b05f25','#b48730','#607bad','#167e91','#007465']
  const migration=rows.some(r=>r.migrant)
  const keys=['无效','失败'].filter(v=>rows.some(row=>nodeState(row)===v))
  return `<div class="line lineage-key"><h2>进化树</h2>
    <small>较差 <i></i> 较优</small><small><b>★</b> 历史最佳</small>
    ${migration?'<small>┄ 迁移亲本</small>':''}
    ${keys.map(v=>`<small>${v==='无效'?'◇':'×'} ${v}</small>`).join('')}
    <div class="tree-actions">
      <button type="button" data-tree="out" aria-label="缩小进化树">−</button>
      <button type="button" data-tree="in" aria-label="放大进化树">＋</button>
      <button type="button" data-tree="fit">适应画布</button>
      <button type="button" data-tree="focus">定位选中</button>
    </div></div>
    <div id="lineage"><svg width="100%" height="100%" preserveAspectRatio="none" viewBox="0 0 ${width} ${height}"
      role="group" aria-label="进化树，${h(objective?.label??"得分")}${direction==='min'?'越低越好':'越高越好'}">
    ${nodes.filter(n=>!n.active).map(edge).join('')}${nodes.filter(n=>n.active).map(edge).join('')}
    ${nodes.map(({row,x,y})=>{
      const value=read(row)
      const label=value==null ? score(row)!=null?'缺少指标':nodeState(row) :
        objective?objective.fmt(value):String(value).length>11 ? String(+value.toPrecision(6)) : String(value)
      const best=value!=null && row.id===row.best
      const island=row.island ? ' 岛'+row.island : ''
      const move=row.migrant?' 迁移自岛'+row.fromIsland:''
      const title=row.id+island+move+' '+(objective?objective.label+' '+label:value??label)+(best?' 历史最佳':'')+(row.parent?' 亲本 '+row.parent:'')
      const rank=ranks.get(value)
      const tint=rank==null?'#a8b0c4':palette[ranks.size>1 ? Math.round(rank*4/(ranks.size-1)) : 2]
      return `<g transform="translate(${x} ${y})" data-pick="${h(row.id)}" role="button" tabindex="0"
          aria-pressed="${row.id===chosen.id}" aria-label="${h(title)}">
        <title>${h(title)}</title>
        <rect x="-23" y="-24" width="118" height="48" rx="12"/>
        <circle class="rim" r="15"/>${glyph(row,tint)}
        ${best?'<text x="-17" y="-12" class="best" text-anchor="middle">★</text>':''}
        <text x="21" y="-3">${h(row.id)}${h(island)}</text>
        <text x="21" y="14" class="value">${h(label)}</text>
      </g>`
    }).join('')}</svg></div>`
}

export function revealSelection() {
  const viewport=document.querySelector('.ledger')
  const picked=viewport?.querySelector('[data-pick][aria-pressed=true]')
  if (!picked) return
  const a=viewport.getBoundingClientRect(), b=picked.getBoundingClientRect()
  if (b.left<a.left || b.right>a.right) viewport.scrollLeft+=(b.left+b.right-a.left-a.right)/2
  if (b.top<a.top || b.bottom>a.bottom) viewport.scrollTop+=(b.top+b.bottom-a.top-a.bottom)/2
}

// The camera uses graph coordinates, so live redraws can replace the SVG
// without discarding a user's pan or zoom. Auto-fit keeps following new nodes.
let camera
export function mountTree(group,id,pick) {
  const svg=group.querySelector('#lineage svg')
  if(!svg) return ()=>{}
  if(!camera || camera.id!==id) camera={id,auto:true}
  const state=camera
  const bounds=svg.viewBox.baseVal
  const w=bounds.width,h=bounds.height
  const fit=()=>Math.min(svg.clientWidth/w,svg.clientHeight/h,1.25)
  const clamp=(x,max)=>Math.max(0,Math.min(max,x))
  // Shallow trees with many siblings need more room between generations.
  // Stretch the edges, keeping the glyphs round and the hit targets separate.
  const horizontal=scale=>Math.max(scale,Math.min(svg.clientWidth/w,Math.max(.48,1-scale*1.1)))
  const nodes=[...svg.querySelectorAll('g[data-pick]')].map(node=>[node,node.getAttribute('transform')])
  const links=[...svg.querySelectorAll('path[data-small]')].map(edge=>[edge,edge.getAttribute('d')])
  let previous,previousX
  function draw() {
    const vw=svg.clientWidth, vh=svg.clientHeight
    if(!vw || !vh) return
    if(state.auto) Object.assign(state,{x:w/2,y:h/2,scale:fit()})
    const sx=horizontal(state.scale),sy=state.scale
    const dx=vw/sx,dy=vh/sy
    if(previous!==sy || previousX!==sx) {
      const size=sy<.48?Math.min(1.85*sy,.48):sy
      for(const [node,at] of nodes) node.setAttribute('transform',at+' scale('+size/sx+' '+size/sy+')')
      if((previous<.48)!==(sy<.48)) {
        for(const [edge,normal] of links) edge.setAttribute('d',sy<.48?edge.dataset.small:normal)
      }
      previous=sy
      previousX=sx
    }
    svg.setAttribute('viewBox',[state.x-dx/2,state.y-dy/2,dx,dy].join(' '))
    svg.classList.toggle('compact',state.scale<.48)
  }
  function zoom(factor,px=0,py=0) {
    const scale=Math.min(4,Math.max(fit()/2,state.scale*factor))
    state.x=clamp(state.x+px*(1/horizontal(state.scale)-1/horizontal(scale)),w)
    state.y=clamp(state.y+py*(1/state.scale-1/scale),h)
    Object.assign(state,{scale,auto:false})
    draw()
  }
  function focus(node) {
    if(!node) return
    const {e,f}=node.transform.baseVal.getItem(0).matrix
    Object.assign(state,{auto:false,x:e+30,y:f,scale:Math.max(state.scale,1)})
    draw()
  }
  group.querySelector('.tree-actions').onclick=e=>{
    const action=e.target.dataset.tree
    if(action==='fit') { state.auto=true;draw() }
    if(action==='focus') focus(svg.querySelector('[aria-pressed=true]'))
    if(action==='out'||action==='in') zoom(action==='in'?1.5:1/1.5)
  }
  svg.addEventListener('wheel',e=>{
    if(!e.deltaY) return
    e.preventDefault()
    const box=svg.getBoundingClientRect()
    zoom(Math.exp(Math.max(-.6,Math.min(.6,-e.deltaY*.003))),
      e.clientX-box.left-box.width/2,e.clientY-box.top-box.height/2)
  },{passive:false})
  let moved=false
  svg.addEventListener('pointerdown',e=>{
    if(!e.isPrimary || e.button!==0) return
    moved=false
    const {x,y,scale}=state
    const hit=e.target
    hit.setPointerCapture(e.pointerId)
    hit.dataset.dragging=''
    hit.onpointermove=next=>{
      const dx=next.clientX-e.clientX,dy=next.clientY-e.clientY
      if(!moved && Math.hypot(dx,dy)<4) return
      moved=true
      Object.assign(state,{auto:false,x:clamp(x-dx/horizontal(scale),w),y:clamp(y-dy/scale,h)})
      draw()
    }
    hit.onlostpointercapture=()=>{
      delete hit.dataset.dragging
      hit.onpointermove=null
    }
  })
  svg.addEventListener('click',e=>{
    if(moved && e.detail) e.stopPropagation()
    moved=false
  },true)
  svg.addEventListener('focusin',e=>{
    if(e.target.matches('g[data-pick]:focus-visible')) focus(e.target)
  })
  return ()=>{
    draw()
    if(!state.auto && state.pick!==pick) {
      const node=svg.querySelector('[aria-pressed=true]')
      if(node) {
        const box=svg.getBoundingClientRect(), n=node.getBoundingClientRect()
        if(n.right<box.left || n.left>box.right || n.top>box.bottom || n.bottom<box.top) focus(node)
      }
    }
    state.pick=pick
  }
}
