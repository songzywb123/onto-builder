# -*- coding: utf-8 -*-
"""
ingest.py — 领域无关的「术语表 → data.json」摄取器（onto-builder 前置环节）

把结构化术语表自动抽取为 onto-builder 的数据包，让后续 build/render 原样消费。
引擎不含任何领域常量：编码位域、名称查表、类生成、分组、属性、不交公理与
能力问题模板全部由声明式 spec 描述。支持两类输入：

  1) spec 模式（任意结构化术语表）：
     python ingest.py spec SPEC.json OUT.json [--source SRC] [--verify]
     input.format 支持 json_map / json_list / csv；编码 encoding 支持
     bitfield（位域编码）或 none。

  2) simple 模式（零配置 CSV 术语表，列 term/parent[,code,definition,source]）：
     python ingest.py simple IN.csv OUT.json --domain NAME --ns IRI [--verify]

选项 --verify 会在生成后立即用 onto_engine 跑一遍验收并打印 CQ 通过情况，
确保「给术语表就出本体并自验收」。纯标准库实现，离线可跑、可审计。
"""
import json, csv, os, re, sys, collections

# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def log(*a):
    print(*a)

def sanitize(s):
    """把任意文本转成 Turtle/SPARQL 安全的 id（\\w+，含 Unicode 字母）。"""
    s = str(s if s is not None else "").strip()
    s = re.sub(r"[^\w]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "X"
    if s[0].isdigit():
        s = "N_" + s
    return s

def resolve_path(base, p):
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))

def eval_expr(expr, rec):
    """从记录中取值。支持 field:/lookup:/literal: 前缀及 value/code_string/source。"""
    if expr is None:
        return ""
    if isinstance(expr, (int, float)):
        return str(expr)
    expr = str(expr)
    if expr.startswith("field:"):
        return rec["fields"].get(expr[6:], "")
    if expr.startswith("lookup:"):
        return rec["lookups"].get(expr[7:], "")
    if expr.startswith("literal:"):
        return expr[8:]
    if expr == "value":
        return rec.get("name", "")
    if expr == "code_string":
        return rec.get("code_string", "")
    if expr == "source":
        return rec.get("source", "")
    return expr

# ----------------------------------------------------------------------------
# 位域编码
# ----------------------------------------------------------------------------
def decode_key(key, bitfields):
    k = int(key)
    return {bf["name"]: (k >> bf["shift"]) & bf["mask"] for bf in bitfields}

def encode_fields(fields, bitfields, only=None):
    k = 0
    for bf in bitfields:
        nm = bf["name"]
        val = fields.get(nm, 0) if (only is None or nm in only) else 0
        k |= (int(val or 0) & bf["mask"]) << bf["shift"]
    return k

def code_dotted(fields, bitfields):
    return ".".join(str(fields.get(bf["name"], 0)) for bf in bitfields)

# ----------------------------------------------------------------------------
# 载入记录
# ----------------------------------------------------------------------------
def load_records(spec, spec_dir, source_override=None):
    inp = spec["input"]
    path = resolve_path(spec_dir, source_override or inp["source"])
    fmt = inp.get("format", "json_map")
    bitfields = inp.get("bitfields")

    if fmt in ("json_map", "json_list"):
        root = json.load(open(path, encoding="utf-8"))
        mk = inp.get("map_key")
        if fmt == "json_map":
            data = root[mk] if mk else root
            pairs = list(data.items())
        else:  # json_list
            nf = inp.get("name_field", "name")
            pairs = [(r.get(inp.get("code_field", "code"), i), r.get(nf, ""))
                     for i, r in enumerate(root)]
        records = []
        for key, name in pairs:
            rec = {"raw_key": key, "name": name, "enums": root, "source": os.path.basename(path)}
            if bitfields:
                rec["fields"] = decode_key(key, bitfields)
                rec["code_string"] = (code_dotted(rec["fields"], bitfields)
                                      if inp.get("code_format", "dotted") == "dotted" else str(int(key)))
            else:
                rec["fields"] = {}
                rec["code_string"] = str(key)
            rec["lookups"] = {}
            for ln, ls in inp.get("lookups", {}).items():
                lookup_key = (str(encode_fields(rec["fields"], bitfields, ls["fields"]))
                              if bitfields else str(key))
                rec["lookups"][ln] = root.get(ls["map_key"], {}).get(lookup_key, "")
            records.append(rec)
        return records

    if fmt == "csv":
        cols = inp.get("columns", {})
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        records = []
        for i, row in enumerate(rows):
            fields = {std: row.get(col, "") for std, col in cols.items()}
            fields["_row"] = i
            code = fields.get("code") or str(i)
            records.append({
                "raw_key": code,
                "name": fields.get("term", ""),
                "fields": fields,
                "lookups": {},
                "code_string": fields.get("code", ""),
                "source": fields.get("source") or os.path.basename(path),
            })
        return records

    raise ValueError("unsupported input.format: %s" % fmt)

