# -*- coding: utf-8 -*-
"""
tests/test_onto_engine.py — onto-builder 引擎回归测试（纯标准库 unittest）

覆盖：
1. 向后兼容（assets/data_template.json）
2. 订单履约过程本体示例（examples/order-fulfillment/data.json）：DL 构造子 /
   属性公理 / Allen 链 / DL-safe 规则 / 唯一性约束 / CQ 验收
3. 图书馆借阅示例（examples/library/data.json）：非事件领域的通用性验证
4. 一致性检查正例与反例（OWA 与 UNA 的分层判定）
5. 数据包校验（结构错误 / 术语告警 / 可判定性 lint）
6. SPARQL 物化查询 / Turtle 序列化 / 修复回路 / 端到端 build+render
运行：python -m unittest discover -s tests -v
"""
import json, os, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import onto_engine as eng                      # noqa: E402
from onto_engine import (build_from_data, validate_data, sparql_select,  # noqa: E402
                         materialize, to_turtle, accept, injection_check,
                         Reasoner)
import build as build_mod                      # noqa: E402
import render_report as rr                     # noqa: E402

TEMPLATE = os.path.join(ROOT, "assets", "data_template.json")
PROCESS = os.path.join(ROOT, "examples", "order-fulfillment", "data.json")
LIBRARY = os.path.join(ROOT, "examples", "library", "data.json")


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def make_data(**kw):
    d = {"meta": {"domain": "t", "namespace": "http://example.org/t#"},
         "classes": [], "object_properties": [], "data_properties": [],
         "instances": [], "relations": [], "competency_questions": []}
    d.update(kw)
    return d


def kinds(v):
    return [x["kind"] for x in v["violations"]]


class TestBackwardCompat(unittest.TestCase):
    def test_template_still_works(self):
        data = load_json(TEMPLATE)
        v = validate_data(data)
        self.assertEqual(v["errors"], [])
        self.assertEqual(v["lint"], [])
        o, ver = build_from_data(data)
        self.assertTrue(ver["consistent"])
        cqs = accept(o, data["competency_questions"], full_closure=o._closure)
        self.assertTrue(all(r["passed"] for r in cqs), cqs)
        inj = injection_check(o, data["demo_injection"])
        self.assertTrue(inj["detected"])
        self.assertEqual(inj["correct_class"], "SubClass")
        self.assertEqual(inj["correct_label"], "子类")


class TestProcessExample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_json(PROCESS)
        cls.validation = validate_data(cls.data)
        cls.o, cls.ver = build_from_data(cls.data)
        cls.cl = cls.o._closure

    def test_validation_clean(self):
        self.assertEqual(self.validation["errors"], [])
        self.assertEqual(self.validation["lint"], [])
        self.assertEqual(self.validation["warnings"], [])

    def test_consistent(self):
        self.assertTrue(self.ver["consistent"], self.ver["violations"])
        self.assertEqual(self.ver["unsatisfiable_details"], [])
        self.assertEqual(self.ver["warnings"], [])

    def test_all_cq_pass(self):
        res = accept(self.o, self.data["competency_questions"], full_closure=self.cl)
        failed = [(r["id"], r["got"], r["missing"], r["extra"]) for r in res if not r["passed"]]
        self.assertEqual(failed, [])

    def test_derived_facts(self):
        rels = self.cl.rels
        self.assertIn(("precedes", "placed1", "shipped1"), rels)          # 传递
        self.assertIn(("precedes", "placed1", "paid1"), rels)             # 子属性
        self.assertNotIn(("immediatelyBefore", "placed1", "shipped1"), rels)
        self.assertIn(("follows", "paid1", "placed1"), rels)              # 逆属性
        self.assertIn(("shippedBy", "order1001", "carrierSF"), rels)      # 规则 r2
        self.assertIn(("intervalBefore", "I1", "I3"), rels)               # 属性链
        self.assertIn(("isStateOf", "state1", "order1001"), rels)         # 逆属性
        self.assertIn(("shipmentOf", "shipment1001", "order1001"), rels)  # 逆属性
        self.assertIn(("intervalMetBy", "I2", "I1"), rels)
        self.assertIn("FulfilledOrder", self.cl.types["order1001"])       # 规则 r1

    def test_multi_type_individual(self):
        ts = self.cl.types["order1001"]
        self.assertIn("Order", ts)
        self.assertIn("Trackable", ts)   # 多类型断言
        self.assertIn("Entity", ts)      # 子类归纳
        self.assertIn("FulfilledOrder", ts)  # 规则 r1 派生

    def test_tbox_features(self):
        kinds = set()
        for c in self.data["classes"]:
            for r in (c.get("restrictions") or []):
                kinds.add(r["type"])
        self.assertEqual(kinds, {"some", "only", "notSome", "min", "max", "hasValue"})
        self.assertEqual(len(self.o.exclusive_groups), 1)
        self.assertEqual(len(self.o.exclusive_groups[0]["members"]), 13)
        self.assertEqual(len(self.o.uniqueness), 1)
        parents = self.o.classes["Shipment"]["parents"]
        self.assertEqual(sorted(parents), ["Entity", "Trackable"])

    def test_rule_stats(self):
        self.assertGreaterEqual(self.ver["rule_derivations"], 2)
        self.assertEqual(self.ver["rule_derivations"], 2)
        self.assertEqual(len(self.o.rules), 2)
        self.assertTrue(all(r["dl_safe"] for r in self.o.rules))


