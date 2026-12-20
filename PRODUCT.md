# Algo RSI

<!-- impeccable:product-schema 1 -->

## Platform

在[整仓实验](docs/final-demo/projects.md)中选择可信目录、求解与评测入口、多个可修改区域。双文件入口可上传 Python 算法、评测函数和 JSON 或 CSV。用户明确确认后，Codex 生成新代码，OpenEvolve 按[进化策略](docs/final-demo/strategy.md)调度候选。可选独立测试集用于冻结后的稳定性报告。实际支持的 Python 语法见[输入要求](docs/final-demo/python-inputs.md)。

web

## Stack

Python 3.12 由 uv 管理。前端用原生 HTML、CSS 和 JavaScript，在本机浏览器中运行。

## Users

算法工程师用已有求解器和业务目标发起代码实验。他们检查每次变更的求解结果，判断是否采纳代码。演示观众需要能打开候选，自行核对源码、作业顺序或路线、评测和采纳决定。

## Product Purpose

用可复核的运行证据判断一项算法改动是否值得采用。单机排程按加权完工时间选优。带时间窗配送（VRPTW）先确保路线合法，再依次比较车次与距离。两个项目共用同一套试写、评测、选优与回放流程，各自定义可改算法和指标。

## Operating Context

确认实验包后，以同等预算评估代码候选。一次运行的亲本、当时最佳、反馈来源与模型预测分别记录。评测基于实际求解结果。开发赢家冻结后才启封独立留出集。回归与配对复评通过后才可提交评审，无赢家保留强基线。

## Capabilities and Constraints

在登记项目示例中，常驻 Agent 与工作区围绕同一候选联动。五个页签覆盖概览、源码、评测、进化与交付。新实验从已登记的本地 Python 算法读取函数和调用方，并绑定可信评测函数。用户补充问题描述、核对约束、选择输入数据和目标。仅可修改登记函数的返回表达式。排程支持自带 JSON 或 CSV 开发实例，复评仍使用独立合成实例。正式运行可追溯真实模型请求和 Git 试写。历史回放显式标识。预设提案可在本机实际运行，另有真实 Codex 配送记录可只读回放。新模型请求另需预算授权。

新问题可直接使用项目内的评测函数。配送、需求预测和库存补货示例复用同一个整仓执行器，开发阶段与独立测试分开。自动理解陌生仓库、从描述生成裁判、托管任意源码及生产部署均未开放。

## Evidence on Hand

[工作台使用说明](docs/final-demo/workspace.md)与[交付手册](docs/final-demo/demo.md)说明当前能力及验证方式。[历史归档](.scratch/final-demo/archive/README.md)包含旧版配送求解器、预置算子试验结果与复算说明。
