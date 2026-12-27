# -*- coding: utf-8 -*-
"""
test_external.py — 第三方推理机复验 + 领域导出器插件接口回归测试

运行:
    python -m unittest discover -s tests -p "test_external.py" -v

说明:
    - 第三方推理机（HermiT/Pellet via owlready2）依赖本机 Java。若环境不可用，
      测试会先断言"优雅降级"（status=unavailable / 退出码 2 / 无异常堆栈），
      然后跳过需要推理机的断言，而不是失败。
    - 测试领域为通用的"图书馆"小本体，不依赖 examples 下的示例。
"""
import contextlib
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import build  # noqa: E402
import plugin_api  # noqa: E402
import verify_external  # noqa: E402


def sample_data():
    """通用领域（图书馆）小本体：3 层类层次 + 1 不交对 + 2 个体 + 1 条 CQ。"""
    return {
        "meta": {
            "domain": "图书馆示例",
            "namespace": "http://example.org/library#",
            "source_label": "测试用例自建",
            "description": "用于第三方推理机复验与插件接口测试的最小图书馆本体",
        },
        "classes": [
            {"id": "Thing", "parent": None, "label": "顶层类", "desc": "根类"},
            {"id": "Publication", "parent": "Thing", "label": "出版物", "desc": "可借阅的出版物"},
            {"id": "Book", "parent": "Publication", "label": "图书", "desc": "图书"},
            {"id": "Journal", "parent": "Publication", "label": "期刊", "desc": "期刊"},
            {"id": "Person", "parent": "Thing", "label": "人", "desc": "作者或读者"},
        ],
        "object_properties": [
            {"id": "writtenBy", "domain": "Publication", "range": "Person", "label": "作者"},
        ],
        "data_properties": [
            {"id": "hasTitle", "domain": "Publication", "datatype": "xsd:string", "label": "题名"},
        ],
        "disjoint": [["Book", "Journal"]],
        "instances": [
            {"id": "b1", "class": "Book", "label": "示例图书", "data": {"hasTitle": "示例题名"}},
            {"id": "p1", "class": "Person", "label": "作者甲"},
        ],
        "relations": [["writtenBy", "b1", "p1"]],
        "competency_questions": [
            {
                "id": "CQ1",
                "zh": "哪些个体是出版物？",
                "meaning": "检验子类推理 Book ⊑ Publication",
                "sparql": "SELECT ?x WHERE { ?x a :Publication }",
                "expect": ["b1"],
                "inference": True,
            }
        ],
    }


def _run_cli(script_name, args, timeout=240):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script_name)] + [str(a) for a in args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        env=env,
    )


def _decode(proc):
    return proc.stdout.decode("utf-8", errors="replace"), proc.stderr.decode("utf-8", errors="replace")


INCONSISTENT_TTL = """@prefix : <http://example.org/library#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<http://example.org/library#> a owl:Ontology .
:Book a owl:Class .
:Journal a owl:Class .
:Book owl:disjointWith :Journal .
:x a owl:NamedIndividual, :Book, :Journal .
"""

UNSAT_CLASS_TTL = """@prefix : <http://example.org/library#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<http://example.org/library#> a owl:Ontology .
:Book a owl:Class .
:Journal a owl:Class .
:Book owl:disjointWith :Journal .
:Impossible a owl:Class ;
    rdfs:subClassOf :Book, :Journal .
"""


class ExternalVerifyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="onto_ext_test_")
        cls.tmp = Path(cls._tmp.name)
        cls.data_path = cls.tmp / "data.json"
        cls.out_dir = cls.tmp / "out"
        cls.data_path.write_text(
            json.dumps(sample_data(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            build.main(str(cls.data_path), str(cls.out_dir))
        cls.ttl_path = cls.out_dir / "ontology.ttl"
        cls.summary_path = cls.out_dir / "run_summary.json"
        cls.verify_result = verify_external.verify(
            str(cls.ttl_path), summary_path=str(cls.summary_path), reasoner="auto"
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _require_reasoner(self):
        if self.verify_result.get("status") == "unavailable":
            self.skipTest(
                "第三方推理机不可用，已跳过推理断言: %s" % self.verify_result.get("error")
            )

    def test_01_build_artifacts_exist(self):
        self.assertTrue(self.ttl_path.is_file(), "ontology.ttl 应存在")
        self.assertTrue(self.summary_path.is_file(), "run_summary.json 应存在")
        summary = json.loads(self.summary_path.read_text(encoding="utf-8"))
        self.assertTrue(summary["verify"]["consistent"])
        self.assertEqual(summary["stats"]["cq_passed"], 1)

    def test_02_verify_consistent_or_graceful(self):
        result = self.verify_result
        # 公共字段
        for key in (
            "ttl",
            "reasoner",
            "owlready2_version",
            "java_ok",
            "status",
            "error",
            "consistent",
            "unsatisfiable_classes",
            "inferred_edges",
        ):
            self.assertIn(key, result, "结果缺少字段 %s" % key)
        self.assertIsInstance(result["java_ok"], bool)
        self.assertIsInstance(result["unsatisfiable_classes"], list)
        self.assertIsInstance(result["inferred_edges"], int)

        if result["status"] == "unavailable":
            # 优雅降级：不抛异常，退出码 2
            self.assertIsNone(result["consistent"])
            self.assertTrue(result["error"])
            proc = _run_cli("verify_external.py", [self.ttl_path, "--out", self.tmp / "unavail.json"])
            self.assertEqual(proc.returncode, 2)
            _, err = _decode(proc)
            self.assertNotIn("Traceback", err)
            self.skipTest("第三方推理机不可用，已跳过一致性断言: %s" % result["error"])

        self.assertEqual(result["status"], "ok", result.get("error"))
        self.assertIsNone(result["error"])
        self.assertIn(result["reasoner"], ("hermit", "pellet"))
        self.assertTrue(result["java_ok"])
        self.assertTrue(result["consistent"])
        self.assertEqual(result["unsatisfiable_classes"], [])
        self.assertEqual(result["summary_consistent"], True)
        self.assertEqual(result["agrees_with_summary"], True)

        # CLI 退出码 0 + JSON 输出
        out_json = self.tmp / "external_verify.json"
        proc = _run_cli(
            "verify_external.py",
            [self.ttl_path, "--out", out_json, "--summary", self.summary_path],
        )
        self.assertEqual(proc.returncode, 0, _decode(proc)[1])
        self.assertTrue(out_json.is_file())
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["consistent"])
        self.assertTrue(payload["agrees_with_summary"])
        stdout, stderr = _decode(proc)
        self.assertNotIn("Traceback", stderr)
        self.assertIn("一致", stdout)

    def test_03_inconsistent_individual_exit_1(self):
        self._require_reasoner()
        ttl = self.tmp / "inconsistent.ttl"
        ttl.write_text(INCONSISTENT_TTL, encoding="utf-8")
        result = verify_external.verify(str(ttl), reasoner="auto")
        self.assertEqual(result["status"], "ok", result.get("error"))
        self.assertFalse(result["consistent"])

        out_json = self.tmp / "inconsistent_verify.json"
        proc = _run_cli("verify_external.py", [ttl, "--out", out_json])
        self.assertEqual(proc.returncode, 1, _decode(proc)[1])
        self.assertTrue(out_json.is_file())
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertFalse(payload["consistent"])
        self.assertEqual(verify_external.exit_code(result), 1)

    def test_04_unsatisfiable_class_reported(self):
        self._require_reasoner()
        ttl = self.tmp / "unsat_class.ttl"
        ttl.write_text(UNSAT_CLASS_TTL, encoding="utf-8")
        result = verify_external.verify(str(ttl), reasoner="auto")
        self.assertEqual(result["status"], "ok", result.get("error"))
        # owlready2 的 inconsistent_classes() 包含不可满足类（等价于 owl:Nothing），
        # 因此按契约 consistent=False，且不可满足类列表应报告 Impossible（过滤掉 owl:Nothing 本身）。
        self.assertFalse(result["consistent"])
        self.assertIn("Impossible", result["unsatisfiable_classes"])
        self.assertNotIn("Nothing", result["unsatisfiable_classes"])
        self.assertEqual(verify_external.exit_code(result), 1)

    def test_05_missing_ttl_graceful(self):
        missing = self.tmp / "does_not_exist.ttl"
        result = verify_external.verify(str(missing))
        self.assertIn(result["status"], ("error", "unavailable"))
        self.assertIsNone(result["consistent"])
        self.assertTrue(result["error"])
        out_json = self.tmp / "missing.json"
        proc = _run_cli("verify_external.py", [missing, "--out", out_json])
        self.assertEqual(proc.returncode, 2)
        _, err = _decode(proc)
        self.assertNotIn("Traceback", err)


class PluginApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="onto_plugin_test_")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_01_list_plugins_contains_csv_tables(self):
        plugins = plugin_api.list_plugins()
        names = [p["name"] for p in plugins]
        self.assertIn("csv_tables", names)
        item = next(p for p in plugins if p["name"] == "csv_tables")
        self.assertIsNone(item["error"])
        self.assertTrue(item["description"])
        proc = _run_cli("plugin_api.py", ["list"])
        self.assertEqual(proc.returncode, 0, _decode(proc)[1])
        stdout, _ = _decode(proc)
        self.assertIn("csv_tables", stdout)

    def test_02_load_plugin(self):
        mod = plugin_api.load_plugin("csv_tables")
        self.assertEqual(mod.NAME, "csv_tables")
        self.assertTrue(mod.DESCRIPTION)
        self.assertTrue(callable(mod.export))
        with self.assertRaises(plugin_api.PluginError):
            plugin_api.load_plugin("no_such_plugin")

    def test_03_run_plugin_csv_tables(self):
        data = sample_data()
        out_dir = self.tmp / "csv_out"
        result = plugin_api.run_plugin("csv_tables", data, str(out_dir))
        files = result["files"]
        self.assertEqual(len(files), 4)
        for path in files:
            self.assertTrue(os.path.isfile(path), "应生成文件 %s" % path)

        expected = {
            "classes.csv": (
                ["id", "parent", "label", "desc"],
                len(data["classes"]),
            ),
            "properties.csv": (
                ["id", "kind", "domain", "range", "label", "flags"],
                len(data["object_properties"]) + len(data["data_properties"]),
            ),
            "instances.csv": (["id", "class", "label"], len(data["instances"])),
            "relations.csv": (["prop", "subject", "object"], len(data["relations"])),
        }
        for filename, (header, nrows) in expected.items():
            path = out_dir / filename
            self.assertTrue(path.is_file(), "缺少 %s" % filename)
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "%s 应为 UTF-8-sig" % filename)
            with open(path, encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(rows[0], header, "%s 表头不正确" % filename)
            self.assertEqual(len(rows) - 1, nrows, "%s 行数不正确" % filename)

        with open(out_dir / "classes.csv", encoding="utf-8-sig", newline="") as fh:
            class_rows = list(csv.DictReader(fh))
        book = next(r for r in class_rows if r["id"] == "Book")
        self.assertEqual(book["parent"], "Publication")
        self.assertEqual(book["label"], "图书")

        with open(out_dir / "properties.csv", encoding="utf-8-sig", newline="") as fh:
            prop_rows = list(csv.DictReader(fh))
        by_id = {r["id"]: r for r in prop_rows}
        self.assertEqual(by_id["writtenBy"]["kind"], "object")
        self.assertEqual(by_id["writtenBy"]["range"], "Person")
        self.assertEqual(by_id["hasTitle"]["kind"], "data")
        self.assertEqual(by_id["hasTitle"]["range"], "xsd:string")

        with open(out_dir / "relations.csv", encoding="utf-8-sig", newline="") as fh:
            rel_rows = list(csv.DictReader(fh))
        self.assertEqual(rel_rows[0], {"prop": "writtenBy", "subject": "b1", "object": "p1"})

    def test_04_property_flags_and_multi_class_instance(self):
        data = sample_data()
        data["object_properties"][0].update({"transitive": True, "inverse": "writes"})
        data["instances"][0]["class"] = ["Book", "Publication"]
        out_dir = self.tmp / "csv_flags"
        plugin_api.run_plugin("csv_tables", data, str(out_dir))
        with open(out_dir / "properties.csv", encoding="utf-8-sig", newline="") as fh:
            props = {r["id"]: r for r in csv.DictReader(fh)}
        flags = props["writtenBy"]["flags"]
        self.assertIn("transitive", flags)
        self.assertIn("inverse=writes", flags)
        with open(out_dir / "instances.csv", encoding="utf-8-sig", newline="") as fh:
            insts = {r["id"]: r for r in csv.DictReader(fh)}
        self.assertEqual(insts["b1"]["class"], "Book;Publication")

    def test_05_cli_run(self):
        data_path = self.tmp / "data.json"
        data_path.write_text(json.dumps(sample_data(), ensure_ascii=False), encoding="utf-8")
        out_dir = self.tmp / "cli_out"
        proc = _run_cli("plugin_api.py", ["run", "csv_tables", data_path, out_dir])
        self.assertEqual(proc.returncode, 0, _decode(proc)[1])
        for name in ("classes.csv", "properties.csv", "instances.csv", "relations.csv"):
            self.assertTrue((out_dir / name).is_file(), "CLI 应生成 %s" % name)

    def test_06_cli_unknown_plugin(self):
        data_path = self.tmp / "data.json"
        data_path.write_text(json.dumps(sample_data(), ensure_ascii=False), encoding="utf-8")
        proc = _run_cli("plugin_api.py", ["run", "nope", data_path, self.tmp / "x"])
        self.assertEqual(proc.returncode, 1)
        _, err = _decode(proc)
        self.assertIn("未找到插件", err)


if __name__ == "__main__":
    unittest.main()