class TestLibraryExample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_json(LIBRARY)
        cls.validation = validate_data(cls.data)
        cls.o, cls.ver = build_from_data(cls.data)
        cls.cl = cls.o._closure

    def test_validation_clean(self):
        self.assertEqual(self.validation["errors"], [])
        self.assertEqual(self.validation["lint"], [])
        self.assertEqual(self.validation["warnings"], [])

    def test_consistent(self):
        self.assertTrue(self.ver["consistent"], self.ver["violations"])
        self.assertEqual(self.ver["unsatisfiable_details"], [])
        self.assertEqual(self.ver["warnings"], [])

    def test_all_cq_pass(self):
        res = accept(self.o, self.data["competency_questions"], full_closure=self.cl)
        failed = [(r["id"], r["got"], r["missing"], r["extra"]) for r in res if not r["passed"]]
        self.assertEqual(failed, [])
        self.assertEqual(len(res), 6)

    def test_derived_facts(self):
        rels = self.cl.rels
        self.assertIn(("broaderCategory", "cat3", "cat1"), rels)   # 传递
        self.assertIn(("borrowedBy", "book1", "member1"), rels)    # 逆属性
        self.assertIn(("containsItem", "cat2", "book1"), rels)     # 逆属性
        self.assertIn(("isLoanOf", "loan1", "member1"), rels)      # 逆属性

    def test_injection(self):
        inj = injection_check(self.o, self.data["demo_injection"])
        self.assertTrue(inj["detected"])
        self.assertEqual(inj["correct_class"], "DVD")
        self.assertEqual(inj["correct_label"], "影音光盘")
        v2 = Reasoner(self.o).verify()
        self.assertTrue(v2["consistent"])


