# -*- coding: utf-8 -*-
"""
onto_engine.py — 领域无关的本体推理与验收引擎（纯标准库）

本模块只实现"机制"，不含任何领域知识。所有领域内容（类、属性、个体、关系、
公理、规则、能力问题）由 data.json 注入。适用于任意领域的 OWL 2 DL 本体流水线。

推理服务（OWL 2 DL / SROIQ(D) 语义；假设显式声明，见 Ontology.options）：
  - 子类传递（subsumption）与类型物化（支持多父类）
  - 属性公理：subPropertyOf、inverse、symmetric、asymmetric、irreflexive、
    functional、inverseFunctional、transitive、property chains、
    disjoint properties
  - 类公理：不交、并覆盖公理 C ⊑ A ⊔ B、限制 some / only / notSome /
    min / max / hasValue
  - DL-safe 规则前向物化（变量仅绑定 ABox 显式个体，物化到不动点）
  - 一致性检查（硬冲突）：不交类型、不可满足类、禁止填充者（¬∃）、
    基数超限（≤n）、函数性、非对称/反自反、不交属性、互斥属性组、
    唯一性冲突（同一键多个值）
  - 开世界诊断（非矛盾，提示补全）：some / min / 覆盖 / hasValue 未在 ABox 见证
  - 极简 SPARQL SELECT（多三元组模式 + 变量联接 + inference 开关）
  - 每条推理事实保留推导依据 provenance，可解释
"""
import re

NUMERIC_XSD = {"xsd:integer", "xsd:int", "xsd:long", "xsd:short", "xsd:decimal",
               "xsd:float", "xsd:double", "xsd:nonNegativeInteger", "xsd:positiveInteger"}
BOOL_XSD = {"xsd:boolean"}
RESTRICTION_KINDS = ("some", "only", "notSome", "min", "max", "hasValue")


# ----------------------------------------------------------------------------
# 本体数据模型
# ----------------------------------------------------------------------------
class Ontology:
    def __init__(self, namespace="http://example.org/onto#"):
        self.namespace = namespace
        self.classes = {}            # class -> {parent,parents,label,desc,restrictions,cover,disjoint_with}
        self.object_props = {}       # prop -> {domain,range,label,transitive,subPropertyOf,inverse,...}
        self.data_props = {}         # prop -> {domain,datatype,label,functional}
        self.subClassOf = []         # (child, parent)
        self.disjointWith = []       # (a, b)
        self.disjoint_props = []     # (p, q)
        self.exclusive_groups = []   # {id, members, note}
        self.individuals = {}        # ind -> {class,classes,label,data,extra_classes}
        self.role_assertions = []    # (prop, subj, obj)
        self.transitive_props = set()
        self.rules = []              # {id, body[(kind,...)], head(kind,...), note, enabled}
        self.uniqueness = []         # {id,subject_class,link,key,value,label}
        self.meta = {}
        # 推理假设（可被 data.reasoning 覆盖）
        self.options = {"unique_names": True, "domain_range": True, "all_value": True}
        self._anc_cache = {}
        self._rest_cache = {}
        self._prop_anc_cache = {}
        self._idx_dirty = True
        self._par_adj = {}
        self._child_adj = {}

    # --- 构建 ---
    def add_class(self, c, parent=None, label=None, desc=None,
                  parents=None, restrictions=None, cover=None, disjoint_with=None,
                  equivalent=None, one_of=None, has_key=None):
        allp = []
        if isinstance(parent, (list, tuple)):
            allp = [x for x in parent if x]
        elif parent:
            allp = [parent]
        for p in (parents or []):
            if p and p not in allp:
                allp.append(p)
        dw = list(disjoint_with or [])
        self.classes[c] = {
            "parent": allp[0] if allp else None,
            "parents": allp,
            "label": label or c,
            "desc": desc or "",
            "restrictions": list(restrictions or []),
            "cover": list(cover or []),
            "disjoint_with": dw,
            "equivalent": list(equivalent or []),
            "one_of": list(one_of or []),
            "has_key": list(has_key or []),
        }
        for q in dw:
            pair = (c, q)
            if pair not in self.disjointWith and (q, c) not in self.disjointWith:
                self.disjointWith.append(pair)
        self._anc_cache.clear(); self._rest_cache.clear()

    def add_prop(self, p, domain, rng, label=None, transitive=False, **kw):
        subs = kw.get("subPropertyOf") or []
        if isinstance(subs, str):
            subs = [subs]
        chains = kw.get("chains") or []
        rec = {
            "domain": domain, "range": rng, "label": label or p,
            "transitive": bool(transitive),
            "subPropertyOf": list(subs),
            "inverse": kw.get("inverse"),
            "symmetric": bool(kw.get("symmetric", False)),
            "asymmetric": bool(kw.get("asymmetric", False)),
            "irreflexive": bool(kw.get("irreflexive", False)),
            "functional": bool(kw.get("functional", False)),
            "inverseFunctional": bool(kw.get("inverseFunctional", False)),
            "chains": [list(c) for c in chains if c],
        }
        self.object_props[p] = rec
        if rec["transitive"]:
            self.transitive_props.add(p)
        if rec["symmetric"] and not rec["inverse"]:
            rec["inverse"] = p
        self._prop_anc_cache.clear()

    def add_dprop(self, p, domain, datatype, label=None, **kw):
        self.data_props[p] = {"domain": domain, "datatype": datatype,
                              "label": label or p,
                              "functional": bool(kw.get("functional", False))}

    def add_sub(self, c, p):
        if p:
            self.subClassOf.append((c, p))
            self._idx_dirty = True
            self._anc_cache.clear(); self._rest_cache.clear()

    def add_disj(self, a, b):
        if (a, b) not in self.disjointWith and (b, a) not in self.disjointWith:
            self.disjointWith.append((a, b))

    def add_disj_prop(self, a, b):
        self.disjoint_props.append((a, b))

    def add_exclusive_group(self, gid, members, note=""):
        self.exclusive_groups.append({"id": gid, "members": list(members), "note": note})

    def add_ind(self, i, cls, label=None, data=None, classes=None):
        cl = []
        if isinstance(cls, (list, tuple)):
            cl = [x for x in cls if x]
        elif cls:
            cl = [cls]
        for extra in (classes or []):
            if extra and extra not in cl:
                cl.append(extra)
        self.individuals[i] = {
            "class": cl[0] if cl else None, "classes": cl,
            "label": label or i, "data": data or {}, "extra_classes": set(),
        }

    def add_role(self, p, s, o):
        self.role_assertions.append((p, s, o))

    # --- 索引与查询辅助 ---
    def _ensure_index(self):
        if not self._idx_dirty:
            return
        self._par_adj, self._child_adj = {}, {}
        for child, parent in self.subClassOf:
            self._par_adj.setdefault(child, set()).add(parent)
            self._child_adj.setdefault(parent, set()).add(child)
        self._idx_dirty = False

    def ancestors(self, c):
        if c in self._anc_cache:
            return self._anc_cache[c]
        self._ensure_index()
        out, stack, seen = set(), [c], {c}
        while stack:
            x = stack.pop()
            for p in self._par_adj.get(x, ()):
                if p not in seen:
                    seen.add(p); out.add(p); stack.append(p)
        self._anc_cache[c] = out
        return out

    def is_subclass(self, a, b):
        return a == b or b in self.ancestors(a)

    def restrictions_of(self, c):
        """类 c 的有效限制集合（自身 + 祖先）。"""
        if c in self._rest_cache:
            return self._rest_cache[c]
        out = []
        for x in {c} | self.ancestors(c):
            rec = self.classes.get(x)
            if rec:
                out.extend(rec.get("restrictions") or [])
                out.extend(rec.get("equivalent") or [])
        self._rest_cache[c] = out
        return out

    def cover_of_all(self):
        """所有带并覆盖公理 C ⊑ A ⊔ B 的类。"""
        return [(c, meta["cover"]) for c, meta in self.classes.items()
                if meta.get("cover")]

    def prop_ancestors(self, p):
        """属性 p 的严格超属性集合（subPropertyOf 传递闭包）。"""
        if p in self._prop_anc_cache:
            return self._prop_anc_cache[p]
        out, stack, seen = set(), [p], {p}
        while stack:
            x = stack.pop()
            for q in (self.object_props.get(x, {}).get("subPropertyOf") or []):
                if q not in seen:
                    seen.add(q); out.add(q); stack.append(q)
        self._prop_anc_cache[p] = out
        return out

    def type_of(self, i):
        """不依赖闭包的浅层类型集（声明类 + extra + 祖先）。"""
        rec = self.individuals.get(i)
        if not rec:
            return set()
        base = set(rec.get("classes") or []) | set(rec.get("extra_classes") or [])
        out = set(base)
        for c in base:
            out |= self.ancestors(c)
        return out

    def instances_of(self, cls, reasoning=True):
        return [i for i in self.individuals
                if cls in (self.type_of(i) if reasoning
                           else set(self.individuals[i].get("classes") or []))]

    def children_of(self, cls):
        self._ensure_index()
        return sorted(self._child_adj.get(cls, ()))


