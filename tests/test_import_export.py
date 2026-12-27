# -*- coding: utf-8 -*-
"""
test_import_export.py — import_rdf.py / export_formats.py 的离线测试

覆盖:
  - RDF/OWL 导入：类层次（多父类）、限制（some/only/min/max/hasValue/notSome）、
    disjointWith、inverseOf、TransitiveProperty、subPropertyOf、propertyChainAxiom、
    DatatypeProperty、个体与对象/数据断言、owl:imports 本地合并
  - 导出：ttl/rdfxml/jsonld/nt/manchester/shacl 六种产物与合法性
  - 往返：import → build → to_turtle → 再 import 不丢关键计数
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import rdflib
from rdflib.namespace import Namespace

import onto_engine
import import_rdf
import export_formats

SH = Namespace("http://www.w3.org/ns/shacl#")

BASE_TTL = """@prefix : <http://example.org/library#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<http://example.org/library> a owl:Ontology ;
    rdfs:label "图书馆本体"@zh .

### 类层次
:LibraryItem a owl:Class ; rdfs:label "馆藏项"@zh .
:Book a owl:Class ; rdfs:label "图书"@zh ; rdfs:subClassOf :LibraryItem .
:DigitalItem a owl:Class ; rdfs:label "数字资源"@zh ; rdfs:subClassOf :LibraryItem .
:EBook a owl:Class ; rdfs:label "电子书"@zh ; rdfs:subClassOf :Book, :DigitalItem .
:Loan a owl:Class ; rdfs:label "借阅"@zh ; rdfs:subClassOf :LibraryItem .
:Contributor a owl:Class ; rdfs:label "贡献者"@zh .
:Author a owl:Class ; rdfs:label "作者"@zh ; rdfs:subClassOf :Contributor .
:Publisher a owl:Class ; rdfs:label "出版社"@zh .
:Member a owl:Class ; rdfs:label "会员"@zh .
:Status a owl:Class ; rdfs:label "状态"@zh .
:Collection a owl:Class ; rdfs:label "馆藏集合"@zh .

### 限制公理：some / only / min / max / hasValue / notSome
:Book rdfs:subClassOf [ a owl:Restriction ; owl:onProperty :hasAuthor ; owl:someValuesFrom :Author ] .
:Book rdfs:subClassOf [ a owl:Restriction ; owl:onProperty :hasPublisher ; owl:allValuesFrom :Publisher ] .
:Loan rdfs:subClassOf [ a owl:Restriction ; owl:onProperty :borrowedBy ; owl:minQualifiedCardinality "1"^^xsd:nonNegativeInteger ; owl:onClass :Member ] .
:Loan rdfs:subClassOf [ a owl:Restriction ; owl:onProperty :hasStatus ; owl:hasValue :statusActive ] .
:Member rdfs:subClassOf [ a owl:Restriction ; owl:onProperty :borrows ; owl:maxCardinality "3"^^xsd:nonNegativeInteger ] .
:DigitalItem rdfs:subClassOf [ a owl:Class ; owl:complementOf [ a owl:Restriction ; owl:onProperty :partOf ; owl:someValuesFrom :Collection ] ] .

### 等价类 / 枚举 / 键
:Loan owl:equivalentClass [ a owl:Restriction ; owl:onProperty :borrowedBy ; owl:someValuesFrom :Member ] .
:EBook owl:equivalentClass [ a owl:Class ; owl:intersectionOf ( :Book :DigitalItem [ a owl:Restriction ; owl:onProperty :hasPublisher ; owl:someValuesFrom :Publisher ] ) ] .
:DigitalItem owl:equivalentClass [ a owl:Class ; owl:oneOf ( :ebook1 ) ] .
:Book owl:hasKey ( :isbn ) .

### 不交
:Book owl:disjointWith :Loan .
:Author owl:disjointWith :Publisher .

### 对象属性
:hasContributor a owl:ObjectProperty ; rdfs:domain :LibraryItem ; rdfs:range :Contributor ; rdfs:label "贡献者"@zh .
:hasAuthor a owl:ObjectProperty ; rdfs:domain :Book ; rdfs:range :Author ; rdfs:label "作者"@zh ;
    rdfs:subPropertyOf :hasContributor ; owl:inverseOf :wrote .