class TestDLConstructors(unittest.TestCase):
    def test_only_propagation_triggers_disjoint(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "D", "parent": "Thing"},
                     {"id": "E", "parent": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "only", "prop": "r", "fill": "D"}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}],
            disjoint=[["D", "E"]],
            instances=[{"id": "i", "class": "C"}, {"id": "j", "class": "E"}],
            relations=[["r", "i", "j"]])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])
        self.assertIn("disjoint_types", kinds(v))
        # ∀r.D(i,j) 推出 D(j)：正是 DL 手册“全称限定 + 关系断言”的实例化
        self.assertIn(("t", "j", "D"), o._closure.prov)

    def test_not_some_restriction(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "Event", "parent": "Thing"},
                     {"id": "AtomEvent", "parent": "Event",
                      "restrictions": [{"type": "notSome", "prop": "hasSubevent", "fill": "Event"}]}],
            object_properties=[{"id": "hasSubevent", "domain": "Event", "range": "Event"}],
            instances=[{"id": "a", "class": "AtomEvent"}, {"id": "b", "class": "Event"}],
            relations=[["hasSubevent", "a", "b"]])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])
        self.assertIn("forbidden_filler", kinds(v))

    def test_some_not_witnessed_is_only_warning(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "D", "parent": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "some", "prop": "r", "fill": "D"}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": "i", "class": "C"}])
        o, v = build_from_data(data)
        self.assertTrue(v["consistent"])
        self.assertIn("some_not_witnessed", [w["kind"] for w in v["warnings"]])

    def test_min_not_witnessed_then_witnessed(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "D", "parent": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "min", "prop": "r", "fill": "D", "n": 2}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": "i", "class": "C"}, {"id": "a", "class": "D"}, {"id": "b", "class": "D"}],
            relations=[["r", "i", "a"]])
        o, v = build_from_data(data)
        self.assertTrue(v["consistent"])
        self.assertEqual(v["warning_counts"].get("min_not_witnessed"), 1)
        data["relations"].append(["r", "i", "b"])
        o2, v2 = build_from_data(data)
        self.assertEqual(v2["warning_counts"].get("min_not_witnessed", 0), 0)

    def test_max_cardinality_requires_una(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "max", "prop": "r", "n": 1}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": "i", "class": "C"}, {"id": "a", "class": "Thing"},
                       {"id": "b", "class": "Thing"}],
            relations=[["r", "i", "a"], ["r", "i", "b"]])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])
        self.assertIn("max_cardinality", kinds(v))
        data["reasoning"] = {"unique_names": False}
        o2, v2 = build_from_data(data)
        self.assertTrue(v2["consistent"])

    def test_has_value_witnessed(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "hasValue", "prop": "r", "ind": "v"}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": "i", "class": "C"}, {"id": "v", "class": "Thing"}],
            relations=[["r", "i", "v"]])
        o, v = build_from_data(data)
        self.assertTrue(v["consistent"])
        self.assertEqual(v["warning_count"], 0)
        data["relations"] = []
        o2, v2 = build_from_data(data)
        self.assertEqual(v2["warning_counts"].get("hasValue_not_witnessed"), 1)

    def test_cover_not_witnessed(self):
        data = make_data(
            classes=[{"id": "Thing"},
                     {"id": "Event", "parent": "Thing", "cover": ["A", "B"]},
                     {"id": "A", "parent": "Event"}, {"id": "B", "parent": "Event"}],
            disjoint=[["A", "B"]],
            instances=[{"id": "e", "class": "Event"}])
        o, v = build_from_data(data)
        self.assertTrue(v["consistent"])
        self.assertIn("cover_not_witnessed", v["warning_counts"])

    def test_unsatisfiable_class_some_vs_not_some(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "D", "parent": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "some", "prop": "r", "fill": "D"},
                                       {"type": "notSome", "prop": "r", "fill": "D"}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])
        self.assertTrue(any(d["class"] == "C" for d in v["unsatisfiable_details"]))

    def test_unsatisfiable_class_min_gt_max(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "min", "prop": "r", "n": 3},
                                       {"type": "max", "prop": "r", "n": 2}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])

    def test_unsatisfiable_class_disjoint_ancestors(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "A", "parent": "Thing"},
                     {"id": "B", "parent": "Thing"},
                     {"id": "C", "parents": ["A", "B"]}],
            disjoint=[["A", "B"]])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])
        self.assertEqual(v["unsatisfiable_classes"][0][0], "C")

    def test_only_some_disjoint_clash(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "D", "parent": "Thing"},
                     {"id": "E", "parent": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "only", "prop": "r", "fill": "D"},
                                       {"type": "some", "prop": "r", "fill": "E"}]}],
            object_properties=[{"id": "r", "domain": "Thing", "range": "Thing"}],
            disjoint=[["D", "E"]])
        o, v = build_from_data(data)
        self.assertFalse(v["consistent"])


