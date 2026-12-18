# -*- coding: utf-8 -*-
"""
onto_engine.py — 领域无关的本体推理与验收引擎（纯标准库）

本模块只实现"机制"，不含任何领域知识。所有领域内容（类、属性、个体、关系、
能力问题）由 data.json 注入。适用于任意领域的 OWL 2 DL 本体构建流水线。

提供的 DL 推理服务：
  - 子类传递（subsumption）与类型物化
  - 概念不交性检测（consistency checking）
  - 属性域/值域类型推断
  - 传递属性闭包
  - 不可满足类检测
  - 极简 SPARQL SELECT（多三元组模式 + 变量联接 + 可选推理）
"""
import re

# ----------------------------------------------------------------------------
# 本体数据模型
# ----------------------------------------------------------------------------
class Ontology:
    def __init__(self, namespace="http://example.org/onto#"):
        self.namespace = namespace
        self.classes = {}            # class -> {parent,label,desc}
        self.object_props = {}       # prop -> {domain,range,label,transitive}
        self.data_props = {}         # prop -> {domain,datatype,label}
        self.subClassOf = []         # (child, parent)
        self.disjointWith = []       # (a, b)
        self.individuals = {}        # ind -> {class,label,data}
        self.role_assertions = []    # (prop, subj, obj)
        self.transitive_props = set()

    # --- 构建 ---
    def add_class(self, c, parent, label=None, desc=None):
        self.classes[c] = {"parent": parent, "label": label or c, "desc": desc or ""}
    def add_prop(self, p, domain, rng, label=None, transitive=False):
        self.object_props[p] = {"domain": domain, "range": rng,
                                "label": label or p, "transitive": transitive}
        if transitive: self.transitive_props.add(p)
    def add_dprop(self, p, domain, datatype, label=None):
        self.data_props[p] = {"domain": domain, "datatype": datatype, "label": label or p}
    def add_sub(self, c, p):
        if p: self.subClassOf.append((c, p))
    def add_disj(self, a, b): self.disjointWith.append((a, b))
    def add_ind(self, i, cls, label=None, data=None):
        self.individuals[i] = {"class": cls, "label": label or i,
                               "data": data or {}, "extra_classes": set()}
    def add_role(self, p, s, o): self.role_assertions.append((p, s, o))

    # --- 查询辅助 ---
    def ancestors(self, c):
        seen, stack = set(), [c]
        while stack:
            x = stack.pop()
            for child, parent in self.subClassOf:
                if child == x and parent and parent not in seen:
                    seen.add(parent); stack.append(parent)
        return seen

    def type_of(self, i):
        rec = self.individuals.get(i)
        if not rec: return set()
        types = {rec["class"]} | rec.get("extra_classes", set())
        out = set(types)
        for c in types: out |= self.ancestors(c)
        return out

    def instances_of(self, cls, reasoning=True):
        return [i for i in self.individuals
                if cls in (self.type_of(i) if reasoning else {self.individuals[i]["class"]})]

    def children_of(self, cls):
        return [c for c, p in self.subClassOf if p == cls]


# ----------------------------------------------------------------------------
# 推理器
# ----------------------------------------------------------------------------
class Reasoner:
    def __init__(self, o): self.o = o

    def check_disjoint_violations(self):
        bad = []
        for ind in self.o.individuals:
            types = self.o.type_of(ind)
            for a, b in self.o.disjointWith:
                if a in types and b in types:
                    bad.append({"individual": ind, "a": a, "b": b})
        return bad

    def unsatisfiable_classes(self):
        bad = []
        for c in self.o.classes:
            anc = self.o.ancestors(c) | {c}
            for a, b in self.o.disjointWith:
                if a in anc and b in anc:
                    bad.append((c, a, b))
        return bad

    def domain_range_inferences(self):
        inf = []
        for prop, s, obj in self.o.role_assertions:
            meta = self.o.object_props.get(prop)
            if not meta: continue
            for ind, side in ((s, "domain"), (obj, "range")):
                cls = meta[side]
                if cls and cls in self.o.classes and cls not in self.o.type_of(ind):
                    inf.append({"individual": ind, "class": cls, "prop": prop, "side": side})
        return inf

    def transitive_closure(self, prop):
        edges = [(s, o) for p, s, o in self.o.role_assertions if p == prop]
        adj = {}
        for s, o in edges: adj.setdefault(s, set()).add(o)
        closure = set()
        for s in adj:
            stack, seen = list(adj[s]), set()
            while stack:
                x = stack.pop()
                if x in seen: continue
                seen.add(x)
                if x != s: closure.add((s, x))
                stack.extend(adj.get(x, ()))
        return closure

    def verify(self):
        dv = self.check_disjoint_violations()
        uc = self.unsatisfiable_classes()
        closure_count = sum(len(self.transitive_closure(p)) for p in self.o.transitive_props)
        return {
            "disjoint_violations": dv,
            "unsatisfiable_classes": uc,
            "domain_range_inferences": self.domain_range_inferences(),
            "transitive_closure_edges": closure_count,
            "consistent": not dv and not uc,
        }


