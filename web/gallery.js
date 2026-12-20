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

export function featuredProjects(index) {
  const cards=index.records.flatMap(run=>{
    const meta=index.catalog?.['project:'+run.id]
    if (!run.canFeature || run.status!=='completed' || run.id===index.active ||
        meta?.removed || !(meta?.featured??run.featuredRank)) return []
    return [`<div class="featured-project">
      <a href="${h(runLink(run.id))}"><b>${h(meta?.title??run.title)}</b>
        <small>${run.showcase?'公开精简回放 · ':''}查看实验</small></a>
      <a class="secondary" href="/projects?reuse=${encodeURIComponent(run.id)}">基于此项目新建</a>
    </div>`]
  })
  return cards.length?'<h2>示例项目</h2>'+cards.join(''):''
}

export function management(key,title,active=false,featured) {
  return `<button type="button" class="catalog-more" aria-label="管理 ${h(title)}" aria-haspopup="dialog"
    ${featured==null?'':`data-featured="${featured}"`} data-manage="${h(key)}" data-title="${h(title)}" ${active?'data-active':''}>⋯</button>`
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
    const type='实验记录'
    const {featured}=button.dataset
    dialog.className='catalog-dialog'
    dialog.setAttribute('aria-label','管理'+type)
    dialog.innerHTML=`<form><label>重命名${type}<input value="${h(title)}" maxlength="120" required autofocus></label>
      <div>${featured==null?'':`<button type="button" class="feature">${featured==='true'?'取消示例项目':'设为示例项目'}</button>`}
      ${button.hasAttribute('data-active')?'':'<button type="button" class="remove">删除</button>'}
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
    const feature=dialog.querySelector('.feature')
    if (feature) feature.onclick=()=>submit({key,action:featured==='true'?'unfeature':'feature'},feature)
    const remove=dialog.querySelector('.remove')
    if (remove) remove.onclick=()=>{
      if (window.confirm('从列表删除「'+title+'」？原文件和实验数据会保留，可在列表底部恢复。'))
        submit({key,action:'delete'},remove)
    }
    dialog.showModal()
    dialog.querySelector('input').select()
  })
}

export function sampleNote(record) {
  return record.id===bundled.vrptw ? "两组各 1 例，仅代表本次样本。" : ""
}
