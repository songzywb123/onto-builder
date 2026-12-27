# -*- coding: utf-8 -*-
"""
import_rdf.py — 把标准 RDF/OWL 文件导入为 onto-builder 的 data.json 契约

用法:
    python scripts/import_rdf.py INPUT [OUT.json] [--format turtle|xml|json-ld|nt]
        [--namespace URI] [--domain TEXT] [--follow-imports] [--verify]

支持范围:
  - 类层次（rdfs:subClassOf，多父类）、owl:disjointWith / owl:AllDisjointClasses
  - 类限制（some / only / min / max / hasValue / complementOf→notSome）、
    owl:equivalentClass 中的限制 / intersectionOf 限制、owl:oneOf、owl:hasKey
  - 对象属性（domain/range、subPropertyOf、inverseOf、传递/对称/反对称/反自反/
    函数/逆函数、propertyChainAxiom、propertyDisjointWith）
  - 数据属性（domain、xsd range、functional）
  - 命名个体（rdf:type、rdfs:label、数据属性断言、对象属性断言）
  - owl:imports 本地文件递归合并（--follow-imports），远程 URL 跳过并告警

依赖: rdflib（仅导入阶段需要；onto_engine 仍为纯标准库）
"""
import argparse
import hashlib
import json
import os
import re
import sys
from urllib.parse import urlparse, unquote

try:
    from rdflib import Graph, URIRef, BNode, Literal
    from rdflib.namespace import RDF, RDFS, OWL, XSD
except ImportError:  # pragma: no cover
    print("需要 rdflib：pip install rdflib", file=sys.stderr)
    raise

STANDARD_PREFIXES = (
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "http://www.w3.org/2000/01/rdf-schema#",
    "http://www.w3.org/2002/07/owl#",
    "http://www.w3.org/2001/XMLSchema#",
    "http://www.w3.org/XML/1998/namespace",
)
ANNOTATION_PREFIXES = (
    "http://www.w3.org/2004/02/skos/core#",
    "http://purl.org/dc/elements/1.1/",
    "http://purl.org/dc/terms/",
    "http://xmlns.com/foaf/0.1/",
)
EXT_FORMATS = {
    ".ttl": "turtle", ".turtle": "turtle", ".n3": "n3",
    ".rdf": "xml", ".owl": "xml", ".xml": "xml",
    ".jsonld": "json-ld", ".json-ld": "json-ld", ".json": "json-ld",
    ".nt": "nt", ".ntriples": "nt",
}
FORMAT_ALIASES = {
    "turtle": "turtle", "ttl": "turtle", "n3": "n3",
    "xml": "xml", "rdf": "xml", "rdfxml": "xml", "owl": "xml",
    "json-ld": "json-ld", "jsonld": "json-ld", "json": "json-ld",
    "nt": "nt", "ntriples": "nt",
}
CHARACTERISTICS = (
    (OWL.TransitiveProperty, "transitive"),
    (OWL.SymmetricProperty, "symmetric"),
    (OWL.AsymmetricProperty, "asymmetric"),
    (OWL.IrreflexiveProperty, "irreflexive"),
    (OWL.FunctionalProperty, "functional"),
    (OWL.InverseFunctionalProperty, "inverseFunctional"),
)


# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def default_warn(msg):
    print("[warn] " + msg, file=sys.stderr)


def _safe_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def _is_standard(uri):
    s = str(uri)
    return any(s.startswith(p) for p in STANDARD_PREFIXES)


def _is_annotation(uri):
    s = str(uri)
    return any(s.startswith(p) for p in ANNOTATION_PREFIXES)


def _split_ns(uri):
    s = str(uri)
    if "#" in s:
        i = s.rindex("#") + 1
        return s[:i], s[i:]
    i = s.rfind("/") + 1
    return s[:i], s[i:]


def _file_uri_to_path(uri_str):
    parsed = urlparse(uri_str)
    if parsed.scheme != "file":
        return uri_str
    path = unquote(parsed.path)
    if re.match(r"^/[A-Za-z]:", path):
        path = path[1:]
    return os.path.normpath(path)


def _import_uri_to_path(uri_str, base_dir):
    """把 owl:imports 目标解析为本地路径；远程/不支持的 scheme 返回 (None, 原因)。"""
    parsed = urlparse(uri_str)
    if parsed.scheme in ("http", "https", "ftp"):
        return None, "remote URL"
    if parsed.scheme == "file":
        return _file_uri_to_path(uri_str), None
    if parsed.scheme == "":
        return os.path.normpath(os.path.join(base_dir, unquote(uri_str))), None
    return None, "unsupported scheme: %s" % parsed.scheme


def _format_candidates(path, fmt=None):
    if fmt:
        f = FORMAT_ALIASES.get(str(fmt).lower(), str(fmt).lower())
        return [f]
    ext = os.path.splitext(path)[1].lower()
    cands = []
    primary = EXT_FORMATS.get(ext)
    if primary:
        cands.append(primary)
    for f in ("turtle", "xml", "json-ld", "nt"):
        if f not in cands:
            cands.append(f)
    return cands


