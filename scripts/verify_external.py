# -*- coding: utf-8 -*-
"""
verify_external.py — 第三方 DL 推理机复验（HermiT / Pellet，via owlready2）

用法:
    python scripts/verify_external.py TTL_PATH [--out JSON_PATH]
        [--summary RUN_SUMMARY.json] [--reasoner auto|hermit|pellet]

背景:
    内置引擎的轻量推理器不是 HermiT/Pellet。本脚本把导出的 ontology.ttl
    交给第三方 DL 推理机复验一致性与不可满足类，并把结果写成 JSON。

实现要点:
    - owlready2 只能直接解析 NTriples / RDF-XML / OWL-XML，不能直接读 Turtle；
      因此先用 rdflib 把 Turtle 转成 NTriples 临时文件，再交给 owlready2 加载。
    - HermiT/Pellet 需要 Java。若 PATH 上没有 java，会尝试 JAVA_HOME 与常见安装路径。
    - 推理在守护线程中执行并带超时保护；推理机缺失/Java 不可用时不抛堆栈，
      而是输出 status="unavailable" 并返回退出码 2。

退出码:
    0 — status=ok 且本体一致
    1 — status=ok 但本体不一致（或存在不可满足类）
    2 — 无法完成推理（owlready2/rdflib 缺失、Java 不可用、解析失败、超时等）
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings

REASONER_CHOICES = ("auto", "hermit", "pellet")
DEFAULT_TIMEOUT = 120.0


def _safe_console():
    """Windows GBK 控制台可能无法编码特殊符号：无法编码的字符降级不报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Java 探测
