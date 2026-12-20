"""Only this simulator sees future demand and computes realized costs."""


def evaluate(run, data: dict) -> dict:
    policy = run({"history": data["history"], "capacity": data["capacity"]})
    if (
        not isinstance(policy, dict)
        or type(policy.get("reorder")) is not int
        or type(policy.get("target")) is not int
        or not 0 <= policy["reorder"] < policy["target"] <= data["capacity"]
    ):
        return {
            "valid": False,
            "score": None,
            "direction": "min",
            "metrics": {},
            "feedback": "策略须给出整数，满足 0 ≤ reorder < target ≤ capacity。",
        }
    stock = data["initial"]
    incoming = orders = lost = 0
    closing = []
    purchases = []
    for period, demand in enumerate(data["demand"]):
        stock += incoming
        sold = min(demand, stock)
        lost += demand - sold
        stock -= sold
        closing.append(stock)
        incoming = 0
        if stock <= policy["reorder"] and period + 1 < len(data["demand"]):
            incoming = policy["target"] - stock
            orders += 1
        purchases.append(incoming)
    holding = sum(closing) * data["holding_cost"]
    shortage = lost * data["lost_cost"]
    ordering = orders * data["order_cost"]
    return {
        "valid": True,
        "score": holding + shortage + ordering,
        "direction": "min",
        "metrics": {
            "lost": lost,
            "orders": orders,
            "holding": holding,
            "shortage": shortage,
            "ordering": ordering,
        },
        "feedback": f"缺货 {lost} 件，下单 {orders} 次。持有成本 {holding}，缺货成本 {shortage}，下单成本 {ordering}。",
        "artifacts": {"closing": closing, "purchases": purchases},
    }