def apply_filters(records, filters):
    if not filters:
        return records
    out = records
    for key, val in filters.items():
        if key.endswith("_in"):
            fld = key[:-3]
            out = [r for r in out if r["fields"].get(fld) in val]
        elif key.endswith("_not"):
            fld = key[:-4]
            out = [r for r in out if r["fields"].get(fld) != val]
        else:
            out = [r for r in out if r["fields"].get(key) == val]
    return out

# ----------------------------------------------------------------------------
# 构建 data.json
# ----------------------------------------------------------------------------
def apply_filter_value(spec, records):
    return apply_filters(records, spec.get("filter"))

def normalize_id_label(mapping, raw, fallback=None):
    """mapping: value -> id 或 value -> {id,label}。数值型字段同时尝试字符串键。"""
    if mapping:
        for key in (raw, str(raw)):
            if key in mapping:
                m = mapping[key]
                if isinstance(m, dict):
                    return m.get("id", sanitize(raw)), m.get("label", str(raw))
                return str(m), str(raw)
    return (sanitize(raw) if fallback is None else fallback), str(raw)

def build_data(spec, records):
    schema = spec["schema"]
    classes = [dict(c) for c in schema.get("static_classes", [])]
    class_ids = {c["id"] for c in classes}
    classes_created = []

    # --- 动态类（从某字段/查表值生成类）---
    dc = schema.get("dynamic_class")
    def class_of(rec):
        if not dc:
            return schema["instance"].get("default_class", next(iter(class_ids)))
        raw = eval_expr(dc["from"], rec)
        if not raw:
            raw = dc.get("fallback_name", "Other")
        mode = dc.get("normalize", "sanitize")
        raw_l = str(raw).lower().replace("-", " ").replace("/", " ")
        cid = label = None
        # 1) 精确映射优先
        fm = dc.get("family_map", {})
        if raw in fm:
            m = fm[raw]
            cid, label = (m["id"], m.get("label", raw)) if isinstance(m, dict) else (str(m), raw)
        # 2) 有序关键词规则（子串匹配，大小写/连字符/斜杠不敏感）
        if cid is None:
            for rule in dc.get("keyword_rules", []):
                if any(kw.lower().replace("-", " ") in raw_l for kw in rule["keywords"]):
                    cid, label = rule["id"], rule.get("label", raw)
                    break
        # 3) 兜底
        if cid is None:
            if mode in ("family_map", "keyword_rules"):
                cid = dc.get("fallback", "Other")
                label = dc.get("fallback_label", "其他")
            else:
                cid, label = sanitize(raw), raw
        if cid not in class_ids:
            classes.append({"id": cid, "parent": dc["parent"],
                            "label": dc.get("label_map", {}).get(cid, label),
                            "desc": "由术语表抽取的类别"})
            class_ids.add(cid)
            classes_created.append(cid)
        return cid

    # --- 分组维度作为个体 ---
    gp = schema.get("group")
    group_members = collections.defaultdict(list)
    group_instances = {}
    if gp:
        gclass = gp["class"]
        if gclass not in class_ids:
            classes.append({"id": gclass, "parent": gp.get("parent"),
                            "label": gp.get("label", gclass), "desc": "术语表分组维度"})
            class_ids.add(gclass)
        for raw, m in gp.get("id_map", {}).items():
            gid = m["id"] if isinstance(m, dict) else str(m)
            glabel = m.get("label", raw) if isinstance(m, dict) else str(raw)
            gdata = {}
            # 分组维度的原始键作为数据属性（若 spec 声明）
            for dp in gp.get("data_properties", []):
                src = dp.get("from", "")
                # group_key：当前分组实例的原始键（分组维度自身的编码值）
                val = raw if src in ("group_key", "field:group_code") else eval_expr(
                    src, {"fields": {}, "lookups": {}, "name": glabel, "code_string": raw, "source": ""})
                if val not in ("", None):
                    gdata[dp["id"]] = str(val)
            group_instances[gid] = {"id": gid, "class": gclass, "label": glabel, "data": gdata}

    # --- 对象属性 / 数据属性 ---
    object_properties = [dict(p) for p in schema.get("object_properties", [])]
    data_properties = [dict(p) for p in schema.get("data_properties", [])]
    # simple 模式：instance.data_properties 带 datatype/domain，需要提升为顶层声明
    seen_dp = {p["id"] for p in data_properties}
    for dp in schema.get("instance", {}).get("data_properties", []):
        if dp["id"] not in seen_dp and "datatype" in dp:
            data_properties.append({k: dp[k] for k in ("id", "domain", "datatype", "label") if k in dp})
            seen_dp.add(dp["id"])
    if gp and gp.get("relation") and gp["relation"]["id"] not in {p["id"] for p in object_properties}:
        object_properties.append(gp["relation"])

    # --- 个体 ---
    inst = schema["instance"]
    cap = inst.get("cap_per_group_class")
    buckets = collections.Counter()
    seen = set()
    instances = [] if not group_instances else list(group_instances.values())
    for g in instances:
        seen.add(g["id"])
    relations = []
    class_members = collections.defaultdict(list)

    class_by_name = {c.get("label", c["id"]): c["id"] for c in classes}
    prebuilt = inst.get("_prebuilt_instances")
    pb_index = {x["term"]: x for x in prebuilt} if prebuilt else None
    for rec in records:
        pb = None
        if pb_index is not None:
            pb = pb_index.get(rec.get("name"))
            if pb is None:
                continue  # simple 模式：该行被引用为类，不生成个体
        cid = (class_by_name.get(pb["parent"], "Thing") if pb else class_of(rec))
        gid = None
        if gp:
            raw_g = eval_expr(gp["from"], rec)
            gid, _ = normalize_id_label(gp.get("id_map"), raw_g,
                                        fallback=sanitize(raw_g) if raw_g else None)
            if gid and gid not in group_instances:
                group_instances[gid] = {"id": gid, "class": gp["class"],
                                        "label": str(raw_g), "data": {}}
                instances.append(group_instances[gid])
                seen.add(gid)
        if cap:
            key = (gid, cid)
            if buckets[key] >= cap:
                continue
            buckets[key] += 1

        parts = []
        for fld in inst.get("id_from", []):
            v = eval_expr("field:" + fld, rec) if not fld.startswith(("field:", "lookup:", "literal:")) else eval_expr(fld, rec)
            s = str(v)
            # 纯数字段直接保留，其余段做 id 安全化
            parts.append(s if re.fullmatch(r"\d+", s) else sanitize(s))
        iid = inst.get("prefix", "") + "_".join(p for p in parts if p) or sanitize(rec.get("raw_key"))
        if iid and iid[0].isdigit():
            iid = "V_" + iid
        if not iid:
            iid = "I_" + sanitize(rec.get("raw_key"))[-12:]
        if iid in seen:
            k = 2
            while iid + "_" + str(k) in seen:
                k += 1
            iid = iid + "_" + str(k)
        seen.add(iid)

        data = {}
        for dp in inst.get("data_properties", []):
            v = eval_expr(dp.get("from"), rec)
            if pb and dp["id"] in pb.get("data", {}):
                v = pb["data"][dp["id"]]
            if dp.get("const") is not None:
                v = dp["const"]
            if v not in ("", None):
                data[dp["id"]] = str(v)
        label = eval_expr(inst.get("name_from", "value"), rec) or str(rec.get("raw_key"))
        instances.append({"id": iid, "class": cid, "label": label, "data": data})
        class_members[cid].append(iid)
        if gid and gp and gp.get("relation"):
            relations.append([gp["relation"]["id"], iid, gid])
            group_members[gid].append(iid)

    # --- 不交公理 ---
    disjoint = [list(x) for x in schema.get("disjoint", [])]
    if dc and dc.get("auto_siblings_disjoint"):
        parent = dc["parent"]
        sibs = [c["id"] for c in classes if c.get("parent") == parent]
        for i in range(len(sibs)):
            for j in range(i + 1, len(sibs)):
                pair = [sibs[i], sibs[j]]
                if pair not in disjoint:
                    disjoint.append(pair)

    data = {
        "meta": spec["meta"],
        "classes": classes,
        "object_properties": object_properties,
        "data_properties": data_properties,
        "disjoint": disjoint,
        "instances": instances,
        "relations": relations,
    }

    add_auto_cq(data, spec, class_members, group_members, classes)
    add_auto_injection(data, spec, class_members, group_members)
    return data