def parse_rdf_file(path, fmt=None):
    """按指定格式或自动探测解析 RDF 文件，返回 (Graph, 实际格式)。"""
    errors = []
    for f in _format_candidates(path, fmt):
        g = Graph()
        try:
            g.parse(path, format=f)
            return g, f
        except Exception as e:
            errors.append("%s: %s" % (f, e))
    raise RuntimeError("无法解析 RDF 文件 %s（%s）" % (path, "; ".join(errors)))


def load_with_imports(path, fmt=None, follow=False, warn=None):
    warn = warn or default_warn
    g, _ = parse_rdf_file(path, fmt)
    if not follow:
        return g
    visited = {os.path.normcase(os.path.realpath(path))}
    _merge_imports(g, os.path.dirname(os.path.abspath(path)), visited, warn)
    return g


def _merge_imports(g, base_dir, visited, warn):
    targets = sorted({str(o) for o in g.objects(None, OWL.imports)})
    for imp in targets:
        local, err = _import_uri_to_path(imp, base_dir)
        if err:
            warn("skipped owl:imports (%s): %s" % (err, imp))
            continue
        if not os.path.isfile(local):
            warn("skipped missing owl:imports: %s" % local)
            continue
        key = os.path.normcase(os.path.realpath(local))
        if key in visited:
            continue
        visited.add(key)
        try:
            sub, _ = parse_rdf_file(local)
        except Exception as e:
            warn("skipped unparsable owl:imports %s: %s" % (local, e))
            continue
        for t in sub:
            g.add(t)
        _merge_imports(sub, os.path.dirname(os.path.abspath(local)), visited, warn)


def _rdf_list(g, head, limit=2000):
    out, seen = [], set()
    node = head
    while node is not None and node != RDF.nil:
        if node in seen or len(out) >= limit:
            break
        seen.add(node)
        first = g.value(node, RDF.first)
        if first is not None:
            out.append(first)
        node = g.value(node, RDF.rest)
    return out


def pick_text(values):
    """从字面量集合里挑一个文本：优先 @zh / 中文，其次按语言与内容稳定排序。"""
    lits = [v for v in values if isinstance(v, Literal)]
    if not lits:
        return None

    def key(lit):
        lang = (lit.language or "").lower()
        s = str(lit)
        if lang.startswith("zh"):
            score = 0
        elif any("\u4e00" <= ch <= "\u9fff" for ch in s):
            score = 1
        else:
            score = 2
        return (score, lang, s)

    best = sorted(lits, key=key)[0]
    text = str(best).strip()
    return text or None


def _detect_namespace(g, ontology_uris):
    counts = {}
    for s, p, o in g:
        for term in (s, p, o):
            if isinstance(term, URIRef) and not _is_standard(term) and not _is_annotation(term):
                ns, _ = _split_ns(term)
                if ns:
                    counts[ns] = counts.get(ns, 0) + 1
    if counts:
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    for ont in sorted(ontology_uris, key=str):
        s = str(ont)
        if s:
            return s if s.endswith(("#", "/")) else s + "#"
    return "http://example.org/onto#"


def _local_name(uri, namespace):
    s = str(uri)
    if namespace and s.startswith(namespace):
        loc = s[len(namespace):]
        if loc:
            return loc
    _, loc = _split_ns(s)
    return loc


def _make_id(uri, namespace, used):
    local = _local_name(uri, namespace)
    s = re.sub(r"[^A-Za-z0-9_]", "_", local or "")
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "n_" + hashlib.md5(str(uri).encode("utf-8")).hexdigest()[:8]
    if s[0].isdigit():
        s = "_" + s
    base = s
    k = 2
    while s in used:
        s = "%s_%d" % (base, k)
        k += 1
    used.add(s)
    return s


def _dedupe_dicts(items):
    seen, out = set(), []
    for d in items:
        key = json.dumps(d, sort_keys=True, ensure_ascii=False)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