# ----------------------------------------------------------------------------
# 推理闭包（类型物化 + 关系物化 + provenance）
# ----------------------------------------------------------------------------
class Closure:
    """一次推理闭包结果：types / rels / prov。构造即执行到不动点。"""

    def __init__(self, ont, use_transitive=True, use_rules=True):
        self.ont = ont
        self.use_transitive = use_transitive
        self.use_rules = use_rules
        self.types = {i: set() for i in ont.individuals}
        self.rels = set()
        self.prov = {}            # ("t", ind, cls) / ("r", p, s, o) -> set(reason str)
        self._build()

    # --- 事实登记 ---
    def _add_type(self, i, c, why):
        if i not in self.types:
            return False
        changed = False
        for x in {c} | self.ont.ancestors(c):
            if x in self.types[i]:
                continue
            self.types[i].add(x)
            self.prov.setdefault(("t", i, x), set()).add(
                why if x == c else "subsumption")
            changed = True
        return changed

    def _add_rel(self, p, s, o, why):
        if s not in self.types or o not in self.types:
            return False
        if (p, s, o) in self.rels:
            return False
        self.rels.add((p, s, o))
        self.prov.setdefault(("r", p, s, o), set()).add(why)
        return True

    # --- 不动点 ---
    def _build(self):
        o = self.ont
        for i, rec in o.individuals.items():
            for c in (rec.get("classes") or []):
                self._add_type(i, c, "asserted")
            for c in (rec.get("extra_classes") or ()):
                self._add_type(i, c, "asserted")
        for p, s, ob in o.role_assertions:
            if s in self.types and ob in self.types:
                self._add_rel(p, s, ob, "asserted")
        # 名义类：owl:oneOf 列举的个体属于该类
        for c, meta in o.classes.items():
            for ind in (meta.get("one_of") or []):
                self._add_type(ind, c, "nominal")
        changed = True
        while changed:
            changed = False
            if self._close_property_axioms(): changed = True
            if self._apply_chains(): changed = True
            if self.use_transitive and self._apply_transitivity(): changed = True
            if self._apply_domain_range(): changed = True
            if self._apply_only_restrictions(): changed = True
            if self._apply_definitions(): changed = True
            if self.use_rules and self._apply_rules(): changed = True

    def _apply_definitions(self):
        """定义类识别：C ≡ ⊓ restrictions 且限制全为正类（some/min/hasValue）时，
        满足全部限制的个体可推出属于 C（充分条件，仅对正限制做闭世界识别）。"""
        o, changed = self.ont, False
        fillers_idx = {}
        for p, s, ob in self.rels:
            fillers_idx.setdefault((p, s), set()).add(ob)
        for c, meta in o.classes.items():
            eq = meta.get("equivalent") or []
            if not eq:
                continue
            if any(r.get("type") not in ("some", "min", "hasValue") for r in eq):
                continue
            for ind in list(self.types):
                if c in self.types[ind]:
                    continue
                ok = True
                for r in eq:
                    p, typ = r.get("prop"), r.get("type")
                    if p not in o.object_props:
                        ok = False; break
                    pool = fillers_idx.get((p, ind), set())
                    fill = r.get("fill")
                    hit = {j for j in pool
                           if fill is None or fill in self.types.get(j, set())}
                    if typ == "some" and not hit:
                        ok = False; break
                    if typ == "min" and len(hit) < r.get("n", 1):
                        ok = False; break
                    if typ == "hasValue" and r.get("ind") not in pool:
                        ok = False; break
                if ok:
                    changed |= self._add_type(ind, c, "definition")

    def _close_property_axioms(self):
        o, changed = self.ont, False
        for p, s, ob in list(self.rels):
            meta = o.object_props.get(p)
            if not meta:
                continue
            for q in o.prop_ancestors(p):
                changed |= self._add_rel(q, s, ob, "subproperty:" + p)
            inv = meta.get("inverse")
            if inv and inv != p:
                changed |= self._add_rel(inv, ob, s, "inverse:" + p)
            if meta.get("symmetric"):
                changed |= self._add_rel(p, ob, s, "symmetric:" + p)
        return changed

    def _apply_chains(self):
        o = self.ont
        chains = []
        for target, meta in o.object_props.items():
            for ch in (meta.get("chains") or []):
                if len(ch) >= 2 and all(c in o.object_props for c in ch):
                    chains.append((target, ch))
        if not chains:
            return False
        byprop = {}
        for p, s, ob in self.rels:
            byprop.setdefault(p, []).append((s, ob))
        changed = False
        for target, chain in chains:
            paths = list(byprop.get(chain[0], ()))
            for nxt in chain[1:]:
                adj = {}
                for s, ob in byprop.get(nxt, ()):
                    adj.setdefault(s, set()).add(ob)
                newp = []
                for s, mid in paths:
                    for ob in adj.get(mid, ()):
                        newp.append((s, ob))
                paths = newp
                if not paths:
                    break
            for s, ob in paths:
                changed |= self._add_rel(target, s, ob, "chain:" + target)
        return changed

    def _apply_transitivity(self):
        o, changed = self.ont, False
        for p in o.transitive_props:
            adj = {}
            for q, s, ob in self.rels:
                if q == p:
                    adj.setdefault(s, set()).add(ob)
            for s in list(adj):
                seen, stack = set(), list(adj[s])
                while stack:
                    x = stack.pop()
                    if x in seen:
                        continue
                    seen.add(x)
                    stack.extend(adj.get(x, ()))
                for x in seen:
                    if x != s:
                        changed |= self._add_rel(p, s, x, "transitive:" + p)
        return changed

    def _apply_domain_range(self):
        o = self.ont
        if not o.options.get("domain_range", True):
            return False
        changed = False
        for p, s, ob in list(self.rels):
            meta = o.object_props.get(p)
            if not meta:
                continue
            d, r = meta.get("domain"), meta.get("range")
            if d and d in o.classes:
                changed |= self._add_type(s, d, "domain:" + p)
            if r and r in o.classes:
                changed |= self._add_type(ob, r, "range:" + p)
        return changed

    def _apply_only_restrictions(self):
        o = self.ont
        if not o.options.get("all_value", True):
            return False
        by_subj = {}
        for (p, s, ob) in self.rels:
            by_subj.setdefault(s, {}).setdefault(p, []).append(ob)
        changed = False
        for i in self.types:
            fillers = by_subj.get(i)
            if not fillers:
                continue
            for c in list(self.types[i]):
                if c not in o.classes:
                    continue
                for r in o.restrictions_of(c):
                    if r.get("type") != "only":
                        continue
                    prop, fill = r.get("prop"), r.get("fill")
                    if not fill or fill not in o.classes:
                        continue
                    for j in fillers.get(prop, ()):
                        changed |= self._add_type(j, fill, "only:" + prop)
        return changed

    def _apply_rules(self):
        o = self.ont
        if not o.rules:
            return False
        rel_by_pred = {}
        for p, s, ob in self.rels:
            rel_by_pred.setdefault(p, []).append((s, ob))
        type_inds = {}
        for i, ts in self.types.items():
            for c in ts:
                type_inds.setdefault(c, set()).add(i)
        changed = False

        def subst(term, b):
            if isinstance(term, str) and term.startswith("?"):
                return b.get(term[1:])
            return term

        for rule in o.rules:
            if not rule.get("enabled", True) or not rule.get("dl_safe", True):
                continue
            bindings = [{}]
            for atom in rule["body"]:
                new = []
                if atom[0] == "class":
                    _, c, var = atom
                    pool = type_inds.get(c, set())
                    for b in bindings:
                        if isinstance(var, str) and var.startswith("?"):
                            k = var[1:]
                            if k in b:
                                if b[k] in pool:
                                    new.append(b)
                            else:
                                for ind in pool:
                                    nb = dict(b); nb[k] = ind; new.append(nb)
                        elif var in pool:
                            new.append(b)
                else:
                    _, p, sv, ov = atom
                    pool = rel_by_pred.get(p, ())
                    for b in bindings:
                        for s, ob in pool:
                            nb, ok = dict(b), True
                            for term, val in ((sv, s), (ov, ob)):
                                if isinstance(term, str) and term.startswith("?"):
                                    k = term[1:]
                                    if k in nb and nb[k] != val:
                                        ok = False; break
                                    nb[k] = val
                                elif term != val:
                                    ok = False; break
                            if ok:
                                new.append(nb)
                bindings = new
                if not bindings:
                    break
            why = "rule:" + str(rule.get("id", ""))
            for b in bindings:
                h = rule["head"]
                if h[0] == "rel":
                    s, ob = subst(h[2], b), subst(h[3], b)
                    if s in self.types and ob in self.types:
                        changed |= self._add_rel(h[1], s, ob, why)
                else:
                    x = subst(h[2], b)
                    if x in self.types:
                        changed |= self._add_type(x, h[1], why)
        return changed