# ----------------------------------------------------------------------------
# Turtle 序列化
# ----------------------------------------------------------------------------
def to_turtle(o):
    L = [f"@prefix : <{o.namespace}> .",
         "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
         "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
         "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .", ""]
    L.append("### TBox: classes")
    for c, m in o.classes.items():
        line = f':{c} a owl:Class ; rdfs:label "{m["label"]}"@zh'
        if m["parent"]: line += f' ; rdfs:subClassOf :{m["parent"]}'
        if m["desc"]: line += f' ; rdfs:comment "{m["desc"]}"@zh'
        L.append(line + " .")
    L.append("\n### TBox: disjoint axioms")
    for a, b in o.disjointWith:
        L.append(f":{a} owl:disjointWith :{b} .")
    L.append("\n### TBox: object properties")
    for p, m in o.object_props.items():
        line = (f':{p} a owl:ObjectProperty ; rdfs:domain :{m["domain"]} ; '
                f'rdfs:range :{m["range"]} ; rdfs:label "{m["label"]}"@zh')
        if m["transitive"]: line += " ; a owl:TransitiveProperty"
        L.append(line + " .")
    L.append("\n### TBox: datatype properties")
    for p, m in o.data_props.items():
        L.append(f':{p} a owl:DatatypeProperty ; rdfs:domain :{m["domain"]} ; '
                 f'rdfs:range {m["datatype"]} ; rdfs:label "{m["label"]}"@zh .')
    L.append("\n### ABox: individuals")
    for i, rec in sorted(o.individuals.items()):
        line = f':{i} a :{rec["class"]} ; rdfs:label "{rec["label"]}"@zh'
        for dp, dv in rec["data"].items():
            safe = str(dv).replace('"', '\\"')
            line += f' ; :{dp} "{safe}"'
        L.append(line + " .")
    L.append("\n### ABox: role assertions")
    for p, s, ob in o.role_assertions:
        L.append(f":{s} :{p} :{ob} .")
    return "\n".join(L)


# ----------------------------------------------------------------------------
# Mini SPARQL SELECT
# ----------------------------------------------------------------------------
_TOK = re.compile(r"(\?\w+|:\w+|a)")

def _parse_patterns(body):
    pats = []
    for stmt in re.split(r"\.\s*", body.strip()):
        toks = _TOK.findall(stmt.strip())
        if len(toks) != 3: continue
        pats.append(tuple(t[1:] if t.startswith(":") else t for t in toks))
    return pats

def materialize(o, include_transitive=True):
    trip = []
    for i, rec in o.individuals.items():
        for c in o.type_of(i): trip.append((i, "a", c))
        for dp, dv in rec["data"].items(): trip.append((i, dp, dv))
    for p, s, ob in o.role_assertions:
        trip.append((s, p, ob))
    if include_transitive:
        for p in o.transitive_props:
            for s, ob in Reasoner(o).transitive_closure(p):
                trip.append((s, p, ob))
    return trip

