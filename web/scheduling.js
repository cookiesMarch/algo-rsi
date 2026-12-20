import { change, details, format, h, option } from './ui.js'

function sequence(item, label, previous) {
  const jobs = new Map(item.instance.jobs.map(job => [job.id, job]))
  const cells = item.order.map((id, i) => {
    const job = jobs.get(id)
    const hint = '作业 ' + id + ' · 工时 ' + job.duration + ' · 权重 ' + job.weight
    return `<span class="${previous && previous.order[i] !== id ? 'moved' : ''}" title="${h(hint)}">${h(id)}</span>`
  }).join('')
  return `<div class="order"><strong>${h(label)}</strong>
    <div aria-label="${h(item.order.join(' → '))}">${cells}</div>
    <b>${format(item.weightedCompletion)}</b></div>`
}

function compare(metrics, before, after, selected, holdout) {
  const item = after.cases?.find(c => c.id === selected) ?? after.cases?.[0]
  if (!item) return ''
  const old = before?.cases.find(c => c.id === item.id)
  const picker = after.cases.map(c => option(c.id, c.instance.name ? c.id + ' · ' + c.instance.name : c.id, item.id)).join('')
  return `<section id="comparison">
    <div class="line"><h2>作业顺序</h2>
      <select id="${holdout ? 'holdout' : 'instance'}" aria-label="${holdout ? '留出' : '开发'}实例">${picker}</select>
    </div>
    <div class="orders">
      ${old ? sequence(old, before.label) : ''}
      ${sequence(item, after.label, old)}
    </div>
    <div class="note">${old ? h(change(metrics, old, item)) + '　紫色标出位置变化的作业。' : '右侧为本例加权完工时间。'}</div>
    ${details('核对作业参数与种子', {seed:item.seed, solverSeed:item.solverSeed, jobs:item.instance.jobs})}
  </section>`
}

export const scheduling = {
  title: '单机排程',
  sample: {name:'scheduling.csv', format:'csv', text:`name,id,duration,weight,due
A,1,2,1,6
A,2,3,3,7
B,1,3,1,8
B,2,3,3,12
B,3,7,1,20
`},
  format: '1–6 个实例，每例 1–50 项作业，编号从 1 连续递增。CSV 按 name 分组。JSON 数组每项包含 name 和 jobs 数组。',

  summary: ({budget:b}) => (b.totalJobs ? `共 ${b.totalJobs} 个作业` : `每例 ${b.jobs} 个作业`) + ' · 加权完工时间越小越好',
  policy: '按函数值从小到大加工，分值相同时按作业编号排序。',
  budget: ({budget:b}) => (b.totalJobs ? `共 ${b.totalJobs} 个作业。` : `每例 ${b.jobs} 个作业。`) + '每个作业的完工时间乘以权重后求和。',
  fault: '漏排检查',
  change: step => `${step.id} 第 ${step.step} 位，作业 ${step.before.job} → ${step.after.job}。`,
  reasons: {higher_cost:'加权完工时间增加', cost_regression:'留出实例加权完工时间增加'},
  comparison: '作业顺序',
  compare
}