# ----------------------------------------------------------------------------
# 推理器：冲突检出 + 开世界诊断 + 可解释统计
# ----------------------------------------------------------------------------
class Reasoner:
    def __init__(self, o):
        self.o = o
        self._default_closure = None

    def closure(self, use_transitive=True, use_rules=True):
        return Closure(self.o, use_transitive=use_transitive, use_rules=use_rules)

    # --- 兼容旧接口 ---
    def check_disjoint_violations(self, cl=None):
        return self.analyze(cl or self.closure())["disjoint_violations"]

    def unsatisfiable_classes(self, cl=None):
        return self.analyze(cl or self.closure())["unsatisfiable_legacy"]

    def domain_range_inferences(self, cl=None):
        return self.analyze(cl or self.closure())["domain_range_inferences"]

    def transitive_closure(self, prop):
        o = self.o
        edges = [(s, ob) for p, s, ob in o.role_assertions if p == prop]
        adj = {}
        for s, ob in edges:
            adj.setdefault(s, set()).add(ob)
        closure = set()
        for s in adj:
            seen, stack = set(), list(adj[s])
            while stack:
                x = stack.pop()
                if x in seen:
                    continue
                seen.add(x)
                if x != s:
                    closure.add((s, x))
                stack.extend(adj.get(x, ()))
        return closure

    # --- 核心分析 ---
    def analyze(self, cl):
        o = self.o
        self._cl = cl
        violations, warnings, unsat, unsat_legacy = [], [], [], []

        # 1) 不交类型冲突
        disj = [tuple(x) for x in o.disjointWith]
        disjoint_violations = []
        for ind in sorted(cl.types):
            ts = cl.types[ind]
            for a, b in disj:
                if a in ts and b in ts:
                    v = {"kind": "disjoint_types", "individual": ind, "a": a, "b": b}
                    disjoint_violations.append(v)
        violations.extend(disjoint_violations)

        # 2) 不可满足类：不交祖先 + 限制矛盾
        for c in o.classes:
            anc = o.ancestors(c) | {c}
            for a, b in disj:
                if a in anc and b in anc:
                    unsat_legacy.append((c, a, b))
                    unsat.append({"class": c, "reason": "disjoint_ancestors",
                                  "a": a, "b": b})
            reason = self._restriction_class_conflict(c)
            if reason:
                unsat.append({"class": c, "reason": reason})

        # 3) 个体限制检查（硬冲突 / 开世界诊断）
        fillers_idx = {}
        for p, s, ob in cl.rels:
            fillers_idx.setdefault((p, s), set()).add(ob)
        una = o.options.get("unique_names", True)
        for ind in sorted(cl.types):
            seen_r = set()
            for c in sorted(cl.types[ind]):
                for r in o.restrictions_of(c):
                    key = (r.get("prop"), r.get("type"), r.get("fill"),
                           r.get("n"), r.get("ind"))
                    if key in seen_r:
                        continue
                    seen_r.add(key)
                    p = r.get("prop")
                    if p not in o.object_props:
                        continue
                    fill = r.get("fill")
                    typ = r.get("type")
                    pool = fillers_idx.get((p, ind), set())
                    fillers = {j for j in pool
                               if fill is None or fill in cl.types.get(j, set())}
                    if typ == "some":
                        if not fillers:
                            warnings.append({"kind": "some_not_witnessed",
                                             "individual": ind, "class": c,
                                             "prop": p, "fill": fill})
                    elif typ == "notSome":
                        if fillers:
                            violations.append({"kind": "forbidden_filler",
                                               "individual": ind, "class": c,
                                               "prop": p, "fill": fill,
                                               "fillers": sorted(fillers)})
                    elif typ == "min":
                        n = r.get("n", 1)
                        if len(fillers) < n:
                            warnings.append({"kind": "min_not_witnessed",
                                             "individual": ind, "class": c,
                                             "prop": p, "fill": fill,
                                             "need": n, "have": len(fillers)})
                    elif typ == "max" and una:
                        n = r.get("n", 0)
                        if len(fillers) > n:
                            violations.append({"kind": "max_cardinality",
                                               "individual": ind, "class": c,
                                               "prop": p, "fill": fill,
                                               "limit": n,
                                               "fillers": sorted(fillers)})
                    elif typ == "hasValue":
                        target = r.get("ind")
                        if target and (p, ind, target) not in cl.rels:
                            warnings.append({"kind": "hasValue_not_witnessed",
                                             "individual": ind, "class": c,
                                             "prop": p, "value": target})
        # 3b) 并覆盖公理：C ⊑ A ⊔ B 在 ABox 未见证
        for ind in sorted(cl.types):
            for c, members in o.cover_of_all():
                if c in cl.types[ind] and not any(m in cl.types[ind] for m in members):
                    warnings.append({"kind": "cover_not_witnessed",
                                     "individual": ind, "class": c,
                                     "members": members})

        # 4) 属性特性检查
        if o.options.get("unique_names", True):
            for p, meta in o.object_props.items():
                if meta.get("functional"):
                    by_subj = {}
                    for q, s, ob in cl.rels:
                        if q == p:
                            by_subj.setdefault(s, set()).add(ob)
                    for s, objs in by_subj.items():
                        if len(objs) > 1:
                            violations.append({"kind": "functional", "individual": s,
                                               "prop": p, "objects": sorted(objs)})
                if meta.get("inverseFunctional"):
                    by_obj = {}
                    for q, s, ob in cl.rels:
                        if q == p:
                            by_obj.setdefault(ob, set()).add(s)
                    for ob, subs in by_obj.items():
                        if len(subs) > 1:
                            violations.append({"kind": "inverseFunctional",
                                               "individual": ob, "prop": p,
                                               "subjects": sorted(subs)})

        by_pair = {}
        for p, s, ob in cl.rels:
            by_pair.setdefault((s, ob), set()).add(p)
            meta = o.object_props.get(p)
            if not meta:
                continue
            if s == ob:
                if meta.get("irreflexive"):
                    violations.append({"kind": "irreflexive", "individual": s, "prop": p})
                if meta.get("asymmetric"):
                    violations.append({"kind": "asymmetric", "individual": s, "prop": p})
        for p, meta in o.object_props.items():
            if not meta.get("asymmetric"):
                continue
            for q, s, ob in cl.rels:
                if q == p and s != ob and (p, ob, s) in cl.rels and s < ob:
                    violations.append({"kind": "asymmetric", "individual": s,
                                       "prop": p, "other": ob})

        dpairs = set()
        for a, b in o.disjoint_props:
            dpairs.add((a, b)); dpairs.add((b, a))
        if dpairs:
            for (s, ob), props in by_pair.items():
                for a, b in dpairs:
                    if a in props and b in props:
                        violations.append({"kind": "disjoint_property",
                                           "subject": s, "object": ob,
                                           "a": a, "b": b})

        for grp in o.exclusive_groups:
            members = set(grp["members"])
            for (s, ob), props in by_pair.items():
                hit = sorted(members & props)
                if len(hit) > 1:
                    violations.append({"kind": "exclusive_property_group",
                                       "group": grp["id"], "subject": s,
                                       "object": ob, "properties": hit})

        # 5) 唯一性约束（同键不同值冲突，如时空状态定位冲突）
        for u in o.uniqueness:
            link, keyp, valp = u.get("link"), u.get("key"), u.get("value")
            sc = u.get("subject_class")
            states = {}
            for p, s, ob in cl.rels:
                if p == link:
                    states.setdefault(s, []).append(ob)
            key_of, val_of = {}, {}
            for p, s, ob in cl.rels:
                if p == keyp:
                    key_of.setdefault(s, set()).add(ob)
                if p == valp:
                    val_of.setdefault(s, set()).add(ob)
            for subj, sts in states.items():
                if sc and sc not in cl.types.get(subj, set()):
                    continue
                bucket = {}
                for st in sts:
                    for k in key_of.get(st, ()):
                        bucket.setdefault(k, set()).update(val_of.get(st, ()))
                for k, vals in bucket.items():
                    if len(vals) > 1:
                        violations.append({"kind": "uniqueness_conflict",
                                           "constraint": u.get("id", ""),
                                           "subject": subj, "key": k,
                                           "values": sorted(vals)})

        # 5b) 名义类（owl:oneOf）与键约束（owl:hasKey）
        for c, meta in o.classes.items():
            nom = meta.get("one_of") or []
            if nom and una:
                allowed = set(nom)
                for ind in sorted(cl.types):
                    if c in cl.types[ind] and ind not in allowed:
                        violations.append({"kind": "nominal_violation",
                                           "individual": ind, "class": c,
                                           "allowed": sorted(allowed)})
            keys = meta.get("has_key") or []
            if keys and una:
                buckets = {}
                for ind in sorted(cl.types):
                    if c not in cl.types[ind]:
                        continue
                    vals = []
                    for kp in keys:
                        if kp in o.object_props:
                            vs = tuple(sorted(ob for q, s, ob in cl.rels
                                              if q == kp and s == ind))
                        elif kp in o.data_props:
                            v = o.individuals[ind]["data"].get(kp)
                            vs = () if v is None else (str(v),)
                        else:
                            vs = ()
                        vals.append(vs)
                    if all(vals):  # 键值不全的个体不参与比较（开放世界）
                        buckets.setdefault(tuple(vals), []).append(ind)
                for k, inds in buckets.items():
                    if len(inds) > 1:
                        violations.append({"kind": "key_violation", "class": c,
                                           "keys": list(keys), "individuals": inds,
                                           "values": [list(x) for x in k]})

        # 6) 统计 provenance
        counts = {}
        for v in violations:
            counts[v["kind"]] = counts.get(v["kind"], 0) + 1
        dr_inf, trans_edges, rule_edges = [], 0, 0
        for key, whys in cl.prov.items():
            for w in whys:
                if w.startswith("domain:") or w.startswith("range:"):
                    if key[0] == "t":
                        dr_inf.append({"individual": key[1], "class": key[2],
                                       "prop": w.split(":", 1)[1],
                                       "side": w.split(":", 1)[0]})
                elif w.startswith("rule:"):
                    rule_edges += 1
        # 传递闭包边 = 所有传递属性对的数目（含直接断言，与旧版 transitive_closure 语义一致）
        if o.transitive_props:
            trans_edges = sum(1 for p, s, ob in cl.rels if p in o.transitive_props)

        consistent = not violations and not unsat
        return {
            "consistent": consistent,
            "disjoint_violations": disjoint_violations,
            "unsatisfiable_legacy": unsat_legacy,
            "unsatisfiable": unsat,
            "violations": violations,
            "violation_counts": counts,
            "warnings": warnings,
            "domain_range_inferences": dr_inf,
            "transitive_edges": trans_edges,
            "rule_derivations": rule_edges,
        }

    def _restriction_class_conflict(self, c):
        """类级限制矛盾（TBox 不可满足）。返回原因串或 None。"""
        o = self.o
        rs = o.restrictions_of(c)
        for i, r in enumerate(rs):
            for s in rs[i + 1:]:
                kind = None
                if r.get("type") == "some" and s.get("type") == "notSome":
                    pos, neg = r, s
                elif r.get("type") == "notSome" and s.get("type") == "some":
                    pos, neg = s, r
                else:
                    pos, neg = None, None
                if pos is not None:
                    if pos.get("prop") == neg.get("prop"):
                        pf, nf = pos.get("fill"), neg.get("fill")
                        if nf is not None and pf is not None and o.is_subclass(pf, nf):
                            kind = "some_vs_notSome:%s/%s" % (pos.get("prop"), pf)
                        elif nf is None:
                            kind = "some_vs_notSome:%s" % pos.get("prop")
                if kind is None and r.get("type") == "only" and s.get("type") == "some":
                    kind = self._only_some_clash(r, s)
                if kind is None and s.get("type") == "only" and r.get("type") == "some":
                    kind = self._only_some_clash(s, r)
                if kind:
                    return kind
                mn = self._minmax_clash(r, s)
                if mn:
                    return mn
        return None

    def _only_some_clash(self, only, some):
        o = self.o
        if only.get("prop") != some.get("prop"):
            return None
        of, sf = only.get("fill"), some.get("fill")
        if not of or not sf:
            return None
        if of == sf:
            return None  # 兼容，不冲突
        for a, b in o.disjointWith:
            if (o.is_subclass(sf, a) and o.is_subclass(of, b)) or \
               (o.is_subclass(sf, b) and o.is_subclass(of, a)):
                return "only_vs_some:%s/%s⊥%s" % (only.get("prop"), of, sf)
        return None

    def _minmax_clash(self, r, s):
        if r.get("type") not in ("min", "max") or s.get("type") not in ("min", "max"):
            return None
        if r.get("type") == s.get("type"):
            return None
        mn, mx = (r, s) if r["type"] == "min" else (s, r)
        if mn.get("prop") != mx.get("prop"):
            return None
        if mn.get("fill") == mx.get("fill"):
            if (mn.get("n") or 0) > (mx.get("n") or 0):
                return "min>max:%s" % mn.get("prop")
        return None

    def verify(self, cl=None):
        cl = cl or self.closure()
        an = self.analyze(cl)
        warnings = an["warnings"]
        return {
            "consistent": an["consistent"],
            "disjoint_violations": an["disjoint_violations"],
            "unsatisfiable_classes": an["unsatisfiable_legacy"],
            "unsatisfiable_details": an["unsatisfiable"],
            "violations": an["violations"],
            "violation_counts": an["violation_counts"],
            "warnings": warnings,
            "warning_count": len(warnings),
            "warning_counts": _count_by(warnings, "kind"),
            "domain_range_inferences": an["domain_range_inferences"],
            "transitive_closure_edges": an["transitive_edges"],
            "rule_derivations": an["rule_derivations"],
            "inferred_type_facts": sum(1 for k, v in cl.prov.items()
                                       if k[0] == "t" and any(
                                           w not in ("asserted", "subsumption") for w in v)),
        }