class TestPropertyAxioms(unittest.TestCase):
    def _base(self, **kw):
        d = make_data(
            classes=[{"id": "Thing"}, {"id": "A", "parent": "Thing"},
                     {"id": "B", "parent": "Thing"}],
            instances=[{"id": "x", "class": "A"}, {"id": "y", "class": "A"}])
        d.update(kw)
        return d

    def test_disjoint_properties(self):
        data = self._base(
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing"},
                               {"id": "q", "domain": "Thing", "range": "Thing"}],
            disjoint_properties=[["p", "q"]],
            relations=[["p", "x", "y"], ["q", "x", "y"]])
        o, v = build_from_data(data)
        self.assertIn("disjoint_property", kinds(v))

    def test_exclusive_group(self):
        data = self._base(
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing"},
                               {"id": "q", "domain": "Thing", "range": "Thing"}],
            exclusive_property_groups=[{"id": "g", "members": ["p", "q"]}],
            relations=[["p", "x", "y"], ["q", "x", "y"]])
        o, v = build_from_data(data)
        self.assertIn("exclusive_property_group", kinds(v))

    def test_asymmetric(self):
        data = self._base(
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing", "asymmetric": True}],
            relations=[["p", "x", "y"], ["p", "y", "x"]])
        o, v = build_from_data(data)
        self.assertIn("asymmetric", kinds(v))

    def test_irreflexive(self):
        data = self._base(
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing", "irreflexive": True}],
            relations=[["p", "x", "x"]])
        o, v = build_from_data(data)
        self.assertIn("irreflexive", kinds(v))

    def test_functional_and_inverse_functional(self):
        data = self._base(
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing",
                                "functional": True, "inverseFunctional": True}],
            relations=[["p", "x", "y"], ["p", "x", "x"], ["p", "y", "x"]])
        o, v = build_from_data(data)
        ks = kinds(v)
        self.assertIn("functional", ks)
        self.assertIn("inverseFunctional", ks)
        data["reasoning"] = {"unique_names": False}
        o2, v2 = build_from_data(data)
        self.assertNotIn("functional", kinds(v2))

    def test_symmetric(self):
        data = self._base(
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing", "symmetric": True}],
            relations=[["p", "x", "y"]])
        o, v = build_from_data(data)
        self.assertIn(("p", "y", "x"), o._closure.rels)

    def test_subproperty_and_transitivity(self):
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "anc", "domain": "Thing", "range": "Thing", "transitive": True},
                               {"id": "par", "domain": "Thing", "range": "Thing",
                                "subPropertyOf": ["anc"]}],
            instances=[{"id": n, "class": "Thing"} for n in ("a", "b", "c")],
            relations=[["par", "a", "b"], ["par", "b", "c"]])
        o, v = build_from_data(data)
        rels = o._closure.rels
        self.assertIn(("anc", "a", "b"), rels)
        self.assertIn(("anc", "a", "c"), rels)
        self.assertNotIn(("par", "a", "c"), rels)   # 传递不回流到子属性

    def test_property_chain(self):
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "hasGrand", "domain": "Thing", "range": "Thing",
                                "chains": [["hasParent", "hasParent"]]},
                               {"id": "hasParent", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": n, "class": "Thing"} for n in ("a", "b", "c")],
            relations=[["hasParent", "a", "b"], ["hasParent", "b", "c"]])
        o, v = build_from_data(data)
        self.assertIn(("hasGrand", "a", "c"), o._closure.rels)

    def test_domain_range_materialized(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "D", "parent": "Thing"},
                     {"id": "R", "parent": "Thing"}],
            object_properties=[{"id": "p", "domain": "D", "range": "R"}],
            instances=[{"id": "x", "class": "Thing"}, {"id": "y", "class": "Thing"}],
            relations=[["p", "x", "y"]])
        o, v = build_from_data(data)
        self.assertIn("D", o._closure.types["x"])
        self.assertIn("R", o._closure.types["y"])
        self.assertTrue(any(d["side"] == "domain" for d in v["domain_range_inferences"]))
        self.assertTrue(any(d["side"] == "range" for d in v["domain_range_inferences"]))
        # 旧实现只统计不物化；此处断言确实进入了闭包类型
        self.assertIn(("t", "x", "D"), o._closure.prov)