# ----------------------------------------------------------------------------
# 图 → data.json
# ----------------------------------------------------------------------------
def extract_data(g, namespace, domain=None, source_label="", warn=None):
    warn = warn or default_warn
    ontology_uris = {s for s in g.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)}

    # --- 1) 显式声明 ---
    decl_classes = set()
    for t in (OWL.Class, RDFS.Class):
        for s in g.subjects(RDF.type, t):
            if isinstance(s, URIRef) and not _is_standard(s) and not _is_annotation(s):
                decl_classes.add(s)
    decl_obj = set()
    for s in g.subjects(RDF.type, OWL.ObjectProperty):
        if isinstance(s, URIRef) and not _is_standard(s) and not _is_annotation(s):
            decl_obj.add(s)
    decl_data = set()
    for s in g.subjects(RDF.type, OWL.DatatypeProperty):
        if isinstance(s, URIRef) and not _is_standard(s) and not _is_annotation(s):
            decl_data.add(s)
    both = decl_obj & decl_data
    for s in sorted(both, key=str):
        warn("property %s declared both ObjectProperty and DatatypeProperty; kept as object property" % s)
    decl_data -= both

    annotation_props = set()
    for s in g.subjects(RDF.type, OWL.AnnotationProperty):
        if isinstance(s, URIRef):
            annotation_props.add(s)

    # 特性类型隐含对象属性（除非已声明为数据属性）
    for t, _flag in CHARACTERISTICS:
        for s in g.subjects(RDF.type, t):
            if isinstance(s, URIRef) and not _is_standard(s) and not _is_annotation(s):
                if s not in decl_data:
                    decl_obj.add(s)
    for s in g.subjects(RDF.type, OWL.ReflexiveProperty):
        if isinstance(s, URIRef) and not _is_standard(s) and s not in decl_data:
            decl_obj.add(s)
            warn("skipped owl:ReflexiveProperty characteristic: %s" % s)

    # --- 2) 属性引用（对象属性） ---
    def add_obj_ref(uri, why):
        if isinstance(uri, URIRef) and not _is_standard(uri) and not _is_annotation(uri):
            if uri not in decl_obj and uri not in decl_data:
                decl_obj.add(uri)
                warn("implicit object property %s (referenced by %s)" % (uri, why))

    for s, o in g.subject_objects(OWL.inverseOf):
        add_obj_ref(s, "owl:inverseOf")
        add_obj_ref(o, "owl:inverseOf")
    for s, o in g.subject_objects(RDFS.subPropertyOf):
        if s in decl_data:
            warn("skipped rdfs:subPropertyOf on data property %s" % s)
            continue
        add_obj_ref(s, "rdfs:subPropertyOf")
        add_obj_ref(o, "rdfs:subPropertyOf")
    for s, o in g.subject_objects(OWL.propertyDisjointWith):
        add_obj_ref(s, "owl:propertyDisjointWith")
        add_obj_ref(o, "owl:propertyDisjointWith")
    for s, head in g.subject_objects(OWL.propertyChainAxiom):
        add_obj_ref(s, "owl:propertyChainAxiom")
        for m in _rdf_list(g, head):
            add_obj_ref(m, "owl:propertyChainAxiom")
    for p in g.objects(None, OWL.onProperty):
        add_obj_ref(p, "owl:onProperty")

    # --- 3) 类引用 ---
    class_uris = set(decl_classes)

    def add_class_ref(uri, why):
        if isinstance(uri, URIRef) and not _is_standard(uri) and not _is_annotation(uri):
            if uri not in class_uris:
                class_uris.add(uri)
                warn("implicit class %s (referenced by %s)" % (uri, why))

    for o in g.objects(None, RDFS.subClassOf):
        add_class_ref(o, "rdfs:subClassOf")
    for a, b in g.subject_objects(OWL.disjointWith):
        add_class_ref(a, "owl:disjointWith")
        add_class_ref(b, "owl:disjointWith")
    for o in g.objects(None, OWL.equivalentClass):
        if isinstance(o, URIRef):
            add_class_ref(o, "owl:equivalentClass")
    for p in decl_obj:
        for o in g.objects(p, RDFS.domain):
            add_class_ref(o, "rdfs:domain")
        for o in g.objects(p, RDFS.range):
            add_class_ref(o, "rdfs:range")
    for p in decl_data:
        for o in g.objects(p, RDFS.domain):
            add_class_ref(o, "rdfs:domain")
    for pred in (OWL.someValuesFrom, OWL.allValuesFrom, OWL.onClass):
        for o in g.objects(None, pred):
            add_class_ref(o, str(pred))
    for pred in (OWL.unionOf, OWL.intersectionOf):
        for head in g.objects(None, pred):
            for m in _rdf_list(g, head):
                if isinstance(m, URIRef):
                    add_class_ref(m, str(pred))
    for s in g.subjects(RDF.type, OWL.AllDisjointClasses):
        for m in _rdf_list(g, g.value(s, OWL.members)):
            if isinstance(m, URIRef):
                add_class_ref(m, "owl:AllDisjointClasses")
    for s, t in g.subject_objects(RDF.type):
        if isinstance(t, URIRef) and not _is_standard(t) and not _is_annotation(t):
            if t in decl_obj or t in decl_data or t in ontology_uris or t in annotation_props:
                continue
            if t not in class_uris:
                class_uris.add(t)
                warn("implicit class %s (referenced by rdf:type)" % t)

    # --- 4) 未声明的谓词：按宾语类型推断数据/对象属性 ---
    pred_objs = {}
    for s, p, o in g:
        if not isinstance(p, URIRef):
            continue
        if _is_standard(p) or _is_annotation(p) or p in annotation_props:
            continue
        if p in class_uris or p in ontology_uris:
            continue
        pred_objs.setdefault(p, []).append(o)
    implicit_data, implicit_obj = set(), set()
    for p in sorted(pred_objs, key=str):
        if p in decl_obj or p in decl_data:
            continue
        objs = pred_objs[p]
        if all(isinstance(o, Literal) for o in objs):
            implicit_data.add(p)
            warn("implicit data property %s (used with literals)" % p)
        else:
            implicit_obj.add(p)
            warn("implicit object property %s (used with resources)" % p)

    obj_prop_uris = set(decl_obj) | implicit_obj
    data_prop_uris = set(decl_data) | implicit_data

    # hasKey 中引用但未声明的属性，默认按对象属性补全
    for c, head in g.subject_objects(OWL.hasKey):
        for m in _rdf_list(g, head):
            if isinstance(m, URIRef) and not _is_standard(m) and not _is_annotation(m):
                if m not in obj_prop_uris and m not in data_prop_uris:
                    obj_prop_uris.add(m)
                    warn("implicit object property %s (referenced by owl:hasKey)" % m)

    # 不支持的标准构造：告警后跳过
    for pred, name in ((OWL.sameAs, "owl:sameAs"), (OWL.differentFrom, "owl:differentFrom"),
                       (OWL.disjointUnionOf, "owl:disjointUnionOf"),
                       (OWL.equivalentProperty, "owl:equivalentProperty")):
        for _ in g.subject_objects(pred):
            warn("skipped %s assertion (not representable in data.json)" % name)
            break

    # --- 5) 个体 ---
    excluded = class_uris | obj_prop_uris | data_prop_uris | ontology_uris | annotation_props
    ind_uris = set()

    def add_ind_ref(u):
        if (isinstance(u, URIRef) and not _is_standard(u) and not _is_annotation(u)
                and u not in excluded):
            ind_uris.add(u)

    for s, t in g.subject_objects(RDF.type):
        if isinstance(s, URIRef) and isinstance(t, URIRef) and t in class_uris:
            add_ind_ref(s)
    for s in g.subjects(RDF.type, OWL.NamedIndividual):
        add_ind_ref(s)
    for s, p, o in g:
        if p in obj_prop_uris:
            add_ind_ref(s)
            add_ind_ref(o)
        elif p in data_prop_uris:
            add_ind_ref(s)
    for head in g.objects(None, OWL.oneOf):
        for m in _rdf_list(g, head):
            add_ind_ref(m)
    for o in g.objects(None, OWL.hasValue):
        add_ind_ref(o)

    # --- 6) 稳定 id 映射（跨类别全局唯一，避免 Turtle 往返合并） ---
    used_ids = set()
    class_ids = {u: _make_id(u, namespace, used_ids) for u in sorted(class_uris, key=str)}
    obj_ids = {u: _make_id(u, namespace, used_ids) for u in sorted(obj_prop_uris, key=str)}
    data_ids = {u: _make_id(u, namespace, used_ids) for u in sorted(data_prop_uris, key=str)}
    ind_ids = {u: _make_id(u, namespace, used_ids) for u in sorted(ind_uris, key=str)}

    # --- 7) 类表达式解析 ---
    def class_ref(node):
        if isinstance(node, URIRef):
            if node == OWL.Thing:
                return None
            if node in class_ids:
                return class_ids[node]
            if not _is_standard(node):
                warn("skipped unknown class reference %s" % node)
            return None
        if isinstance(node, BNode):
            warn("skipped anonymous class filler (complex class expression)")
        return None

    def restriction_dict(node):
        onp = g.value(node, OWL.onProperty)
        if not isinstance(onp, URIRef):
            warn("skipped restriction with non-IRI owl:onProperty")
            return None
        prop = obj_ids.get(onp)
        if not prop:
            if onp in data_ids:
                warn("skipped restriction on data property %s (not supported)" % onp)
            else:
                warn("skipped restriction on unknown property %s" % onp)
            return None
        some = g.value(node, OWL.someValuesFrom)
        if some is not None:
            fill = class_ref(some)
            d = {"type": "some", "prop": prop}
            if fill:
                d["fill"] = fill
            return d
        only = g.value(node, OWL.allValuesFrom)
        if only is not None:
            fill = class_ref(only)
            d = {"type": "only", "prop": prop}
            if fill:
                d["fill"] = fill
            return d
        hv = g.value(node, OWL.hasValue)
        if hv is not None:
            if isinstance(hv, URIRef) and hv in ind_ids:
                return {"type": "hasValue", "prop": prop, "ind": ind_ids[hv]}
            warn("skipped owl:hasValue on %s with non-individual value" % onp)
            return None
        for kw, typ in ((OWL.minQualifiedCardinality, "min"), (OWL.minCardinality, "min"),
                        (OWL.maxQualifiedCardinality, "max"), (OWL.maxCardinality, "max")):
            v = g.value(node, kw)
            if v is None:
                continue
            try:
                n = int(str(v))
            except (TypeError, ValueError):
                warn("skipped non-integer cardinality %r on %s" % (v, onp))
                return None
            d = {"type": typ, "prop": prop}
            oncls = g.value(node, OWL.onClass)
            if oncls is not None:
                fill = class_ref(oncls)
                if fill:
                    d["fill"] = fill
            d["n"] = n
            return d
        warn("skipped unsupported restriction on %s" % onp)
        return None

    def expr_restrictions(node, out):
        if not isinstance(node, BNode):
            return
        if g.value(node, OWL.onProperty) is not None:
            d = restriction_dict(node)
            if d:
                out.append(d)
            return
        comp = g.value(node, OWL.complementOf)
        if comp is not None:
            if isinstance(comp, BNode) and g.value(comp, OWL.onProperty) is not None:
                d = restriction_dict(comp)
                if d and d.get("type") == "some":
                    nd = {"type": "notSome", "prop": d["prop"]}
                    if d.get("fill"):
                        nd["fill"] = d["fill"]
                    out.append(nd)
                elif d:
                    warn("skipped owl:complementOf non-some restriction (%s)" % d.get("type"))
            else:
                warn("skipped owl:complementOf non-restriction expression")
            return
        inter = g.value(node, OWL.intersectionOf)
        if inter is not None:
            for m in _rdf_list(g, inter):
                if isinstance(m, BNode):
                    expr_restrictions(m, out)
            return
        warn("skipped unsupported anonymous class expression")

    def subclass_expr(node, parents, restrictions, cover):
        if not isinstance(node, BNode):
            return
        if g.value(node, OWL.onProperty) is not None:
            d = restriction_dict(node)
            if d:
                restrictions.append(d)
            return
        if g.value(node, OWL.complementOf) is not None:
            expr_restrictions(node, restrictions)
            return
        inter = g.value(node, OWL.intersectionOf)
        if inter is not None:
            for m in _rdf_list(g, inter):
                if isinstance(m, URIRef):
                    cid = class_ids.get(m)
                    if cid:
                        parents.add(cid)
                    else:
                        warn("skipped intersectionOf member %s" % m)
                elif isinstance(m, BNode):
                    subclass_expr(m, parents, restrictions, cover)
            return
        union = g.value(node, OWL.unionOf)
        if union is not None:
            members, ok = [], True
            for m in _rdf_list(g, union):
                if isinstance(m, URIRef) and m in class_ids:
                    members.append(class_ids[m])
                else:
                    ok = False
                    warn("skipped unionOf member %s" % m)
            if ok and members:
                for m in members:
                    if m not in cover:
                        cover.append(m)
            return
        if g.value(node, OWL.oneOf) is not None:
            warn("skipped anonymous oneOf superclass (only owl:oneOf on the class is supported)")
            return
        warn("skipped unsupported anonymous superclass")

    def equivalent_expr(node, equivalents, oneof_out, parents):
        if isinstance(node, URIRef):
            warn("skipped named owl:equivalentClass %s" % node)
            return
        if not isinstance(node, BNode):
            return
        if g.value(node, OWL.onProperty) is not None:
            d = restriction_dict(node)
            if d:
                equivalents.append(d)
            return
        if g.value(node, OWL.complementOf) is not None:
            expr_restrictions(node, equivalents)
            return
        inter = g.value(node, OWL.intersectionOf)
        if inter is not None:
            for m in _rdf_list(g, inter):
                if isinstance(m, BNode):
                    equivalent_expr(m, equivalents, oneof_out, parents)
                elif isinstance(m, URIRef):
                    cid = class_ids.get(m)
                    if cid:
                        # C ≡ A ⊓ ... 蕴含 C ⊑ A：命名合取项近似为父类
                        parents.add(cid)
                        warn("owl:equivalentClass intersectionOf named class %s "
                             "approximated as superclass" % m)
                    else:
                        warn("skipped unknown class %s in owl:equivalentClass intersectionOf" % m)
            return
        oneof = g.value(node, OWL.oneOf)
        if oneof is not None:
            for m in _rdf_list(g, oneof):
                if isinstance(m, URIRef) and m in ind_ids:
                    if ind_ids[m] not in oneof_out:
                        oneof_out.append(ind_ids[m])
                else:
                    warn("skipped non-individual member in owl:oneOf: %s" % m)
            return
        warn("skipped unsupported owl:equivalentClass expression")

    # --- 8) classes ---
    classes = []
    for uri in sorted(class_uris, key=lambda u: class_ids[u]):
        cid = class_ids[uri]
        parents = set()
        restrictions, equivalents, cover, oneof, haskey = [], [], [], [], []
        for obj in g.objects(uri, RDFS.subClassOf):
            if isinstance(obj, URIRef):
                if obj == OWL.Thing or _is_standard(obj):
                    continue
                pid = class_ids.get(obj)
                if pid and pid != cid:
                    parents.add(pid)
            elif isinstance(obj, BNode):
                subclass_expr(obj, parents, restrictions, cover)
        for obj in g.objects(uri, OWL.equivalentClass):
            equivalent_expr(obj, equivalents, oneof, parents)
        for head in g.objects(uri, OWL.oneOf):
            for m in _rdf_list(g, head):
                if isinstance(m, URIRef) and m in ind_ids:
                    if ind_ids[m] not in oneof:
                        oneof.append(ind_ids[m])
                else:
                    warn("skipped non-individual member in owl:oneOf: %s" % m)
        for head in g.objects(uri, OWL.hasKey):
            for m in _rdf_list(g, head):
                pid = obj_ids.get(m) or data_ids.get(m)
                if pid:
                    if pid not in haskey:
                        haskey.append(pid)
                else:
                    warn("skipped unknown owl:hasKey member %s" % m)
        rec = {"id": cid}
        plist = sorted(parents)
        if plist:
            rec["parent"] = plist[0]
            if len(plist) > 1:
                rec["parents"] = plist
        label = pick_text(g.objects(uri, RDFS.label))
        if label:
            rec["label"] = label
        desc = pick_text(g.objects(uri, RDFS.comment))
        if desc:
            rec["desc"] = desc
        if restrictions:
            rec["restrictions"] = _dedupe_dicts(restrictions)
        if equivalents:
            rec["equivalent"] = _dedupe_dicts(equivalents)
        if cover:
            rec["cover"] = sorted(set(cover))
        if oneof:
            rec["oneOf"] = sorted(set(oneof))
        if haskey:
            rec["hasKey"] = sorted(set(haskey))
        classes.append(rec)

    # --- 9) disjoint 类对 ---
    disjoint_pairs = set()
    for a, b in g.subject_objects(OWL.disjointWith):
        if isinstance(a, URIRef) and isinstance(b, URIRef):
            ia, ib = class_ids.get(a), class_ids.get(b)
            if ia and ib and ia != ib:
                disjoint_pairs.add(tuple(sorted((ia, ib))))
            elif ia or ib:
                warn("skipped owl:disjointWith with unknown class: %s %s" % (a, b))
        else:
            warn("skipped anonymous owl:disjointWith")
    for s in g.subjects(RDF.type, OWL.AllDisjointClasses):
        ids = []
        for m in _rdf_list(g, g.value(s, OWL.members)):
            if isinstance(m, URIRef) and m in class_ids:
                ids.append(class_ids[m])
            else:
                warn("skipped non-class member in owl:AllDisjointClasses")
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                disjoint_pairs.add(tuple(sorted((ids[i], ids[j]))))

    # --- 10) 属性取值辅助 ---
    def first_class(uri, pred, what):
        vals = []
        for o in g.objects(uri, pred):
            if isinstance(o, URIRef):
                if o in class_ids:
                    vals.append(class_ids[o])
                elif o == OWL.Thing or _is_standard(o):
                    pass
                else:
                    warn("skipped unknown %s class %s on %s" % (what, o, uri))
            else:
                warn("skipped anonymous %s on %s" % (what, uri))
        vals = sorted(set(vals))
        if len(vals) > 1:
            warn("multiple %s classes on %s; using %s" % (what, uri, vals[0]))
        return vals[0] if vals else None

    # --- 11) object_properties ---
    obj_props = []
    for uri in sorted(obj_prop_uris, key=lambda u: obj_ids[u]):
        pid = obj_ids[uri]
        rec = {"id": pid}
        dom = first_class(uri, RDFS.domain, "domain")
        if dom:
            rec["domain"] = dom
        rng = first_class(uri, RDFS.range, "range")
        if rng:
            rec["range"] = rng
        label = pick_text(g.objects(uri, RDFS.label))
        if label:
            rec["label"] = label
        desc = pick_text(g.objects(uri, RDFS.comment))
        if desc:
            rec["desc"] = desc
        types = set(g.objects(uri, RDF.type))
        for t, flag in CHARACTERISTICS:
            if t in types:
                rec[flag] = True
        subs = []
        for sup in g.objects(uri, RDFS.subPropertyOf):
            if isinstance(sup, URIRef) and sup in obj_ids and sup != uri:
                if obj_ids[sup] not in subs:
                    subs.append(obj_ids[sup])
            else:
                warn("skipped rdfs:subPropertyOf target %s on %s" % (sup, pid))
        if subs:
            rec["subPropertyOf"] = sorted(subs)
        invs = list(g.objects(uri, OWL.inverseOf))
        if invs:
            inv_uris = sorted([o for o in invs if isinstance(o, URIRef)], key=str)
            if len(inv_uris) > 1:
                warn("multiple owl:inverseOf on %s; using first" % pid)
            for o in invs:
                if not isinstance(o, URIRef):
                    warn("skipped anonymous owl:inverseOf on %s" % pid)
            if inv_uris:
                inv_id = obj_ids.get(inv_uris[0])
                if inv_id and inv_id != pid:
                    rec["inverse"] = inv_id
                elif inv_id is None:
                    warn("skipped owl:inverseOf unknown property %s on %s" % (inv_uris[0], pid))
        chains = []
        for head in g.objects(uri, OWL.propertyChainAxiom):
            members = _rdf_list(g, head)
            ids, ok = [], bool(members)
            for m in members:
                if isinstance(m, URIRef) and m in obj_ids:
                    ids.append(obj_ids[m])
                else:
                    ok = False
                    warn("skipped property chain member %s on %s" % (m, pid))
            if ok and len(ids) >= 2:
                chains.append(ids)
            elif ok:
                warn("skipped property chain shorter than 2 on %s" % pid)
        if chains:
            rec["chains"] = chains
        obj_props.append(rec)

    # 逆属性双向登记（与 onto_engine.build_from_data 行为一致）
    prop_by_id = {p["id"]: p for p in obj_props}
    for rec in obj_props:
        inv = rec.get("inverse")
        if inv and inv in prop_by_id and inv != rec["id"] and not prop_by_id[inv].get("inverse"):
            prop_by_id[inv]["inverse"] = rec["id"]

    # --- 12) data_properties ---
    data_props = []
    xsd_prefix = str(XSD)
    for uri in sorted(data_prop_uris, key=lambda u: data_ids[u]):
        pid = data_ids[uri]
        rec = {"id": pid}
        dom = first_class(uri, RDFS.domain, "domain")
        if dom:
            rec["domain"] = dom
        dts = set()
        for o in g.objects(uri, RDFS.range):
            if isinstance(o, URIRef) and str(o).startswith(xsd_prefix):
                dts.add("xsd:" + str(o)[len(xsd_prefix):])
            elif isinstance(o, URIRef) and o == RDFS.Literal:
                pass
            else:
                warn("skipped non-xsd range %s on data property %s" % (o, pid))
        if dts:
            dlist = sorted(dts)
            if len(dlist) > 1:
                warn("multiple xsd ranges on data property %s; using %s" % (pid, dlist[0]))
            rec["datatype"] = dlist[0]
        label = pick_text(g.objects(uri, RDFS.label))
        if label:
            rec["label"] = label
        desc = pick_text(g.objects(uri, RDFS.comment))
        if desc:
            rec["desc"] = desc
        if OWL.FunctionalProperty in set(g.objects(uri, RDF.type)):
            rec["functional"] = True
        data_props.append(rec)

    # --- 13) 属性不交 ---
    disj_prop_pairs = set()
    for a, b in g.subject_objects(OWL.propertyDisjointWith):
        ia, ib = obj_ids.get(a), obj_ids.get(b)
        if ia and ib and ia != ib:
            disj_prop_pairs.add(tuple(sorted((ia, ib))))
        else:
            warn("skipped owl:propertyDisjointWith (unknown/non-object property): %s %s" % (a, b))
    disjoint_properties = [list(p) for p in sorted(disj_prop_pairs)]

    # --- 14) instances & relations ---
    oneof_class = {}
    for uri in class_uris:
        cid = class_ids[uri]
        for head in g.objects(uri, OWL.oneOf):
            for m in _rdf_list(g, head):
                if isinstance(m, URIRef) and m in ind_ids and m not in oneof_class:
                    oneof_class[m] = cid
        for obj in g.objects(uri, OWL.equivalentClass):
            if isinstance(obj, BNode):
                head = g.value(obj, OWL.oneOf)
                if head is not None:
                    for m in _rdf_list(g, head):
                        if isinstance(m, URIRef) and m in ind_ids and m not in oneof_class:
                            oneof_class[m] = cid

    instances = []
    for uri in sorted(ind_uris, key=lambda u: ind_ids[u]):
        iid = ind_ids[uri]
        rec = {"id": iid}
        types = []
        for t in g.objects(uri, RDF.type):
            if isinstance(t, URIRef):
                if t in (OWL.Thing, OWL.NamedIndividual):
                    continue
                if t in class_ids:
                    cid = class_ids[t]
                    if cid not in types:
                        types.append(cid)
                else:
                    warn("skipped rdf:type %s on individual %s" % (t, iid))
            elif isinstance(t, BNode):
                warn("skipped anonymous rdf:type on individual %s" % iid)
        if not types and uri in oneof_class:
            types.append(oneof_class[uri])
        types = sorted(set(types))
        if types:
            rec["class"] = types[0]
            if len(types) > 1:
                rec["classes"] = types
        label = pick_text(g.objects(uri, RDFS.label))
        if label:
            rec["label"] = label
        data = {}
        for pred, obj in g.predicate_objects(uri):
            if pred in data_ids:
                dpid = data_ids[pred]
                if isinstance(obj, Literal):
                    val = str(obj)
                    if dpid in data:
                        if data[dpid] != val:
                            warn("multiple values for %s on %s; keeping %r"
                                 % (dpid, iid, data[dpid]))
                        continue
                    data[dpid] = val
                else:
                    warn("skipped non-literal value for data property %s on %s" % (dpid, iid))
        if data:
            rec["data"] = {k: data[k] for k in sorted(data)}
        instances.append(rec)

    rel_set = set()
    for s, p, o in g:
        if p in obj_ids:
            if isinstance(s, URIRef) and isinstance(o, URIRef):
                if s in ind_ids and o in ind_ids:
                    rel_set.add((obj_ids[p], ind_ids[s], ind_ids[o]))
                elif s in ind_ids or o in ind_ids:
                    warn("skipped assertion with non-individual endpoint: %s %s %s" % (p, s, o))
            elif isinstance(o, BNode):
                warn("skipped anonymous object in assertion %s on %s" % (obj_ids[p], s))
            elif isinstance(s, URIRef) and s in ind_ids:
                warn("skipped non-resource object for object property %s" % obj_ids[p])
    relations = [[p, s, o] for p, s, o in sorted(rel_set)]

    # --- 15) meta ---
    ont_label = ont_comment = None
    for ont in sorted(ontology_uris, key=str):
        if ont_label is None:
            ont_label = pick_text(g.objects(ont, RDFS.label))
        if ont_comment is None:
            ont_comment = pick_text(g.objects(ont, RDFS.comment))
    stem = os.path.splitext(os.path.basename(source_label))[0] if source_label else ""
    dom_name = domain or ont_label or ont_comment or stem or "未命名领域"
    description = ("由 import_rdf.py 从 %s 自动导入：%d 个类、%d 个对象属性、"
                   "%d 个数据属性、%d 个个体、%d 条关系断言。"
                   % (source_label or "RDF 文件", len(classes), len(obj_props),
                      len(data_props), len(instances), len(relations)))
    meta = {
        "domain": dom_name,
        "namespace": namespace,
        "source_label": source_label or "RDF 导入",
        "description": description,
    }

    data = {"meta": meta}
    if classes:
        data["classes"] = classes
    if obj_props:
        data["object_properties"] = obj_props
    if data_props:
        data["data_properties"] = data_props
    if disjoint_pairs:
        data["disjoint"] = [list(p) for p in sorted(disjoint_pairs)]
    if disjoint_properties:
        data["disjoint_properties"] = disjoint_properties
    if instances:
        data["instances"] = instances
    if relations:
        data["relations"] = relations
    return data