:wrote a owl:ObjectProperty ; rdfs:domain :Author ; rdfs:range :Book ; rdfs:label "撰写"@zh .
:hasPublisher a owl:ObjectProperty ; rdfs:domain :Book ; rdfs:range :Publisher ; rdfs:label "出版社"@zh .
:borrowedBy a owl:ObjectProperty ; rdfs:domain :Loan ; rdfs:range :Member ; rdfs:label "借阅人"@zh ; owl:inverseOf :borrows .
:borrows a owl:ObjectProperty ; rdfs:domain :Member ; rdfs:range :Loan ; rdfs:label "借阅"@zh .
:hasStatus a owl:ObjectProperty ; rdfs:domain :Loan ; rdfs:range :Status ; rdfs:label "状态"@zh .
:partOf a owl:ObjectProperty, owl:TransitiveProperty ; rdfs:domain :LibraryItem ; rdfs:range :Collection ; rdfs:label "属于"@zh .
:relatedBook a owl:ObjectProperty ; rdfs:domain :Book ; rdfs:range :Book ; rdfs:label "相关图书"@zh ;
    owl:propertyChainAxiom ( :hasAuthor :wrote ) .

### 数据属性
:title a owl:DatatypeProperty ; rdfs:domain :Book ; rdfs:range xsd:string ; rdfs:label "书名"@zh .
:pageCount a owl:DatatypeProperty ; rdfs:domain :Book ; rdfs:range xsd:integer ; rdfs:label "页数"@zh .
:isbn a owl:DatatypeProperty, owl:FunctionalProperty ; rdfs:domain :Book ; rdfs:range xsd:string ; rdfs:label "ISBN"@zh .
"""

MAIN_TTL = """@prefix : <http://example.org/library#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

<http://example.org/library> a owl:Ontology ;
    owl:imports <base.ttl> ;
    rdfs:label "图书馆本体"@zh .

:book1 a :Book ; rdfs:label "本体工程"@zh ;
    :title "Ontology Engineering" ;
    :pageCount 320 ;
    :isbn "978-7-111-00001-1" ;
    :hasAuthor :author1 ; :partOf :collection1 .
:book2 a :Book ; rdfs:label "图书馆系统"@zh ;
    :title "Library Systems" ;
    :pageCount 210 ;
    :hasAuthor :author2 .
:ebook1 a :EBook, :DigitalItem ; rdfs:label "电子书1"@zh ;
    :title "Digital Ontologies" ;
    :hasAuthor :author1 ; :hasPublisher :pub1 .
:author1 a :Author ; rdfs:label "张三"@zh .
:author2 a :Author .
:pub1 a :Publisher .
:member1 a :Member .
:loan1 a :Loan ; rdfs:label "借阅记录1"@zh ;
    :borrowedBy :member1 ; :hasStatus :statusActive .
