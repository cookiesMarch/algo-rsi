import {h} from './ui.js'

const bundled={
  vrptw:'32a8ed3cee64408787c85da44c5f2b09',
  gh400:'63f752bca03c453db3e0aac6a1aa9a8a',
  oldVrp:'9b3ff75ca0696cec62c8272047fe077c'
}

export const runLink=id=>'/projects?run='+encodeURIComponent(id)

export function replayFor(index,source) {
  const records=index.records??[]
  const entry=records.find(r=>r.bundled===true && r.id===bundled[source.id] && r.mode==='codex')
  if (entry) return {url:runLink(entry.id),label:'查看真实回放',entry}
  const offline=records.find(r=>r.bundled===true && r.mode==='offline' && r.title===source.title)
  return offline ? {url:runLink(offline.id),label:'查看离线回放',entry:offline} : null
}

export function projectRecord(run) {
  const isBundled=run.bundled===true
  const nums=run.scores
  if (isBundled && run.id===bundled.vrptw && run.mode==='codex') return {
    title:'VRPTW 配送路线', source:'真实 Codex'+(Number.isInteger(run.attempts)?' · '+run.attempts+' 轮':''),
    result:nums?.length===4&&nums.every(Number.isFinite)?'开发集 '+nums[0]+' → '+nums[1]+' · 独立测试集 '+nums[2]+' → '+nums[3]:'', feature:true
  }
  if (isBundled && run.id===bundled.gh400 && run.mode==='codex') return {
    title:'PyVRP · GH400 R1_4_1', source:'限时求解 · 真实 Codex'
  }
  const source=run.mode==='offline'?'离线回放':run.mode==='codex'?'Codex':run.mode==='qoder'?'Qoder':'本地项目'
  if (run.featuredRank) return {title:run.title,source:source+(run.showcase?' · 公开回放':' · 本机记录'),feature:true}
  return {title:run.title,source,archive:isBundled && run.id===bundled.oldVrp}
}

export function archive(rows) {
  return rows ? '<details class="gallery-archive"><summary>旧版示例与回放</summary>'+rows+'</details>' : ''
}

export function projectExamples(index) {
  const order=['circle','vrptw','forecast','inventory','gh400']
  return index.sources.filter(s=>s.demo).sort((a,b)=>
    (order.includes(a.id)?order.indexOf(a.id):order.length)-
    (order.includes(b.id)?order.indexOf(b.id):order.length)
  ).map(s=>{
    const replay=replayFor(index,s)
    const info=replay && projectRecord(replay.entry)
    const timing=s.id==='gh400'
    const note=info?.feature?info.source+(info.result?' · '+info.result:''):
      timing?'限时求解 · 5 秒 PyVRP':replay?'受控提案 · 离线回放':s.description
    return `<section class="example-row${info?.feature?' gallery-feature':''}">
      <span><b>${h(s.title)}</b><small>${h(note)}</small></span>
      <div class="gallery-actions">
        ${replay?`<a class="${info?.feature?'primary':'secondary'}" href="${h(replay.url)}">${h(replay.label)}</a>`:''}
        <a class="secondary" href="/projects?source=${encodeURIComponent(s.id)}">打开项目</a>
      </div>
    </section>`
  }).join('')
}

export function sampleNote(record) {
  return record.id===bundled.vrptw ? "两组各 1 例，仅代表本次样本。" : ""
}
