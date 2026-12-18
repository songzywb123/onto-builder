# -*- coding: utf-8 -*-
"""
build.py — 本体构建流水线主编排（领域无关）

用法:
    python build.py <data.json> <output_dir>

流程: 载入领域数据包 -> TBox/ABox 构建 -> 推理校验(+可选修复回路演示)
      -> 能力问题验收 -> 导出 Turtle 与 run_summary.json

所有领域知识来自 data.json；本脚本不含任何特定领域概念。
"""
import json, os, sys, datetime
from onto_engine import build_from_data, injection_check, accept, to_turtle, Reasoner

def log(loglist, step, msg, level="info"):
    loglist.append({"step": step, "level": level, "msg": msg})
    mark = {"info": "   ", "ok": "[OK]", "warn": "[!!]", "fix": "[FIX]"}.get(level, "   ")
    print(f"{mark} [{step}] {msg}")

def main(data_path, out_dir):
    with open(data_path, encoding="utf-8") as f:
        data = json.load(f)
    os.makedirs(out_dir, exist_ok=True)
    LOGS = []

    meta = data.get("meta", {})
    domain = meta.get("domain", "unnamed domain")
    log(LOGS, "START", f"=== 本体构建启动：{domain} ===")
    log(LOGS, "01-ANCHOR",
        f"载入领域数据包：{len(data.get('classes',[]))}类 / "
        f"{len(data.get('object_properties',[]))}对象属性 / "
        f"{len(data.get('instances',[]))}个体 / "
        f"{len(data.get('relations',[]))}关系；"
        f"来源={meta.get('source_label','未标注')}")

    o, verify = build_from_data(data)
    log(LOGS, "02-TBOX",
        f"TBox：{len(o.classes)}类 / {len(o.object_props)}对象属性 / "
        f"{len(o.data_props)}数据属性 / {len(o.subClassOf)}子类公理 / "
        f"{len(o.disjointWith)}不交公理", "ok")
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
                f"检出不交冲突={inject_result['detected']}；依据锚定语料修正为 "
                f"{inject_result['correct_label']}", "fix")
        verify = Reasoner(o).verify()

    log(LOGS, "05-INF",
        f"推理：一致={verify['consistent']}；不交冲突={len(verify['disjoint_violations'])}；"
        f"不可满足类={len(verify['unsatisfiable_classes'])}；"
        f"域/值域推断={len(verify['domain_range_inferences'])}；"
        f"传递闭包边={verify['transitive_closure_edges']}",
        "ok" if verify["consistent"] else "warn")

    cq_results = accept(o, data.get("competency_questions", []))
    passed = sum(1 for r in cq_results if r["passed"])
    for r in cq_results:
        log(LOGS, "06-CQ",
            f"{r['id']} {'PASS' if r['passed'] else 'FAIL'} | {r['zh']}",
            "ok" if r["passed"] else "warn")

    ttl = to_turtle(o)
    ttl_path = os.path.join(out_dir, "ontology.ttl")
    with open(ttl_path, "w", encoding="utf-8") as f: f.write(ttl)

    stats = {
        "classes": len(o.classes), "object_props": len(o.object_props),
        "data_props": len(o.data_props), "subClassOf": len(o.subClassOf),
        "disjoint": len(o.disjointWith), "individuals": len(o.individuals),
        "role_assertions": len(o.role_assertions),
        "cq_passed": passed, "cq_total": len(cq_results),
    }
    summary = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "meta": meta, "stats": stats, "verify": verify,
        "injection": inject_result, "log": LOGS, "cq_results": cq_results,
    }
    with open(os.path.join(out_dir, "run_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    log(LOGS, "DONE",
        f"导出完成：ontology.ttl；CQ {passed}/{len(cq_results)}", "ok")
    # 重新落盘以包含 DONE 日志
    with open(os.path.join(out_dir, "run_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"\n输出目录: {out_dir}")
    print(f"  ontology.ttl ({len(ttl.splitlines())} 行)")
    print(f"  run_summary.json")
    return summary

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("用法: python build.py <data.json> <output_dir>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])