def _count_by(items, field):
    out = {}
    for it in items:
        k = it.get(field, "")
        out[k] = out.get(k, 0) + 1
    return out


# ----------------------------------------------------------------------------
# 轻量 SPARQL SELECT（基于闭包物化图）
# ----------------------------------------------------------------------------
def triples_of(cl):
    o = cl.ont
    trip = []
    for i, ts in cl.types.items():
        for c in sorted(ts):
            trip.append((i, "a", c))
        for dp, dv in (o.individuals.get(i, {}).get("data") or {}).items():
            trip.append((i, dp, str(dv)))
    for p, s, ob in sorted(cl.rels):
        trip.append((s, p, ob))
    return trip


def materialize(o, include_transitive=True, closure=None):
    cl = closure or Reasoner(o).closure(use_transitive=include_transitive)
    return triples_of(cl)


_PAT = re.compile(r'([?:\w]+)\s+([?:\w]+)\s+("[^"]*"|[?:\w][^\s{}]*)')


def _parse_patterns(body):
    pats = []
    for s, p, ob in _PAT.findall(body or ""):
        def norm(t):
            if len(t) >= 2 and t[0] == '"' and t[-1] == '"':
                return t[1:-1]
            return t[1:] if t.startswith(":") else t
        if not (s.startswith("?") or s == "a" or s.startswith(":")):
            continue
        pats.append((norm(s), norm(p), norm(ob)))
    return pats


