# -*- coding: utf-8 -*-
"""tests/test_advanced_features.py — 高级 DL 构造子回归（纯标准库 unittest）

覆盖：
1. equivalent（定义类 ≡ 正限制）：满足 some 限制的个体自动识别为定义类
2. equivalent 含 only（非全正限制）：只作必要约束，不做闭世界识别
3. oneOf（名义类 owl:oneOf）：列举个体获得类型；其他个体被归入 → nominal_violation
4. hasKey（键约束 owl:hasKey）：同键不同个体 → key_violation
5. meta.profile 边界 lint（EL/QL/RL）与 DL 默认不限制
6. Turtle 序列化含 owl:equivalentClass / owl:oneOf / owl:hasKey
7. validate_data 对等价/名义/键引用的结构校验
"""
import sys, os, json, copy, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from onto_engine import (build_from_data, validate_data, to_turtle,  # noqa: E402
                         Reasoner, sparql_select)


def base_data():
    return {
        "meta": {"domain": "test", "namespace": "http://example.org/t#",
                 "source_label": "unit-test", "profile": "DL"},
        "classes": [
            {"id": "Person", "parent": None, "label": "人"},
            {"id": "Student", "parent": "Person", "label": "学生"},
            {"id": "Course", "parent": None, "label": "课程"},
            {"id": "HonoursCourse", "parent": "Course", "label": "荣誉课程"},
            {"id": "HonoursStudent", "parent": "Student", "label": "荣誉学生",
             "equivalent": [{"type": "some", "prop": "enrolledIn", "fill": "HonoursCourse"}]},
        ],
        "object_properties": [
            {"id": "enrolledIn", "domain": "Student", "range": "Course", "label": "修读"},
        ],
        "data_properties": [
            {"id": "studentId", "domain": "Student", "datatype": "xsd:string", "label": "学号"},
        ],
        "disjoint": [],
        "instances": [
            {"id": "alice", "class": "Student", "label": "Alice", "data": {}},
            {"id": "bob", "class": "Student", "label": "Bob", "data": {"studentId": "A002"}},
            {"id": "hc1", "class": "HonoursCourse", "label": "荣誉课1", "data": {}},
        ],
        "relations": [["enrolledIn", "alice", "hc1"]],
        "competency_questions": [],
    }


class TestEquivalent(unittest.TestCase):
    def test_positive_definition_recognition(self):
        d = base_data()
        o, v = build_from_data(d)
        cl = o._closure
        self.assertIn("HonoursStudent", cl.types["alice"])
        self.assertNotIn("HonoursStudent", cl.types["bob"])
        self.assertTrue(v["consistent"])

    def test_nonpositive_definition_not_recognized(self):
        d = base_data()
        for c in d["classes"]:
            if c["id"] == "HonoursStudent":
                c["equivalent"] = [
                    {"type": "some", "prop": "enrolledIn", "fill": "HonoursCourse"},
                    {"type": "only", "prop": "enrolledIn", "fill": "Course"},
                ]
        o, v = build_from_data(d)
        self.assertNotIn("HonoursStudent", o._closure.types["alice"])
        self.assertTrue(v["consistent"])

    def test_equivalent_restriction_acts_as_constraint(self):
        d = base_data()
        # alice 修读一门普通课程：不满足 some 荣誉课程，但也不应产生硬冲突
        d["instances"].append({"id": "c1", "class": "Course", "label": "普通课", "data": {}})
        d["relations"].append(["enrolledIn", "alice", "c1"])
        o, v = build_from_data(d)
        self.assertTrue(v["consistent"])

    def test_turtle_equivalent(self):
        o, _ = build_from_data(base_data())
        ttl = to_turtle(o)
        self.assertIn("owl:equivalentClass", ttl)
        self.assertIn("owl:someValuesFrom :HonoursCourse", ttl)


