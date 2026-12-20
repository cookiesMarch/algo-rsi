"""Isolated streaming entry point for the registered ALNS algorithm modules."""

import ast
import builtins
import importlib
import json
import resource
import sys
from pathlib import Path
from time import monotonic_ns
from types import ModuleType

MODULES = ("algorithm", "operators", "policy")
MAX_SOURCE_BYTES = 96_000
MAX_PUBLISHES = 1024
MAX_FRAME = 24_000
DEFAULT_SEED = 42
STANDARD = {
    "math": "ceil comb copysign cos e exp fabs floor fmod fsum inf isclose isfinite isqrt log log1p pi sin sqrt tau",
    "random": "Random",
    "itertools": "accumulate chain combinations combinations_with_replacement compress count cycle dropwhile filterfalse groupby islice pairwise permutations product repeat starmap takewhile tee zip_longest",
    "collections": "Counter defaultdict deque namedtuple",
    "bisect": "bisect bisect_left bisect_right insort insort_left insort_right",
    "heapq": "heapify heappop heappush heappushpop heapreplace merge nlargest nsmallest",
    "functools": "cache lru_cache partial reduce",
    "statistics": "fmean mean median median_high median_low pstdev pvariance stdev variance",
    "operator": "add and_ eq floordiv ge getitem gt itemgetter le lt mod mul ne neg not_ or_ pow sub truediv xor",
}
BUILTIN_NAMES = """
ArithmeticError AssertionError Exception IndexError KeyError LookupError RuntimeError
StopIteration TypeError ValueError ZeroDivisionError abs all any bool callable classmethod
dict divmod enumerate filter float frozenset int isinstance issubclass iter len list map
max min next object pow property range reversed round set slice sorted staticmethod str
sum super tuple type zip
"""
SPECIALS = {
    "__init__",
    "__len__",
    "__iter__",
    "__next__",
    "__getitem__",
    "__setitem__",
    "__contains__",
    "__bool__",
    "__eq__",
    "__lt__",
    "__hash__",
    "__repr__",
}


def validated_code(source, module):
    if not isinstance(source, str) or not 0 < len(source.encode()) <= MAX_SOURCE_BYTES:
        raise ValueError(f"{module}.py 源码缺失或过大")
    try:
        tree = ast.parse(source, filename=module + ".py")
        nodes = list(ast.walk(tree))
        if (
            sum(
                type(node.value) in (int, float, complex)
                for node in nodes
                if isinstance(node, ast.Constant)
            )
            > 384
        ):
            raise ValueError("算法不能内嵌大量数字常量")
        for node in nodes:
            _check_node(node)
        return compile(tree, module + ".py", "exec", dont_inherit=True)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError(f"{module}.py 语法不受支持") from exc


def _check_node(node):
    allowed = STANDARD.keys() | set(MODULES)
    if isinstance(node, ast.Import):
        if any(alias.name not in allowed for alias in node.names):
            raise ValueError("只允许导入登记的算法模块和标准库")
    elif isinstance(node, ast.ImportFrom):
        if (
            node.level
            or node.module not in allowed
            or any(
                alias.name.startswith("_")
                or alias.name == "*"
                or (
                    node.module in STANDARD
                    and alias.name not in STANDARD[node.module].split()
                )
                for alias in node.names
            )
        ):
            raise ValueError("导入成员超出算法模块权限")
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith("_") or node.attr in {"format", "format_map", "mro"}:
            raise ValueError("算法不可访问内部对象")
    elif isinstance(node, ast.Name):
        if node.id.startswith("__"):
            raise ValueError("算法不可访问内部名称")
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        if node.name.startswith("__") and node.name not in SPECIALS:
            raise ValueError("算法不可覆盖系统方法")
    elif isinstance(node, ast.Constant):
        if isinstance(node.value, (str, bytes)) and len(node.value) > 256:
            raise ValueError("算法不应内嵌实例数据或长文本")
        if type(node.value) is int and node.value.bit_length() > 64:
            raise ValueError("整数常量超过 64 位")


def _algorithm(standard):
    loaded = {}
    safe = {name: getattr(builtins, name) for name in BUILTIN_NAMES.split()}
    safe["type"] = lambda value: type(value)
    safe["__build_class__"] = builtins.__build_class__

    def get_module(name, globals=None, locals=None, fromlist=(), level=0):
        if not level and name in standard:
            return standard[name]
        if level or name not in MODULES:
            raise ImportError("module outside the allowed algorithm")
        if name not in loaded:
            obj = ModuleType(name)
            obj.__dict__["__builtins__"] = safe
            loaded[name] = obj
            source = Path(name + ".py").read_text(encoding="utf-8")
            exec(validated_code(source, name), obj.__dict__)  # noqa: S102
        return loaded[name]

    safe["__import__"] = get_module
    return get_module("algorithm").search


def _libraries():
    libraries = {}
    for name, members in STANDARD.items():
        implementation = importlib.import_module(name)
        facade = ModuleType(name)
        for member in members.split():
            setattr(facade, member, getattr(implementation, member))
        libraries[name] = facade
    return libraries


def _limits():
    for limit, value in (
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NOFILE, 24),
        (resource.RLIMIT_CPU, 6),
    ):
        resource.setrlimit(limit, (value, value))


def _wire_routes(routes):
    if type(routes) not in (list, tuple) or not 1 <= len(routes) <= 1000:
        return False
    count = 0
    for route in routes:
        if type(route) not in (list, tuple) or not 1 <= len(route) <= 1000 - count:
            return False
        if not all(type(client) is int and 1 <= client <= 1000 for client in route):
            return False
        count += len(route)
    return count == 1000


def _wire_profile(profile):
    if type(profile) is not dict or len(profile) > 96:
        return {}
    return {
        key: value
        for key, value in profile.items()
        if type(key) is str
        and len(key) <= 64
        and type(value) in (int, float)
        and 0 <= value <= 2**53 - 1
    }


def valid_seed(seed):
    return type(seed) is int and 0 <= seed < 2**64


def _main():
    _limits()
    if sys.version_info[:2] != (3, 12):
        raise ValueError("unexpected solver environment")
    libraries = _libraries()
    wire = sys.stdout
    sys.stdout = sys.stderr

    def send(kind, payload):
        wire.write(
            json.dumps([kind, payload], allow_nan=False, separators=(",", ":")) + "\n"
        )
        wire.flush()

    if json.loads(sys.stdin.buffer.readline(32)) is not None:
        raise ValueError("unexpected handshake")
    send("result", {"ready": True})
    wire_input = sys.stdin.buffer.readline(128_000)
    if not wire_input:
        return
    parsed, seed, vehicle_cap, start_ns = json.loads(wire_input)
    if not valid_seed(seed):
        raise ValueError("invalid solver seed")

    def elapsed():
        return (monotonic_ns() - start_ns) / 1_000_000_000

    count = 0

    def publish(routes):
        nonlocal count
        if elapsed() >= 5:
            return
        count += 1
        if count <= MAX_PUBLISHES:
            send("route", routes if _wire_routes(routes) else None)
        elif count == MAX_PUBLISHES + 1:
            send("limit", None)

    search = _algorithm(libraries)
    profile = search(parsed, publish, elapsed, seed, vehicle_cap)
    send("done", _wire_profile(profile))


if __name__ == "__main__":
    _main()