def sparql_select(o, query, allow_inference=True, closure=None):
    m = re.search(r"SELECT\s+(.+?)\s+WHERE\s*\{(.*?)\}", query or "", re.S | re.I)
    if not m:
        return {"cols": [], "rows": [], "error": "parse failed"}
    cols = [c.strip().lstrip("?") for c in m.group(1).split() if c.strip().startswith("?")]
    pats = _parse_patterns(m.group(2))
    cl = closure or Reasoner(o).closure(use_transitive=allow_inference)
    trip = triples_of(cl)
    by_pred = {}
    for t in trip:
        by_pred.setdefault(t[1], []).append(t)
    bindings = [{}]
    for pat in pats:
        new = []
        p_tok = pat[1]
        candidates = by_pred.get(p_tok, ()) if not p_tok.startswith("?") else trip
        for b in bindings:
            for s, p, ob in candidates:
                triple = (s, p, ob)
                nb, ok = dict(b), True
                for var, val in zip(("s", "p", "o"), pat):
                    if val.startswith("?"):
                        key = val[1:]
                        if key in nb and nb[key] != triple[{"s": 0, "p": 1, "o": 2}[var]]:
                            ok = False; break
                        nb[key] = triple[{"s": 0, "p": 1, "o": 2}[var]]
                    elif triple[{"s": 0, "p": 1, "o": 2}[var]] != val:
                        ok = False; break
                if ok:
                    new.append(nb)
        bindings = new
        if not bindings:
            break
    rows = []
    for b in bindings:
        row = [b.get(c, "") for c in cols]
        if all(row):
            rows.append(row)
    seen, uniq = set(), []
    for r in rows:
        k = tuple(r)
        if k not in seen:
            seen.add(k); uniq.append(r)
    return {"cols": cols, "rows": uniq}


# ----------------------------------------------------------------------------
# data.json → Ontology
# ----------------------------------------------------------------------------
def _norm_atom(a):
    """规则原子归一化：关系原子 ('rel', p, s, o) / 类原子 ('class', c, x)。"""
    if isinstance(a, dict):
        if "c" in a:
            return ("class", a.get("c"), a.get("x"))
        if "p" in a:
            return ("rel", a.get("p"), a.get("s"), a.get("o"))
    return None


def _rule_dl_safe(body, head):
    """DL-safe：每个变量必须至少出现在一个关系原子（ABox 原子）中。"""
    bound, used = set(), set()
    for n in body:
        if n and n[0] == "rel":
            for t in n[2:]:
                if isinstance(t, str) and t.startswith("?"):
                    bound.add(t[1:])
    for n in list(body) + [head]:
        if not n:
            continue
        terms = n[2:] if n[0] == "rel" else (n[2],)
        for t in terms:
            if isinstance(t, str) and t.startswith("?"):
                used.add(t[1:])
    return used <= bound


def build_from_data(data):
    """data: 符合数据契约的 dict。返回 (ontology, verify_result)。"""
    o = Ontology(data.get("meta", {}).get("namespace", "http://example.org/onto#"))
    o.options.update({k: v for k, v in (data.get("reasoning") or {}).items()
                      if k in o.options})
    o.meta = dict(data.get("meta", {}))

    for c in data.get("classes", []):
        o.add_class(c["id"], c.get("parent"), c.get("label"), c.get("desc"),
                    parents=c.get("parents"), restrictions=c.get("restrictions"),
                    cover=c.get("cover"), disjoint_with=c.get("disjoint_with"),
                    equivalent=c.get("equivalent"), one_of=c.get("oneOf") or c.get("one_of"),
                    has_key=c.get("hasKey") or c.get("has_key"))
    for c in data.get("classes", []):
        for p in (o.classes.get(c["id"], {}).get("parents") or []):
            o.add_sub(c["id"], p)
    for p in data.get("object_properties", []):
        o.add_prop(p["id"], p.get("domain"), p.get("range"), p.get("label"),
                   p.get("transitive", False),
                   subPropertyOf=p.get("subPropertyOf"), inverse=p.get("inverse"),
                   symmetric=p.get("symmetric", False),
                   asymmetric=p.get("asymmetric", False),
                   irreflexive=p.get("irreflexive", False),
                   functional=p.get("functional", False),
                   inverseFunctional=p.get("inverseFunctional", False),
                   chains=p.get("chains"))
    # 反属性自动对称登记
    for p, meta in o.object_props.items():
        inv = meta.get("inverse")
        if inv and inv in o.object_props and inv != p:
            if not o.object_props[inv].get("inverse"):
                o.object_props[inv]["inverse"] = p
    for p in data.get("data_properties", []):
        o.add_dprop(p["id"], p.get("domain"), p.get("datatype"), p.get("label"),
                    functional=p.get("functional", False))
    for a, b in data.get("disjoint", []):
        o.add_disj(a, b)
    for a, b in data.get("disjoint_properties", []):
        o.add_disj_prop(a, b)
    for grp in data.get("exclusive_property_groups", []):
        o.add_exclusive_group(grp.get("id", ""), grp.get("members", []), grp.get("note", ""))
    for i in data.get("instances", []):
        o.add_ind(i["id"], i.get("class"), i.get("label"), i.get("data"),
                  classes=i.get("classes"))
    for p, s, ob in data.get("relations", []):
        o.add_role(p, s, ob)
    for r in data.get("rules", []):
        body = [_norm_atom(a) for a in (r.get("body") or [])]
        head = _norm_atom(r.get("head"))
        if not body or head is None or any(x is None for x in body):
            continue
        o.rules.append({
            "id": r.get("id", ""), "body": body, "head": head,
            "note": r.get("note", ""),
            "enabled": r.get("enabled", True),
            "dl_safe": _rule_dl_safe(body, head),
        })
    for u in data.get("uniqueness_constraints", []):
        o.uniqueness.append(dict(u))

    cl = Reasoner(o).closure()
    o._closure = cl
    return o, Reasoner(o).verify(cl)


# ----------------------------------------------------------------------------
# 数据包校验（结构错误 / 术语冲突 / 可判定性 lint）
# ----------------------------------------------------------------------------
def _inst_classes(inst):
    """个体声明的类列表（兼容 class 为字符串/数组与 classes 字段）。"""
    c = inst.get("class")
    cs = list(c) if isinstance(c, (list, tuple)) else ([c] if c else [])
    for x in (inst.get("classes") or []):
        if x and x not in cs:
            cs.append(x)
    return [x for x in cs if x]


