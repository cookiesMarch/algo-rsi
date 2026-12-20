import {h} from './ui.js'

const bundled={
  circle:'874af9a4775b4f4589d805552bf53d9b',
  forecast:'fca3cf64a98b9ab99ad21557280a197b',
  inventory:'334630c7e27fbd6ee9846cddafeac682',
  vrptw:'32a8ed3cee64408787c85da44c5f2b09',
  gh400:'63f752bca03c453db3e0aac6a1aa9a8a',
  oldVrp:'9b3ff75ca0696cec62c8272047fe077c'
}

export const runLink=id=>'/projects?run='+encodeURIComponent(id)

export function replayFor(index,source) {
  const id=bundled[source.id]
  if (!id || source.id==='oldVrp' || index.catalog?.['project:'+id]?.removed) return null
  const entry=index.records?.find(r=>r.id===id && (r.bundled || r.featuredRank) &&
    r.status==='completed' && ['offline','codex','qoder'].includes(r.mode))
  return entry ? {url:runLink(id),label:'查看实验',entry} : null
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
  const source=run.mode==='offline'?'预设提案':run.mode==='codex'?'Codex':run.mode==='qoder'?'Qoder':'本地项目'
  if (run.featuredRank) return {title:run.title,source,feature:true}
  return {title:run.title,source,archive:isBundled && run.id===bundled.oldVrp}
}

export function management(key,title,active=false) {
  return `<button type="button" class="catalog-more" aria-label="管理 ${h(title)}" aria-haspopup="dialog"
    data-manage="${h(key)}" data-title="${h(title)}" ${active?'data-active':''}>⋯</button>`
}

export function trash(items) {
  return items.length?`<details class="catalog-trash"><summary>已删除（${items.length}）</summary>
    ${items.map(({key,title})=>`<div><span>${h(title)}</span>
      <button type="button" class="link" data-restore="${h(key)}">恢复</button>
      <button type="button" class="link" data-purge="${h(key)}" data-title="${h(title)}">彻底删除</button></div>`).join('')}</details>`:''
}

export function bindCatalog(container) {
  container.addEventListener('click',async event=>{
    const button=event.target.closest('[data-manage],[data-restore],[data-purge]')
    if (!button) return
    const {manage:key,title,restore,purge}=button.dataset
    async function submit(body,control) {
      const controls=control.closest('dialog,.catalog-trash > div')?.querySelectorAll('button')??[control]
      for (const el of controls) el.disabled=true
      try {
        const response=await fetch('/api/catalog',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
        const data=await response.json()
        if (!response.ok || !data.ok) throw Error(data.error||'无法保存修改')
        location.reload()
      } catch(error) {
        for (const el of controls) el.disabled=false
        window.alert(error.message)
      }
    }
    if (restore) return submit({key:restore,action:'restore'},button)
    if (purge) {
      if (window.confirm('从本机列表彻底删除「'+title+'」？删除后无法从列表恢复，原文件和实验数据会保留。'))
        return submit({key:purge,action:'purge'},button)
      return
    }
    const dialog=document.createElement('dialog')
    const type=key.startsWith('example:')?'示例项目':'实验记录'
    dialog.className='catalog-dialog'
    dialog.setAttribute('aria-label','管理'+type)
    dialog.innerHTML=`<form><label>重命名${type}<input value="${h(title)}" maxlength="120" required autofocus></label>
      <div>${button.hasAttribute('data-active')?'':'<button type="button" class="remove">删除</button>'}
      <button type="button" class="cancel">取消</button><button type="submit" class="primary">保存</button></div></form>`
    document.body.append(dialog)
    dialog.onclose=()=>dialog.remove()
    dialog.querySelector('.cancel').onclick=()=>dialog.close()
    dialog.querySelector('form').onsubmit=e=>{
      e.preventDefault()
      const value=dialog.querySelector('input').value.trim()
      if (value && value!==title) submit({key,action:'rename',title:value},dialog.querySelector('[type=submit]'))
      else if (value) dialog.close()
    }
    const remove=dialog.querySelector('.remove')
    if (remove) remove.onclick=()=>{
      if (window.confirm('从列表删除「'+title+'」？原文件和实验数据会保留，可在列表底部恢复。'))
        submit({key,action:'delete'},remove)
    }
    dialog.showModal()
    dialog.querySelector('input').select()
  })
}

export function projectExamples(index) {
  const order=['circle','vrptw','forecast','inventory','gh400']
  const removed=[]
  const rows=index.sources.filter(s=>s.demo).sort((a,b)=>
    (order.includes(a.id)?order.indexOf(a.id):order.length)-
    (order.includes(b.id)?order.indexOf(b.id):order.length)
  ).map(s=>{
    const key='example:'+s.id
    const meta=index.catalog?.[key]
    const title=meta?.title??s.title
    if (meta?.removed) {
      if (!meta.purged) removed.push({key,title})
      return ''
    }
    const replay=replayFor(index,s)
    const info=replay && projectRecord(replay.entry)
    const note=info ? '实验 · '+info.source+(s.id==='circle'?' · 仅 NumPy':'')+
      (info.result?' · '+info.result:'') : ''
    return `<section class="example-row">
      <span><b>${h(title)}</b>${note?'<small>'+h(note)+'</small>':''}</span>
      <div class="gallery-actions">
        ${replay?`<a class="secondary" href="${h(replay.url)}">${h(replay.label)}</a>`:''}
        <a class="secondary" href="/projects?source=${encodeURIComponent(s.id)}">打开项目</a>
        ${management(key,title)}
      </div>
    </section>`
  }).join('')
  return rows+trash(removed)
}

export function sampleNote(record) {
  return record.id===bundled.vrptw ? "两组各 1 例，仅代表本次样本。" : ""
}