def import_file(path, fmt=None, namespace=None, domain=None, follow_imports=False, warn=None):
    """读取 RDF/OWL 文件并返回 data.json 字典。"""
    warn = warn or default_warn
    g = load_with_imports(path, fmt=fmt, follow=follow_imports, warn=warn)
    ontology_uris = {s for s in g.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)}
    if namespace:
        ns = namespace.strip()
        if not ns.endswith(("#", "/")):
            ns += "#"
    else:
        ns = _detect_namespace(g, ontology_uris)
    return extract_data(g, ns, domain=domain,
                        source_label=os.path.basename(path), warn=warn)


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(
        description="从 RDF/OWL 文件导入为 onto-builder data.json（依赖 rdflib）")
    p.add_argument("input", help="输入 RDF/OWL 文件（.ttl/.rdf/.owl/.jsonld/.nt）")
    p.add_argument("output", nargs="?", default=None,
                   help="输出 data.json（缺省：<输入路径>.data.json）")
    p.add_argument("--format", default=None, choices=["turtle", "xml", "json-ld", "nt"],
                   help="输入 RDF 语法（缺省按扩展名/自动探测）")
    p.add_argument("--namespace", default=None,
                   help="本体命名空间 IRI（缺省：取出现最多的非标准命名空间）")
    p.add_argument("--domain", default=None,
                   help="领域名称，写入 meta.domain（缺省：本体 label/comment 或文件名）")
    p.add_argument("--follow-imports", action="store_true",
                   help="递归合并 owl:imports 指向的本地文件（远程 URL 跳过并告警）")
    p.add_argument("--verify", action="store_true",
                   help="导入后调用 onto_engine 构建并打印一致性与 CQ 通过数")
    return p


