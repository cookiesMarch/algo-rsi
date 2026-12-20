# GH400 单例实验的计时与可行性

2026-12-19。以下结论针对 PyVRP 0.14.0、Python 3.12 与 R1_4_1。只读取公开实例，未使用参考解。10366.7 是本轮事先固定的距离目标。单例结果不能证明跨实例泛化。

## 计时与有效解

[求解入口](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/solve.py#L124-L183)先计算邻域，配置算子、惩罚和初始解，再进入迭代局部搜索。默认初始化还包含对随机解的穷尽局部搜索。[内置计时器](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/stop/MaxRuntime.py)第一次被调用才启动，故只传 MaxRuntime(5) 会漏掉前面的工作。[迭代循环](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/IteratedLocalSearch.py#L208-L290)在每轮开始前检查停止条件，最后一次迭代可能跨过截止时刻。

本实验采用以下判定。

1. 固定依赖和读入方式，读完原始数据后、执行候选逻辑和算法预处理前由固定控制器记录单调时钟起点。默认版和候选都用 seed 42、同一线程限制及相同统计选项。以纳秒整数计时。
2. 由固定控制器构造停止条件和[回调](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/IteratedLocalSearch.py#L22-L107)。on_start 接收初始解，on_best 捕获新最佳。只保留截止前已报告的可行解。不得直接取超时后返回的最终 best。记录最后一次有效改善的时间和实际总耗时。可在同一次默认版 15 秒搜索中分别记录 5 秒和 15 秒截点。
3. 限时搜索的迭代量受负载影响。复核时应检查已存的求解轨迹、时间和逐车路线，独立重算目标与约束。重新求解属于另一笔测量，不能保证相同秒数下逐次重现。无可行解或核验失败时不得参加排名。

## 修改边界

[求解参数](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/solve.py#L29-L63)可指定 ILS、惩罚、邻域、搜索算子和扰动，另可向求解入口提供初始解。本版的[邻域参数](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/search/_search.pyi#L275-L285)包括等待成本权重、邻居数和对称性。[算子列表](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/search/__init__.py#L35-L55)包含多种移动与交换。可以分别开放参数和生成邻域、初始解或选择算子的逻辑。固定执行层负责种子、时钟、回调、输入和计分，候选不应接触裁判或修改计时。

## 独立核验

[公开原始实例](https://raw.githubusercontent.com/PyVRP/Instances/main/VRPTW/GH400/R1_4_1.vrp)的本机 SHA-256 为 `c126593ac2e392a81afb4ef70a8264a7bc7a9ef95e71db0da4354df70329d261`。仓库在第一行，400 名客户，最多 100 辆车，容量 200，服务时间 10，仓库时间窗为 0 至 804。

- [读取与 DIMACS 缩放](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/read.py#L30-L68)采用逐边乘十后截断。用原始整数坐标重算每条边 `isqrt(100 * (dx * dx + dy * dy))`，同时作为行程时间。总距离累加整数后除以 10。目标对应整数上限 103667。
- [时间和需求处理](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/read.py#L198-L273)与[仓库时间窗映射](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/read.py#L478-L513)要求统一单位。时间窗和服务时间乘十。载荷可直接用原始需求对比 200，或用内部需求对比 2000。
- [Route 迭代返回 ScheduledActivity](https://github.com/PyVRP/PyVRP/blob/v0.14.0/pyvrp/_pyvrp.pyi#L362-L400)，包含仓库。保留 Solution 对象引用，提取客户活动。对于本单仓实例，客户活动编号 0 至 399 对应坐标行下标 1 至 400，原文件节点号 2 至 401。核实没有中途回仓或额外活动、每客恰好一次、车辆数和载重满足限制。逐边累加行程，早到等待，服务开始不得超过窗尾，离开客户时再加服务时长，最后回仓不得超过 8040。
- 本机只读核对使用 uv 中的 pyvrp==0.14.0 与上述实例，原始坐标算出的 401 × 401 个整数距离与 PyVRP 的距离矩阵全部相等，400 个客户的需求、服务时长和时间窗全部相符。使用随机初始对象检查了活动编号映射，未用它作基线评价。
