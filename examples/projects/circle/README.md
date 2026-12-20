# 圆形装填

在 RSI 工作台导入本目录。开发集包含一个实例，独立测试集留空。原始项目按登记指纹执行，每次求解上限 200 秒，包含导入、初始化和返回结果。无需用满时限。设定搜索总时长时，剩余不足 310 秒就停止新提案，预留提案 90 秒、求解 200 秒、调度和评测 20 秒。

Python 3.12 在 macOS 14 及以上的 Apple Silicon 设备上运行。可使用标准库、只读工具和锁定的 NumPy 2.5.5、SciPy 1.18.1。请先在平台目录执行 `uv sync --frozen`，导入本项目时核对并确认本地离线依赖。限制单线程，禁止网络、子进程及安装依赖。普通导入项目即使使用相同依赖也不自动获得 200 秒时限。

`solver.solve(payload)` 的输入是只含字段 `n` 的字典，`n` 为整数，本例为 `{"n": 26}`。返回 `list[list[number]]`，恰好 `n` 行 `[x, y, r]`。每个数必须有限，半径必须为正，圆必须完整位于单位正方形内，任意两圆不得重叠，允许相切。禁止硬编码解、使用参考坐标或读取外部布局。可以完全重写 `solver.py`、新增函数和替换内部解表示，保留输入输出接口。

主分是所有圆的半径总和，越大越好。提案使用原始主分，已知参考值与带符号差距仅供本地核验。评测器按输入浮点数表示的精确值检查边界与重叠，并计算 `signedGapPct`。该值为负时表示半径总和超过参考值。

只读通用数学工具使用 `from optim import dot, minimize, constrained` 导入。

- `dot(a, b)` 返回向量点积。
- `minimize(fun, x0, steps=80) -> list[float]`。回调 `fun(x)` 返回 `(value, gradient_list)`。
- `constrained(fun, x0, rounds=8, steps=45) -> list[float]`。回调 `fun(x)` 返回 `(value, gradient_list, constraints)`，其中 `constraints` 形如 `[(g, {index: derivative, ...}), ...]`，每项约定 `g <= 0`。结果无可行性保证。