def main(argv=None):
    _safe_console()
    args = build_parser().parse_args(argv)
    in_path = args.input
    if in_path.startswith("file://"):
        in_path = _file_uri_to_path(in_path)
    if not os.path.isfile(in_path):
        print("[error] 输入文件不存在：%s" % in_path, file=sys.stderr)
        return 2
    out_path = args.output or (os.path.splitext(in_path)[0] + ".data.json")
    try:
        data = import_file(in_path, fmt=args.format, namespace=args.namespace,
                           domain=args.domain, follow_imports=args.follow_imports)
    except Exception as e:
        print("[error] 导入失败：%s" % e, file=sys.stderr)
        return 2
    out_dir = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("[ok] 已写入 %s：%d 类 / %d 对象属性 / %d 数据属性 / %d 个体 / %d 关系"
          % (out_path, len(data.get("classes", [])), len(data.get("object_properties", [])),
             len(data.get("data_properties", [])), len(data.get("instances", [])),
             len(data.get("relations", []))), file=sys.stderr)
    if args.verify:
        scripts_dir = os.path.dirname(os.path.abspath(__file__))
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import onto_engine
        o, verify = onto_engine.build_from_data(data)
        cqs = data.get("competency_questions", [])
        results = onto_engine.accept(o, cqs, full_closure=getattr(o, "_closure", None))
        passed = sum(1 for r in results if r.get("passed"))
        consistent = bool(verify.get("consistent"))
        print("consistent=%s  CQ %d/%d" % (consistent, passed, len(results)))
        if not consistent:
            for v in verify.get("violations", [])[:20]:
                print("  violation: %s" % json.dumps(v, ensure_ascii=False))
            for u in verify.get("unsatisfiable_details", [])[:20]:
                print("  unsatisfiable: %s" % json.dumps(u, ensure_ascii=False))
        return 0 if (consistent and passed == len(results)) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
