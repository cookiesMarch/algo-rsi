"""Small, local Python subset. Uploaded source is parsed and interpreted, never imported."""

import ast
import csv
import io
import json
import math
import operator
import resource
import subprocess
import sys

if __name__ == "__main__":
    # The isolated interpreter skips project imports. The caller owns the cap.
    MAX_SOURCE_BYTES = int(sys.argv[2])
else:
    from algo_rsi.limits import MAX_SOURCE_BYTES

LEGACY_SOURCE_BYTES = 8192
_SUBSET = (
    "Exactly one unannotated def solve(case): returning a JSON value. "
    "No imports, helpers, lambda, while, recursion or attributes except list.append, "
    "list.sort and dict.get. Use assignments, if/for, break/continue, plain arithmetic "
    "(+ - * / // %), comparisons, indexing, slicing, tuples/lists/dicts, list "
    "comprehensions, and builtins abs, min, max, sum, len, range, sorted, enumerate, "
    "zip, int, float, round, bool, list, all, any, isinstance. No keyword arguments. "
    "Use sum([x for x in xs]), not generator expressions. "
)
LEGACY_RULES = _SUBSET + f"Max {LEGACY_SOURCE_BYTES} UTF-8 bytes, keep loops small."
RULES = (
    _SUBSET + f"Max {MAX_SOURCE_BYTES} UTF-8 bytes, keep loops and expressions small."
)
CHECK_MARKER = "\n# Algo RSI check before scoring v1\n"
_SIGNATURES = {
    "checker": "def feasible(case, result):",
    "algorithm": "def solve(case):",
    "evaluator": "def evaluate(case, result):",
}
_BINS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_}
_CMP = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}
_TYPES = {"int": int, "float": float, "bool": bool, "list": list}
_FUNCS = {
    f.__name__: f
    for f in (
        abs,
        min,
        max,
        sum,
        len,
        range,
        sorted,
        enumerate,
        zip,
        round,
        all,
        any,
        isinstance,
    )
}
_FUNCS.update(_TYPES)
_METHODS = {"append": list.append, "sort": list.sort, "get": dict.get}
_NODES = {
    ast.Assign,
    ast.AugAssign,
    ast.For,
    ast.If,
    ast.Break,
    ast.Continue,
    ast.Pass,
    ast.Expr,
    ast.Return,
    ast.Load,
    ast.Store,
    ast.Name,
    ast.Constant,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.List,
    ast.Dict,
    ast.Call,
    ast.Attribute,
    ast.IfExp,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.Compare,
    ast.BinOp,
    ast.UnaryOp,
    ast.ListComp,
    ast.comprehension,
    *_BINS,
    *_UNARY,
    *_CMP,
}


def check_size(text, limit):
    if not isinstance(text, str) or len(text) > limit:
        raise ValueError(f"请上传不超过 {limit} 字节的 UTF-8 文件")
    try:
        if len(text.encode()) > limit:
            raise ValueError(f"请上传不超过 {limit} 字节的 UTF-8 文件")
    except UnicodeError:
        raise ValueError("请使用 UTF-8 编码") from None


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 字段名不能重复")
    return obj


def _integer(text):
    try:
        return int(text)
    except ValueError:
        raise ValueError("整数过长") from None


def _cell(text):
    for convert in (int, float):
        try:
            return convert(text)
        except ValueError:
            pass
    return text


def _csv(text):
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    keys = [key.strip() for key in next(reader, [])]
    if not keys or not all(keys) or len(keys) != len(set(keys)):
        raise ValueError("CSV 首行请填写非空且不重复的字段名")
    cases = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(keys):
            raise ValueError(f"CSV 第 {reader.line_num} 行列数与表头不一致")
        cases.append(dict(zip(keys, map(_cell, row))))
        if len(cases) > 20:
            raise ValueError("数据最多 20 例")
    return cases