class TestUniquenessConstraint(unittest.TestCase):
    def _data(self, space2):
        return make_data(
            classes=[{"id": "Thing"}, {"id": "Object", "parent": "Thing"},
                     {"id": "State", "parent": "Thing"}, {"id": "Temporal", "parent": "Thing"},
                     {"id": "Space", "parent": "Thing"}],
            object_properties=[{"id": "hasState", "domain": "Object", "range": "State"},
                               {"id": "atTime", "domain": "State", "range": "Temporal"},
                               {"id": "inSpace", "domain": "State", "range": "Space"}],
            instances=[{"id": "o", "class": "Object"},
                       {"id": "s1", "class": "State"}, {"id": "s2", "class": "State"},
                       {"id": "t1", "class": "Temporal"}, {"id": "a1", "class": "Space"},
                       {"id": "a2", "class": "Space"}],
            relations=[["hasState", "o", "s1"], ["hasState", "o", "s2"],
                       ["atTime", "s1", "t1"], ["atTime", "s2", "t1"],
                       ["inSpace", "s1", "a1"], ["inSpace", "s2", space2]],
            uniqueness_constraints=[{"id": "U1", "subject_class": "Object", "link": "hasState",
                                     "key": "atTime", "value": "inSpace"}])

    def test_conflict(self):
        o, v = build_from_data(self._data("a2"))
        self.assertFalse(v["consistent"])
        self.assertIn("uniqueness_conflict", kinds(v))

    def test_no_conflict_same_space(self):
        o, v = build_from_data(self._data("a1"))
        self.assertTrue(v["consistent"])


class TestRules(unittest.TestCase):
    def test_forward_rule_with_class_atom(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "Agent", "parent": "Thing"}],
            object_properties=[{"id": "owns", "domain": "Thing", "range": "Thing"},
                               {"id": "hasOwner", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": "a", "class": "Agent"}, {"id": "b", "class": "Thing"}],
            relations=[["owns", "b", "a"]],
            rules=[{"id": "r1", "body": [{"p": "owns", "s": "?o", "o": "?x"},
                                         {"c": "Agent", "x": "?x"}],
                    "head": {"p": "hasOwner", "s": "?o", "o": "?x"}}])
        o, v = build_from_data(data)
        self.assertIn(("hasOwner", "b", "a"), o._closure.rels)
        self.assertEqual(v["rule_derivations"], 1)

    def test_non_dl_safe_rule_disabled(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "Agent", "parent": "Thing"},
                     {"id": "Target", "parent": "Thing"}],
            instances=[{"id": "a", "class": "Agent"}],
            rules=[{"id": "bad", "body": [{"c": "Agent", "x": "?x"}],
                    "head": {"c": "Target", "x": "?x"}}])
        lint = validate_data(data)["lint"]
        self.assertTrue(any(l["kind"] == "rule_not_dl_safe" for l in lint))
        o, v = build_from_data(data)
        self.assertFalse(o.rules[0]["dl_safe"])
        self.assertNotIn("Target", o._closure.types["a"])

    def test_disabled_rule(self):
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing"},
                               {"id": "q", "domain": "Thing", "range": "Thing"}],
            instances=[{"id": "a", "class": "Thing"}, {"id": "b", "class": "Thing"}],
            relations=[["p", "a", "b"]],
            rules=[{"id": "r", "enabled": False,
                    "body": [{"p": "p", "s": "?x", "o": "?y"}],
                    "head": {"p": "q", "s": "?x", "o": "?y"}}])
        o, v = build_from_data(data)
        self.assertNotIn(("q", "a", "b"), o._closure.rels)


