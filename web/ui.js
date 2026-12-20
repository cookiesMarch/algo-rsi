export const tabs = {
  Overview: '概览', Code: '代码', Evaluation: '评测', Evolution: '进化', Delivery: '交付'
}
const paths = {
  Overview: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  Code: 'm7 6-5 6 5 6m10-12 5 6-5 6M14 3l-4 18',
  Evaluation: 'M8 5H5v16h14V5h-3M8 3h8v4H8zM8 14l3 3 5-6',
  Evolution: 'M3 4v16h18M6 15l5-6 4 4 6-8m-4 0h4v4',
  Delivery: 'M12 2 2 7v10l10 5 10-5V7zM2 7l10 5 10-5M12 12v10M7 4.5l10 5',
  agent: 'M12 2 15 9 22 12 15 15 12 22 9 15 2 12 9 9Z',
  panel: 'M3 4h18v16H3zM9 4v16', jump: 'M4 12h16m-6-6 6 6-6 6',
  plus: 'M5 12h14M12 5v14', send: 'M12 20V4m-7 7 7-7 7 7',
  file: 'M5 3h9l5 5v13H5zM14 3v5h5M9 12h6m-6 4h6',
  lock: 'M4 10h16v11H4zM8 10V7a4 4 0 0 1 8 0v3M12 14v3',
  check: 'M4 12l5 5L20 6', close: 'M5 5l14 14M5 19 19 5'
}
export const icon = name => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[name]}"/></svg>`
export const h = text => String(text ?? '').replace(/[&<>"']/g, c => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[c])
export const option = (value, label, current) =>
  `<option value="${h(value)}" ${current === value ? 'selected' : ''}>${h(label)}</option>`
export const jump = (label, tab, pick = '', at = '') =>
  `<button class="link" data-tab="${tab}" data-pick="${h(pick)}" data-at="${at}">${h(label)}${icon('jump')}</button>`
export const details = (label, value) =>
  `<details><summary>${h(label)}</summary><pre>${h(typeof value === 'string' ? value : JSON.stringify(value, null, 2))}</pre></details>`
export const button = (action, label, disabled = false, cls = 'primary') =>
  `<button class="${cls}" data-act="${action}" ${disabled ? 'disabled' : ''}>${h(label)}</button>`
export const hash = id => `<code title="${h(id)}">${h(id?.slice(0, 9))}</code>`

export function format(value) {
  if (!Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', { minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2 })
}

export function delta(current, prior) {
  if (![current, prior].every(Number.isFinite)) return '—'
  const d = current - prior
  if (Math.abs(d) < 1e-7) return '持平'
  return (d > 0 ? '+' : '−') + (Math.abs(d) < .005 ? '<0.005' : format(Math.abs(d)))
}

export function change(metrics, before, after) {
  return metrics.map(m => m.label + ' ' + delta(after?.[m.key], before?.[m.key])).join('，')
}