def _finite(value):
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _json_size(value, left, depth=0):
    # Count before encoding. Even a tiny graph of repeated references can expand
    # exponentially when converted to a JSON tree.
    if depth > 32 or left < 0:
        raise ValueError("JSON 嵌套过深或内容过长")
    if type(value) in (list, dict):
        if isinstance(value, dict):
            for key in value:
                if type(key) is not str:
                    raise ValueError("JSON 对象的字段名必须是字符串")
                left -= len(key) + 3
            value = value.values()
        for item in value:
            left = _json_size(item, left - 1, depth + 1)
        return left - 2
    if type(value) is str:
        return left - len(value) - 2
    if value is None or type(value) is bool:
        return left - 4
    if type(value) in (float, int) and _finite(value):
        return left - len(str(value))
    raise ValueError("只接受 JSON 值，数字必须有限")


def _check_cases(cases):
    if type(cases) is not list or not 1 <= len(cases) <= 20:
        raise ValueError("请提供包含 1–20 例的 JSON 数组或 CSV 数据")
    try:
        _json_size(cases, 2 << 20)
        json.dumps(cases, ensure_ascii=False).encode()
    except (UnicodeError, OverflowError):
        raise ValueError("请检查数据中的字符或数字范围") from None


def parse_data(format: str, text: str) -> list:
    check_size(text, 65536)
    text = text.removeprefix("\ufeff")
    try:
        if format == "json":
            cases = json.loads(text, object_pairs_hook=_object, parse_int=_integer)
            if isinstance(cases, dict):
                if not cases:
                    raise ValueError("单个 JSON 实例不能为空对象")
                cases = [cases]
        elif format == "csv":
            cases = _csv(text)
        else:
            raise ValueError("仅支持 JSON 和 CSV")
    except (json.JSONDecodeError, csv.Error, RecursionError):
        raise ValueError("数据格式有误，请检查 JSON 或 CSV") from None
    _check_cases(cases)
    return cases