class TestLint(unittest.TestCase):
    def test_min_on_transitive_role_is_lint(self):
        data = make_data(
            classes=[{"id": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "min", "prop": "t", "n": 1}]}],
            object_properties=[{"id": "t", "domain": "Thing", "range": "Thing", "transitive": True}])
        lint = validate_data(data)["lint"]
        self.assertTrue(any(l["kind"] == "simple_role_violation" for l in lint))

    def test_simple_subrole_of_transitive_is_allowed(self):
        """immediatelyBefore ⊑ before(传递) 时，immediatelyBefore 仍是简单角色。"""
        data = make_data(
            classes=[{"id": "Thing"},
                     {"id": "C", "parent": "Thing",
                      "restrictions": [{"type": "min", "prop": "imm", "n": 1}]}],
            object_properties=[{"id": "before", "domain": "Thing", "range": "Thing",
                                "transitive": True},
                               {"id": "imm", "domain": "Thing", "range": "Thing",
                                "subPropertyOf": ["before"]}])
        self.assertEqual(validate_data(data)["lint"], [])
        roles = eng._simple_roles(data, data["classes"], data["object_properties"])
        self.assertIn("imm", roles)
        self.assertNotIn("before", roles)

    def test_disjoint_properties_on_nonsimple_is_lint(self):
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "t", "domain": "Thing", "range": "Thing", "transitive": True},
                               {"id": "p", "domain": "Thing", "range": "Thing"}],
            disjoint_properties=[["t", "p"]])
        lint = validate_data(data)["lint"]
        self.assertTrue(any(l["kind"] == "simple_role_violation" for l in lint))

    def test_characteristic_axioms_on_nonsimple_role_is_lint(self):
        """OWL 2 DL 全局限制：asymmetric/irreflexive/functional/inverseFunctional 只允许简单角色。"""
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "t", "domain": "Thing", "range": "Thing",
                                "transitive": True, "asymmetric": True,
                                "irreflexive": True}])
        lint = validate_data(data)["lint"]
        axioms = {l.get("axiom") for l in lint if l["kind"] == "simple_role_violation"}
        self.assertEqual(axioms, {"asymmetric", "irreflexive"})

    def test_characteristic_axioms_on_simple_subrole_allowed(self):
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "before", "domain": "Thing", "range": "Thing",
                                "transitive": True},
                               {"id": "imm", "domain": "Thing", "range": "Thing",
                                "subPropertyOf": ["before"], "asymmetric": True,
                                "irreflexive": True}])
        self.assertEqual(validate_data(data)["lint"], [])


class TestValidation(unittest.TestCase):
    def test_structural_errors(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "Thing"}, {"id": "A", "parent": "Missing"},
                     {"id": "B", "parent": "Thing",
                      "restrictions": [{"type": "bogus", "prop": "nope", "n": 1}]}],
            object_properties=[{"id": "p", "domain": "Missing2", "range": "Thing",
                                "subPropertyOf": ["nope"], "inverse": "nope", "chains": [["p"]]}],
            data_properties=[{"id": "d", "domain": "Thing", "datatype": "xsd:string"}],
            instances=[{"id": "i", "class": "Missing3"}, {"id": "i", "class": "Thing"}],
            relations=[["nope2", "i", "i"]],
            rules=[{"id": "r", "body": [{"p": "nope3", "s": "?x", "o": "?y"}],
                    "head": {"c": "Nope4", "x": "?x"}}],
            disjoint=[["Nope5", "Thing"]],
            uniqueness_constraints=[{"id": "U", "link": "x", "key": "y", "value": "z"}])
        v = validate_data(data)
        joined = " | ".join(v["errors"])
        for frag in ("重复 id", "父类未定义", "限制类型不合法", "引用未定义对象属性",
                     "domain 未定义", "subPropertyOf 未定义", "inverse 未定义",
                     "属性链至少两个角色", "类未定义", "关系断言引用未定义对象属性",
                     "规则 r 引用未定义对象属性", "规则 r 引用未定义类", "引用未定义类"):
            self.assertIn(frag, joined)

    def test_warnings(self):
        data = make_data(
            classes=[{"id": "A", "parent": None, "label": "同名"},
                     {"id": "B", "parent": "A", "label": "同名"}],
            data_properties=[{"id": "n", "domain": "A", "datatype": "xsd:integer"}],
            instances=[{"id": "i", "class": "A", "data": {"n": "abc"}}])
        warns = " | ".join(validate_data(data)["warnings"])
        self.assertIn("同名异义", warns)
        self.assertIn("词法形式", warns)


