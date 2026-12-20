"""Verify submitted circles using the exact values represented by JSON numbers."""

from fractions import Fraction
from math import nextafter

BKS = Fraction("2.635983084919")
COUNT = 26
CHECKS = ["26 个有限数值三元组，半径均为正", "所有圆均在单位正方形内", "任意两圆不重叠"]


def invalid(message, *, checked=True):
    return {
        "valid": False,
        "score": None,
        "direction": "max",
        "metrics": {},
        "feedback": message,
        "artifacts": {
            "feasibility": {"checked": checked, "passed": False, "checks": [message]},
        },
    }


def evaluate(run, data):
    if type(data) is not dict or type(data.get("n")) is not int or data["n"] != COUNT:
        return invalid("开发实例须指定 n=26。", checked=False)
    circles = run(data)
    if type(circles) is not list or len(circles) != COUNT:
        return invalid("请返回恰好 26 行 [x, y, r]。")

    exact = []
    for i, row in enumerate(circles, 1):
        if type(row) is not list or len(row) != 3:
            return invalid(f"第 {i} 个圆必须为 [x, y, r]。")
        if any(type(value) not in (int, float) for value in row):
            return invalid(f"第 {i} 个圆的坐标和半径必须是数值，不能使用布尔值。")
        x, y, r = row
        # These bounds also exclude infinities and NaN before Fraction conversion.
        if not (0 <= x <= 1 and 0 <= y <= 1 and 0 < r <= 1):
            return invalid(f"第 {i} 个圆的圆心须在单位正方形内，半径须为有限正数。")
        x, y, r = map(Fraction, row)
        if not (r <= x <= 1 - r and r <= y <= 1 - r):
            return invalid(f"第 {i} 个圆超出单位正方形。")
        for j, (other_x, other_y, other_r) in enumerate(exact, 1):
            if (x - other_x) ** 2 + (y - other_y) ** 2 < (r + other_r) ** 2:
                return invalid(f"第 {j} 个圆与第 {i} 个圆重叠。")
        exact.append((x, y, r))

    radius_sum = sum(r for _, _, r in exact)
    signed_gap = float(100 * (BKS - radius_sum) / BKS)
    score = float(radius_sum)
    # Preserve the exact pass/fail boundary when both values round to one float.
    if radius_sum < BKS and score == float(BKS):
        score = nextafter(score, 0.0)
    return {
        "valid": True,
        "score": score,
        "direction": "max",
        "metrics": {
            "radiusSum": score,
            "bks": float(BKS),
            "signedGapPct": signed_gap,
        },
        "feedback": f"26 个圆均可行，半径总和 {score!r}。",
        "artifacts": {
            "circles": circles,
            "feasibility": {"checked": True, "passed": True, "checks": CHECKS},
        },
    }
