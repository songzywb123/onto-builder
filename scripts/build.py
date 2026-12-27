# -*- coding: utf-8 -*-
"""
build.py — 本体构建流水线主编排（领域无关）

用法:
    python build.py <data.json> <output_dir>

流程: 校验数据包 -> TBox/ABox 构建 -> 推理闭包(+可选修复回路演示)
      -> 一致性/边界校验 -> 能力问题验收 -> 导出 Turtle 与 run_summary.json

所有领域知识来自 data.json；本脚本不含任何特定领域概念。
"""
import json, os, sys, datetime
from onto_engine import (build_from_data, injection_check, accept, to_turtle,
                         Reasoner, validate_data)


def log(loglist, step, msg, level="info"):
    loglist.append({"step": step, "level": level, "msg": msg})
    mark = {"info": "   ", "ok": "[OK]", "warn": "[!!]", "fix": "[FIX]"}.get(level, "   ")
    print(f"{mark} [{step}] {msg}")


def _safe_console():
    """Windows GBK 控制台可能无法编码 ⊑/¬ 等符号：无法编码的字符降级不报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def _fmt_restriction(r):
    """把限制公理渲染成简写形式（如 some hasAgent.Agent）。"""
    t, p, fill, n = r.get("type"), r.get("prop"), r.get("fill"), r.get("n")
    if t in ("min", "max"):
        return "%s %s.%s %s" % (t, p, fill or "Thing", n)
    if t == "hasValue":
        return "hasValue %s.%s" % (p, r.get("ind"))
    if t == "notSome":
        return "¬∃%s.%s" % (p, fill or "Thing")
    return "%s %s.%s" % (t, p, fill or "Thing")


def _rule_text(rule):
    def atom_text(n):
        if n[0] == "class":
            return "%s(%s)" % (n[1], n[2])
        return "%s(%s,%s)" % (n[1], n[2], n[3])
    return (" ∧ ".join(atom_text(a) for a in rule["body"]) + " → " +
            atom_text(rule["head"]))


def main(data_path, out_dir):
    _safe_console()
    with open(data_path, encoding="utf-8") as f:
        data = json.load(f)
    os.makedirs(out_dir, exist_ok=True)
    LOGS = []

    meta = data.get("meta", {})
    domain = meta.get("domain", "unnamed domain")
    log(LOGS, "START", f"=== 本体构建启动：{domain} ===")

    # 0) 结构校验与可判定性 lint
    validation = validate_data(data)
    log(LOGS, "00-CHECK",
        f"数据包校验：结构错误 {len(validation['errors'])} / "
        f"术语告警 {len(validation['warnings'])} / 边界 lint {len(validation['lint'])}",
        "ok" if not validation["errors"] and not validation["lint"] else "warn")
    for e in validation["errors"]:
        log(LOGS, "00-CHECK", "结构错误：" + e, "warn")
    for w in validation["warnings"]:
        log(LOGS, "00-CHECK", "术语/词法告警：" + w, "info")
    for l in validation["lint"]:
        log(LOGS, "00-CHECK", "越界 lint：" + l.get("detail", str(l)), "warn")

    log(LOGS, "01-LOAD",
        f"载入领域数据包：{len(data.get('classes',[]))}类 / "
        f"{len(data.get('object_properties',[]))}对象属性 / "
        f"{len(data.get('instances',[]))}个体 / "
        f"{len(data.get('relations',[]))}关系；"
        f"来源={meta.get('source_label','未标注')}")

    o, verify = build_from_data(data)
    cl = getattr(o, "_closure", None) or Reasoner(o).closure()
    log(LOGS, "02-TBOX",
        f"TBox：{len(o.classes)}类 / {len(o.object_props)}对象属性 / "
        f"{len(o.data_props)}数据属性 / {len(o.subClassOf)}子类公理 / "
        f"{len(o.disjointWith)}不交公理", "ok")
    restraints = sum(len(m.get("restrictions") or []) for m in o.classes.values())
    n_eq = sum(1 for m in o.classes.values() if m.get("equivalent"))
    n_one = sum(1 for m in o.classes.values() if m.get("one_of"))
    n_key = sum(1 for m in o.classes.values() if m.get("has_key"))
    if restraints or o.rules or n_eq or n_one or n_key:
        log(LOGS, "02-TBOX",
            f"类限制 {restraints} 条；等价定义 {n_eq} 个；名义类 {n_one} 个；"
            f"键约束 {n_key} 个；DL-safe 规则 {len(o.rules)} 条"
            f"（可物化 {sum(1 for r in o.rules if r.get('enabled') and r.get('dl_safe'))}）", "ok")
    for cid, m in o.classes.items():
        for r in (m.get("restrictions") or []):
            log(LOGS, "02-TBOX", f"  :{cid} ⊑ {_fmt_restriction(r)}", "info")
    log(LOGS, "04-ABOX",
        f"ABox：{len(o.individuals)}个体 / {len(o.role_assertions)}关系断言", "ok")

    # 可选修复回路演示
    inj = data.get("demo_injection")
    inject_result = None
    if inj:
        inject_result = injection_check(o, inj)
        if inject_result:
            log(LOGS, "03-CHK",
                f"注入校验：{inject_result['instance']} 误标为 {inject_result['wrong_label']}"
                f"（{inject_result['reason']}）", "warn")
            log(LOGS, "03-FIX",
                f"检出冲突={inject_result['detected']}；依据锚定语料修正为 "
                f"{inject_result['correct_label']}", "fix")

    # 规则物化统计
    rule_counts = {}
    for key, whys in cl.prov.items():
        for w in whys:
            if w.startswith("rule:"):
                rid = w[5:]
                rule_counts[rid] = rule_counts.get(rid, 0) + 1
    rules_summary = []
    for r in o.rules:
        rules_summary.append({
            "id": r.get("id", ""), "text": _rule_text(r), "note": r.get("note", ""),
            "enabled": bool(r.get("enabled", True)), "dl_safe": bool(r.get("dl_safe", True)),
            "derived": rule_counts.get(r.get("id", ""), 0),
        })

    counts = verify.get("violation_counts", {})
    log(LOGS, "05-INF",
        f"推理：一致={verify['consistent']}；硬冲突 {len(verify['violations'])}"
        f"（{counts if counts else '无'}）；不可满足类={len(verify['unsatisfiable_classes'])}；"
        f"域/值域推断={len(verify['domain_range_inferences'])}；"
        f"传递闭包边={verify['transitive_closure_edges']}；"
        f"规则派生={verify['rule_derivations']}；"
        f"待补全提示={verify['warning_count']}",
        "ok" if verify["consistent"] else "warn")

    cq_results = accept(o, data.get("competency_questions", []), full_closure=cl)
    passed = sum(1 for r in cq_results if r["passed"])
    for r in cq_results:
        diag = ""
        if not r["passed"]:
            diag = (f"；缺 {r['missing']}" if r["missing"] else "") + \
                   (f"；多 {r['extra']}" if r["extra"] else "")
        log(LOGS, "06-CQ",
            f"{r['id']} {'PASS' if r['passed'] else 'FAIL'} | {r['zh']}{diag}",
            "ok" if r["passed"] else "warn")

    ttl = to_turtle(o)
    ttl_path = os.path.join(out_dir, "ontology.ttl")
    with open(ttl_path, "w", encoding="utf-8") as f:
        f.write(ttl)

    stats = {
        "classes": len(o.classes), "object_props": len(o.object_props),
        "data_props": len(o.data_props), "subClassOf": len(o.subClassOf),
        "disjoint": len(o.disjointWith), "individuals": len(o.individuals),
        "role_assertions": len(o.role_assertions),
        "cq_passed": passed, "cq_total": len(cq_results),
        "rules": len(o.rules),
        "equivalent_classes": n_eq, "nominal_classes": n_one, "key_classes": n_key,
    }
    summary = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "meta": meta, "stats": stats, "verify": verify,
        "validation": validation, "rules": rules_summary,
        "injection": inject_result, "log": LOGS, "cq_results": cq_results,
    }
    log(LOGS, "DONE",
        f"导出完成：ontology.ttl；CQ {passed}/{len(cq_results)}", "ok")
    with open(os.path.join(out_dir, "run_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"\n输出目录: {out_dir}")
    print(f"  ontology.ttl ({len(ttl.splitlines())} 行)")
    print("  run_summary.json")
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python build.py <data.json> <output_dir>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])