class TestSparqlAndMaterialize(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_json(PROCESS)
        cls.o, cls.ver = build_from_data(cls.data)
        cls.cl = cls.o._closure

    def test_select_two_vars(self):
        r = sparql_select(self.o, "SELECT ?x ?c WHERE { ?x a ?c }", closure=self.cl)
        self.assertEqual(r["cols"], ["x", "c"])
        self.assertIn(["placed1", "OrderPlaced"], r["rows"])

    def test_inference_disabled_closure(self):
        direct = Reasoner(self.o).closure(use_transitive=False)
        self.assertNotIn(("precedes", "placed1", "shipped1"), direct.rels)
        self.assertIn(("precedes", "placed1", "paid1"), direct.rels)

    def test_data_literal_query(self):
        r = sparql_select(self.o, "SELECT ?x WHERE { ?x :orderCode SO1001 }", closure=self.cl)
        self.assertEqual(r["rows"], [["order1001"]])

    def test_materialize_without_transitive(self):
        t1 = materialize(self.o, include_transitive=True)
        t2 = materialize(self.o, include_transitive=False)
        self.assertGreater(len(t1), len(t2))
        self.assertIn(("placed1", "precedes", "shipped1"), t1)

    def test_got_includes_derived(self):
        res = accept(self.o, self.data["competency_questions"], full_closure=self.cl)
        by = {r["id"]: r for r in res}
        self.assertEqual(by["CQ5"]["got"], ["order1001"])
        self.assertEqual(by["CQ7"]["got"], ["I1"])


class TestTurtle(unittest.TestCase):
    def test_turtle_features(self):
        data = make_data(
            classes=[{"id": "Thing", "label": '引"号\\反斜杠'},
                     {"id": "A", "parent": "Thing", "label": "甲"},
                     {"id": "B", "parent": "Thing", "label": "乙"},
                     {"id": "C", "parents": ["A", "B"], "label": "丙", "cover": ["A", "B"],
                      "restrictions": [{"type": "some", "prop": "p", "fill": "A"},
                                       {"type": "only", "prop": "p", "fill": "A"},
                                       {"type": "notSome", "prop": "p", "fill": "B"},
                                       {"type": "min", "prop": "p", "fill": "A", "n": 2},
                                       {"type": "max", "prop": "p", "n": 3},
                                       {"type": "hasValue", "prop": "p", "ind": "v"}]}],
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing",
                                "transitive": True, "inverse": "q",
                                "chains": [["p", "p"]]},
                               {"id": "q", "domain": "Thing", "range": "Thing"}],
            data_properties=[{"id": "num", "domain": "Thing", "datatype": "xsd:integer",
                              "functional": True},
                             {"id": "flag", "domain": "Thing", "datatype": "xsd:boolean"},
                             {"id": "txt", "domain": "Thing", "datatype": "xsd:string"}],
            instances=[{"id": "v", "class": ["C", "A"], "label": "个体",
                        "data": {"num": 5, "flag": True, "txt": 'a"b'}}],
            relations=[["p", "v", "v"]])
        o, ver = build_from_data(data)
        ttl = to_turtle(o)
        self.assertIn('引\\"号\\\\反斜杠', ttl)
        self.assertIn('"5"^^xsd:integer', ttl)
        self.assertIn('"True"^^xsd:boolean', ttl)
        self.assertIn('"a\\"b"', ttl)
        self.assertIn("owl:unionOf ( :A :B )", ttl)
        self.assertIn("owl:someValuesFrom :A", ttl)
        self.assertIn("owl:allValuesFrom :A", ttl)
        self.assertIn("owl:complementOf", ttl)
        self.assertIn("minQualifiedCardinality", ttl)
        self.assertIn("maxCardinality", ttl)
        self.assertIn("owl:hasValue :v", ttl)
        self.assertIn("owl:propertyChainAxiom ( :p :p )", ttl)
        self.assertIn("owl:inverseOf :q", ttl)
        self.assertIn("rdfs:subClassOf :A, :B", ttl)
        self.assertIn("owl:FunctionalProperty", ttl)
        self.assertIn(":v a :C, :A", ttl)


