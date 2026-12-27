# -*- coding: utf-8 -*-
"""
plugin_api.py — 领域导出器插件接口

插件是 `plugins/` 目录下的独立 `.py` 文件（不要求 plugins 是 Python 包），
模块级约定：

    NAME = "plugin_name"            # 插件名（str，唯一）
    DESCRIPTION = "一句话说明"       # 说明（str）
    def export(data: dict, out_dir: str, **kwargs) -> dict:
        '''把 data.json 内容导出为插件自己的格式。
        返回 {"files": [...], "notes": ...}（notes 可选）。'''

用法:
    python scripts/plugin_api.py list
    python scripts/plugin_api.py run NAME DATA.json OUT_DIR

也可以作为库调用:
    import plugin_api
    plugin_api.list_plugins()
    mod = plugin_api.load_plugin("csv_tables")
    plugin_api.run_plugin("csv_tables", data, out_dir)
"""
import argparse
import importlib.util
import json
import os
import pathlib
import sys

PLUGINS_DIR = pathlib.Path(__file__).resolve().parent.parent / "plugins"


class PluginError(Exception):
    """插件加载或运行失败。"""


def _plugin_files():
    if not PLUGINS_DIR.is_dir():
        return []
    return sorted(
        p
        for p in PLUGINS_DIR.iterdir()
        if p.is_file() and p.suffix == ".py" and not p.name.startswith("_")
    )


def _load_module(path):
    mod_name = "onto_plugin_" + path.stem
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    if spec is None or spec.loader is None:
        raise PluginError("无法为插件创建模块规范: %s" % path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        sys.modules.pop(mod_name, None)
        raise PluginError("插件 %s 加载失败: %s: %s" % (path.name, type(exc).__name__, exc)) from exc
    return module


def _plugin_name(module, path):
    name = getattr(module, "NAME", None)
    if name:
        return str(name).strip()
    return path.stem


def _find_plugin_file(name):
    files = _plugin_files()
    # 先按文件名匹配，再按模块级 NAME 匹配
    for path in files:
        if path.stem == name:
            return path
    for path in files:
        try:
            module = _load_module(path)
        except PluginError:
            continue
        if _plugin_name(module, path) == name:
            return path
    return None


def list_plugins():
    """列出 plugins/ 下的所有插件。

    返回: [{"name", "description", "file", "error"}, ...]
    加载失败的插件也会列出，error 字段给出原因。
    """
    result = []
    for path in _plugin_files():
        try:
            module = _load_module(path)
        except PluginError as exc:
            result.append(
                {
                    "name": path.stem,
                    "description": "",
                    "file": str(path),
                    "error": str(exc),
                }
            )
            continue
        result.append(
            {
                "name": _plugin_name(module, path),
                "description": str(getattr(module, "DESCRIPTION", "") or ""),
                "file": str(path),
                "error": None,
            }
        )
    return result


def load_plugin(name):
    """按插件名（文件名或模块级 NAME）加载并返回模块对象。"""
    path = _find_plugin_file(name)
    if path is None:
        available = ", ".join(p["name"] for p in list_plugins()) or "（无）"
        raise PluginError("未找到插件: %s（可用插件: %s）" % (name, available))
    module = _load_module(path)
    if not callable(getattr(module, "export", None)):
        raise PluginError("插件 %s 未定义可调用的 export(data, out_dir, **kwargs)" % name)
    return module


def run_plugin(name, data, out_dir, **kwargs):
    """运行插件。data 可以是 dict，也可以是 data.json 路径。"""
    module = load_plugin(name)
    if isinstance(data, (str, os.PathLike)):
        try:
            with open(data, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:  # noqa: BLE001
            raise PluginError("读取数据包失败: %s: %s" % (data, exc)) from exc
    if not isinstance(data, dict):
        raise PluginError("data 必须是 dict 或 data.json 路径")
    os.makedirs(out_dir, exist_ok=True)
    try:
        result = module.export(data, str(out_dir), **kwargs)
    except Exception as exc:  # noqa: BLE001
        raise PluginError("插件 %s 运行失败: %s: %s" % (name, type(exc).__name__, exc)) from exc
    if result is None:
        result = {"files": [], "notes": ""}
    if not isinstance(result, dict):
        raise PluginError("插件 %s 的 export 必须返回 dict（如 {\"files\": [...]}）" % name)
    return result


def _cmd_list():
    plugins = list_plugins()
    if not plugins:
        print("（plugins/ 下没有插件）")
        return 0
    for item in plugins:
        if item.get("error"):
            print("- %s [加载失败: %s]" % (item["name"], item["error"]))
        else:
            print("- %s — %s" % (item["name"], item["description"] or "（无说明）"))
    return 0


def _cmd_run(name, data_path, out_dir):
    try:
        result = run_plugin(name, data_path, out_dir)
    except PluginError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 1
    files = result.get("files", [])
    print("插件 %s 导出完成，共 %d 个文件：" % (name, len(files)))
    for item in files:
        print("  %s" % item)
    if result.get("notes"):
        print("说明: %s" % result["notes"])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="领域导出器插件接口（list / run）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="列出 plugins/ 下的插件")
    run_p = sub.add_parser("run", help="运行插件导出数据")
    run_p.add_argument("name", help="插件名")
    run_p.add_argument("data", help="data.json 路径")
    run_p.add_argument("out_dir", help="输出目录")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    if args.command == "list":
        return _cmd_list()
    if args.command == "run":
        return _cmd_run(args.name, args.data, args.out_dir)
    return 1


if __name__ == "__main__":
    sys.exit(main())
