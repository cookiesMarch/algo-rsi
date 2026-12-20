"""Host-only provider selection. Never read this file during historical replay."""

import argparse
import os
import re
import shutil
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import routing

PROVIDERS = ("codex", "qoder")
QODER_DEFAULT = {"DeepSeek-Flash": 90, "Qwen4-Max": 10}


def path():
    return Path(
        os.environ.get("ALGO_RSI_CONFIG", Path.home() / ".algo-rsi/config.toml")
    )


def _read():
    target = path()
    try:
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError("模型配置必须是普通文件")
        content = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        content = ""
    except (OSError, UnicodeError) as error:
        raise ValueError("模型配置不可读") from error
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise ValueError("模型配置 TOML 格式错误") from error
    cfg = data.get("llm", {})
    if (
        not isinstance(cfg, dict)
        or cfg.keys() - {"provider", *PROVIDERS}
        or cfg.get("provider", "codex") not in PROVIDERS
    ):
        raise ValueError("请核对 [llm] 的 provider 与供应商配置")
    return content, data


def executable(name):
    command = {"codex": "codex", "qoder": "qodercli"}[name]
    found = shutil.which(command) or shutil.which(
        str(Path.home() / ".local/bin" / command)
    )
    if not found:
        raise ValueError(f"未找到 {command}，请检查工作台的 PATH")
    return found


@dataclass(frozen=True)
class Selection:
    provider: str
    model: str
    weights: dict[str, int]


def client(provider, model, *, codex):
    if provider == "codex":
        return codex(model)
    if provider != "qoder":
        raise ValueError("无效的模型供应商")
    from .qoder import QoderAgent

    return QoderAgent(
        model=model, executable=executable("qoder"), timeout=90, output_limit=768 * 1024
    )


def select(cfg, name):
    options = cfg.get(name, {})
    if not isinstance(options, dict) or options.keys() - {"model", "weights"}:
        raise ValueError(f"请核对 [llm.{name}]，只支持 model 和 weights")
    if name == "qoder":
        from .qoder import list_models

        available = list_models(executable(name))
        if not available:
            raise ValueError("Qoder CLI 未返回可用模型，请检查登录与模型权限")
        default = max(QODER_DEFAULT, key=QODER_DEFAULT.get)
    else:
        default = routing.LEGACY_MODEL
    model = options.get("model", default)
    weights = options.get("weights")
    if name == "codex" and (
        routing.ENV in os.environ or weights is None and "model" not in options
    ):
        weights = routing.parse_weights(os.environ.get(routing.ENV, routing.DEFAULT))
    elif name == "qoder" and not options:
        weights = QODER_DEFAULT.copy()
    elif weights is None:
        if not isinstance(model, str) or not model:
            raise ValueError("模型名无效")
        weights = {model: 1}
    routing.validate(routing.policy(name, 0, weights))
    if "model" not in options and name == "qoder":
        model = max(weights, key=weights.get)
    if not isinstance(model, str) or not model:
        raise ValueError("模型名无效")
    routing.validate(routing.policy(name, 0, {model: 1}))
    if name == "qoder" and not ({model, *weights} <= set(available)):
        raise ValueError("配置的 Qoder 模型不在当前可用目录中")
    return Selection(name, model, weights)


def configured_provider():
    """Check the global choice without invoking a CLI during confirmation."""
    return _read()[1].get("llm", {}).get("provider", "codex")


def current():
    cfg = _read()[1].get("llm", {})
    return select(cfg, cfg.get("provider", "codex"))


def use(name):
    """Change one selector only. Refuse ambiguous TOML and preserve other settings."""
    import fcntl

    if name not in PROVIDERS:
        raise ValueError("仅支持 codex 或 qoder")
    target = path()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (target.parent / ".rsi-model.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        content, data = _read()
        cfg = data.setdefault("llm", {})
        executable(name)
        selected = select(cfg, name)
        lines = content.splitlines(keepends=True)
        header = next(
            (
                i
                for i, line in enumerate(lines)
                if re.fullmatch(r"\s*\[llm\]\s*(?:#.*)?", line.rstrip())
            ),
            None,
        )
        setting = f'provider = "{name}"\n'
        if header is None:
            lines.append(("\n" if content else "") + "[llm]\n" + setting)
        else:
            lines[header] = lines[header].rstrip("\n") + "\n"
            for i in range(header + 1, len(lines)):
                if lines[i].lstrip().startswith("["):
                    break
                if re.match(r"\s*provider\s*=", lines[i]):
                    lines[i] = setting
                    break
            if "provider" not in cfg:
                lines.insert(header + 1, setting)
        cfg["provider"] = name
        updated = "".join(lines)
        if tomllib.loads(updated) != data:
            raise ValueError("配置结构不支持快捷编辑，请使用独立的 [llm] 小节")
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=target.parent, delete=False
        ) as tmp:
            tmp.write(updated)
            tmp.flush()
            os.fsync(tmp.fileno())
        try:
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return selected


def main(argv=None):
    parser = argparse.ArgumentParser(prog="rsi")
    commands = parser.add_subparsers(required=True)
    models = commands.add_parser("model").add_subparsers(dest="action", required=True)
    models.add_parser("status")
    models.add_parser("use").add_argument("provider", choices=PROVIDERS)
    args = parser.parse_args(argv)
    try:
        if args.action == "use":
            selected = use(args.provider)
        else:
            selected = current()
            executable(selected.provider)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"模型设置不可用，未切换。{exc}\n")
    print(f"当前供应商 {selected.provider}，设计师与报告 {selected.model}")
    print(
        "进化提案权重 "
        + "、".join(f"{model} × {weight}" for model, weight in selected.weights.items())
    )
    print(f"配置文件 {path()}。已有预检计划和在途任务保留原设置。")