class TestOneOf(unittest.TestCase):
    def _data(self):
        d = base_data()
        d["classes"].append({"id": "BoardMember", "parent": "Person", "label": "董事",
                             "oneOf": ["bob", "carol"]})
        d["instances"].append({"id": "carol", "class": "Person", "label": "Carol", "data": {}})
        return d

    def test_nominal_members_typed(self):
        o, v = build_from_data(self._data())
        self.assertIn("BoardMember", o._closure.types["bob"])
        self.assertIn("BoardMember", o._closure.types["carol"])
        self.assertTrue(v["consistent"])

    def test_nominal_violation(self):
        d = self._data()
        d["instances"].append({"id": "dave", "class": "BoardMember", "label": "Dave", "data": {}})
        o, v = build_from_data(d)
        self.assertFalse(v["consistent"])
        self.assertIn("nominal_violation", v["violation_counts"])

    def test_turtle_oneof(self):
        o, _ = build_from_data(self._data())
        self.assertIn("owl:oneOf ( :bob :carol )", to_turtle(o))


class TestHasKey(unittest.TestCase):
    def _data(self):
        d = base_data()
        for c in d["classes"]:
            if c["id"] == "Student":
                c["hasKey"] = ["studentId"]
        return d

    def test_key_violation(self):
        d = self._data()
        d["instances"].append({"id": "eve", "class": "Student", "label": "Eve",
                               "data": {"studentId": "A002"}})
        o, v = build_from_data(d)
        self.assertFalse(v["consistent"])
        self.assertIn("key_violation", v["violation_counts"])

    def test_key_ok(self):
        d = self._data()
        o, v = build_from_data(d)
        self.assertTrue(v["consistent"])

    def test_turtle_haskey(self):
        o, _ = build_from_data(self._data())
        self.assertIn("owl:hasKey ( :studentId )", to_turtle(o))


class TestProfileLint(unittest.TestCase):
    def _data(self, profile):
        d = base_data()
        d["meta"]["profile"] = profile
        for c in d["classes"]:
            if c["id"] == "HonoursStudent":
                c["restrictions"] = [{"type": "only", "prop": "enrolledIn", "fill": "Course"}]
        return d

    def test_el_profile_violation(self):
        v = validate_data(self._data("EL"))
        kinds = [x["kind"] for x in v["lint"]]
        self.assertIn("profile_violation", kinds)

    def test_dl_profile_no_violation(self):
        v = validate_data(self._data("DL"))
        self.assertEqual([], [x for x in v["lint"] if x["kind"] == "profile_violation"])


class TestValidation(unittest.TestCase):
    def test_unknown_refs(self):
        d = base_data()
        for c in d["classes"]:
            if c["id"] == "HonoursStudent":
                c["equivalent"].append({"type": "some", "prop": "noSuchProp", "fill": "NoSuchClass"})
                c["oneOf"] = ["ghost"]
                c["hasKey"] = ["noSuchKey"]
        v = validate_data(d)
        joined = " | ".join(v["errors"])
        self.assertIn("noSuchProp", joined)
        self.assertIn("NoSuchClass", joined)
        self.assertIn("ghost", joined)
        self.assertIn("noSuchKey", joined)

    def test_clean_data_has_no_errors(self):
        v = validate_data(base_data())
        self.assertEqual([], v["errors"])

    def test_expect_literal_skips_unknown_id_warning(self):
        d = base_data()
        d["competency_questions"] = [{
            "id": "CQL", "sparql": "SELECT ?v WHERE { :a :hasValue ?v }",
            "expect": ["literal value"], "expect_literal": True,
        }]
        v = validate_data(d)
        self.assertFalse([w for w in v["warnings"] if "期望答案不在个体集合中" in w])
        d["competency_questions"][0]["expect_literal"] = False
        v = validate_data(d)
        self.assertTrue([w for w in v["warnings"] if "期望答案不在个体集合中" in w])


class TestLiteralQuery(unittest.TestCase):
    def test_literal_with_dots_and_quotes(self):
        d = base_data()
        d["instances"].append({"id": "carol", "class": "Student", "label": "Carol",
                               "data": {"studentId": "A.002.1"}})
        o, _ = build_from_data(d)
        r = sparql_select(o, "SELECT ?x WHERE { ?x :studentId A.002.1 }")
        self.assertEqual([["carol"]], r["rows"])
        r = sparql_select(o, 'SELECT ?x WHERE { ?x :studentId "A.002.1" }')
        self.assertEqual([["carol"]], r["rows"])


if __name__ == "__main__":
    unittest.main()
