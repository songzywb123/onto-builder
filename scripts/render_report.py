# -*- coding: utf-8 -*-
"""
render_report.py — 领域无关的自包含 HTML 报告生成器

用法:
    python render_report.py <data.json> <output_dir> [report.html]

从领域数据包 + 运行结果渲染单页 HTML：概览、类层次 SVG、属性表、类明细、
个体浏览器（可筛选）、关系断言表、能力验收表、完整 Turtle。
若 data.json 含 display.timeline，则额外渲染阶段时间线。
所有内容数据驱动，不含任何特定领域概念。
"""
import json, os, sys, html

E = lambda s: html.escape(str(s))

def load(data_path, out_dir):
    data = json.load(open(data_path, encoding="utf-8"))
    summary = json.load(open(os.path.join(out_dir, "run_summary.json"), encoding="utf-8"))
    ttl = open(os.path.join(out_dir, "ontology.ttl"), encoding="utf-8").read()
    return data, summary, ttl

def _diag(r):
    if r.get("passed"):
        return ""
    parts = []
    if r.get("missing"):
        parts.append("缺 " + ", ".join(r["missing"]))
    if r.get("extra"):
        parts.append("多 " + ", ".join(r["extra"]))
    return "；".join(parts) or "结果不符"

def build_index(data):
    classes = {c["id"]: c for c in data.get("classes", [])}
    parent = {c["id"]: (class_parents(c)[0] if class_parents(c) else None)
              for c in data.get("classes", [])}
    inst = {i["id"]: i for i in data.get("instances", [])}
    return classes, parent, inst

def class_parents(c):
    """类声明的父类列表（兼容 parent 字符串 与 parents 数组）。"""
    ps = []
    if isinstance(c.get("parent"), str) and c.get("parent"):
        ps.append(c["parent"])
    for p in (c.get("parents") or []):
        if p and p not in ps:
            ps.append(p)
    return ps

def inst_classes(i):
    """个体声明的类列表（兼容 class 为字符串/数组与 classes 字段）。"""
    c = i.get("class")
    cs = list(c) if isinstance(c, (list, tuple)) else ([c] if c else [])
    for x in (i.get("classes") or []):
        if x and x not in cs:
            cs.append(x)
    return [x for x in cs if x]

def ancestors(c, parent):
    out, x = [], parent.get(c)
    while x:
        out.append(x); x = parent.get(x)
    return out

def top_family(c, parent):
    a = ancestors(c, parent)
    return a[-1] if a else c

def class_tree_svg(data):
    classes = data.get("classes", [])
    roots = [c for c in classes if not c.get("parent")]
    if not roots:
        return '<p class="lead">（无类定义）</p>'
    parent = {c["id"]: c.get("parent") for c in classes}
    label = {c["id"]: c.get("label", c["id"]) for c in classes}
    col_w, x0, y0, node_h = 200, 30, 46, 26
    width = col_w * len(roots) + 40
    L = [f'<svg viewBox="0 0 {width} 560" xmlns="http://www.w3.org/2000/svg" class="tree-svg">']
    for ci, root in enumerate(roots):
        cx = x0 + ci * col_w
        L.append(f'<rect x="{cx}" y="{y0}" width="{col_w-16}" height="30" rx="6" class="svg-root"/>')
        L.append(f'<text x="{cx+8}" y="{y0+19}" class="svg-root-t">{E(label[root["id"]])}</text>')
        kids = [c for c in classes if c.get("parent") == root["id"]]
        for ki, kc in enumerate(kids[:9]):
            ky = y0 + 52 + ki * node_h
            L.append(f'<line x1="{cx+col_w/2-8}" y1="{y0+30}" x2="{cx+col_w/2-8}" y2="{ky}" class="svg-edge"/>')
            L.append(f'<rect x="{cx+10}" y="{ky}" width="{col_w-36}" height="22" rx="4" class="svg-node"/>')
            L.append(f'<text x="{cx+16}" y="{ky+15}" class="svg-node-t">{E(label[kc["id"]])}</text>')
        if len(kids) > 9:
            ky = y0 + 52 + 9 * node_h
            L.append(f'<text x="{cx+12}" y="{ky+14}" class="svg-more">…另 {len(kids)-9} 类</text>')
    L.append('</svg>')
    return "\n".join(L)

