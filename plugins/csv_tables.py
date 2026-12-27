# -*- coding: utf-8 -*-
"""
csv_tables.py — 示例导出器插件：把 data.json 导出为 4 张 CSV 表

产物（UTF-8-sig，带 BOM，便于 Excel 直接打开）：
    classes.csv     id,parent,label,desc
    properties.csv  id,kind,domain,range,label,flags
    instances.csv   id,class,label
    relations.csv   prop,subject,object

用法:
    python scripts/plugin_api.py run csv_tables DATA.json OUT_DIR
"""
import csv
import os

NAME = "csv_tables"
DESCRIPTION = "把 data.json 导出为 classes / properties / instances / relations 四张 CSV 表（UTF-8-sig，便于 Excel 打开）"

CLASS_FIELDS = ["id", "parent", "label", "desc"]
PROPERTY_FIELDS = ["id", "kind", "domain", "range", "label", "flags"]
INSTANCE_FIELDS = ["id", "class", "label"]
RELATION_FIELDS = ["prop", "subject", "object"]


def _write_csv(path, fields, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _class_rows(data):
    rows = []
    for cls in data.get("classes", []) or []:
        parent = cls.get("parent")
        if parent is None and cls.get("parents"):
            parents = cls["parents"]
            if isinstance(parents, (list, tuple)):
                parent = ";".join(str(x) for x in parents)
            else:
                parent = str(parents)
        rows.append(
            {
                "id": cls.get("id", ""),
                "parent": parent or "",
                "label": cls.get("label", ""),
                "desc": cls.get("desc", ""),
            }
        )
    return rows


def _prop_flags(prop):
    flags = []
    for flag in (
        "transitive",
        "symmetric",
        "asymmetric",
        "irreflexive",
        "functional",
        "inverseFunctional",
    ):
        if prop.get(flag):
            flags.append(flag)
    inverse = prop.get("inverse")
    if inverse:
        flags.append("inverse=%s" % inverse)
    subs = prop.get("subPropertyOf")
    if subs:
        if isinstance(subs, str):
            subs = [subs]
        flags.append("subPropertyOf=%s" % "|".join(str(x) for x in subs))
    for chain in prop.get("chains") or []:
        if chain:
            flags.append("chain=%s" % ">".join(str(x) for x in chain))
    return ";".join(flags)


def _property_rows(data):
    rows = []
    for prop in data.get("object_properties", []) or []:
        rows.append(
            {
                "id": prop.get("id", ""),
                "kind": "object",
                "domain": prop.get("domain", ""),
                "range": prop.get("range", ""),
                "label": prop.get("label", ""),
                "flags": _prop_flags(prop),
            }
        )
    for prop in data.get("data_properties", []) or []:
        rows.append(
            {
                "id": prop.get("id", ""),
                "kind": "data",
                "domain": prop.get("domain", ""),
                "range": prop.get("datatype", ""),
                "label": prop.get("label", ""),
                "flags": _prop_flags(prop),
            }
        )
    return rows


def _instance_rows(data):
    rows = []
    for inst in data.get("instances", []) or []:
        cls = inst.get("class", inst.get("classes", ""))
        if isinstance(cls, (list, tuple)):
            cls = ";".join(str(x) for x in cls)
        rows.append(
            {
                "id": inst.get("id", ""),
                "class": cls or "",
                "label": inst.get("label", ""),
            }
        )
    return rows


def _relation_rows(data):
    rows = []
    for rel in data.get("relations", []) or []:
        if isinstance(rel, (list, tuple)) and len(rel) >= 3:
            rows.append(
                {
                    "prop": rel[0],
                    "subject": rel[1],
                    "object": rel[2],
                }
            )
    return rows


def export(data, out_dir, **kwargs):
    """把 data.json 导出为 4 个 CSV 文件，返回 {"files": [...], "notes": ...}。"""
    os.makedirs(out_dir, exist_ok=True)
    tables = [
        ("classes.csv", CLASS_FIELDS, _class_rows(data)),
        ("properties.csv", PROPERTY_FIELDS, _property_rows(data)),
        ("instances.csv", INSTANCE_FIELDS, _instance_rows(data)),
        ("relations.csv", RELATION_FIELDS, _relation_rows(data)),
    ]
    files = []
    counts = {}
    for filename, fields, rows in tables:
        path = os.path.join(out_dir, filename)
        _write_csv(path, fields, rows)
        files.append(os.path.abspath(path))
        counts[filename] = len(rows)
    notes = "已导出 %d 张表：%s" % (
        len(files),
        "，".join("%s %d 行" % (name, count) for name, count in counts.items()),
    )
    return {"files": files, "notes": notes, "counts": counts}
