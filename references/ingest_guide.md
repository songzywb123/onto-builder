# 术语表摄取器（前置环节）使用指南

`scripts/ingest.py` 把结构化术语表自动抽取为 `data.json`，供后续 `run.py` 消费。
这一步实现"给术语表就出本体"的前半程；引擎代码不含任何领域常量，全部由
声明式 spec 描述。纯标准库，离线可跑、可审计。

---

## 两种模式

### A. simple 模式（零配置 CSV）

适用于最常见的两列术语表：`term`（术语）与 `parent`（上位词）。
被其它行引用为 parent 的术语自动成为**类**并建立父子层次；叶子术语成为**个体**。

```bash
python scripts/ingest.py simple IN.csv OUT.json \
  --domain "领域名" --ns "http://example.org/x#" \
  --term-col term --parent-col parent \
  --code-col code --def-col definition --source-col source \
  --level-col level --synonym-col synonym --confidence-col confidence \
  --verify
```

- 必填：`IN.csv`、`OUT.json`。
- 可选列：`code`（术语编码）、`definition`（定义）、`source`（出处）、
  `level`（术语抽象层级）、`synonym`（同义词）、`confidence`（抽取决信度）；不给则跳过。
  后三项对应通用语料锚定术语字段（术语抽象层级、同义形、抽取决信度），便于事后审计
  “每条术语的层级/同义形/把握度”。
- `--verify`：生成后立即跑一遍校验、推理与 CQ 验收，结构错误/硬冲突/lint 为 0
  且 CQ 全过才返回 0。

语义要点：`parent` 列决定层次。若术语 X 的 parent 是 Y，而 Y 的 parent 是 Z，
则得到类层次 `Thing > Z > Y`，X 作为 Y 的个体；未被任何行引用的叶子术语成为个体。

### B. spec 模式（任意结构化术语表）

适用于带编码、名称查表、分组维度的结构化分类表。全声明式配置：

```bash
python scripts/ingest.py spec SPEC.json OUT.json \
  --source SRC.json --verify
```

`--source` 覆盖 spec 里的 `input.source`（便于本机路径不写死在配置里）。

---

## spec 字段详解

### input — 输入与编码
| 字段 | 说明 |
|---|---|
| `format` | `json_map` / `json_list` / `csv` |
| `source` | 源路径（相对 spec 文件或绝对；可被 --source 覆盖） |
| `map_key` | json_map 时取哪个键作为记录表 |
| `bitfields` | 位域编码：`[{name,shift,mask},...]`。key 按位解出各字段 |
| `code_format` | `dotted`（点分展示）或 `int` |
| `lookups` | 名称查表：`{字段: {map_key, fields}}`，用相关字段拼 key 去另一张表取名 |
| `columns` | csv 时标准列名 → 实际列名映射（term/parent/code/definition/source） |

位域编码如何工作：若 key 是整数，`field = (key >> shift) & mask`。`lookups` 用指定
字段（其余置 0）重新编码成 key 去查名称表——这是把"名称按多维编码索引"的标准表
转成可读名称的通用处理方式。

### filter — 过滤
`{"field":1, "field2_in":[...], "field3_not":...}`。
支持精确值、`_in`（在列表内）、`_not`（不等于）。

### schema — 本体结构
- `static_classes`：顶层固定类 `[{id,parent,label,desc}]`。
- `data_properties[].from`：支持表达式（`field:xxx` / `lookup:xxx` / `literal:xxx` /
  `value` / `code_string` / `source`）；`group.data_properties` 额外支持 `group_key`。
- `dynamic_class`：从字段/查表值动态生成类。关键字段：
  - `from`：取值表达式（如 `lookup:category_name`）
  - `parent`：生成类的父类
  - `normalize`：`sanitize`（直接清洗）/`family_map`（精确映射）/`keyword_rules`（关键词规则）
  - `keyword_rules`：`[{id,label,keywords:[...]}]`，按顺序做大小写不敏感的子串匹配——
    这是处理术语变体（大小写/连字符/斜杠）的推荐方式
  - `family_map`：精确名 → id 或 `{id,label}`
  - `fallback` / `fallback_label`：未匹配时的兜底类
  - `label_map`：类 id → 中文显示名
