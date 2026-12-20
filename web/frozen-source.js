import {h} from './ui.js'

export function displaySource(data,path) {
  const spans=data.targets.filter(key=>key.split('#')[0]===path).map(key=>data.spans[key])
  const lines=data.files[path].split(/\r\n?|\n/)
  if (lines.at(-1)==='') lines.pop()
  const code=lines.map((line,i)=>{
    const marked=spans.some(([start,end])=>i>=start && i<end)
    return `<span${marked?' class="is-editable"':''}><span class="line-number" aria-hidden="true">${i+1}</span>${h(line)}</span>`
  }).join('\n')
  return `<p><strong>${h(path)}</strong> · ${spans.length?'高亮为原实验可改范围':'只读上下文'}</p><pre><code>${code}</code></pre>`
}

export function sourceTree(data,path) {
  const files=Object.keys(data.files)
  const paths=files.map(name=>
    `<button type="button" data-frozen-file="${h(name)}" aria-pressed="${name===path}">${h(name)}</button>`).join('')
  return `<h3>P00 原始源码</h3>
    <div class="frozen-browser"><div class="frozen-paths">${paths}</div>
    <div class="frozen-code">${displaySource(data,path)}</div></div>
    <small>仅显示求解源码和已授权的只读接口。其余 ${data.protectedCount} 个文件留在本机。</small>`
}

export function sourceViewer(api) {
  let pending, path
  return async function render(node,id) {
    if (!node) return
    node.textContent='正在读取 P00…'
    try {
      pending??=api('frozen-source?id='+encodeURIComponent(id))
      const data=await pending
      path??=data.targets[0].split('#')[0]
      node.innerHTML=sourceTree(data,path)
      node.onclick=event=>{
        const button=event.target.closest('button[data-frozen-file]')
        if (!button) return
        path=button.dataset.frozenFile
        for (const child of node.querySelectorAll('[data-frozen-file]'))
          child.setAttribute('aria-pressed',String(child===button))
        node.querySelector('.frozen-code').innerHTML=displaySource(data,path)
      }
    } catch(error) {
      pending=null
      node.textContent=error.message
    }
  }
}

export function reuseNotice(meta) {
  const {legacy,review,limit}=meta.reuse??{}
  if (!meta.reused && !meta.localOnly && !legacy && !review) return ''
  return `<div id="reuse-note" role="status">
    ${meta.reused?`<p>基于 P00 的独立草稿。原实验上限为 ${h(limit)} 次，请重新填写调用上限、核对可改范围并确认授权。原始输入和评测器留在本机。</p>`:''}
    ${legacy||meta.localOnly?'<p class="warn">旧版评分包含已知参考值，仅允许本地预检。请检查并移除问题与目标里的参考值提示。</p><a href="/projects?source=circle">切换到新版盲搜示例</a>':
      review?'<p class="warn">请仔细核对发送预览。如需盲搜，请先移除问题和目标中的参考值及来源。</p>':''}
    </div>`
}