class TestAcceptAndInjection(unittest.TestCase):
    def test_accept_diagnostics(self):
        data = make_data(
            classes=[{"id": "Thing"}, {"id": "A", "parent": "Thing"},
                     {"id": "B", "parent": "Thing"}],
            instances=[{"id": "x", "class": "A"}, {"id": "y", "class": "B"}],
            competency_questions=[{"id": "CQ1", "zh": "?", "meaning": "",
                                   "sparql": "SELECT ?x WHERE { ?x a :A }",
                                   "expect": ["y"], "inference": True}])
        o, v = build_from_data(data)
        res = accept(o, data["competency_questions"], full_closure=o._closure)
        self.assertFalse(res[0]["passed"])
        self.assertEqual(res[0]["missing"], ["y"])
        self.assertEqual(res[0]["extra"], ["x"])

    def test_injection_preserves_other_classes(self):
        data = load_json(PROCESS)
        o, v = build_from_data(data)
        inj = injection_check(o, data["demo_injection"])
        self.assertTrue(inj["detected"])
        self.assertEqual(inj["correct_class"], "Order")
        self.assertEqual(inj["correct_label"], "订单")
        rec = o.individuals["order1001"]
        self.assertIn("Order", rec["classes"])
        self.assertIn("Trackable", rec["classes"])
        self.assertNotIn("OrderEvent", rec["classes"])
        # 修复后重新推理仍然一致
        v2 = Reasoner(o).verify()
        self.assertTrue(v2["consistent"])


class TestEndToEnd(unittest.TestCase):
    def test_build_and_render_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = build_mod.main(PROCESS, tmp)
            self.assertEqual(summary["stats"]["cq_passed"], summary["stats"]["cq_total"])
            self.assertTrue(summary["verify"]["consistent"])
            self.assertEqual(len(summary["rules"]), 2)
            for f in ("ontology.ttl", "run_summary.json"):
                self.assertTrue(os.path.exists(os.path.join(tmp, f)))
            rr.render(PROCESS, tmp, "report.html")
            html = read_text(os.path.join(tmp, "report.html"))
        self.assertIn("校验明细", html)
        self.assertIn("规则层", html)
        self.assertIn("CQ", html)
        self.assertNotIn("Traceback", html)
        self.assertIn("PASS", html)


class TestScale(unittest.TestCase):
    def test_transitive_chain_scale(self):
        n = 120
        data = make_data(
            classes=[{"id": "Thing"}],
            object_properties=[{"id": "p", "domain": "Thing", "range": "Thing", "transitive": True}],
            instances=[{"id": "n%03d" % i, "class": "Thing"} for i in range(n)],
            relations=[["p", "n%03d" % i, "n%03d" % (i + 1)] for i in range(n - 1)])
        t0 = time.time()
        o, v = build_from_data(data)
        dt = time.time() - t0
        self.assertEqual(v["transitive_closure_edges"], n * (n - 1) // 2)
        self.assertLess(dt, 10.0, "闭包计算退化为不可接受复杂度：%.2fs" % dt)


if __name__ == "__main__":
    unittest.main()