- `group`：把某维度做成个体。关键字段：`from` 取值，`class` 类名，
  `id_map`（值 → id 或 `{id,label}`），`relation`（对象属性），
  `data_properties`（如分组编码；取值表达式用 `group_key` 表示分组维度自身的原始键）。
  数值型字段与字符串键自动兼容。
- `object_properties` / `data_properties`：显式声明。
- `disjoint`：不交公理 `[[a,b],...]`。也可设 `dynamic_class.auto_siblings_disjoint:true`
  自动生成兄弟类互斥（谨慎：仅当兄弟类语义确实互斥时）。
- `instance`：个体生成。`prefix`、`id_from`（拼 id 的字段）、`name_from`（值表达式）、
  `cap_per_group_class`（每个分组×类最多取几个，防止爆炸）、
  `data_properties`（从字段/查表取值的属性）。

### auto — 自动生成
- `cq`：`by_class`（类 id 或 `"all"`/`"leaf"`）、`by_group`（组 id 或 `"all"`）、
  `by_class_and_group`（`[[类,组],...]`）、`root_count`（顶层类，测传递推理）。
  期望答案从抽取结果直接计算，保证自洽。
- `injection`：注入演示。`instance_class` + `wrong_class`（须与前者不交）+
  `prefer_group`，引擎自动挑选一个合适个体演示"误标→检出→修复"。

---

## 表达式语法（expr）

用于 `from` / `name_from` 等取值处：
- `field:xxx` — 记录字段
- `lookup:xxx` — 名称查表结果
- `literal:xxx` — 常量文本
- `value` — 记录原始名称
- `code_string` — 编码展示串
- `source` — 来源文件名
- `group_key` — 分组维度自身的原始键（仅用于 group.data_properties）

---

## 推荐工作流

1. 先看术语表结构：是 CSV 两列（simple），还是带编码/查表（spec）？
2. simple：直接跑，确认类层次与 CQ 合理。
3. spec：按上面字段说明编写 SPEC.json——先改 `input`（编码/查表），
   再改 `filter`（切片），再改 `schema`（类/组/属性），最后 `auto`（CQ/注入）。
4. 一律带 `--verify` 跑，确保所有 CQ 通过、一致性 True。
5. 生成的数据包可直接交给 `python scripts/run.py OUT.json OUTDIR report.html`
   出完整报告；或在 ingest 阶段就检查 `data.json` 是否符合预期。

---

## 已知边界

- SPARQL 子集：只支持 `SELECT ... WHERE { s p o . ... }` 的合取模式，
  支持 `:id` 常量与裸字面量（数据属性值，如 `?x :eventCode R001`，不需引号），
  不支持 FILTER / OPTIONAL / UNION / 聚合 / 否定。这是引擎的刻意简化。
- 摄取器只生成“提案层”：类层次、对象/数据属性声明、个体、关系、不交、
  CQ 与注入演示。**不自动生成** DL 限制公理（`some`/`all`/`notSome`/`min`/`max`/
  `hasValue`/`cover`）、属性公理（传递/互逆/链/对称/不对称/反自反/函数/域值域/
  属性不交）、DL-safe 规则层 `rules`、唯一性约束 `uniqueness_constraints` 与
  互斥属性组 `exclusive_property_groups`。这些需在生成的 `data.json` 上按
  `references/data_contract.md` 手写可选字段（或缺省即得更弱但合法的本体）。
- `cap_per_group_class` 是抽样上限：大术语表全量展开可能生成上万个体，
  建议先小 cap 验证结构，再按需放大。
- 关键词规则是启发式：语义边界模糊时应由领域专家复核 `keyword_rules`
  的顺序与归属。
- 摄取器是"提案"环节：生成的数据包仍应人工/LLM 复核，尤其是
  `disjoint` 与 `keyword_rules`，再进入形式化把关。
