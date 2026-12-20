import { change, format, details, h, option } from './ui.js'

const colors = ['#5140ba', '#167a68', '#b55516', '#216dba', '#b73173', '#796119', '#307a85']

function map(item, label) {
  const points = new Map(item.instance.customers.map(c => [c.id, c]))
  const coords = id => [Number(points.get(id).x), 100 - Number(points.get(id).y)]
  const [x, y] = coords(0)
  const grid = Array.from({ length: 11 }, (_, i) => `M${i * 10} 0v100M0 ${i * 10}h100`).join('')
  const routes = item.routes.map((route, index) => {
    const color = colors[index % colors.length]
    const ids = [0, ...route, 0]
    return `<g stroke="${color}" fill="${color}">
      <title>第 ${index + 1} 辆 · ${h(ids.join(' → '))}</title>
      <polyline points="${ids.map(id => coords(id).join(',')).join(' ')}" fill="none"/>
      ${route.map(id => {
        const [cx, cy] = coords(id)
        const c = points.get(id)
        return `<circle cx="${cx}" cy="${cy}" r="1.75" stroke="white" stroke-width=".65">
          <title>客户 ${h(id)} · 需求 ${h(c.demand)} · 时间窗 ${h(c.ready)}–${h(c.due)}</title></circle>`
      }).join('')}
    </g>`
  }).join('')
  return `<figure>
    <figcaption><strong>${h(label)}</strong> ${format(item.vehicles)} 辆 · ${format(item.distance)}</figcaption>
    <svg viewBox="-18 -5 136 113" role="img" aria-label="${h(label)}，${h(item.id)}，${format(item.vehicles)} 条路线">
      <path d="${grid}" fill="none" stroke="#dbe0f1" stroke-width=".32"/>
      <text x="-12" y="2">100</text><text x="-6" y="100">0</text><text x="95" y="106">100</text>
      ${routes}
      <path d="M${x} ${y - 4}l4 4-4 4-4-4Z" stroke="#fff" fill="#22243a"><title>配送仓</title></path>
    </svg>
  </figure>`
}

export function routes(metrics, before, after, selected, holdout = false) {
  const first = after?.cases?.find(item => item.id === selected) ?? after?.cases?.[0]
  if (!first) return ''
  const old = before?.cases.find(item => item.id === first.id)
  const picker = after.cases.map(item => option(item.id, item.id, first.id)).join('')
  const sequence = item => item.routes.map((r, i) => `第 ${i + 1} 辆    ${[0, ...r, 0].join(' → ')}`).join('\n')
  return `<section id="comparison">
    <div class="line"><h2>${old ? '同例路线' : '强基线路线'}</h2>
      <span class="muted"><i class="depot"></i> 配送仓</span>
      <select id="${holdout ? 'holdout' : 'instance'}" aria-label="${holdout ? '留出' : '开发'}实例">${picker}</select>
    </div>
    <div class="maps">
      ${old ? map(old, before.label) : ''}
      ${map(first, after.label)}
    </div>
    <div class="note">${old ? h(change(metrics, old, first)) + '　' : ''}${first.instance.customers.length - 1} 位客户</div>
    ${details('核对访问顺序与种子', `实例 ${first.seed}　求解 ${first.solverSeed}\n\n` +
      (old ? before.label + '\n' + sequence(old) + '\n\n' : '') + after.label + '\n' + sequence(first))}
  </section>`
}

export const deliveryScenario = {
  title: '路线算法进化',
  fixtureLimit: 3,
  comparisonQuestion: /路线|路径|走访/,
  summary: plan => `带时间窗的车辆路径问题 · 每例 ${plan.budget.rounds} 轮求解`,
  policy: '唯一可行插法优先。其余客户按函数值从高到低回插。',
  budget: ({budget: b, travelMetric}) =>
    `每例 ${b.customers} 位客户，${b.rounds} 轮求解，每轮移除 ${b.remove} 位相关客户。${travelMetric}。`,
  fault: '回仓检查',
  change: step => `${step.id} 第 ${step.round} 轮第 ${step.step} 步，回插客户 ${step.before.customer} → ${step.after.customer}。`,
  reasons: {vehicle_regression:'留出实例增车', extra_vehicle:'总车次增加', longer_distance:'总距离增加'},
  comparison: '同例路线',
  compare: routes
}