def descendants(classes, root):
    kids = collections.defaultdict(list)
    for c in classes:
        if c.get("parent"):
            kids[c["parent"]].append(c["id"])
    out, stack = set(), [root]
    while stack:
        x = stack.pop()
        for k in kids.get(x, []):
            if k not in out:
                out.add(k); stack.append(k)
    return out

def add_auto_cq(data, spec, class_members, group_members, classes):
    auto = spec.get("auto", {}).get("cq", {})
    if not auto or auto.get("enabled") is False:
        data["competency_questions"] = []
        return
    gp = spec["schema"].get("group")
    rel = gp["relation"]["id"] if gp and gp.get("relation") else None
    label = {c["id"]: c.get("label", c["id"]) for c in classes}
    cqs = []
    counter = [0]
    def add(zh, meaning, sparql, expect, inference=True):
        counter[0] += 1
        cqs.append({"id": "CQ%d" % counter[0], "zh": zh, "meaning": meaning,
                    "sparql": sparql, "expect": sorted(set(expect)), "inference": inference})

    def resolve_classes(specv):
        if specv == "all":
            return [c for c in class_members if class_members[c]]
        if specv == "leaf":
            return [c for c in class_members
                    if class_members[c] and not any(cl.get("parent") == c for cl in classes)]
        return [c for c in (specv or []) if c in class_members]

    for cid in resolve_classes(auto.get("by_class", [])):
        add("术语表中哪些个体属于「%s」？" % label.get(cid, cid), "按类检索",
            "SELECT ?x WHERE { ?x a :%s }" % cid, class_members[cid])

    gspec = auto.get("by_group", [])
    gids = list(group_members.keys()) if gspec == "all" else [g for g in gspec if g in group_members]
    for gid in gids:
        add("哪些个体归属于「%s」？" % gid, "按分组与关系检索",
            "SELECT ?x WHERE { ?x :%s :%s }" % (rel, gid), group_members[gid])

    for pair in auto.get("by_class_and_group", []):
        cid, gid = pair[0], pair[1]
        if cid in class_members and gid in group_members:
            inter = [i for i in class_members[cid] if i in group_members[gid]]
            add("「%s」中属于「%s」的个体有哪些？" % (gid, label.get(cid, cid)), "多模式联接（类 + 关系）",
                "SELECT ?x WHERE { ?x a :%s . ?x :%s :%s }" % (cid, rel, gid), inter)

    rootc = auto.get("root_count")
    if rootc and rootc in {c["id"] for c in classes}:
        # 按实例的直接类归属统计所有子类（含分组个体），避免遗漏 class_members 之外的个体
        sub_ids = descendants(classes, rootc) | {rootc}
        ids = [i["id"] for i in data.get("instances", []) if i["class"] in sub_ids]
        add("本体中共有多少个「%s」及其子类的实例？" % label.get(rootc, rootc), "类层次推理传递",
            "SELECT ?x WHERE { ?x a :%s }" % rootc, ids)

    data["competency_questions"] = cqs