def validate_data(data):
    """校验 data.json 的结构与可判定性边界。返回 {errors, warnings, lint}。"""
    errors, warnings, lint = [], [], []
    classes = data.get("classes", [])
    ops = data.get("object_properties", [])
    dps = data.get("data_properties", [])
    insts = data.get("instances", [])
    cids = {c.get("id") for c in classes}
    pids = {p.get("id") for p in ops}
    dpids = {p.get("id") for p in dps}
    iids = {i.get("id") for i in insts}

    def err(msg): errors.append(msg)
    def warn(msg): warnings.append(msg)

    for kind, seq in (("class", classes), ("object_property", ops),
                      ("data_property", dps), ("instance", insts)):
        seen = set()
        for item in seq:
            k = item.get("id")
            if not k:
                err("%s 缺少 id：%r" % (kind, item)); continue
            if k in seen:
                err("重复 id（%s）：%s" % (kind, k))
            seen.add(k)
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                warn("id 建议使用字母/数字/下划线（Turtle 安全）：%s" % k)

    # 类层次
    parent_map = {}
    for c in classes:
        ps = []
        if isinstance(c.get("parent"), str) and c["parent"]:
            ps.append(c["parent"])
        for p in (c.get("parents") or []):
            if p and p not in ps:
                ps.append(p)
        for p in ps:
            if p not in cids:
                err("类 %s 的父类未定义：%s" % (c.get("id"), p))
        parent_map[c.get("id")] = ps
    # 环检测
    visiting, done = set(), set()

    def has_cycle(x, path):
        if x in visiting:
            err("类层次存在环：%s" % " -> ".join(path + [x])); return True
        if x in done:
            return False
        visiting.add(x)
        for p in parent_map.get(x, []):
            if p in cids and has_cycle(p, path + [x]):
                visiting.discard(x); return True
        visiting.discard(x); done.add(x)
        return False

    for cid in cids:
        has_cycle(cid, [])

    # 属性
    for p in ops:
        for side in ("domain", "range"):
            if p.get(side) and p[side] not in cids:
                err("对象属性 %s 的 %s 未定义：%s" % (p.get("id"), side, p[side]))
        subs = p.get("subPropertyOf") or []
        if isinstance(subs, str):
            subs = [subs]
        for q in subs:
            if q not in pids:
                err("对象属性 %s 的 subPropertyOf 未定义：%s" % (p.get("id"), q))
        inv = p.get("inverse")
        if inv and inv not in pids:
            err("对象属性 %s 的 inverse 未定义：%s" % (p.get("id"), inv))
        for ch in (p.get("chains") or []):
            if len(ch) < 2:
                err("属性链至少两个角色：%s" % p.get("id"))
            for q in ch:
                if q not in pids:
                    err("属性链中的角色未定义：%s（%s）" % (q, p.get("id")))
    for p in dps:
        if p.get("domain") and p["domain"] not in cids:
            err("数据属性 %s 的 domain 未定义：%s" % (p.get("id"), p["domain"]))
    for a, b in data.get("disjoint", []):
        for x in (a, b):
            if x not in cids:
                err("不交公理引用未定义类：%s" % x)
    for a, b in data.get("disjoint_properties", []):
        for x in (a, b):
            if x not in pids:
                err("不交属性引用未定义属性：%s" % x)
    for grp in data.get("exclusive_property_groups", []):
        for x in grp.get("members", []):
            if x not in pids:
                err("互斥属性组 %s 引用未定义属性：%s" % (grp.get("id"), x))

    # 类限制
    for c in classes:
        for r in (c.get("restrictions") or []):
            t, prop, fill = r.get("type"), r.get("prop"), r.get("fill")
            if t not in RESTRICTION_KINDS:
                err("类 %s 的限制类型不合法：%s" % (c.get("id"), t))
            if prop not in pids:
                err("类 %s 的限制引用未定义对象属性：%s" % (c.get("id"), prop))
            if fill and fill not in cids:
                err("类 %s 的限制引用未定义填充类：%s" % (c.get("id"), fill))
            if t in ("min", "max") and not isinstance(r.get("n"), int):
                err("类 %s 的 %s 限制缺少整数 n" % (c.get("id"), t))
            if t == "hasValue" and r.get("ind") not in iids:
                warn("类 %s 的 hasValue 限制引用未知个体：%s" % (c.get("id"), r.get("ind")))
        for q in (c.get("disjoint_with") or []):
            if q not in cids:
                err("类 %s 的 disjoint_with 引用未定义类：%s" % (c.get("id"), q))
        for m in (c.get("cover") or []):
            if m not in cids:
                err("类 %s 的覆盖公理引用未定义类：%s" % (c.get("id"), m))
        for r in (c.get("equivalent") or []):
            t, prop, fill = r.get("type"), r.get("prop"), r.get("fill")
            if t not in RESTRICTION_KINDS:
                err("类 %s 的等价定义限制类型不合法：%s" % (c.get("id"), t))
            if prop not in pids:
                err("类 %s 的等价定义引用未定义对象属性：%s" % (c.get("id"), prop))
            if fill and fill not in cids:
                err("类 %s 的等价定义引用未定义填充类：%s" % (c.get("id"), fill))
            if t in ("min", "max") and not isinstance(r.get("n"), int):
                err("类 %s 的等价定义 %s 限制缺少整数 n" % (c.get("id"), t))
            if t == "hasValue" and r.get("ind") not in iids:
                warn("类 %s 的等价定义 hasValue 引用未知个体：%s" % (c.get("id"), r.get("ind")))
        for x in (c.get("oneOf") or c.get("one_of") or []):
            if x not in iids:
                err("类 %s 的 oneOf 引用未定义个体：%s" % (c.get("id"), x))
        for kp in (c.get("hasKey") or c.get("has_key") or []):
            if kp not in pids and kp not in dpids:
                err("类 %s 的 hasKey 引用未定义属性：%s" % (c.get("id"), kp))

    # 个体与关系
    for i in insts:
        cs = _inst_classes(i)
        for c in cs:
            if c not in cids:
                err("个体 %s 的类未定义：%s" % (i.get("id"), c))
        for dp, dv in (i.get("data") or {}).items():
            if dp not in dpids:
                warn("个体 %s 使用了未声明的数据属性：%s" % (i.get("id"), dp))
                continue
            dt = next((p.get("datatype") for p in dps if p.get("id") == dp), None)
            if dt in NUMERIC_XSD and not re.fullmatch(r"[+-]?\d+(\.\d+)?", str(dv)):
                warn("个体 %s 的 %s=%r 不符合 %s 的词法形式" % (i.get("id"), dp, dv, dt))
            if dt in BOOL_XSD and str(dv).lower() not in ("true", "false", "1", "0"):
                warn("个体 %s 的 %s=%r 不符合 xsd:boolean" % (i.get("id"), dp, dv))
    for rel in data.get("relations", []):
        if len(rel) != 3:
            err("关系断言必须是三元组：%r" % (rel,)); continue
        p, s, ob = rel
        if p not in pids:
            err("关系断言引用未定义对象属性：%s" % p)
        for x in (s, ob):
            if x not in iids:
                warn("关系断言引用未知个体：%s" % x)

    # 规则
    for r in data.get("rules", []):
        body = [_norm_atom(a) for a in (r.get("body") or [])]
        head = _norm_atom(r.get("head"))
        rid = r.get("id", "?")
        if head is None or any(x is None for x in body):
            err("规则 %s 的原子格式不合法（应为 {p,s,o} 或 {c,x}）" % rid); continue
        for n in body + [head]:
            if n[0] == "rel":
                if n[1] not in pids:
                    err("规则 %s 引用未定义对象属性：%s" % (rid, n[1]))
            else:
                if n[1] not in cids:
                    err("规则 %s 引用未定义类：%s" % (rid, n[1]))
        if not _rule_dl_safe(body, head):
            lint.append({"kind": "rule_not_dl_safe", "rule": rid,
                         "detail": "存在只出现在类原子中的变量或头部存在未绑定变量；"
                                   "该规则不可物化（违反 DL-safe），已禁用"})

    # 唯一性约束
    for u in data.get("uniqueness_constraints", []):
        uid = u.get("id", "?")
        for f in ("link", "key", "value"):
            if u.get(f) not in pids:
                err("唯一性约束 %s 的 %s 未定义对象属性：%s" % (uid, f, u.get(f)))
        if u.get("subject_class") and u["subject_class"] not in cids:
            err("唯一性约束 %s 的 subject_class 未定义：%s" % (uid, u["subject_class"]))

    # 术语冲突（同名异义）
    labels = {}
    for kind, seq in (("class", classes), ("object_property", ops),
                      ("data_property", dps)):
        for item in seq:
            lb = item.get("label")
            if lb:
                labels.setdefault(lb, set()).add(item.get("id"))
    for lb, ids in labels.items():
        if len(ids) > 1:
            warn("术语冲突（同名异义）：label「%s」对应多个 id %s" % (lb, sorted(ids)))

    # 可判定性 lint：SROIQ 简单角色限制
    simple = _simple_roles(data, classes, ops)
    for c in classes:
        for r in (c.get("restrictions") or []):
            if r.get("type") in ("min", "max") and r.get("prop") not in simple:
                lint.append({"kind": "simple_role_violation", "class": c.get("id"),
                             "prop": r.get("prop"),
                             "detail": "数量约束只允许简单角色；该属性为传递/复合角色，"
                                       "越出 SROIQ 可判定片段（应另设非传递的直接属性）"})
    for a, b in data.get("disjoint_properties", []):
        for x in (a, b):
            if x in pids and x not in simple:
                lint.append({"kind": "simple_role_violation", "prop": x,
                             "detail": "属性不交只允许简单角色"})
    # OWL 2 DL 全局限制：反对称/反自反/函数/逆函数公理也只允许简单角色
    for p in ops:
        pid = p.get("id")
        if pid not in simple:
            for key, zh in (("asymmetric", "反对称"), ("irreflexive", "反自反"),
                            ("functional", "函数"), ("inverseFunctional", "逆函数")):
                if p.get(key):
                    lint.append({"kind": "simple_role_violation", "prop": pid,
                                 "axiom": key,
                                 "detail": "%s公理只允许简单角色（OWL 2 DL 全局限制）；"
                                           "该属性为传递或链复合角色，应把公理移到非传递的"
                                           "直接子属性，或降级为外部约束" % zh})

    # 可判定性 lint：profile 边界（meta.profile = DL/EL/QL/RL，默认 DL 不限制）
    lint.extend(_profile_lint(data, classes, ops, dps))

    # CQ 基本核查
    for cq in data.get("competency_questions", []):
        if not cq.get("sparql"):
            err("能力问题 %s 缺少 sparql" % cq.get("id"))
        # 数据属性查询的期望值是字面量而非个体 id：可用 expect_literal 显式声明跳过
        if not cq.get("expect_literal"):
            for x in (cq.get("expect") or []):
                if x not in iids:
                    warn("CQ %s 的期望答案不在个体集合中：%s" % (cq.get("id"), x))
    return {"errors": errors, "warnings": warnings, "lint": lint}