def render(data_path, out_dir, report_name="report.html"):
    data, summary, ttl = load(data_path, out_dir)
    meta = summary.get("meta", {})
    stats = summary["stats"]
    verify = summary["verify"]
    cq = summary.get("cq_results", [])
    classes, parent, inst = build_index(data)
    label = {c["id"]: c.get("label", c["id"]) for c in data.get("classes", [])}

    # 类族分组
    fam_groups = {}
    for c in data.get("classes", []):
        fam_groups.setdefault(top_family(c["id"], parent), []).append(c)
    class_groups = []
    for fam in sorted(fam_groups):
        items = fam_groups[fam]
        rows = "".join(
            f'<li><code>:{E(c["id"])}</code> <span>{E(c.get("label",""))}</span>'
            + (f' <span class="subof">⊑ {" , ".join(":"+E(x) for x in class_parents(c))}</span>'
               if class_parents(c) else "") + '</li>'
            for c in items)
        class_groups.append(f'<div class="cgroup"><h4>{E(label.get(fam,fam))} '
                            f'<span class="cnt">{len(items)}</span></h4><ul>{rows}</ul></div>')

    # 个体浏览器
    inst_rows = "".join(
        f'<tr><td><code>:{E(i["id"])}</code></td><td>{E(i.get("label",""))}</td>'
        f'<td><span class="mini-tag">{E(" , ".join(str(label.get(x, x)) for x in inst_classes(i)))}</span></td>'
        f'<td>{E(" · ".join(f"{k}={v}" for k,v in i.get("data",{}).items()))}</td></tr>'
        for i in data.get("instances", []))

    # 关系断言（按属性分组统计 + 全表）
    rel_stat = {}
    for p, s, o in data.get("relations", []):
        rel_stat[p] = rel_stat.get(p, 0) + 1
    rel_rows = "".join(
        f'<tr><td><code>:{E(p)}</code></td><td><code>:{E(s)}</code></td>'
        f'<td><code>:{E(o)}</code></td></tr>'
        for p, s, o in data.get("relations", []))

    obj_prop_rows = "".join(
        f'<tr><td><code>:{E(p["id"])}</code></td><td>{E(p.get("label",""))}</td>'
        f'<td>{E(label.get(p["domain"],p["domain"]))} → {E(label.get(p["range"],p["range"]))}</td>'
        f'<td>{rel_stat.get(p["id"],0)}</td>'
        + ('<td><span class="mini-tag">传递</span></td>' if p.get("transitive") else '<td></td>')
        + '</tr>'
        for p in data.get("object_properties", []))

    data_prop_rows = "".join(
        f'<tr><td><code>:{E(p["id"])}</code></td><td>{E(p.get("label",""))}</td>'
        f'<td>{E(label.get(p["domain"],p["domain"]))}</td><td><code>{E(p["datatype"])}</code></td></tr>'
        for p in data.get("data_properties", []))

    cq_rows = "".join(
        f'<tr class="{"pass" if r["passed"] else "fail"}"><td><b>{E(r["id"])}</b></td>'
        f'<td>{E(r["zh"])}</td><td>{E(r["meaning"])}</td>'
        f'<td><code>{E(r["sparql"])}</code></td><td>{E(" / ".join(r["got"]))}</td>'
        f'<td><span class="badge {"b-pass" if r["passed"] else "b-fail"}">'
        f'{"PASS" if r["passed"] else "FAIL"}</span></td>'
        f'<td>{E(_diag(r))}</td></tr>'
        for r in cq)

    # 不交公理
    disj_html = " · ".join(f'<code>:{E(a)}</code> ⟂ <code>:{E(b)}</code>' for a,b in data.get("disjoint",[]))

    # 校验明细：硬冲突 / 开世界提示 / 边界 lint / 规则物化
    violation_list = verify.get("violations", [])
    warning_list = verify.get("warnings", [])
    validation = summary.get("validation") or {}
    lint_list = validation.get("lint", [])
    error_list = validation.get("errors", [])

    def _item_table(items, as_list=False):
        if not items:
            return '<p>（无）</p>'
        if as_list:
            rows = "".join(
                f'<li><span class="mini-tag">{E(it.get("kind",""))}</span> '
                f'{E(it.get("detail", str(it)))}</li>' for it in items)
            return f'<ul class="plain">{rows}</ul>'
        rows = "".join(
            f'<tr><td><span class="mini-tag">{E(it.get("kind",""))}</span></td>'
            f'<td><code>{E(json.dumps({k: v for k, v in it.items() if k != "kind"}, ensure_ascii=False))}</code></td></tr>'
            for it in items)
        return ('<div class="scroll"><table><thead><tr><th>类型</th><th>明细</th></tr></thead>'
                f'<tbody>{rows}</tbody></table></div>')

    rule_sum = summary.get("rules") or []
    rule_html = ""
    if rule_sum:
        rr = "".join(
            f'<tr><td><b>{E(r.get("id",""))}</b></td><td><code>{E(r.get("text",""))}</code></td>'
            f'<td>{r.get("derived",0)}</td>'
            f'<td>{"启用" if r.get("enabled") else "禁用"}'
            f'{"" if r.get("dl_safe",True) else " · 非 DL-safe"}</td>'
            f'<td>{E(r.get("note",""))}</td></tr>' for r in rule_sum)
        rule_html = ('<h4 style="font-size:14px;margin:18px 0 8px">规则层（外部 DL-safe 物化）</h4>'
                     '<table><thead><tr><th>编号</th><th>规则</th><th>派生事实数</th>'
                     '<th>状态</th><th>备注</th></tr></thead>'
                     f'<tbody>{rr}</tbody></table>')

    # 可选阶段时间线（先取，供章节编号计算）
    tl = data.get("display", {}).get("timeline")

    # 章节编号动态计算
    _n = 6
    check_no = _n; _n += 1
    timeline_no = _n if tl else None
    if tl: _n += 1
    cq_no = _n; _n += 1
    ttl_no = _n

    check_html = (
        f'<section id="check"><h2>{check_no}、校验明细</h2>'
        '<p class="lead">硬冲突（逻辑矛盾，必须修复）、开世界提示（ABox 未见证，非矛盾）、'
        '可判定性 lint、数据包结构错误与规则物化。</p>'
        f'<h4 style="font-size:14px;margin:18px 0 8px">硬冲突（{len(violation_list)}）</h4>'
        f'{_item_table(violation_list)}'
        f'<h4 style="font-size:14px;margin:18px 0 8px">开世界提示（{len(warning_list)}）</h4>'
        f'{_item_table(warning_list)}'
        f'<h4 style="font-size:14px;margin:18px 0 8px">可判定性 lint（{len(lint_list)}）</h4>'
        f'{_item_table(lint_list, as_list=True)}'
        f'<h4 style="font-size:14px;margin:18px 0 8px">数据包结构错误（{len(error_list)}）</h4>'
        f'{_item_table([{"kind": "error", "detail": e} for e in error_list], as_list=True)}'
        f'{rule_html}</section>')

    # 可选阶段时间线
    timeline_html = ""
    if tl:
        cards = []
        for t in tl:
            rows = "".join(
                f'<div class="pc-row"><span class="tag {k}">{E(v.get("label",k))}</span>'
                f'<p>{E(v.get("text",""))}</p></div>'
                for k, v in (t.get("fields") or {}).items())
            cards.append(f'<div class="phase-card"><div class="phase-head">'
                         f'<span class="phase-name">{E(t.get("name",""))}</span>'
                         f'<span class="phase-time">{E(t.get("time",""))}</span></div>'
                         f'<div class="phase-body">{rows}</div></div>')
        timeline_html = (f'<section id="timeline"><h2>阶段时间线</h2>'
                         f'<p class="lead">来自 display.timeline 的阶段化过程。</p>'
                         f'{"".join(cards)}</section>')

    inj = summary.get("injection")
    inj_html = ""
    if inj:
        inj_html = (f'<div class="notice">修复回路演示：注入「{E(inj["instance"])} 误标为 '
                    f'{E(inj["wrong_label"])}」→ 推理机检出不交冲突={inj["detected"]} '
                    f'→ 依据锚定语料（{E(inj["reason"])}）修正为 {E(inj["correct_label"])} → 复验。</div>')

    HTML = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>本体报告 · {E(meta.get('domain','Untitled'))}</title>