def add_auto_injection(data, spec, class_members, group_members):
    inj = spec.get("auto", {}).get("injection")
    if not inj:
        return
    src, wrong = inj.get("instance_class"), inj.get("wrong_class")
    pref = inj.get("prefer_group")
    pool = [i for i in class_members.get(src, [])
            if not pref or i in group_members.get(pref, [])]
    if not pool:
        return
    iid = pool[0]
    inst = next(x for x in data["instances"] if x["id"] == iid)
    data["demo_injection"] = {
        "instance": iid, "wrong_class": wrong,
        "wrong_label": inst["label"] + "（误标）",
        "correct_class": src,
        "reason": inj.get("reason", "依据锚定语料，该实例应属 %s" % src),
    }

# ----------------------------------------------------------------------------
# simple 模式：零配置 CSV
# ----------------------------------------------------------------------------
def build_simple_spec(csv_path, domain, ns, term_col="term", parent_col="parent",
                      code_col=None, def_col=None, src_col=None,
                      level_col=None, synonym_col=None, confidence_col=None):
    """简易 CSV：term 为术语，parent 为其上位词。
    被其它行引用为 parent 的 term 自动成为【类】，并按键值链建立父子层次；
    未被任何行引用的叶子 term 成为【个体】，其类为其 parent。
    可选锚定列：code/definition/source/level/synonym/confidence（对应专著表 3-1 的
    语料锚定字段：术语层级、同义词、抽取决信度）。"""
    cols = {"term": term_col, "parent": parent_col}
    if code_col: cols["code"] = code_col
    if def_col: cols["definition"] = def_col
    if src_col: cols["source"] = src_col
    if level_col: cols["level"] = level_col
    if synonym_col: cols["synonym"] = synonym_col
    if confidence_col: cols["confidence"] = confidence_col

    rows = list(csv.DictReader(open(csv_path, encoding="utf-8-sig", newline="")))
    terms = [r.get(term_col, "").strip() for r in rows]
    parents = [r.get(parent_col, "").strip() for r in rows]
    referenced = set(p for p in parents if p)

    classes = [{"id": "Thing", "parent": None, "label": "顶层"}]
    # 构建 parent->class 映射（递归解析多层上位链，防环）
    pmap = {}
    for term, par in zip(terms, parents):
        if term in referenced:
            pmap[term] = par if par else "Thing"
    def resolve_cls(x, seen=None):
        seen = seen or set()
        if not x or x == "Thing" or x in {"Thing"}:
            return "Thing"
        cid = sanitize(x)
        if cid in {c["id"] for c in classes}:
            return cid
        par = pmap.get(x, "Thing")
        if x in seen:
            return "Thing"
        seen.add(x)
        pcid = resolve_cls(par, seen)
        classes.append({"id": cid, "parent": pcid, "label": x, "desc": "由术语表 parent 列抽取"})
        return cid
    for term in referenced:
        resolve_cls(term)

    # 个体：叶子 term
    insts = []
    for i, (term, par) in enumerate(zip(terms, parents)):
        if term in referenced:
            continue
        insts.append((term, par, rows[i]))

    dps = [{"id": "hasSource", "domain": "Thing", "datatype": "xsd:string", "label": "语料出处", "from": "source"}]
    if code_col:
        dps.append({"id": "hasCode", "domain": "Thing", "datatype": "xsd:string", "label": "术语编码", "from": "code_string"})
    if def_col:
        dps.append({"id": "hasDefinition", "domain": "Thing", "datatype": "xsd:string", "label": "定义", "from": "field:definition"})
    if level_col:
        dps.append({"id": "hasLevel", "domain": "Thing", "datatype": "xsd:string", "label": "术语层级", "from": "field:level"})
    if synonym_col:
        dps.append({"id": "hasSynonym", "domain": "Thing", "datatype": "xsd:string", "label": "同义词", "from": "field:synonym"})
    if confidence_col:
        dps.append({"id": "hasConfidence", "domain": "Thing", "datatype": "xsd:string", "label": "抽取决信度", "from": "field:confidence"})

    prebuilt = []
    for t, p, r in insts:
        d = {}
        for dp in dps:
            if dp["id"] == "hasSource":
                v = os.path.basename(csv_path)
            elif dp["id"] == "hasCode" and code_col:
                v = r.get(code_col, "")
            elif dp["id"] == "hasDefinition" and def_col:
                v = r.get(def_col, "")
            elif dp["id"] == "hasLevel" and level_col:
                v = r.get(level_col, "")
            elif dp["id"] == "hasSynonym" and synonym_col:
                v = r.get(synonym_col, "")
            elif dp["id"] == "hasConfidence" and confidence_col:
                v = r.get(confidence_col, "")
            else:
                v = ""
            d[dp["id"]] = v
        prebuilt.append({"term": t, "parent": p, "data": d})

    return {
        "meta": {"domain": domain, "namespace": ns,
                 "source_label": "CSV 术语表：%s" % os.path.basename(csv_path),
                 "description": "由简易 CSV 术语表自动抽取的分类本体（parent 列构建类层次，叶子术语为个体）"},
        "input": {"source": csv_path, "format": "csv", "columns": cols},
        "schema": {
            "static_classes": classes,
            "instance": {"prefix": "I_", "id_from": ["_row"], "name_from": "value",
                         "default_class": "Thing", "data_properties": dps,
                         "_prebuilt_instances": prebuilt},
        },
        "auto": {"cq": {"enabled": True, "by_class": "leaf", "root_count": "Thing"}},
    }

# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def verify(data):
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from onto_engine import build_from_data, accept
    o, v = build_from_data(data)
    res = accept(o, data.get("competency_questions", []))
    passed = sum(1 for r in res if r["passed"])
    log("[VERIFY] 一致=%s 不交冲突=%d 不可满足类=%d | CQ %d/%d"
        % (v["consistent"], len(v["disjoint_violations"]),
           len(v["unsatisfiable_classes"]), passed, len(res)))
    for r in res:
        if not r["passed"]:
            log("   FAIL %s %s | got=%s expect=%s"
                % (r["id"], r["zh"], r.get("got"), r.get("expect")))
    return passed == len(res) and v["consistent"]

def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    if not argv or argv[0] not in ("spec", "simple"):
        log(__doc__)
        sys.exit(1)
    mode = argv[0]
    args = argv[1:]
    verify_flag = "--verify" in args
    args = [a for a in args if a != "--verify"]

    if mode == "spec":
        if len(args) < 2:
            log("用法: python ingest.py spec SPEC.json OUT.json [--source SRC] [--verify]")
            sys.exit(1)
        spec_path, out_path = args[0], args[1]
        source = None
        if "--source" in args:
            source = args[args.index("--source") + 1]
        spec_dir = os.path.dirname(os.path.abspath(spec_path))
        spec = json.load(open(spec_path, encoding="utf-8"))
        records = apply_filter_value(spec, load_records(spec, spec_dir, source))
        log("[INGEST] %s -> %d 条记录（过滤后）" % (os.path.basename(spec_path), len(records)))
        data = build_data(spec, records)
    else:
        if len(args) < 2:
            log("用法: python ingest.py simple IN.csv OUT.json --domain NAME --ns IRI "
                "[--term-col term] [--parent-col parent] [--code-col code] "
                "[--def-col definition] [--source-col source] "
                "[--level-col level] [--synonym-col synonym] [--confidence-col confidence] "
                "[--verify]")
            sys.exit(1)
        csv_path, out_path = args[0], args[1]
        dom, ns = "CSV 术语表本体", "http://example.org/csv-terms#"
        def opt(name, default):
            return args[args.index(name) + 1] if name in args else default
        dom = opt("--domain", dom)
        ns = opt("--ns", ns)
        spec = build_simple_spec(
            csv_path, dom, ns,
            term_col=opt("--term-col", "term"),
            parent_col=opt("--parent-col", "parent"),
            code_col=opt("--code-col", None),
            def_col=opt("--def-col", None),
            src_col=opt("--source-col", None),
            level_col=opt("--level-col", None),
            synonym_col=opt("--synonym-col", None),
            confidence_col=opt("--confidence-col", None),
        )
        records = load_records(spec, os.path.dirname(os.path.abspath(csv_path)))
        log("[INGEST] simple CSV -> %d 条记录" % len(records))
        data = build_data(spec, records)

    json.dump(data, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("[OK] 生成 %s：%d类 / %d对象属性 / %d数据属性 / %d不交 / %d个体 / %d关系 / %d CQ"
        % (out_path, len(data["classes"]), len(data["object_properties"]),
           len(data["data_properties"]), len(data["disjoint"]),
           len(data["instances"]), len(data["relations"]),
           len(data.get("competency_questions", []))))
    if verify_flag:
        ok = verify(data)
        log("[VERIFY] " + ("全部通过 ✓" if ok else "存在未通过项，请检查"))
        if not ok:
            sys.exit(2)
    return data

if __name__ == "__main__":
    main(sys.argv[1:])