:statusActive a :Status ; rdfs:label "在借"@zh .
:collection1 a :Collection .
:collection2 a :Collection .
:collection1 :partOf :collection2 .
:author1 :wrote :book2 .
"""


def _quiet(fn, *args, **kwargs):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(*args, **kwargs)
    return rc, out.getvalue(), err.getvalue()


class ImportExportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.base = os.path.join(self.tmp, "base.ttl")
        self.main = os.path.join(self.tmp, "main.ttl")
        with open(self.base, "w", encoding="utf-8") as f:
            f.write(BASE_TTL)
        with open(self.main, "w", encoding="utf-8") as f:
            f.write(MAIN_TTL)

    def tearDown(self):
        self._tmp.cleanup()

    def _import(self, follow=True):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            data = import_rdf.import_file(self.main, fmt="turtle", follow_imports=follow)
        return data

    # ------------------------------------------------------------------
    # import_rdf 结构
    # ------------------------------------------------------------------
    def test_import_structure(self):
        data = self._import(follow=True)
        self.assertEqual(data["meta"]["namespace"], "http://example.org/library#")
        self.assertEqual(data["meta"]["domain"], "图书馆本体")
        self.assertEqual(data["meta"]["source_label"], "main.ttl")
        self.assertTrue(data["meta"]["description"])

        classes = {c["id"]: c for c in data["classes"]}
        self.assertEqual(len(classes), 11)
        self.assertEqual(classes["Book"]["parent"], "LibraryItem")
        # 多父类：首个写 parent，同时给 parents 数组
        self.assertEqual(classes["EBook"]["parent"], "Book")
        self.assertEqual(classes["EBook"]["parents"], ["Book", "DigitalItem"])
        self.assertEqual(classes["Book"]["label"], "图书")

        # restrictions: some / only / min / max / hasValue / notSome
        book_r = classes["Book"]["restrictions"]
        self.assertIn({"type": "some", "prop": "hasAuthor", "fill": "Author"}, book_r)
        self.assertIn({"type": "only", "prop": "hasPublisher", "fill": "Publisher"}, book_r)
        loan_r = classes["Loan"]["restrictions"]
        self.assertIn({"type": "min", "prop": "borrowedBy", "fill": "Member", "n": 1}, loan_r)
        self.assertIn({"type": "hasValue", "prop": "hasStatus", "ind": "statusActive"}, loan_r)
        member_r = classes["Member"]["restrictions"]
        self.assertIn({"type": "max", "prop": "borrows", "n": 3}, member_r)
        di_r = classes["DigitalItem"]["restrictions"]
        self.assertIn({"type": "notSome", "prop": "partOf", "fill": "Collection"}, di_r)

        # equivalent / oneOf / hasKey
        self.assertIn({"type": "some", "prop": "borrowedBy", "fill": "Member"},
                      classes["Loan"]["equivalent"])
        self.assertIn({"type": "some", "prop": "hasPublisher", "fill": "Publisher"},
                      classes["EBook"]["equivalent"])
        self.assertEqual(classes["DigitalItem"]["oneOf"], ["ebook1"])
        self.assertEqual(classes["Book"]["hasKey"], ["isbn"])

        # 对象属性
        ops = {p["id"]: p for p in data["object_properties"]}
        self.assertEqual(len(ops), 9)
        ha = ops["hasAuthor"]
        self.assertEqual(ha["domain"], "Book")
        self.assertEqual(ha["range"], "Author")
        self.assertEqual(ha["subPropertyOf"], ["hasContributor"])
        self.assertEqual(ha["inverse"], "wrote")
        self.assertEqual(ops["wrote"]["inverse"], "hasAuthor")
        self.assertEqual(ops["borrowedBy"]["inverse"], "borrows")
        self.assertTrue(ops["partOf"].get("transitive"))
        self.assertEqual(ops["relatedBook"]["chains"], [["hasAuthor", "wrote"]])
        self.assertNotIn("transitive", ops["hasAuthor"])

        # 数据属性
        dps = {p["id"]: p for p in data["data_properties"]}
        self.assertEqual(len(dps), 3)
        self.assertEqual(dps["title"]["datatype"], "xsd:string")
        self.assertEqual(dps["pageCount"]["datatype"], "xsd:integer")
        self.assertTrue(dps["isbn"].get("functional"))
        self.assertEqual(dps["title"]["domain"], "Book")

        # 不交
        self.assertEqual(sorted(data["disjoint"]),
                         [["Author", "Publisher"], ["Book", "Loan"]])

        # 个体
        insts = {i["id"]: i for i in data["instances"]}
        self.assertEqual(len(insts), 11)
        self.assertEqual(insts["book1"]["class"], "Book")
        self.assertEqual(insts["book1"]["label"], "本体工程")
        self.assertEqual(insts["book1"]["data"],
                         {"isbn": "978-7-111-00001-1", "pageCount": "320",
                          "title": "Ontology Engineering"})
        self.assertEqual(insts["ebook1"]["class"], "DigitalItem")
        self.assertEqual(insts["ebook1"]["classes"], ["DigitalItem", "EBook"])
        self.assertNotIn("data", insts["member1"])

        # 关系
        rels = {tuple(r) for r in data["relations"]}
        self.assertEqual(len(data["relations"]), 9)
        self.assertIn(("hasAuthor", "book1", "author1"), rels)
        self.assertIn(("hasPublisher", "ebook1", "pub1"), rels)
        self.assertIn(("partOf", "book1", "collection1"), rels)
        self.assertIn(("partOf", "collection1", "collection2"), rels)
        self.assertIn(("borrowedBy", "loan1", "member1"), rels)
        self.assertIn(("hasStatus", "loan1", "statusActive"), rels)
        self.assertIn(("wrote", "author1", "book2"), rels)

        # 能构建且一致
        o, verify = onto_engine.build_from_data(data)
        self.assertTrue(verify["consistent"], verify.get("violations"))
        self.assertEqual(len(o.classes), 11)
        self.assertEqual(len(o.individuals), 11)
        self.assertIn(("relatedBook", "book1", "book2"),
                      [(p, s, ob) for p, s, ob in o._closure.rels])
        self.assertIn(("partOf", "book1", "collection2"),
                      [(p, s, ob) for p, s, ob in o._closure.rels])

    def test_import_without_follow_imports_still_builds(self):
        # 不合并 imports 时 base.ttl 里的声明缺失，但不应崩溃，应尽量推断
        data = self._import(follow=False)
        self.assertGreaterEqual(len(data.get("instances", [])), 11)
        o, verify = onto_engine.build_from_data(data)
        self.assertTrue(verify["consistent"], verify.get("violations"))

    def test_import_cli_and_verify(self):
        out_json = os.path.join(self.tmp, "lib.data.json")
        rc, _out, err = _quiet(
            import_rdf.main,
            [self.main, out_json, "--format", "turtle",
             "--follow-imports", "--domain", "测试图书馆", "--verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.isfile(out_json))
        with open(out_json, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["meta"]["domain"], "测试图书馆")
        self.assertEqual(len(data["classes"]), 11)
        rc, out, _err = _quiet(
            import_rdf.main,
            [self.main, out_json, "--format", "turtle",
             "--follow-imports", "--verify"])
        self.assertEqual(rc, 0)
        self.assertIn("consistent=True", out)
        self.assertIn("CQ 0/0", out)

    def test_import_namespace_override_and_sanitize(self):
        # 非合法 id 的 local name 应安全化且不冲突
        weird = os.path.join(self.tmp, "weird.ttl")
        with open(weird, "w", encoding="utf-8") as f:
            f.write(
                "@prefix : <http://example.org/weird#> .\n"
                "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
                "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
                "<http://example.org/weird> a owl:Ontology .\n"
                ":foo-bar a owl:Class ; rdfs:subClassOf :foo.bar .\n"
                ":foo.bar a owl:Class .\n"
                ":123item a owl:Class .\n"
                ":书 a owl:Class .\n")
        data = import_rdf.import_file(weird, fmt="turtle")
        ids = [c["id"] for c in data["classes"]]
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(set(ids)), 4)
        for cid in ids:
            self.assertRegex(cid, r"^[A-Za-z_][A-Za-z0-9_]*$")
        # 安全化后的层次仍保持：foo-bar 与 foo.bar 都归一为 foo_bar，第二个加后缀
        self.assertIn("foo_bar", ids)
        self.assertIn("foo_bar_2", ids)
        self.assertEqual(data["meta"]["namespace"], "http://example.org/weird#")

    # ------------------------------------------------------------------
    # export_formats
    # ------------------------------------------------------------------
    def _write_data_json(self):
        data = self._import(follow=True)
        path = os.path.join(self.tmp, "data.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return data, path

    def test_export_formats_all(self):
        data, data_path = self._write_data_json()
        out_dir = os.path.join(self.tmp, "out")
        rc, out, err = _quiet(export_formats.main, [data_path, out_dir])
        self.assertEqual(rc, 0, err)
        expected = ["ontology.ttl", "ontology.rdf", "ontology.jsonld",
                    "ontology.nt", "ontology.omn", "shapes.ttl"]
        for name in expected:
            self.assertTrue(os.path.isfile(os.path.join(out_dir, name)), name)
            self.assertIn(name, out)

        # 四种 RDF 语法 + SHACL 均可被 rdflib 解析
        parse_specs = [("ontology.ttl", "turtle"), ("ontology.rdf", "xml"),
                       ("ontology.jsonld", "json-ld"), ("ontology.nt", "nt"),
                       ("shapes.ttl", "turtle")]
        for name, fmt in parse_specs:
            g = rdflib.Graph()
            g.parse(os.path.join(out_dir, name), format=fmt)
            self.assertGreater(len(g), 0, name)

        # SHACL 内容：NodeShape / targetClass / minCount / 数据属性 datatype
        with open(os.path.join(out_dir, "shapes.ttl"), encoding="utf-8") as f:
            sh_text = f.read()
        self.assertIn("sh:NodeShape", sh_text)
        self.assertIn("sh:minCount", sh_text)
        self.assertIn("sh:maxCount", sh_text)
        self.assertIn("sh:hasValue", sh_text)
        self.assertIn("sh:targetClass :Book", sh_text)
        g = rdflib.Graph()
        g.parse(data=sh_text, format="turtle")
        shapes = set(g.subjects(rdflib.RDF.type, SH.NodeShape))
        self.assertEqual(len(shapes), 4)  # Book / Loan / Member / DigitalItem
        book_shape = rdflib.URIRef("http://example.org/library#BookShape")
        self.assertIn(book_shape, shapes)
        # Book 的 some 限制 → minCount 1 且 sh:class Author
        found_some = False
        found_dt = False
        for pshape in g.objects(book_shape, SH.property):
            path = g.value(pshape, SH.path)
            if path == rdflib.URIRef("http://example.org/library#hasAuthor"):
                self.assertEqual(int(str(g.value(pshape, SH.minCount))), 1)
                self.assertEqual(g.value(pshape, SH["class"]),
                                 rdflib.URIRef("http://example.org/library#Author"))
                found_some = True
            if path == rdflib.URIRef("http://example.org/library#pageCount"):
                self.assertEqual(g.value(pshape, SH.datatype),
                                 rdflib.URIRef("http://www.w3.org/2001/XMLSchema#integer"))
                found_dt = True
        self.assertTrue(found_some)
        self.assertTrue(found_dt)

        # Manchester 语法覆盖类、属性、个体
        with open(os.path.join(out_dir, "ontology.omn"), encoding="utf-8") as f:
            omn = f.read()
        for needle in ("Class: Book", "Class: EBook", "ObjectProperty: hasAuthor",
                       "DataProperty: title", "Individual: book1",
                       "SubClassOf: LibraryItem", "SubClassOf: hasAuthor some Author",
                       "SubClassOf: hasPublisher only Publisher",
                       "borrowedBy min 1 Member", "hasStatus value statusActive",
                       "borrows max 3", "not (partOf some Collection)",
                       "Domain: Book", "Range: Author", "InverseOf: wrote",
                       "SubPropertyOf: hasContributor", "Characteristics: Transitive",
                       "Characteristics: Functional", "Types: DigitalItem, EBook",
                       "Facts: title \"Ontology Engineering\""):
            self.assertIn(needle, omn, needle)

    def test_export_formats_subset(self):
        _data, data_path = self._write_data_json()
        out_dir = os.path.join(self.tmp, "out_sub")
        rc, out, err = _quiet(export_formats.main,
                              [data_path, out_dir, "--formats", "ttl,manchester"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "ontology.ttl")))
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "ontology.omn")))
        for name in ("ontology.rdf", "ontology.jsonld", "ontology.nt", "shapes.ttl"):
            self.assertFalse(os.path.exists(os.path.join(out_dir, name)), name)
        # 未知格式报错且非 0
        rc, _out, _err = _quiet(export_formats.main,
                                [data_path, out_dir, "--formats", "bogus"])
        self.assertNotEqual(rc, 0)

    # ------------------------------------------------------------------
    # 往返
    # ------------------------------------------------------------------
    def test_roundtrip_counts(self):
        data = self._import(follow=True)
        o, verify = onto_engine.build_from_data(data)
        self.assertTrue(verify["consistent"])
        ttl = onto_engine.to_turtle(o)
        rt_ttl = os.path.join(self.tmp, "roundtrip.ttl")
        with open(rt_ttl, "w", encoding="utf-8") as f:
            f.write(ttl)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            data2 = import_rdf.import_file(rt_ttl, fmt="turtle")
        self.assertGreaterEqual(len(data2.get("classes", [])), len(data["classes"]))
        self.assertGreaterEqual(len(data2.get("instances", [])), len(data["instances"]))
        self.assertGreaterEqual(len(data2.get("object_properties", [])),
                                len(data["object_properties"]))
        self.assertGreaterEqual(len(data2.get("data_properties", [])),
                                len(data["data_properties"]))
        self.assertGreaterEqual(len(data2.get("relations", [])), len(data["relations"]))
        self.assertGreaterEqual(len(data2.get("disjoint", [])), len(data["disjoint"]))
        o2, verify2 = onto_engine.build_from_data(data2)
        self.assertTrue(verify2["consistent"], verify2.get("violations"))
        # 限制类型不丢
        c2 = {c["id"]: c for c in data2["classes"]}
        types_book = {r["type"] for r in c2["Book"].get("restrictions", [])}
        self.assertEqual(types_book, {"some", "only"})
        types_loan = {r["type"] for r in c2["Loan"].get("restrictions", [])}
        self.assertEqual(types_loan, {"min", "hasValue"})
        types_member = {r["type"] for r in c2["Member"].get("restrictions", [])}
        self.assertEqual(types_member, {"max"})
        types_di = {r["type"] for r in c2["DigitalItem"].get("restrictions", [])}
        self.assertEqual(types_di, {"notSome"})
        # 属性标志不丢
        ops2 = {p["id"]: p for p in data2["object_properties"]}
        self.assertTrue(ops2["partOf"].get("transitive"))
        self.assertEqual(ops2["relatedBook"].get("chains"), [["hasAuthor", "wrote"]])
        self.assertEqual(ops2["hasAuthor"].get("inverse"), "wrote")
        self.assertEqual(ops2["hasAuthor"].get("subPropertyOf"), ["hasContributor"])
        dps2 = {p["id"]: p for p in data2["data_properties"]}
        self.assertTrue(dps2["isbn"].get("functional"))
        self.assertEqual(dps2["pageCount"].get("datatype"), "xsd:integer")


if __name__ == "__main__":
    unittest.main()