<style>
:root{{--ink:#1e293b;--sub:#64748b;--line:#e2e8f0;--bg:#f8fafc;--card:#fff;--pri:#4f46e5;--red:#e11d48}}
*{{box-sizing:border-box}}body{{margin:0;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:var(--ink);background:var(--bg);line-height:1.65}}
header{{background:linear-gradient(135deg,#1e293b,#334155);color:#fff;padding:32px 24px}}
header h1{{margin:0 0 6px;font-size:25px}}header p{{margin:0;color:#cbd5e1;font-size:14px}}
.badges{{margin-top:14px;display:flex;gap:10px;flex-wrap:wrap}}
.badges span{{background:rgba(255,255,255,.12);padding:5px 12px;border-radius:20px;font-size:12px}}
nav{{position:sticky;top:0;background:#fff;border-bottom:1px solid var(--line);padding:0 24px;display:flex;gap:4px;flex-wrap:wrap;z-index:20;box-shadow:0 2px 8px rgba(0,0,0,.04)}}
nav a{{padding:12px 14px;font-size:13px;color:var(--sub);text-decoration:none;border-bottom:2px solid transparent}}
nav a:hover{{color:var(--pri);border-bottom-color:var(--pri)}}
.wrap{{max-width:1180px;margin:0 auto;padding:26px 24px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:24px 26px;margin-bottom:22px}}
h2{{font-size:19px;margin:0 0 6px;padding-left:12px;border-left:4px solid var(--pri)}}
.lead{{color:var(--sub);font-size:13px;margin:6px 0 18px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:14px;margin:18px 0}}
.kpi{{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:16px;text-align:center}}
.kpi .n{{font-size:28px;font-weight:700;color:var(--pri)}}.kpi .l{{font-size:12px;color:var(--sub);margin-top:4px}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}@media(max-width:820px){{.grid2{{grid-template-columns:1fr}}}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#f1f5f9}}tr:nth-child(even) td{{background:#fafcff}}
code{{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:12px;color:#334155}}
.badge{{padding:2px 8px;border-radius:10px;font-size:11px;font-weight:600}}
.b-pass{{background:#dcfce7;color:#15803d}}.b-fail{{background:#fee2e2;color:#b91c1c}}
.pass td{{background:#f4fdf7}}.fail td{{background:#fff5f9}}
.svg-box{{border:1px solid var(--line);border-radius:10px;background:#fff;padding:10px;overflow:auto}}
.tree-svg{{width:100%;height:auto;min-height:300px}}
.svg-root{{fill:#4f46e5}}.svg-root-t{{fill:#fff;font-size:12px;font-weight:600}}
.svg-node{{fill:#f1f5f9;stroke:#cbd5e1}}.svg-node-t{{fill:#334155;font-size:11px}}
.svg-edge{{stroke:#94a3b8;stroke-width:1}}.svg-more{{fill:#94a3b8;font-size:10px}}
.tabs{{display:flex;gap:6px;margin:10px 0 16px;flex-wrap:wrap}}
.tab{{padding:7px 14px;border:1px solid var(--line);border-radius:20px;background:#fff;cursor:pointer;font-size:13px}}
.tab.active{{background:var(--pri);color:#fff;border-color:var(--pri)}}
.panel{{display:none}}.panel.on{{display:block}}
.tag{{display:inline-block;padding:2px 9px;border-radius:5px;font-size:11px;font-weight:600;color:#fff;white-space:nowrap}}
.tag.green{{background:#16a34a}}.tag.blue{{background:#2563eb}}.tag.amber{{background:#d97706}}.tag.purple{{background:#7c3aed}}
.phase-card{{border:1px solid var(--line);border-radius:10px;margin:14px 0;overflow:hidden}}
.phase-head{{background:#f1f5f9;padding:10px 14px;display:flex;justify-content:space-between;align-items:center}}
.phase-name{{font-weight:600;font-size:14px}}.phase-time{{font-size:12px;color:var(--sub);font-family:monospace}}
.phase-body{{padding:6px 14px}}.pc-row{{display:flex;gap:12px;padding:8px 0;border-bottom:1px dashed var(--line)}}
.pc-row:last-child{{border-bottom:none}}.pc-row p{{margin:0;font-size:13px;flex:1}}
.cgroup{{margin:14px 0}}.cgroup h4{{font-size:13px;margin:0 0 8px;color:var(--pri)}}
.cgroup .cnt{{font-size:11px;background:#eef2ff;color:var(--pri);padding:1px 7px;border-radius:10px}}
.cgroup ul{{columns:2;column-gap:24px;margin:0;padding-left:18px;font-size:12px}}
.cgroup li{{margin:3px 0;break-inside:avoid}}.cgroup li span{{color:var(--sub)}}
.subof{{color:#94a3b8!important;font-family:monospace;font-size:11px}}
pre{{background:#0f172a;color:#e2e8f0;padding:16px;border-radius:10px;overflow:auto;font-size:11px;max-height:520px;line-height:1.5}}
.notice{{background:#fffbeb;border-left:4px solid #d97706;padding:12px 16px;border-radius:6px;font-size:13px;color:#92400e;margin:12px 0}}
footer{{text-align:center;color:var(--sub);font-size:12px;padding:24px}}
.filters{{display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap}}
.filters input{{padding:7px 10px;border:1px solid var(--line);border-radius:6px;font-size:13px;flex:1;min-width:200px}}
.mini-tag{{font-size:11px;padding:1px 6px;border-radius:4px;background:#eef2ff;color:var(--pri)}}
.scroll{{max-height:520px;overflow:auto}}
ul.plain{{margin:0;padding-left:18px;font-size:12px;line-height:1.8}}
ul.plain li{{margin:2px 0}}
</style></head><body>
<header><h1>本体报告 · {E(meta.get('domain','Untitled'))}</h1>
<p>{E(meta.get('description','由 onto-builder 生成的领域本体'))}</p>
<div class="badges"><span>生成 {E(summary['generated_at'])}</span><span>OWL 2 DL · Turtle</span>
<span>一致性 {str(verify['consistent'])}</span><span>来源 {E(meta.get('source_label','未标注'))}</span></div></header>
<nav><a href="#overview">概览</a><a href="#schema">架构</a><a href="#classes">类层次</a>
<a href="#inst">个体</a><a href="#rel">关系</a><a href="#check">校验</a>{'<a href="#timeline">时间线</a>' if tl else ''}
<a href="#cq">能力验收</a><a href="#ttl">本体文件</a></nav>
<div class="wrap">
<section id="overview"><h2>一、概览</h2>
<p class="lead">TBox 定义概念体系，ABox 装载领域事实；推理机做一致性检查、子类归纳与域/值域推断，能力问题做端到端验收。</p>
<div class="kpis">
<div class="kpi"><div class="n">{stats['classes']}</div><div class="l">本体类</div></div>
<div class="kpi"><div class="n">{stats['object_props']}</div><div class="l">对象属性</div></div>
<div class="kpi"><div class="n">{stats['individuals']}</div><div class="l">个体</div></div>
<div class="kpi"><div class="n">{stats['role_assertions']}</div><div class="l">关系断言</div></div>
<div class="kpi"><div class="n">{stats['disjoint']}</div><div class="l">不交公理</div></div>
<div class="kpi"><div class="n">{stats['cq_passed']}/{stats['cq_total']}</div><div class="l">CQ 通过</div></div>
</div>
<div class="grid2"><div><h4 style="font-size:14px">推理与校验</h4>
<table><tr><th>检查项</th><th>结果</th></tr>
<tr><td>一致性</td><td><span class="badge b-pass">{str(verify['consistent']).upper()}</span></td></tr>
<tr><td>不交性冲突</td><td>{len(verify['disjoint_violations'])}</td></tr>
<tr><td>不可满足类</td><td>{len(verify['unsatisfiable_classes'])}</td></tr>
<tr><td>硬冲突总数</td><td>{len(verify.get('violations', []))}</td></tr>
<tr><td>开世界待补全提示</td><td>{verify.get('warning_count', 0)}</td></tr>
<tr><td>域/值域隐含类型推断</td><td>{len(verify['domain_range_inferences'])} 条</td></tr>
<tr><td>传递闭包边</td><td>{verify['transitive_closure_edges']}</td></tr>
<tr><td>规则派生事实</td><td>{verify.get('rule_derivations', 0)}</td></tr>
<tr><td>可判定性 lint</td><td>{len(lint_list)}</td></tr></table>
{inj_html}</div>
<div><h4 style="font-size:14px">个体按类族分布</h4><table><tr><th>顶层类族</th><th>个体数</th></tr>
{''.join(f'<tr><td>{E(label.get(k,k))}</td><td>{sum(1 for i in data.get("instances",[]) if any(top_family(x,parent)==k for x in inst_classes(i)))}</td></tr>' for k in sorted(fam_groups))}
</table></div></div></section>

<section id="schema"><h2>二、架构</h2>
<p class="lead">顶层类族及二级子类。命名空间：<code>{E(meta.get('namespace',''))}</code></p>
<div class="svg-box">{class_tree_svg(data)}</div>
<h4 style="font-size:14px;margin:18px 0 8px">对象属性</h4>
<table><tr><th>属性</th><th>中文</th><th>定义域 → 值域</th><th>断言</th><th>特性</th></tr>{obj_prop_rows}</table>
<h4 style="font-size:14px;margin:18px 0 8px">数据属性</h4>
<table><tr><th>属性</th><th>中文</th><th>定义域</th><th>类型</th></tr>{data_prop_rows}</table>
</section>

<section id="classes"><h2>三、类层次（TBox）</h2>
<p class="lead">{stats['classes']} 类 / {stats['subClassOf']} 子类公理 / {stats['disjoint']} 不交公理。⊑ 表示 rdfs:subClassOf。</p>
{''.join(class_groups)}
<h4 style="font-size:14px;margin:18px 0 8px">不交公理</h4><p>{disj_html or '（无）'}</p></section>

<section id="inst"><h2>四、个体浏览器（ABox）</h2>
<div class="filters"><input id="isearch" placeholder="输入名称 / 类 / 数据属性筛选…"></div>
<div class="scroll"><table id="itable"><thead><tr><th>个体</th><th>名称</th><th>类</th><th>数据属性</th></tr></thead>
<tbody>{inst_rows}</tbody></table></div></section>

<section id="rel"><h2>五、关系断言（ABox）</h2>
<p class="lead">共 {stats['role_assertions']} 条三元组断言。</p>
<div class="scroll"><table><thead><tr><th>谓词</th><th>主语</th><th>宾语</th></tr></thead><tbody>{rel_rows}</tbody></table></div></section>

{check_html}

{timeline_html}

<section id="cq"><h2>{cq_no}、能力问题验收</h2>
<p class="lead">用 SPARQL 查询本体回答领域关键问题（{stats['cq_passed']}/{stats['cq_total']} 通过）。</p>
<table><thead><tr><th>编号</th><th>问题</th><th>检验点</th><th>SPARQL</th><th>结果</th><th>判定</th><th>诊断</th></tr></thead>
<tbody>{cq_rows}</tbody></table></section>

<section id="ttl"><h2>{ttl_no}、本体文件（Turtle / OWL 2 DL）</h2>
<p class="lead">完整 Turtle 本体，{len(ttl.splitlines())} 行，可导入 Protégé 或接 owlready2 / HermiT 做完整推理。</p>
<pre>{E(ttl)}</pre></section>
<footer>onto-builder · 领域无关本体工程流水线<br>语料锚定 → TBox → 推理校验 → ABox → DL 推理 → SPARQL 验收 → OWL 导出</footer>
</div>
<script>
document.querySelectorAll('.tab').forEach(function(t){{t.addEventListener('click',function(){{
var box=t.closest('section');box.querySelectorAll('.tab').forEach(function(x){{x.classList.remove('active');}});
box.querySelectorAll('.panel').forEach(function(x){{x.classList.remove('on');}});
t.classList.add('active');var p=box.querySelector('#p-'+t.getAttribute('data-t'));if(p)p.classList.add('on');}});}});
var s=document.getElementById('isearch');if(s){{s.addEventListener('input',function(){{
var q=this.value.trim().toLowerCase();document.querySelectorAll('#itable tbody tr').forEach(function(tr){{
tr.style.display=tr.textContent.toLowerCase().indexOf(q)>-1?'':'none';}});}});}}
var navs=document.querySelectorAll('nav a');window.addEventListener('scroll',function(){{
var cur='';document.querySelectorAll('section[id]').forEach(function(sec){{if(window.scrollY>=sec.offsetTop-80)cur=sec.id;}});
navs.forEach(function(a){{a.style.color=a.getAttribute('href')==='#'+cur?'#4f46e5':'';}});}});
</script></body></html>'''

    dest = os.path.join(out_dir, report_name)
    with open(dest, "w", encoding="utf-8") as f: f.write(HTML)
    print(f"报告生成: {dest} ({len(HTML)} 字符)")
    return dest

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法: python render_report.py <data.json> <output_dir> [report.html]")
        sys.exit(1)
    name = sys.argv[3] if len(sys.argv) > 3 else "report.html"
    render(sys.argv[1], sys.argv[2], name)