def _profile_lint(data, classes, ops, dps):
    """OWL 2 profile 边界的保守 lint（建议性，不阻止构建）。
    meta.profile: "DL"（默认，不限制）/ "EL" / "QL" / "RL"。"""
    profile = str((data.get("meta") or {}).get("profile") or "DL").upper()
    if profile == "DL":
        return []
    out = []

    def bad(kind, detail):
        out.append({"kind": "profile_violation", "profile": profile,
                    "construct": kind, "detail": detail})

    def restr_types(c):
        rs = list(c.get("restrictions") or []) + list(c.get("equivalent") or [])
        return rs

    if profile == "EL":
        for c in classes:
            for r in restr_types(c):
                if r.get("type") in ("only", "notSome", "max"):
                    bad("restriction", "EL 不支持 %s 限制（类 %s）" % (r.get("type"), c.get("id")))
            if c.get("cover"):
                bad("cover", "EL 不支持并覆盖公理（类 %s）" % c.get("id"))
            if c.get("oneOf") or c.get("one_of"):
                bad("oneOf", "EL 不支持名义类（类 %s）" % c.get("id"))
        for p in ops:
            for k, zh in (("inverse", "逆属性"), ("symmetric", "对称"),
                          ("asymmetric", "反对称"), ("irreflexive", "反自反"),
                          ("functional", "函数"), ("inverseFunctional", "逆函数")):
                if p.get(k):
                    bad(k, "EL 不支持%s公理（属性 %s）" % (zh, p.get("id")))
        if data.get("disjoint_properties"):
            bad("disjoint_properties", "EL 不支持属性不交")
    elif profile == "QL":
        for p in ops:
            for k, zh in (("transitive", "传递"), ("functional", "函数"),
                          ("inverseFunctional", "逆函数"), ("asymmetric", "反对称"),
                          ("irreflexive", "反自反")):
                if p.get(k):
                    bad(k, "QL 不支持%s公理（属性 %s）" % (zh, p.get("id")))
            if p.get("chains"):
                bad("chains", "QL 不支持属性链（属性 %s）" % p.get("id"))
        for c in classes:
            for r in restr_types(c):
                if r.get("type") in ("only", "notSome"):
                    bad("restriction", "QL 不支持 %s 限制（类 %s）" % (r.get("type"), c.get("id")))
                if r.get("type") in ("min", "max") and (r.get("n") or 0) > 1:
                    bad("restriction", "QL 数量约束只允许 0/1（类 %s）" % c.get("id"))
            if c.get("cover"):
                bad("cover", "QL 不支持并覆盖公理（类 %s）" % c.get("id"))
            if c.get("oneOf") or c.get("one_of"):
                bad("oneOf", "QL 不支持名义类（类 %s）" % c.get("id"))
    elif profile == "RL":
        for c in classes:
            for r in restr_types(c):
                if r.get("type") in ("only", "notSome"):
                    bad("restriction", "RL 不支持 %s 限制（类 %s）" % (r.get("type"), c.get("id")))
                if r.get("type") in ("min", "max") and (r.get("n") or 0) > 1:
                    bad("restriction", "RL 数量约束只允许 0/1（类 %s）" % c.get("id"))
            if c.get("cover"):
                bad("cover", "RL 不支持并覆盖公理（类 %s）" % c.get("id"))
            if c.get("oneOf") or c.get("one_of"):
                bad("oneOf", "RL 不支持名义类（类 %s）" % c.get("id"))
    return out


def _simple_roles(data, classes, ops):
    """SROIQ 简单角色集合：非传递、非链目标、且不存在非简单子角色。"""
    nonsimple = set()
    for p in ops:
        if p.get("transitive"):
            nonsimple.add(p.get("id"))
        for ch in (p.get("chains") or []):
            nonsimple.add(p.get("id"))
    # 子角色闭包：若 S 非简单且 S ⊑ R，则 R 也非简单；逆角色保持非简单性
    supers = {p.get("id"): (p.get("subPropertyOf") or []) for p in ops}
    invs = {p.get("id"): p.get("inverse") for p in ops}
    changed = True
    while changed:
        changed = False
        for pid in list(supers):
            if pid in nonsimple:
                for sup in supers[pid]:
                    if sup not in nonsimple:
                        nonsimple.add(sup); changed = True
        for pid, inv in invs.items():
            if inv and ((pid in nonsimple) != (inv in nonsimple)):
                nonsimple.add(pid); nonsimple.add(inv); changed = True
    return {p.get("id") for p in ops} - nonsimple


# ----------------------------------------------------------------------------
# Turtle 序列化（OWL 2 DL）
# ----------------------------------------------------------------------------
def _ttl(s):
    return (str(s).replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))


def _ttl_literal(datatype, value):
    v = _ttl(value)
    if datatype in NUMERIC_XSD and re.fullmatch(r"[+-]?\d+(\.\d+)?", str(value)):
        return '"%s"^^%s' % (v, datatype)
    if datatype in BOOL_XSD and str(value).lower() in ("true", "false", "1", "0"):
        return '"%s"^^%s' % (v, datatype)
    return '"%s"' % v


def _ttl_restriction(r):
    t, p, fill = r.get("type"), r.get("prop"), r.get("fill")
    n = r.get("n")
    if t == "some":
        return ('[ a owl:Restriction ; owl:onProperty :%s ; '
                'owl:someValuesFrom :%s ]' % (p, fill or "owl:Thing"))
    if t == "only":
        return ('[ a owl:Restriction ; owl:onProperty :%s ; '
                'owl:allValuesFrom :%s ]' % (p, fill or "owl:Thing"))
    if t == "notSome":
        return ('[ a owl:Class ; owl:complementOf [ a owl:Restriction ; '
                'owl:onProperty :%s ; owl:someValuesFrom :%s ] ]'
                % (p, fill or "owl:Thing"))
    if t in ("min", "max"):
        kw = "owl:min" if t == "min" else "owl:max"
        if fill:
            return ('[ a owl:Restriction ; owl:onProperty :%s ; '
                    '%sQualifiedCardinality "%d"^^xsd:nonNegativeInteger ; '
                    'owl:onClass :%s ]' % (p, kw, int(n or 0), fill))
        return ('[ a owl:Restriction ; owl:onProperty :%s ; '
                '%sCardinality "%d"^^xsd:nonNegativeInteger ]'
                % (p, kw, int(n or 0)))
    if t == "hasValue":
        return ('[ a owl:Restriction ; owl:onProperty :%s ; '
                'owl:hasValue :%s ]' % (p, r.get("ind")))
    return None