def sparql_select(o, query, allow_inference=True):
    m = re.search(r"SELECT\s+(.+?)\s+WHERE\s*\{(.*?)\}", query, re.S | re.I)
    if not m: return {"cols": [], "rows": [], "error": "parse failed"}
    cols = [c.strip().lstrip("?") for c in m.group(1).split()]
    pats = _parse_patterns(m.group(2))
    trip = materialize(o, include_transitive=allow_inference)
    bindings = [{}]
    for pat in pats:
        new = []
        for b in bindings:
            for s, p, ob in trip:
                triple = {"s": s, "p": p, "o": ob}
                nb, ok = dict(b), True
                for var, val in zip(("s", "p", "o"), pat):
                    if val.startswith("?"):
                        key = val[1:]
                        if key in nb and nb[key] != triple[var]: ok = False; break
                        nb[key] = triple[var]
                    elif triple[var] != val:
                        ok = False; break
                if ok: new.append(nb)
        bindings = new
    rows = []
    for b in bindings:
        row = [b.get(c, "") for c in cols]
        if all(row): rows.append(row)
    seen, uniq = set(), []
    for r in rows:
        k = tuple(r)
        if k not in seen: seen.add(k); uniq.append(r)
    return {"cols": cols, "rows": uniq}


# ----------------------------------------------------------------------------
# 从 data.json 构建本体（领域无关）
# ----------------------------------------------------------------------------
def build_from_data(data):
    """data: 符合数据契约的 dict。返回 (ontology, verify_result)。"""
    o = Ontology(data.get("meta", {}).get("namespace", "http://example.org/onto#"))
    for c in data.get("classes", []):
        o.add_class(c["id"], c.get("parent"), c.get("label"), c.get("desc"))
    for c in data.get("classes", []):
        o.add_sub(c["id"], c.get("parent"))
    for p in data.get("object_properties", []):
        o.add_prop(p["id"], p["domain"], p["range"], p.get("label"), p.get("transitive", False))
    for p in data.get("data_properties", []):
        o.add_dprop(p["id"], p["domain"], p["datatype"], p.get("label"))
    for a, b in data.get("disjoint", []):
        o.add_disj(a, b)
    for i in data.get("instances", []):
        o.add_ind(i["id"], i["class"], i.get("label"), i.get("data"))
    for p, s, ob in data.get("relations", []):
        o.add_role(p, s, ob)
    return o, Reasoner(o).verify()


def injection_check(o, injection):
    """可选的校验回路演示：叠加一个错误类型断言，检测不交冲突，然后修复。
    injection: {instance, wrong_class, correct_class, reason}
    真实 DL 中一个个体可有多个类型断言，故错误类型以 extra_classes 叠加，
    与正确类型（或其祖先）不交时推理机会检出冲突。"""
    if not injection: return None
    i = injection["instance"]
    if i not in o.individuals: return None
    rec = o.individuals[i]
    original = rec["class"]
    # 注入：叠加错误类型（不覆盖正确类型）
    rec["extra_classes"].add(injection["wrong_class"])
    r = Reasoner(o)
    detected = [v for v in r.check_disjoint_violations() if v["individual"] == i]
    # 修复：移除错误类型，恢复正确类型
    rec["extra_classes"].discard(injection["wrong_class"])
    rec["class"] = injection.get("correct_class", original)
    return {"instance": i, "wrong_class": injection["wrong_class"],
            "wrong_label": injection.get("wrong_label", injection["wrong_class"]),
            "correct_class": rec["class"],
            "correct_label": rec["label"],
            "reason": injection.get("reason", ""),
            "detected": len(detected) > 0,
            "violations": detected,
            "original_class": original}


def accept(o, cqs):
    """能力问题验收。返回逐条结果。"""
    results = []
    for cq in cqs:
        res = sparql_select(o, cq["sparql"], allow_inference=cq.get("inference", True))
        if len(res["cols"]) > 1:
            got = sorted(set(" / ".join(r) for r in res["rows"]))
        else:
            got = sorted(set(r[0] for r in res["rows"]) if res["rows"] else [])
        expected = sorted(cq["expect"])
        results.append({
            "id": cq.get("id", ""), "zh": cq.get("zh", ""),
            "meaning": cq.get("meaning", ""), "sparql": cq["sparql"],
            "cols": res["cols"], "rows": res["rows"],
            "expect": expected, "got": got, "passed": got == expected,
        })
    return results
