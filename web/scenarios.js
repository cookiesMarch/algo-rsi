import { scheduling } from './scheduling.js'
import { deliveryScenario } from './vrptw.js'

const views = new Map([['scheduling', scheduling], ['vrptw', deliveryScenario]])

// A registered adapter without a custom view still gets all common evidence.
export function scenarioFor(id, title) {
  return views.get(id) ?? {
    title: title ?? id, summary: plan => plan.goal,
    policy: '只允许修改登记的返回表达式。',
    budget: () => '', fault:'约束检查',
    change: step => JSON.stringify(step)
  }
}