def to_turtle(o):
    L = ["@prefix : <%s> ." % o.namespace,
         "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
         "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .",
         "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
         "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .", ""]
    meta = o.meta or {}
    ont_line = "<%s> a owl:Ontology" % o.namespace
    if meta.get("domain"):
        ont_line += ' ; rdfs:label "%s"@zh' % _ttl(meta["domain"])
    if meta.get("description"):
        ont_line += ' ; rdfs:comment "%s"@zh' % _ttl(meta["description"])
    if meta.get("source_label"):
        src = str(meta["source_label"])
        if not src.startswith("语料来源"):
            src = "语料来源：" + src
        ont_line += ' ; rdfs:comment "%s"@zh' % _ttl(src)
    L.append(ont_line + " .")

    L.append("\n### TBox: classes")
    for c, m in o.classes.items():
        parts = [":%s a owl:Class" % c, 'rdfs:label "%s"@zh' % _ttl(m["label"])]
        parents = m.get("parents") or ([m["parent"]] if m.get("parent") else [])
        if parents:
            parts.append("rdfs:subClassOf " + ", ".join(":" + x for x in parents))
        if m.get("desc"):
            parts.append('rdfs:comment "%s"@zh' % _ttl(m["desc"]))
        L.append(" ; ".join(parts) + " .")

    L.append("\n### TBox: class axioms (restrictions / coverage)")
    for c, m in o.classes.items():
        for r in (m.get("restrictions") or []):
            expr = _ttl_restriction(r)
            if expr:
                L.append(":%s rdfs:subClassOf %s ." % (c, expr))
        if m.get("cover"):
            L.append(":%s rdfs:subClassOf [ a owl:Class ; owl:unionOf ( %s ) ] ."
                     % (c, " ".join(":" + x for x in m["cover"])))
        eq = m.get("equivalent") or []
        if eq:
            exprs = [_ttl_restriction(r) for r in eq]
            exprs = [e for e in exprs if e]
            if len(exprs) == 1:
                L.append(":%s owl:equivalentClass %s ." % (c, exprs[0]))
            elif exprs:
                L.append(":%s owl:equivalentClass [ a owl:Class ; owl:intersectionOf ( %s ) ] ."
                         % (c, " ".join(exprs)))
        if m.get("one_of"):
            L.append(":%s owl:oneOf ( %s ) ."
                     % (c, " ".join(":" + x for x in m["one_of"])))
        if m.get("has_key"):
            L.append(":%s owl:hasKey ( %s ) ."
                     % (c, " ".join(":" + x for x in m["has_key"])))

    L.append("\n### TBox: disjoint axioms")
    for a, b in o.disjointWith:
        L.append(":%s owl:disjointWith :%s ." % (a, b))
    for a, b in o.disjoint_props:
        L.append(":%s owl:propertyDisjointWith :%s ." % (a, b))

    L.append("\n### TBox: object properties")
    for p, m in o.object_props.items():
        types = ["owl:ObjectProperty"]
        if m.get("transitive"):
            types.append("owl:TransitiveProperty")
        if m.get("symmetric"):
            types.append("owl:SymmetricProperty")
        if m.get("asymmetric"):
            types.append("owl:AsymmetricProperty")
        if m.get("irreflexive"):
            types.append("owl:IrreflexiveProperty")
        if m.get("functional"):
            types.append("owl:FunctionalProperty")
        if m.get("inverseFunctional"):
            types.append("owl:InverseFunctionalProperty")
        parts = [":%s a %s" % (p, ", ".join(types)),
                 'rdfs:label "%s"@zh' % _ttl(m["label"])]
        if m.get("domain"):
            parts.append("rdfs:domain :%s" % m["domain"])
        if m.get("range"):
            parts.append("rdfs:range :%s" % m["range"])
        if m.get("subPropertyOf"):
            parts.append("rdfs:subPropertyOf " +
                         ", ".join(":" + x for x in m["subPropertyOf"]))
        if m.get("inverse") and m["inverse"] != p:
            parts.append("owl:inverseOf :%s" % m["inverse"])
        L.append(" ; ".join(parts) + " .")
        for ch in (m.get("chains") or []):
            if len(ch) >= 2:
                L.append(":%s owl:propertyChainAxiom ( %s ) ."
                         % (p, " ".join(":" + x for x in ch)))

    L.append("\n### TBox: datatype properties")
    for p, m in o.data_props.items():
        types = ["owl:DatatypeProperty"]
        if m.get("functional"):
            types.append("owl:FunctionalProperty")
        parts = [":%s a %s" % (p, ", ".join(types)),
                 'rdfs:label "%s"@zh' % _ttl(m["label"])]
        if m.get("domain"):
            parts.append("rdfs:domain :%s" % m["domain"])
        if m.get("datatype"):
            parts.append("rdfs:range %s" % m["datatype"])
        L.append(" ; ".join(parts) + " .")

    if o.rules:
        L.append("\n### Rules (external layer: DL-safe forward materialization; "
                 "not OWL axioms)")
        for r in o.rules:
            body = " ∧ ".join((":%s" % n[1]) if n[0] == "class" else
                              "(%s %s %s)" % (n[1], n[2], n[3]) for n in r["body"])
            h = r["head"]
            head = (":%s" % h[1]) if h[0] == "class" else "%s(%s, %s)" % (h[1], h[2], h[3])
            L.append("# %s: %s -> %s%s" % (r.get("id", ""), body, head,
                                           "" if r.get("dl_safe", True) else " [NOT DL-safe]"))

    if o.exclusive_groups:
        L.append("\n### Exclusive property groups (external constraints: "
                 "at most one member per (subject, object); not OWL axioms)")
        for grp in o.exclusive_groups:
            L.append("# %s: %s%s" % (
                grp.get("id", ""), " | ".join(grp.get("members", [])),
                ("  —— " + grp["note"]) if grp.get("note") else ""))

    if o.uniqueness:
        L.append("\n### Key constraints (external: same key must not map to "
                 "two values; not OWL axioms)")
        for u in o.uniqueness:
            L.append("# %s: %s -[%s]-> state, key %s, value %s%s" % (
                u.get("id", ""), u.get("subject_class") or "任意主体",
                u.get("link", ""), u.get("key", ""), u.get("value", ""),
                ("  —— " + u["label"]) if u.get("label") else ""))

    L.append("\n### ABox: individuals")
    for i, rec in sorted(o.individuals.items()):
        cl = rec.get("classes") or ([rec["class"]] if rec.get("class") else [])
        parts = [":%s a %s" % (i, ", ".join(":" + x for x in cl) or "owl:Thing"),
                 'rdfs:label "%s"@zh' % _ttl(rec["label"])]
        for dp, dv in rec["data"].items():
            dt = (o.data_props.get(dp) or {}).get("datatype")
            parts.append(":%s %s" % (dp, _ttl_literal(dt, dv)))
        L.append(" ; ".join(parts) + " .")

    L.append("\n### ABox: role assertions")
    for p, s, ob in o.role_assertions:
        L.append(":%s :%s :%s ." % (s, p, ob))
    return "\n".join(L)


# ----------------------------------------------------------------------------
# 修复回路演示 + 能力问题验收
# ----------------------------------------------------------------------------
def injection_check(o, injection):
    """校验回路演示：叠加错误类型断言 → 检出冲突 → 修复 → 复验。
    injection: {instance, wrong_class, correct_class, reason, wrong_label}"""
    if not injection:
        return None
    i = injection["instance"]
    if i not in o.individuals:
        return None
    rec = o.individuals[i]
    original = list(rec.get("classes") or [])
    rec["extra_classes"].add(injection["wrong_class"])
    try:
        cl = Reasoner(o).closure(use_rules=False)
        detected = [v for v in Reasoner(o).check_disjoint_violations(cl)
                    if v["individual"] == i]
    finally:
        rec["extra_classes"].discard(injection["wrong_class"])
        if injection.get("correct_class"):
            # 修复：把错误类替换为正确类，保留其余已声明的类（支持多类型个体）
            fixed = [c for c in (rec.get("classes") or [])
                     if c != injection["wrong_class"]]
            if injection["correct_class"] not in fixed:
                fixed.append(injection["correct_class"])
            rec["classes"] = fixed
            rec["class"] = fixed[0]
    correct = injection.get("correct_class") or rec.get("class")
    cm = o.classes.get(correct) or {}
    return {"instance": i, "wrong_class": injection["wrong_class"],
            "wrong_label": injection.get("wrong_label", injection["wrong_class"]),
            "correct_class": correct,
            "correct_label": cm.get("label") or correct,
            "reason": injection.get("reason", ""),
            "detected": len(detected) > 0,
            "violations": detected,
            "original_class": original[0] if original else rec.get("class")}


def accept(o, cqs, full_closure=None, direct_closure=None):
    """能力问题验收。inference=False 时只用不含传递闭包的闭包。"""
    results = []
    need_full = any(cq.get("inference", True) for cq in cqs)
    full = full_closure
    if need_full and full is None:
        full = Reasoner(o).closure(use_transitive=True)
    direct = direct_closure
    for cq in cqs:
        use_inf = cq.get("inference", True)
        if use_inf:
            cl = full
        else:
            if direct is None:
                direct = Reasoner(o).closure(use_transitive=False)
            cl = direct
        res = sparql_select(o, cq["sparql"], allow_inference=use_inf, closure=cl)
        if len(res["cols"]) > 1:
            got = sorted(set(" / ".join(r) for r in res["rows"]))
        else:
            got = sorted(set(r[0] for r in res["rows"]) if res["rows"] else [])
        expected = sorted(cq["expect"])
        missing = sorted(set(expected) - set(got))
        extra = sorted(set(got) - set(expected))
        results.append({
            "id": cq.get("id", ""), "zh": cq.get("zh", ""),
            "meaning": cq.get("meaning", ""), "sparql": cq["sparql"],
            "cols": res["cols"], "rows": res["rows"],
            "expect": expected, "got": got, "passed": got == expected,
            "missing": missing, "extra": extra,
        })
    return results
