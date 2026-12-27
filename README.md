# onto-builder

领域本体工程流水线：**LLM 提案 + 形式化工具把关**。输入一份带出处的领域数据包（或术语表），
输出可验证的 OWL 2 DL 本体（Turtle）、推理校验结果与自包含 HTML 报告。纯标准库，离线可跑。

## 七步闭环方法论

界定范围 + 能力问题（CQ）先行 → 语料锚定与术语规范（每条术语带出处，抗幻觉）→
TBox 构建（类层次 / 类限制 / 属性公理 / 不交与覆盖）→ 推理校验 + 修复回路
（注入错误 → 检出 → 修正 → 复验）→ ABox 填充 → DL 推理 + CQ 验收 →
导出 OWL/Turtle + 自包含 HTML 报告。

## 快速开始

```bash
# 端到端跑示例（电商订单履约过程本体：DL 构造子 + Allen 13 互斥 + DL-safe 规则 + 唯一性约束 + 12 条 CQ）
python scripts/run.py examples/order-fulfillment/data.json out_order report.html

# 非事件领域示例（图书馆借阅本体：类层次 + 逆/传递/函数属性 + 6 条 CQ）
python scripts/run.py examples/library/data.json out_library report.html

# 最小模板（向后兼容基线）
python scripts/run.py assets/data_template.json out_tpl report.html

# 从术语表自动摄取（simple CSV / 声明式 spec）
python scripts/ingest.py simple IN.csv DATA.json --domain "..." --ns "http://example.org/x#" --verify
python scripts/ingest.py spec SPEC.json DATA.json --source SRC.json --verify

# 标准输入：从 RDF/OWL 文件导入（Turtle/RDF-XML/JSON-LD/N-Triples，支持本地 owl:imports）
python scripts/import_rdf.py ontology.ttl data.json --follow-imports --verify

# 多格式导出：RDF/XML、JSON-LD、N-Triples、Manchester、SHACL 形状
python scripts/export_formats.py DATA.json out_dir --formats ttl,rdfxml,jsonld,nt,manchester,shacl

# 第三方推理机复验（owlready2 + HermiT/Pellet，需 Java；不可用时优雅降级）
python scripts/verify_external.py out_order/ontology.ttl --summary out_order/run_summary.json

# 领域导出器插件（示例插件：导出四张 CSV）
python scripts/plugin_api.py list
python scripts/plugin_api.py run csv_tables DATA.json out_plugin

# 回归测试
python -m unittest discover -s tests -v
```

## 引擎能力

- **类公理**：单/多父类（`C ⊑ A ⊓ B`）、类限制（`some` ∃ / `only` ∀ / `notSome` ¬∃ /
  `min` / `max` / `hasValue`）、并覆盖（`C ⊑ A ⊔ B`）、类不交、定义类等价（`equivalent`，
  `C ≡ ⊓ 限制`）、名义类（`oneOf`）、键约束（`hasKey`）。
- **属性公理**：`subPropertyOf`、`inverse`、`symmetric`、`transitive`、`asymmetric`、
  `irreflexive`、`functional`、`inverseFunctional`、属性链 `chains`、属性不交、
  互斥属性组（Allen 13）。
- **外部层**：DL-safe 规则前向物化（带 provenance）、键唯一性约束（状态定位冲突）。
- **推理与校验**：一次闭包多重复用；硬冲突（逻辑矛盾）与开世界提示（未见证）分层；
  不可满足类、可判定性 lint（SROIQ 简单角色限制、DL-safe 规则、OWL 2 profile 边界）、
  结构/术语/词法校验。
- **标准 I/O**：`import_rdf.py` 导入 RDF/OWL；导出 Turtle / RDF/XML / JSON-LD / N-Triples /
  Manchester / SHACL 形状；`verify_external.py` 用 owlready2 + HermiT/Pellet 第三方复验。
- **插件**：`plugins/` 下的领域导出器（`plugin_api.py` 发现/运行），不进通用内核。

## 语义边界

- 开放世界语义（OWA）为准；`max`/`functional` 等"不同名即不同对象"的判定依赖
  唯一名假设（UNA），由 `reasoning.unique_names` 显式开关。
- 轻量推理器不是 HermiT/Pellet：不含消解性析取推理、不含 ∃ 头的反向规则回溯；
  需要完整 DL 判定时用 `scripts/verify_external.py`（owlready2 + HermiT/Pellet）复验，
  或把 `ontology.ttl` 导入 Protégé。第三方复验不可用（无 Java/owlready2）时脚本优雅降级。

## 文档

- `SKILL.md` — skill 入口：用途、快速开始、工作流、排错、资源索引。
- `references/methodology.md` — 方法论（七步闭环、六环节流程对应、坑清单、DL 理论对应）。
- `references/data_contract.md` — `data.json` 完整字段规范（含新增可选层与语义分层）。
- `references/ingest_guide.md` — 摄取前端两种模式、spec 字段、表达式语法。
- `plugins/README.md` — 领域导出器插件协议与示例。
- `examples/order-fulfillment/data.json` — 事件/过程本体完整示例（订单履约）。
- `examples/library/data.json` — 非事件领域示例（图书馆借阅）。
