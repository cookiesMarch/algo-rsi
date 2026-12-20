"""Reviewed views of legacy immutable starter manifests. No routing by task name."""

from algo_rsi.experiment.records import digest

_CIRCLE = {
    "description": "在单位正方形内放置 26 个半径可变的圆。",
    "constraints": "坐标与半径须有限，半径严格为正。每个圆完整位于正方形内，两两不重叠，允许相切。",
    "interface": "solve(payload) 接收仅含 n: int 的字典。返回 list[list[number]]，恰好 n 行 [x,y,r]，分别表示圆心坐标与半径。",
    "restrictions": "禁止硬编码解、使用外部布局或参考坐标。",
}
_DELIVERY = {
    "description": "为每个包含 1000 位客户的配送实例安排车辆和访问顺序。",
    "constraints": "每位客户恰好服务一次，遵守载重、服务开始时间窗及回仓时限，允许等待。每例车次不得超过同种子原版。",
    "interface": "距离和旅行时间以十分位整数计算，逐段截断。每例 5 秒含初始化，种子 42。",
    "restrictions": "禁止按实例硬编码、使用参考路线或其他求解器的求解结果。",
}
_TOTAL = _DELIVERY | {"goal": "最小化六个实例的配送总距离。"}
_RELATIVE = _DELIVERY | {"goal": "最大化六例相对原版的平均距离改善率。"}
_SMALL = {
    "description": "为 400 位客户安排配送路线。",
    "constraints": "每位客户恰好访问一次，遵守载重、服务开始时间窗及回仓时限，允许等待。",
    "restrictions": "禁止预置路线、使用参考答案或访问文件。",
}
_CARDS = {
    "try-circle": _CIRCLE
    | {
        "restrictions": _CIRCLE["restrictions"]
        + "算法须自行实现，仅可用 Python 标准库和 NumPy 基础数值运算，禁止现成优化器和外部求解器。"
    },
    "projects/circle": _CIRCLE
    | {"interface": _CIRCLE["interface"] + "可使用只读通用工具 optim.py。"},
    "gh1000-e": _TOTAL
    | {
        "interface": _TOTAL["interface"]
        + "通过 publish(routes) 提交完整路线，运行器保留时限内最优合规解。"
    },
    "gh1000-b": _RELATIVE,
    "gh1000-c": _RELATIVE,
    "gh1000-b-distance": _TOTAL,
    "gh1000-c-distance": _TOTAL,
    "gh400-study": _SMALL
    | {
        "goal": "最小化六例配送总距离。",
        "constraints": _SMALL["constraints"]
        + "每例车次不得超过原版。单例、三例筛查允许总距离比原版高 10% 和 5%，仅通过六例可入选。",
        "interface": "solve(payload) 输入含 coords、demand、windows、service、capacity、vehicles、seed、seconds。仓库为 0，路线只返回 1..400 客户。每段距离 isqrt(100*(dx*dx+dy*dy))，时间和距离均为十分位。每例限墙钟 3 秒、CPU 2 秒，含启动。",
    },
    "projects/gh400": _SMALL
    | {
        "goal": "最小化 5 秒内的可行配送总距离。",
        "interface": "单线程，seed=42，5 秒含初始化和策略计算。solve(features) 接收 clients、capacity、mean_window、service。保留 params 和 operators 的键和类型、缩进及外层返回接口。可用算子 Relocate1/2/3、Swap11/21/22/31/32/33、SwapTails，名称完整且不重复。",
        "restrictions": _SMALL["restrictions"] + "禁止改动计时或使用第三方库。",
    },
    "projects/inventory": {"goal": "最小化多期持有、缺货与固定下单成本之和。"},
    "projects/forecast": {"goal": "最小化两轮预测的加权绝对百分比误差 WAPE。"},
    "projects/vrptw": {
        "description": "安排车辆从原点出发配送并返回仓库。",
        "goal": "最小化出车成本与曼哈顿总路程之和，每车固定成本 50。",
        "constraints": "每个客户恰好访问一次，满足容量、服务开始时间窗和回仓时限，允许等待。",
    },
}


def fingerprint(files, config):
    keys = ("entry", "evaluator", "direction", "development")
    paths = (
        "rsi.json",
        config.get("development"),
        *(str(config.get(k)).partition(":")[0] for k in keys[:2]),
    )
    if not all(isinstance(p, str) and p in files for p in paths):
        return None
    return digest([[config.get(k) for k in keys], [files[p] for p in paths]])


_INDEX = {
    "8bf16d94a83bb97748e2c2c3fccad4e19184d0c40261650d6cf4a4cb2a3e0f65": "try-circle",
    "da965939f52c5744b64ad81b789b24e215ffd268cd3c94815ca83caf9c6c5e66": "try-circle",
    "201fad9f68f39e242176b4c0bbfa0830c3e7394351396f7ce34910daeb88bd3a": "projects/circle",
    "e68885abffaa4b2a8733bab9ea0ccef61a561b48ef275179c71a9f7ec3decfd1": "gh1000-e",
    "e5d68b0319d58330dadbd36577befc9ee4118092034414b49479a1b015970d93": "gh1000-b",
    "009f4f891a156682881cbc8d3bff37fe35b12260fd95d4aca098f9d929de082f": "gh1000-c",
    "5bc117fe9a62eb9bd60cba12481264ca9217730b4401105b2bf4f7e813702099": "gh1000-b-distance",
    "0593e85d1fdd54576f6d71aeb55f6430352e61e579c38b5a06e1ba7946d50036": "gh1000-c-distance",
    "397ca1a5808585061ffa276c8835c121e738f21dec939d54c92e41870585c5ab": "gh400-study",
    "8a9da182086a8690ccdea805c3f88df978ea0ceb78c613333d1de178af8a0158": "projects/gh400",
    "16d3da499ed8783fd949ee7d07635f9fd91f3bf3d3a401d497dfd6142c4860d8": "projects/inventory",
    "803c4090b2ed7aa7bc973e813cb81f1df8e737d27f0e56615372e148fcc29636": "projects/forecast",
    "97f74680ee69444e5a3e47c50d97f7ab9374e1d0504b01f36d417f4f54f1e670": "projects/vrptw",
}


def lookup(files, config):
    import json

    key = _INDEX.get(fingerprint(files, config))
    if not key:
        return {}
    original = json.loads(files["rsi.json"])
    view = _CARDS[key].copy()
    if key == "gh1000-e" and "solverSeconds" in config:
        view["interface"] = view["interface"].replace(
            "每例 5 秒", f"每例 {config['solverSeconds']} 秒"
        )
    if original["goal"] != config.get("goal"):
        view.pop("goal", None)
    if original["description"] != config.get("description"):
        view.pop("description", None)
    return view