# ---------------------------------------------------------------------------
def find_java():
    """返回可执行的 java 路径（已验证 `java -version` 可运行），找不到返回 None。"""
    candidates = []

    env_exe = os.environ.get("JAVA_EXE")
    if env_exe:
        candidates.append(env_exe)

    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        exe = "java.exe" if os.name == "nt" else "java"
        candidates.append(os.path.join(java_home, "bin", exe))

    which = shutil.which("java")
    if which:
        candidates.append(which)

    if os.name == "nt":
        patterns = [
            "C:/Program Files/Microsoft/jdk*/bin/java.exe",
            "C:/Program Files/Java/jdk*/bin/java.exe",
            "C:/Program Files/Eclipse Adoptium/jdk*/bin/java.exe",
            "C:/Program Files/AdoptOpenJDK/jdk*/bin/java.exe",
        ]
        for pat in patterns:
            candidates.extend(sorted(glob.glob(pat), reverse=True))

    seen = set()
    for cand in candidates:
        if not cand:
            continue
        key = os.path.normcase(os.path.abspath(cand)) if os.path.isabs(cand) else os.path.normcase(cand)
        if key in seen:
            continue
        seen.add(key)
        exe = cand if (os.path.isfile(cand) or shutil.which(cand)) else None
        if not exe:
            continue
        try:
            proc = subprocess.run(
                [exe, "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
            )
        except Exception:
            continue
        if proc.returncode == 0:
            return exe
    return None


# ---------------------------------------------------------------------------
# Turtle -> NTriples（owlready2 不直接支持 Turtle 解析）
# ---------------------------------------------------------------------------
def _ttl_to_ntriples(ttl_path, workdir):
    import rdflib

    graph = rdflib.Graph()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        graph.parse(str(ttl_path), format="turtle")
        nt_path = os.path.join(workdir, "ontology.nt")
        graph.serialize(destination=nt_path, format="nt")
    return nt_path


# ---------------------------------------------------------------------------
# 推理执行（在守护线程中运行，便于超时保护）
# ---------------------------------------------------------------------------
class _TimeoutError(Exception):
    pass


def _call_with_timeout(fn, timeout):
    box = {}

    def target():
        try:
            box["result"] = fn()
        except BaseException as exc:  # noqa: BLE001 - 需要把异常带回主线程
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise _TimeoutError("推理超时（超过 %ss）" % timeout)
    if "error" in box:
        raise box["error"]
    return box.get("result")


def _short(text, limit=400):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + " ..."


def _local(entity):
    """实体本地名（owlready2 的 str(c) 会带临时文件前缀，这里取干净的本地名）。"""
    name = getattr(entity, "name", None)
    if name:
        return str(name)
    return str(entity)


def _sync_fn(owlready2, world, name):
    if name == "hermit":
        fn = getattr(owlready2, "sync_reasoner_hermit", None) or getattr(world, "sync_reasoner_hermit", None)
        if fn is None:
            fn = getattr(owlready2, "sync_reasoner", None) or getattr(world, "sync_reasoner", None)
    else:
        fn = getattr(owlready2, "sync_reasoner_pellet", None) or getattr(world, "sync_reasoner_pellet", None)
    return fn


def _invoke_reasoner(fn, world):
    is_bound = getattr(fn, "__self__", None) is not None
    for kwargs in (
        {"infer_property_values": False, "debug": 0},
        {"infer_property_values": False},
        {},
    ):
        try:
            if is_bound:
                return fn(**kwargs)
            return fn(world, **kwargs)
        except TypeError as exc:
            msg = str(exc)
            if any(k in msg for k in ("argument", "keyword", "positional")):
                continue
            raise
    raise TypeError("无法调用推理机接口")


def _direct_pairs(onto, owlready2):
    """收集命名类之间的直接 is_a 边 (子类, 父类)，排除 owl:Thing。"""
    pairs = set()
    thing = getattr(owlready2, "Thing", None)
    for cls in onto.classes():
        if thing is not None and cls is thing:
            continue
        for sup in cls.is_a:
            if not isinstance(sup, owlready2.ThingClass):
                continue
            if thing is not None and sup is thing:
                continue
            child_name, parent_name = _local(cls), _local(sup)
            if child_name != parent_name:
                pairs.add((child_name, parent_name))
    return pairs


def _run_engine(nt_path, requested):
    """加载 NTriples 并调用第三方推理机。返回结果字典（部分字段）。"""
    import owlready2

    world = owlready2.World()
    uri = "file://" + os.path.abspath(nt_path).replace("\\", "/")
    onto = world.get_ontology(uri).load()
    before = _direct_pairs(onto, owlready2)

    if requested == "pellet":
        order = ["pellet"]
    else:
        order = ["hermit"]

    failures = []
    for name in order:
        fn = _sync_fn(owlready2, world, name)
        if fn is None:
            failures.append((name, "unavailable", "owlready2 未提供 %s 推理接口" % name))
            continue
        try:
            _invoke_reasoner(fn, world)
        except owlready2.OwlReadyInconsistentOntologyError:
            # HermiT/Pellet 判定本体全局不一致（例如个体同时属于两个不交类）
            return {
                "status": "ok",
                "reasoner": name,
                "consistent": False,
                "unsatisfiable_classes": [],
                "inferred_edges": 0,
                "inferred_subclass_pairs": [],
                "error": None,
                "note": "推理机报告本体全局不一致（inconsistent ontology）",
            }
        except owlready2.OwlReadyJavaError as exc:
            failures.append((name, "unavailable", "Java/推理机错误: %s" % _short(exc)))
            continue
        except (FileNotFoundError, OSError, ImportError) as exc:
            failures.append((name, "unavailable", _short(exc)))
            continue
        except Exception as exc:  # noqa: BLE001
            failures.append((name, "error", "%s: %s" % (type(exc).__name__, _short(exc))))
            continue

        raw_unsat = list(world.inconsistent_classes())
        unsat = sorted(
            {_local(c) for c in raw_unsat if _local(c) not in ("Nothing", "owl:Nothing")}
        )
        consistent = len(raw_unsat) == 0
        after = _direct_pairs(onto, owlready2)
        new_pairs = sorted(after - before)
        return {
            "status": "ok",
            "reasoner": name,
            "consistent": consistent,
            "unsatisfiable_classes": unsat,
            "inferred_edges": len(new_pairs),
            "inferred_subclass_pairs": [list(p) for p in new_pairs],
            "error": None,
        }

    kinds = [kind for _, kind, _ in failures]
    status = "unavailable" if kinds and all(k == "unavailable" for k in kinds) else "error"
    error = "; ".join("%s: %s" % (name, msg) for name, _, msg in failures) or "没有可用的推理机"
    return {
        "status": status,
        "reasoner": None,
        "consistent": None,
        "unsatisfiable_classes": [],
        "inferred_edges": 0,
        "inferred_subclass_pairs": [],
        "error": error,
    }


# ---------------------------------------------------------------------------
# 汇总与入口
# ---------------------------------------------------------------------------
def _finalize(result, summary_path, t0):
    result["elapsed_seconds"] = round(time.time() - t0, 3)
    if summary_path:
        try:
            with open(summary_path, encoding="utf-8") as fh:
                summary = json.load(fh)
            summary_consistent = summary.get("verify", {}).get("consistent")
            result["summary_consistent"] = summary_consistent
            if summary_consistent is None or result.get("consistent") is None:
                result["agrees_with_summary"] = None
            else:
                result["agrees_with_summary"] = bool(summary_consistent) == bool(result["consistent"])
        except Exception as exc:  # noqa: BLE001
            result["summary_consistent"] = None
            result["agrees_with_summary"] = None
            result["summary_error"] = "%s: %s" % (type(exc).__name__, exc)
    return result


def verify(ttl_path, summary_path=None, reasoner="auto", timeout=DEFAULT_TIMEOUT):
    """对 ontology.ttl 做第三方推理机复验，返回结果字典（不抛异常）。"""
    if reasoner not in REASONER_CHOICES:
        raise ValueError("reasoner 必须是 %s 之一" % "/".join(REASONER_CHOICES))
    ttl_abs = os.path.abspath(str(ttl_path))
    result = {
        "ttl": ttl_abs,
        "reasoner": None,
        "requested_reasoner": reasoner,
        "owlready2_version": None,
        "java_ok": False,
        "status": "error",
        "error": None,
        "consistent": None,
        "unsatisfiable_classes": [],
        "inferred_edges": 0,
        "inferred_subclass_pairs": [],
    }
    t0 = time.time()

    java_path = find_java()
    result["java_ok"] = java_path is not None
    if java_path:
        result["java_path"] = java_path

    try:
        import owlready2
    except Exception as exc:  # noqa: BLE001
        result["status"] = "unavailable"
        result["error"] = "owlready2 不可用: %s" % _short(exc)
        return _finalize(result, summary_path, t0)

    result["owlready2_version"] = (
        getattr(owlready2, "VERSION", None) or getattr(owlready2, "version", None)
    )

    if not result["java_ok"]:
        result["status"] = "unavailable"
        result["error"] = "未找到可用的 Java 运行时（HermiT/Pellet 需要 Java）"
        return _finalize(result, summary_path, t0)

    owlready2.JAVA_EXE = java_path

    try:
        import rdflib  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        result["status"] = "unavailable"
        result["error"] = "rdflib 不可用（用于 Turtle -> NTriples 转换）: %s" % _short(exc)
        return _finalize(result, summary_path, t0)

    if not os.path.isfile(ttl_abs):
        result["status"] = "error"
        result["error"] = "TTL 文件不存在: %s" % ttl_abs
        return _finalize(result, summary_path, t0)

    with tempfile.TemporaryDirectory(prefix="onto_verify_") as workdir:
        try:
            nt_path = _ttl_to_ntriples(ttl_abs, workdir)
        except Exception as exc:  # noqa: BLE001
            result["status"] = "error"
            result["error"] = "Turtle 解析/转换失败: %s: %s" % (type(exc).__name__, _short(exc))
            return _finalize(result, summary_path, t0)

        # auto：先 HermiT，超时/不可用/报错时自动回退 Pellet（大 ABox + 多数据属性时
        # HermiT 可能极慢，而 Pellet 往往秒级完成；两者都是完整 DL 推理机）
        attempts = ["hermit", "pellet"] if reasoner == "auto" else [reasoner]
        last_error = None
        for idx, engine_name in enumerate(attempts):
            try:
                engine = _call_with_timeout(lambda: _run_engine(nt_path, engine_name), timeout)
            except _TimeoutError as exc:
                last_error = str(exc)
                continue
            except Exception as exc:  # noqa: BLE001
                last_error = "%s: %s" % (type(exc).__name__, _short(exc))
                continue
            if engine.get("status") == "ok" or idx == len(attempts) - 1:
                if idx > 0:
                    note = "%s 未完成，已回退 %s" % (attempts[0].capitalize(), engine_name)
                    engine["note"] = (engine.get("note") + "；" + note) if engine.get("note") else note
                result.update(engine)
                last_error = None
                break
            last_error = engine.get("error") or "%s 不可用" % engine_name
        if last_error is not None and result.get("status") != "ok":
            result["status"] = "error"
            result["error"] = last_error

    return _finalize(result, summary_path, t0)


def exit_code(result):
    if result.get("status") != "ok":
        return 2
    return 0 if result.get("consistent") else 1


def format_summary(result):
    lines = ["=== 第三方推理机复验 ==="]
    lines.append("TTL        : %s" % result.get("ttl"))
    rname = result.get("reasoner") or "（未运行）"
    ver = result.get("owlready2_version")
    lines.append("推理机     : %s%s" % (rname, ("（owlready2 %s）" % ver) if ver else ""))
    if result.get("java_ok"):
        lines.append("Java       : 可用（%s）" % result.get("java_path", "java"))
    else:
        lines.append("Java       : 不可用")
    lines.append("状态       : %s" % result.get("status"))
    if result.get("status") == "ok":
        lines.append("一致性     : %s" % ("一致（consistent=True）" if result.get("consistent") else "不一致（consistent=False）"))
        unsat = result.get("unsatisfiable_classes") or []
        lines.append("不可满足类 : %s" % (", ".join(unsat) if unsat else "无"))
        pairs = result.get("inferred_subclass_pairs") or []
        extra = ""
        if pairs:
            preview = ", ".join("%s ⊑ %s" % (a, b) for a, b in pairs[:5])
            extra = "（%s%s）" % (preview, " 等" if len(pairs) > 5 else "")
        lines.append("推理新增 is_a 边: %d%s" % (result.get("inferred_edges", 0), extra))
        if "summary_consistent" in result:
            lines.append(
                "run_summary 一致性: %s；与本次复验一致: %s"
                % (result.get("summary_consistent"), result.get("agrees_with_summary"))
            )
    elif result.get("error"):
        lines.append("错误       : %s" % result["error"])
    if result.get("note"):
        lines.append("备注       : %s" % result["note"])
    if result.get("elapsed_seconds") is not None:
        lines.append("耗时       : %.2fs" % result["elapsed_seconds"])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="用第三方 DL 推理机（HermiT/Pellet，via owlready2）复验 ontology.ttl"
    )
    parser.add_argument("ttl", help="ontology.ttl 路径")
    parser.add_argument("--out", default=None, help="输出 JSON 路径（默认 TTL 同目录 external_verify.json）")
    parser.add_argument("--summary", default=None, help="可选：run_summary.json，用于比对一致性")
    parser.add_argument("--reasoner", choices=list(REASONER_CHOICES), default="auto", help="推理机选择（默认 auto）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="推理超时秒数（默认 120）")
    args = parser.parse_args(argv)
    _safe_console()

    result = verify(args.ttl, summary_path=args.summary, reasoner=args.reasoner, timeout=args.timeout)
    out_path = args.out or os.path.join(
        os.path.dirname(os.path.abspath(args.ttl)), "external_verify.json"
    )
    out_path = os.path.abspath(out_path)
    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    print(format_summary(result))
    print("JSON 已写入: %s" % out_path)
    return exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