def _body(source, kind, source_limit):
    check_size(source, source_limit)
    if (
        "\r" in source
        or source.endswith("\n\n")
        or any(line.endswith((" ", "\t")) for line in source.split("\n"))
    ):
        raise ValueError("请使用 LF 换行，删除行尾空格、制表符及文件末尾的多余空行")
    if not isinstance(kind, str) or kind not in _SIGNATURES:
        raise ValueError("未知的代码类型")
    try:
        tree = ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise ValueError("Python 语法错误或嵌套过深") from None
    if len(source.encode()) > LEGACY_SOURCE_BYTES:
        pending = [(tree, 0)]
        while pending:
            node, depth = pending.pop()
            if depth > 128:
                raise ValueError("Python 语法嵌套过深")
            pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    signature = _SIGNATURES[kind]
    expected = ast.parse(signature + " pass").body[0]
    if (
        len(tree.body) != 1
        or not isinstance(fn := tree.body[0], ast.FunctionDef)
        or fn.name != expected.name
        or fn.args.posonlyargs
        or fn.args.kwonlyargs
        or fn.args.vararg
        or fn.args.kwarg
        or fn.args.defaults
        or any(arg.annotation for arg in fn.args.args)
        or [arg.arg for arg in fn.args.args] != [arg.arg for arg in expected.args.args]
        or fn.returns
        or fn.decorator_list
        or fn.type_params
    ):
        raise ValueError(f"文件中只允许一个函数 {signature}")
    consumed = set()
    for parent in ast.walk(fn):
        if isinstance(parent, (ast.For, ast.comprehension)):
            consumed.add(parent.iter)
        elif (
            isinstance(parent, ast.Call)
            and isinstance(parent.func, ast.Name)
            and parent.func.id == "list"
            and len(parent.args) == 1
        ):
            consumed.add(parent.args[0])
    for stmt in fn.body:
        for node in ast.walk(stmt):
            if type(node) not in _NODES:
                raise ValueError(
                    f"第 {getattr(node, 'lineno', stmt.lineno)} 行超出支持的 Python 子集"
                )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("enumerate", "zip")
                and node not in consumed
            ):
                raise ValueError("enumerate 和 zip 仅可直接用于 for、列表推导或 list()")
            if isinstance(node, ast.Attribute) and node.attr not in _METHODS:
                raise ValueError("仅支持列表 append、sort 和字典 get 方法")
            if isinstance(node, ast.Call) and not (
                isinstance(node.func, ast.Attribute)
                or (isinstance(node.func, ast.Name) and node.func.id in _FUNCS)
            ):
                raise ValueError(f"第 {node.lineno} 行只允许调用指定的内置函数")
            if (
                isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Store)
                and node.id in _FUNCS
            ):
                raise ValueError("变量名不能覆盖内置函数")
            if isinstance(node, ast.Dict) and None in node.keys:
                raise ValueError("不支持字典解包")
            if isinstance(node, ast.comprehension) and node.is_async:
                raise ValueError("不支持异步推导式")
            if isinstance(node, ast.Constant) and type(node.value) not in (
                type(None),
                int,
                float,
                bool,
                str,
            ):
                raise ValueError("仅支持 JSON 类型的常量")
    # ast.parse accepts context errors such as break outside a loop. Check the
    # actual Python compiler too, but never execute its code object.
    try:
        compile(tree, "<upload>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        raise ValueError("Python 语法错误或嵌套过深，请检查循环控制语句") from None
    return fn.body


def validate_source(source: str, kind: str, *, source_limit=MAX_SOURCE_BYTES) -> None:
    if kind == "evaluator" and CHECK_MARKER in source:
        check_size(source, source_limit)
        original, checker = source.split(CHECK_MARKER, 1)
        _body(checker, "checker", source_limit)
        source = original
    _body(source, kind, source_limit)


def _run(source, kind, cases, results=None, observe=()):
    label = "算法" if kind == "algorithm" else "评测函数"
    payload = json.dumps([source, cases, results, observe], ensure_ascii=False).encode()
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", __file__, kind, str(MAX_SOURCE_BYTES)],
            check=False,
            env={},
            cwd="/",
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(f"{label}进程超时或启动失败") from None
    if proc.returncode == 2:
        raise ValueError(f"{label}超过运算、内存或输出限制")
    if proc.returncode == 3 and kind == "checker":
        raise ValueError("可行性检查必须返回布尔值")
    if proc.returncode == 3:
        raise ValueError(
            "评测函数必须返回有限数字或 None"
            if results is not None
            else "算法必须返回 JSON 值"
        )
    if proc.returncode != 0:
        raise ValueError(f"{label}运行失败，请检查字段、类型与预算")
    return json.loads(proc.stdout)


def evaluate(algorithm: str, evaluator: str, cases: list, check_mode=None) -> dict:
    validate_source(algorithm, "algorithm")
    validate_source(evaluator, "evaluator")
    _check_cases(cases)
    # The judge receives a new copy of the original data and only JSON results.
    results = _run(algorithm, "algorithm", cases)
    scorer, marker, checker = evaluator.partition(CHECK_MARKER)
    flags, observe = None, []
    if check_mode is not None:
        from algo_rsi import feasibility

        info = feasibility.describe(
            {"evaluator.py": evaluator}, "evaluator.py:evaluate", True
        )
        observe = list(feasibility.observable(info))
    if marker:
        flags = _run(checker, "checker", cases, results)
    passing = [i for i in range(len(cases)) if not marker or flags[i]]
    scores = [None] * len(cases)
    traces = [[] for _ in cases]
    if passing:
        measured = _run(
            scorer,
            "evaluator",
            [cases[i] for i in passing],
            [results[i] for i in passing],
            observe,
        )
        if observe:
            measured, evidence = measured
            for i, observed in zip(passing, evidence, strict=True):
                traces[i] = observed
        for i, value in zip(passing, measured, strict=True):
            scores[i] = value
    max_integer = 2**53 - 1
    if any(type(n) is int and abs(n) > max_integer for n in scores):
        raise ValueError("单例整数得分绝对值不能超过 9007199254740991")
    valid = None not in scores
    try:
        score = sum(scores) if valid else None
    except OverflowError:
        raise ValueError("总分超出数值范围") from None
    if type(score) is int and abs(score) > max_integer:
        raise ValueError("整数总分绝对值不能超过 9007199254740991")
    if valid and not _finite(score):
        raise ValueError("总分超出数值范围")
    report = {"valid": valid, "score": score, "scores": scores}
    if check_mode is not None:
        proof = feasibility.file_report(info, check_mode, scores, flags, traces)
        report["artifacts"] = {"feasibility": proof}
    elif marker:
        report["artifacts"] = {"feasibility": {"checked": True, "passed": all(flags)}}
    return report


class _Limit(Exception):
    pass


class _Return(Exception):
    pass


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _Interpreter:
    """Walk a closed AST. No Python globals, user callables, or attribute lookup."""

    def __init__(self):
        self.steps = 0
        self.allocated = 0
        self.local = {}
        self.observe = set()
        self.trace = {}

    def charge(self, units=0):
        self.steps += 1
        self.allocated += units
        if self.steps > 600_000 or self.allocated > 500_000 or units > 65536:
            raise _Limit
        if self.steps % 128 == 0:
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if rss * (1 if sys.platform == "darwin" else 1024) > 128 << 20:
                raise _Limit

    def assign(self, target, value):
        if isinstance(target, ast.Name):
            self.local[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            for el, item in zip(target.elts, value, strict=True):
                self.assign(el, item)
        elif isinstance(target, ast.Subscript) and not isinstance(
            target.slice, ast.Slice
        ):
            container = self.expr(target.value)
            index = self.expr(target.slice)
            self.charge(1)
            container[index] = value
        else:
            raise TypeError

    def block(self, body):
        for stmt in body:
            self.charge()
            match stmt:
                case ast.Return(value=v):
                    raise _Return(self.expr(v))
                case ast.Assign(targets=targets, value=v):
                    value = self.expr(v)
                    for target in targets:
                        self.assign(target, value)
                case ast.AugAssign(target=t, op=op, value=v):
                    if isinstance(t, ast.Subscript):
                        if isinstance(t.slice, ast.Slice):
                            raise TypeError
                        obj, key = self.expr(t.value), self.expr(t.slice)
                    else:
                        obj, key = self.local, t.id
                    old, rhs = obj[key], self.expr(v)
                    if isinstance(old, list) and isinstance(op, (ast.Add, ast.Mult)):
                        self.charge(
                            len(rhs)
                            if isinstance(op, ast.Add)
                            else len(old) * max(0, rhs)
                        )
                        if isinstance(op, ast.Add):
                            old += rhs
                        else:
                            old *= rhs
                    else:
                        obj[key] = self.binary(old, op, rhs)
                case ast.Expr(value=v):
                    self.expr(v)
                case ast.If(test=t, body=b, orelse=e):
                    decision = bool(self.expr(t))
                    if stmt.lineno in self.observe:
                        self.trace[stmt.lineno] = decision
                    self.block(b if decision else e)
                case ast.For(target=t, iter=it, body=b, orelse=e):
                    for item in self.expr(it):
                        self.assign(t, item)
                        try:
                            self.block(b)
                        except _Break:
                            break
                        except _Continue:
                            continue
                    else:
                        self.block(e)
                case ast.Break():
                    raise _Break
                case ast.Continue():
                    raise _Continue
                case ast.Pass():
                    pass
                case _:
                    raise TypeError

    def binary(self, a, op, b):
        seq = (list, tuple, str)
        if isinstance(op, ast.Mult):
            if isinstance(b, seq):
                a, b = b, a
            if isinstance(a, seq):
                if not isinstance(b, int):
                    raise TypeError
                self.charge(len(a) * max(0, b))
        if isinstance(a, seq):
            if isinstance(op, ast.Mod):
                raise TypeError
            if isinstance(op, ast.Add):
                self.charge(len(a) + len(b))
        result = _BINS[type(op)](a, b)
        if type(result) is int and result.bit_length() > 1024:
            raise _Limit
        return result

    def call(self, fn, args):
        if isinstance(fn, ast.Attribute):
            obj = self.expr(fn.value)
            values = [self.expr(a) for a in args]
            self.charge(1)
            return _METHODS[fn.attr](obj, *values)
        name = fn.id
        if name == "isinstance":
            obj, typ = args
            return isinstance(self.expr(obj), _TYPES[typ.id])
        values = [self.expr(a) for a in args]
        # A direct list(enumerate(...)) or list(zip(...)) has already
        # charged its allocation when constructing the iterator.
        if (
            name == "list"
            and len(values) == 1
            and isinstance(values[0], (enumerate, zip))
        ):
            return list(values[0])
        if name in ("list", "sorted", "enumerate", "zip") and values:
            n = min(map(len, values)) if name == "zip" else len(values[0])
            self.charge(n * len(values))
        if name == "sum" and len(values) == 2 and type(values[1]) not in (int, float):
            raise TypeError
        value = _FUNCS[name](*values)
        if name == "range":
            self.charge(len(value))
        return value

    def comprehension(self, node, i, output):
        if i == len(node.generators):
            self.charge(1)
            output.append(self.expr(node.elt))
            return
        gen = node.generators[i]
        for item in self.expr(gen.iter):
            self.charge()
            self.assign(gen.target, item)
            if all(self.expr(cond) for cond in gen.ifs):
                self.comprehension(node, i + 1, output)

    def expr(self, node):
        self.charge()
        match node:
            case None:
                return None
            case ast.Constant(value=value):
                return value
            case ast.Name(id=name):
                return self.local[name]
            case ast.Call(func=fn, args=args):
                return self.call(fn, args)
            case ast.BinOp(left=a, op=op, right=b):
                return self.binary(self.expr(a), op, self.expr(b))
            case ast.UnaryOp(op=op, operand=v):
                return _UNARY[type(op)](self.expr(v))
            case ast.IfExp(test=t, body=b, orelse=e):
                return self.expr(b if self.expr(t) else e)
            case ast.BoolOp(op=op, values=values):
                for el in values:
                    value = self.expr(el)
                    if bool(value) == isinstance(op, ast.Or):
                        break
                return value
            case ast.Compare(left=left, ops=ops, comparators=others):
                a = self.expr(left)
                for op, el in zip(ops, others):
                    b = self.expr(el)
                    if not _CMP[type(op)](a, b):
                        return False
                    a = b
                return True
            case ast.Subscript(value=v, slice=index):
                value = self.expr(v)
                if isinstance(index, ast.Slice):
                    self.charge(len(value))
                return value[self.expr(index)]
            case ast.Slice(lower=a, upper=b, step=c):
                return slice(self.expr(a), self.expr(b), self.expr(c))
            case ast.List(elts=els) | ast.Tuple(elts=els):
                self.charge(len(els))
                items = [self.expr(el) for el in els]
                return tuple(items) if isinstance(node, ast.Tuple) else items
            case ast.Dict(keys=keys, values=vals):
                self.charge(len(keys))
                return {self.expr(k): self.expr(v) for k, v in zip(keys, vals)}
            case ast.ListComp():
                outer = self.local
                self.local = outer.copy()
                output = []
                self.comprehension(node, 0, output)
                self.local = outer
                return output
            case _:
                raise TypeError

    def run(self, body, variables):
        self.local = variables
        try:
            self.block(body)
        except _Return as ret:
            return ret.args[0]
        return None


def _worker(kind):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    # macOS does not reliably implement RLIMIT_AS. Both platforms enforce
    # allocation/step budgets above, plus a resident memory check.
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (192 << 20, 192 << 20))
    source, cases, results, observe = json.load(sys.stdin.buffer)
    body = _body(source, kind, MAX_SOURCE_BYTES)
    runtime = _Interpreter()
    runtime.observe = set(observe)
    traces = []
    output = []
    left = 65536
    for i, case in enumerate(cases):
        variables = {"case": case}
        if kind in ("evaluator", "checker"):
            variables["result"] = results[i]
        value = runtime.run(body, variables)
        if observe:
            traces.append(list(runtime.trace.items()))
            runtime.trace.clear()
        if kind == "checker" and type(value) is not bool:
            return 3
        if (
            kind == "evaluator"
            and value is not None
            and type(value) not in (int, float)
        ):
            return 3
        try:
            left = _json_size(value, left)
            if left < 0:
                return 2
        except (ValueError, OverflowError):
            return 3
        output.append(value)
    encoded = json.dumps(
        [output, traces] if observe else output,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    if len(encoded) > 65536:
        return 2
    sys.stdout.buffer.write(encoded)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_worker(sys.argv[1]))
    except (_Limit, MemoryError):
        sys.exit(2)
