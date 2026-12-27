# -*- coding: utf-8 -*-
"""
export_formats.py — 从 data.json 导出多种标准本体格式

用法:
    python scripts/export_formats.py DATA.json OUT_DIR
        [--formats ttl,rdfxml,jsonld,nt,manchester,shacl]

产物:
    ontology.ttl        OWL 2 Turtle（由 onto_engine.to_turtle 生成）
    ontology.rdf        RDF/XML
    ontology.jsonld     JSON-LD
    ontology.nt         N-Triples
    ontology.omn        Manchester 语法（从 data 模型生成）
    shapes.ttl          SHACL 形状（每个有约束的类一个 sh:NodeShape）

依赖: rdflib（rdfxml/jsonld/nt 序列化与 shapes.ttl 校验）
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from rdflib import Graph
except ImportError:  # pragma: no cover
    print("需要 rdflib：pip install rdflib", file=sys.stderr)
    raise

from onto_engine import (build_from_data, to_turtle, NUMERIC_XSD, BOOL_XSD)

ALL_FORMATS = ["ttl", "rdfxml", "jsonld", "nt", "manchester", "shacl"]
FORMAT_ALIASES = {
    "ttl": "ttl", "turtle": "ttl",
    "rdfxml": "rdfxml", "rdf": "rdfxml", "xml": "rdfxml",
    "jsonld": "jsonld", "json-ld": "jsonld", "json": "jsonld",
    "nt": "nt", "ntriples": "nt", "n-triples": "nt",
    "manchester": "manchester", "omn": "manchester",
    "shacl": "shacl", "shapes": "shacl",
}


def _safe_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def _esc(s):
    return (str(s).replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))


def _literal(dp_id, value, dp_map):
    dt = (dp_map.get(dp_id) or {}).get("datatype")
    v = _esc(value)
    if dt in NUMERIC_XSD and re.fullmatch(r"[+-]?\d+(\.\d+)?", str(value)):
        return '"%s"^^%s' % (v, dt)
    if dt in BOOL_XSD and str(value).lower() in ("true", "false", "1", "0"):
        return '"%s"^^%s' % (v, dt)
    return '"%s"' % v


# ----------------------------------------------------------------------------
# Manchester 语法（ontology.omn）
# ----------------------------------------------------------------------------
def _m_restriction(r):
    t, p = r.get("type"), r.get("prop")
    fill, n, ind = r.get("fill"), r.get("n"), r.get("ind")
    if not t or not p:
        return None
    if t == "some":
        return "%s some %s" % (p, fill or "owl:Thing")
    if t == "only":
        return "%s only %s" % (p, fill or "owl:Thing")
    if t == "notSome":
        return "not (%s some %s)" % (p, fill or "owl:Thing")
    if t == "min":
        return ("%s min %d %s" % (p, int(n or 0), fill) if fill
                else "%s min %d" % (p, int(n or 0)))
    if t == "max":
        return ("%s max %d %s" % (p, int(n or 0), fill) if fill
                else "%s max %d" % (p, int(n or 0)))
    if t == "hasValue":
        return "%s value %s" % (p, ind)
    return None


def to_manchester(data):
    """从 data 模型生成 Manchester 语法（合理即可，不依赖外部校验器）。"""
    meta = data.get("meta") or {}
    ns = meta.get("namespace") or "http://example.org/onto#"
    classes = data.get("classes") or []
    ops = data.get("object_properties") or []
    dps = data.get("data_properties") or []
    insts = data.get("instances") or []
    rels = data.get("relations") or []
    dp_map = {p.get("id"): p for p in dps if p.get("id")}

    disj = {}
    for pair in (data.get("disjoint") or []):
        if len(pair) != 2:
            continue
        a, b = pair
        disj.setdefault(a, []).append(b)
        disj.setdefault(b, []).append(a)
    for c in classes:
        cid = c.get("id")
        for b in (c.get("disjoint_with") or []):
            disj.setdefault(cid, []).append(b)
            disj.setdefault(b, []).append(cid)

    L = [
        "Prefix: : <%s>" % ns,
        "Prefix: owl: <http://www.w3.org/2002/07/owl#>",
        "Prefix: rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>",
        "Prefix: rdfs: <http://www.w3.org/2000/01/rdf-schema#>",
        "Prefix: xsd: <http://www.w3.org/2001/XMLSchema#>",
        "",
        "Ontology: <%s>" % ns,
        "",
    ]
    if meta.get("domain"):
        L.append('Annotations: rdfs:label "%s"@zh' % _esc(meta["domain"]))
        L.append("")

    for c in classes:
        cid = c.get("id")
        L.append("Class: %s" % cid)
        ann = []
        if c.get("label"):
            ann.append('rdfs:label "%s"@zh' % _esc(c["label"]))
        if c.get("desc"):
            ann.append('rdfs:comment "%s"@zh' % _esc(c["desc"]))
        if ann:
            L.append("    Annotations: " + ", ".join(ann))
        parents = []
        if c.get("parent"):
            parents.append(c["parent"])
        for p in (c.get("parents") or []):
            if p and p not in parents:
                parents.append(p)
        for p in parents:
            L.append("    SubClassOf: %s" % p)
        for r in (c.get("restrictions") or []):
            expr = _m_restriction(r)
            if expr:
                L.append("    SubClassOf: %s" % expr)
        if c.get("cover"):
            L.append("    SubClassOf: " + " or ".join(c["cover"]))
        equiv = [e for e in (_m_restriction(r) for r in (c.get("equivalent") or [])) if e]
        if c.get("oneOf"):
            equiv.append("{" + ", ".join(c["oneOf"]) + "}")
        if equiv:
            L.append("    EquivalentTo: " + " and ".join(equiv))
        for d in sorted(set(disj.get(cid, []))):
            L.append("    DisjointWith: %s" % d)
        if c.get("hasKey"):
            L.append("    HasKey: " + ", ".join(c["hasKey"]))
        L.append("")

    for p in ops:
        pid = p.get("id")
        L.append("ObjectProperty: %s" % pid)
        ann = []
        if p.get("label"):
            ann.append('rdfs:label "%s"@zh' % _esc(p["label"]))
        if p.get("desc"):
            ann.append('rdfs:comment "%s"@zh' % _esc(p["desc"]))
        if ann:
            L.append("    Annotations: " + ", ".join(ann))
        if p.get("domain"):
            L.append("    Domain: %s" % p["domain"])
        if p.get("range"):
            L.append("    Range: %s" % p["range"])
        subs = p.get("subPropertyOf") or []
        if isinstance(subs, str):
            subs = [subs]
        for s in subs:
            L.append("    SubPropertyOf: %s" % s)
        if p.get("inverse") and p["inverse"] != pid:
            L.append("    InverseOf: %s" % p["inverse"])
        ch = []
        for key, name in (("transitive", "Transitive"), ("symmetric", "Symmetric"),
                          ("asymmetric", "Asymmetric"), ("irreflexive", "Irreflexive"),
                          ("functional", "Functional"),
                          ("inverseFunctional", "InverseFunctional")):
            if p.get(key):
                ch.append(name)
        if ch:
            L.append("    Characteristics: " + ", ".join(ch))
        for chain in (p.get("chains") or []):
            if len(chain) >= 2:
                L.append("    SubPropertyChain: " + " o ".join(chain))
        L.append("")

    for p in dps:
        pid = p.get("id")
        L.append("DataProperty: %s" % pid)
        ann = []
        if p.get("label"):
            ann.append('rdfs:label "%s"@zh' % _esc(p["label"]))
        if ann:
            L.append("    Annotations: " + ", ".join(ann))
        if p.get("domain"):
            L.append("    Domain: %s" % p["domain"])
        if p.get("datatype"):
            L.append("    Range: %s" % p["datatype"])
        if p.get("functional"):
            L.append("    Characteristics: Functional")
        L.append("")

    facts = {}
    for rel in rels:
        if len(rel) == 3:
            p, s, o = rel
            facts.setdefault(s, []).append((p, o))

    for i in insts:
        iid = i.get("id")
        L.append("Individual: %s" % iid)
        ann = []
        if i.get("label"):
            ann.append('rdfs:label "%s"@zh' % _esc(i["label"]))
        if ann:
            L.append("    Annotations: " + ", ".join(ann))
        types = []
        c = i.get("class")
        if isinstance(c, (list, tuple)):
            types.extend([x for x in c if x])
        elif c:
            types.append(c)
        for x in (i.get("classes") or []):
            if x and x not in types:
                types.append(x)
        if types:
            L.append("    Types: " + ", ".join(types))
        for dp, dv in (i.get("data") or {}).items():
            L.append("    Facts: %s %s" % (dp, _literal(dp, dv, dp_map)))
        for p, ob in facts.get(iid, []):
            L.append("    Facts: %s %s" % (p, ob))
        L.append("")

    return "\n".join(L).rstrip() + "\n"


# ----------------------------------------------------------------------------
# SHACL（shapes.ttl）
# ----------------------------------------------------------------------------
def _shacl_restriction(r):
    t, p = r.get("type"), r.get("prop")
    fill, n, ind = r.get("fill"), r.get("n"), r.get("ind")
    if not p:
        return None
    bits = ["sh:path :%s" % p]
    if t == "some":
        bits.append("sh:minCount 1")
        if fill:
            bits.append("sh:class :%s" % fill)
    elif t == "only":
        if not fill:
            return None
        bits.append("sh:class :%s" % fill)
    elif t == "notSome":
        bits.append("sh:maxCount 0")
        if fill:
            bits.append("sh:class :%s" % fill)
    elif t == "min":
        bits.append("sh:minCount %d" % int(n or 0))
        if fill:
            bits.append("sh:class :%s" % fill)
    elif t == "max":
        bits.append("sh:maxCount %d" % int(n or 0))
        if fill:
            bits.append("sh:class :%s" % fill)
    elif t == "hasValue":
        if not ind:
            return None
        bits.append("sh:hasValue :%s" % ind)
    else:
        return None
    return " ; ".join(bits)


def to_shacl(data):
    """生成 SHACL 形状：每个有约束的类一个 sh:NodeShape。"""
    meta = data.get("meta") or {}
    ns = meta.get("namespace") or "http://example.org/onto#"
    classes = data.get("classes") or []
    dps = data.get("data_properties") or []
    class_ids = {c.get("id") for c in classes}

    dp_by_domain = {}
    for p in dps:
        pid, dom, dt = p.get("id"), p.get("domain"), p.get("datatype") or ""
        if pid and dom in class_ids and dt.startswith("xsd:"):
            dp_by_domain.setdefault(dom, []).append((pid, dt))

    L = [
        "@prefix : <%s> ." % ns,
        "@prefix sh: <http://www.w3.org/ns/shacl#> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "",
    ]
    any_shape = False
    for c in classes:
        cid = c.get("id")
        parts = []
        for r in (c.get("restrictions") or []):
            part = _shacl_restriction(r)
            if part:
                parts.append(part)
        for pid, dt in dp_by_domain.get(cid, []):
            parts.append("sh:path :%s ; sh:datatype %s" % (pid, dt))
        if not parts:
            continue
        any_shape = True
        L.append(":%sShape a sh:NodeShape ;" % cid)
        L.append("    sh:targetClass :%s ;" % cid)
        L.append('    rdfs:label "%s" ;' % _esc(c.get("label") or cid))
        for idx, part in enumerate(parts):
            end = " ." if idx == len(parts) - 1 else " ;"
            L.append("    sh:property [ %s ]%s" % (part, end))
        L.append("")
    if not any_shape:
        L.append("# 本数据包没有可映射为 SHACL 的约束")
    return "\n".join(L).rstrip() + "\n"


# ----------------------------------------------------------------------------
# 导出主流程
# ----------------------------------------------------------------------------
def _norm_formats(spec):
    if not spec:
        return list(ALL_FORMATS)
    out = []
    for tok in str(spec).split(","):
        tok = tok.strip().lower()
        if not tok:
            continue
        if tok not in FORMAT_ALIASES:
            raise ValueError("未知导出格式：%s（可选：%s）" % (tok, ", ".join(ALL_FORMATS)))
        f = FORMAT_ALIASES[tok]
        if f not in out:
            out.append(f)
    return out or list(ALL_FORMATS)


def export_all(data_path, out_dir, formats=None):
    """按 formats 导出，返回 [(文件路径, 行数), ...]。"""
    formats = formats or list(ALL_FORMATS)
    with open(data_path, encoding="utf-8") as f:
        data = json.load(f)
    os.makedirs(out_dir, exist_ok=True)
    o, _verify = build_from_data(data)
    ttl = to_turtle(o)
    written = []

    def write(name, text):
        if not text.endswith("\n"):
            text += "\n"
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        written.append((path, len(text.splitlines())))

    if "ttl" in formats:
        write("ontology.ttl", ttl)

    if any(f in formats for f in ("rdfxml", "jsonld", "nt")):
        g = Graph()
        g.parse(data=ttl, format="turtle")
        if "rdfxml" in formats:
            write("ontology.rdf", g.serialize(format="xml"))
        if "jsonld" in formats:
            write("ontology.jsonld", g.serialize(format="json-ld"))
        if "nt" in formats:
            write("ontology.nt", g.serialize(format="nt"))

    if "manchester" in formats:
        write("ontology.omn", to_manchester(data))

    if "shacl" in formats:
        shapes = to_shacl(data)
        Graph().parse(data=shapes, format="turtle")  # 校验合法 Turtle
        write("shapes.ttl", shapes)

    return written


def build_parser():
    p = argparse.ArgumentParser(
        description="从 data.json 导出 Turtle/RDF-XML/JSON-LD/N-Triples/Manchester/SHACL")
    p.add_argument("data", help="输入 data.json")
    p.add_argument("out_dir", help="输出目录")
    p.add_argument("--formats", default=None,
                   help="逗号分隔的导出格式：ttl,rdfxml,jsonld,nt,manchester,shacl（缺省全部）")
    return p


def main(argv=None):
    _safe_console()
    args = build_parser().parse_args(argv)
    try:
        formats = _norm_formats(args.formats)
    except ValueError as e:
        print("[error] %s" % e, file=sys.stderr)
        return 2
    try:
        written = export_all(args.data, args.out_dir, formats)
    except Exception as e:
        print("[error] 导出失败：%s" % e, file=sys.stderr)
        return 2
    for path, lines in written:
        print("[ok] %s  (%d 行)" % (path, lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
