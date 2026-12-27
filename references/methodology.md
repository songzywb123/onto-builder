# 本体工程方法论：七步闭环

本文件是 onto-builder 的理论内核。它描述**方法论与过程**，与领域无关。
核心范式：**LLM 提案 + 形式化工具把关**（神经-符号闭环）。让 LLM 负责生成候选
本体，让推理器负责判定对错并给出反例，二者构成迭代回路。

---

## 指导原则

1. **能力问题（CQ）先行**：先写 CQ（本体必须能回答的领域问题），再建本体。
   CQ 是本体评估的事实标准，后续每一步都拿它验收。
2. **语料锚定，拒绝幻觉**：每个术语、每条事实都要有出处（标准、术语表、教科书、
   权威数据库 + 章节/URL）。生成时不得引入锚定语料之外的词汇。
3. **TBox / ABox 分离**：TBox 存术语（类层次、属性、公理），ABox 存事实（个体、
   关系断言）。这是描述逻辑的基本约定，也是推理可判定的前提。
4. **OWL 2 DL / SROIQ(D) 可判定子集**：把语言约束在可判定的描述逻辑片段内，
   保证推理可判定（可终止）。判定的硬约束是**简单角色限制**：数量约束（≥n/≤n）
   与属性不交只能用在简单角色上；引擎会把越界写法记入 `validation.lint`。
5. **推理器把关**：一致性、不交性、不可满足类、域/值域推断必须由形式化工具验证，
   不能靠 LLM 自评。
6. **本体纯 DL、规则外置**：事件/过程类本体需要的一阶规则（如 `hasPayment ∧
   hasShipment → FulfilledOrder`）不写入 OWL 公理，而是作为外部 **DL-safe 规则**
   前向物化；违反 DL-safe（变量只出现在类原子中）的规则不物化并记 lint。
7. **区分硬矛盾与未见证**：开放世界语义（OWA）下，`∃r.C` 在 ABox 中找不到填充者
   不是矛盾（仅提示），`¬∃r.C` 碰到填充者、`A⊓B`（A⊥B）才是硬矛盾。
   而 `max`/`functional` 这类“不同名即不同对象”的判定依赖**唯一名假设 UNA**，
   由 `reasoning.unique_names` 控制。

---

## 七步闭环

### 第 1 步：界定范围与写 CQ（Scope & Competency Questions）
- 明确领域边界、粒度、用途。
- 写出 8~15 条 CQ，每条含：自然语言问题、检验点、SPARQL 骨架、期望答案。
- CQ 覆盖：类层次推理、关系查询、传递性、属性链、基数/不交等。
- 产物：`competency_questions`（数据包的 cq 部分）。

### 第 2 步：语料锚定（Corpus Grounding）
- 收集权威语料，抽取术语表：术语、同义词、上下位关系、定义。
- 每条术语标注出处（文件名 + 章节 / URL）；建议同时记录 `level`（抽象层级）、
  `synonym`（同义词）、`confidence`（抽取决信度）等锚定字段（见 ingest_guide）。
- 建立"允许词汇表"——生成阶段不得越界。
- 这一步是抗幻觉的命门：没有出处的术语一律不用。
- 产物：`meta.source_label` 与带 `hasSource` 的个体。

> 与**六环节本体工程流程**的对齐：
> 语料锚定 → 术语规范 → 概念化 → （公理）协调 → 操作化 → 验收。
> 本七步闭环里：第 2 步对应“语料锚定”+“术语规范”（校验阶段会报告同名异义）；
> 第 3 步对应“概念化”+“协调”（不交/限制/属性公理/并覆盖）；
> 第 6 步对应“操作化”+“验收”；第 4 步是两者的形式化闸门。

### 第 3 步：TBox 生成（Schema Construction）
- **类层次**：从上下位关系构建 class 树（默认单父类 `parent`；需多父类可用
  `parents: [...]` 表达 `C ⊑ A ⊓ B`）。
- **类限制**：`some`（∃）、`only`（∀）、`notSome`（¬∃）、`min`/`max`（数量）、
  `hasValue`（具体值）；`cover` 表达 `C ⊑ A ⊔ B`（如 `Event ⊑ AtomEvent ⊔ CompositeEvent`）。
- **对象属性**：定义 domain / range；按语义标注 `transitive`、`subPropertyOf`、
  `inverse`、`symmetric`、`asymmetric`、`irreflexive`、`functional`、
  `inverseFunctional`、`chains`（属性链）。典型：`immediatelyBefore ⊑ before`（子属性），
  `before` 传递且逆为 `after`（传递角色是非简单角色，不得再声明 asymmetric/irreflexive，
  这两个公理放在简单子属性 `immediatelyBefore` 上），
  `intervalMeets ∘ intervalMeets ⊑ intervalBefore`。
- **数据属性**：定义 domain / datatype（xsd:string / integer / ...），可标 `functional`。
- **不交公理**：语义互斥的类对（如 `A ⊥ B`）。这是检错的关键——推理器靠它发现
  LLM 把个体归错类。Allen 13 区间关系这类多路互斥用 `exclusive_property_groups` 声明。
- **规则层（可选）**：`rules` 声明外部 DL-safe 规则，前向物化到闭包中。
- **唯一性约束（可选）**：`uniqueness_constraints` 表达“同键只能对应一个值”
  （如对象状态在同时刻的位置唯一，检测定位冲突）。
- 约束：所有 domain/range 必须引用已定义的类，否则推理器无法做域值域推断。
- **判定边界**：SROIQ 简单角色限制——`min`/`max`（数量约束）、属性不交，以及对象的
  `asymmetric`/`irreflexive`/`functional`/`inverseFunctional` 公理只允许**简单角色**
  （非传递、非链目标、无非简单子属性）。因此传递角色（如 `before`）上不要声明
  `asymmetric`/`irreflexive`，改为在简单子属性（如 `immediatelyBefore`）上声明。
  越界会在 `validation.lint` 报告（不阻断构建，但导出 TTL 给外部 DL 推理机前必须改）。
- 产物：`classes` / `object_properties` / `data_properties` / `disjoint` / 可选层。

### 第 4 步：推理校验 + 修复回路（Validate & Repair）
- 先跑**数据包校验**（`validate_data`）：
  - 结构错误（errors）：重复 id、未定义引用、限制类型非法、规则原子不合法、环、
    关系断言格式错等；
  - 术语/词法告警（warnings）：同名异义（同一 label 对应多个 id）、数值/布尔字面量
    词法形式不符；
  - 可判定性 lint（lint）：简单角色越界（`simple_role_violation`）、非 DL-safe 规则
    （`rule_not_dl_safe`）。
- 再跑推理器（`Reasoner.verify`）得到闭包后的判定：
  - **硬冲突**（`violations`，类别见 data_contract）：不交类型冲突、`¬∃` 被填充、
    基数/函数属性超限、逆反/反自反被破坏、属性不交/互斥组被同对命中、唯一性冲突；
  - **不可满足类**（`unsatisfiable_details`）：不交祖先、`some` 与 `notSome` 矛盾、
    `min>max`、`only` 与 `some` 不相容；
  - **开世界提示**（`warnings`）：`some`/`min`/`hasValue`/`cover` 未见证；
  - 推断统计：域值域隐含类型（已**真正物化**）、传递闭包边、规则派生事实。
- **修复回路**：可注入一个"典型 LLM 错误"（把某实例标成与正确类不交的错误类），
  演示推理器检出冲突 → 依据语料修复 → 复验一致。用 `demo_injection` 字段配置。
- 一致性和无不满足类是进入下一步的门槛；开世界提示应在报告中显式列出而不强制修。
- 坑：注入错误类型时必须**叠加**（extra_classes）而非替换原类型，否则不交检测
  发现不了冲突；修复时要保留原有的多类型声明（引擎已内置此逻辑）。

### 第 5 步：ABox 填充（Instance Population）
- 从语料抽取个体：类型断言、数据属性值、关系断言。
- 每个个体尽量带 `hasSource` 数据属性指向出处。
- 关系断言要连通：孤立个体无法回答 CQ。
- 产物：`instances` / `relations`。

### 第 6 步：推理与验收（Inference & Acceptance）
- 推理服务（闭包一次算出、多处复用）：子类传递、属性闭包（子属性/逆/对称/
  属性链/传递）、域值域推断、`∀` 限制传播、DL-safe 规则物化，均带 provenance。
- 用 mini SPARQL 跑每条 CQ，比对期望答案；FAIL 时给出 `missing`/`extra` 诊断。
- **传递属性的两面性**：传递属性的闭包会把所有后继都物化出来。问"直接相邻"
  这类**直接关系**时，设 `inference:false` 关闭传递闭包（子属性/逆/规则仍生效）；
  问"间接可达"时保持开启。这是最常见的坑。
- 目标：CQ 全通过、一致性 True、硬冲突 0、不可满足类 0、lint 0。

### 第 7 步：导出与报告（Export & Report）
- 导出 OWL 2 DL Turtle：中文 label/comment、多父类 subClassOf、不交/属性不交、
  限制公理（someValuesFrom / allValuesFrom / complementOf / QualifiedCardinality /
  hasValue）、并覆盖（owl:unionOf）、属性特征（Transitive/Symmetric/Asymmetric/
  Irreflexive/Functional/InverseFunctional）、subPropertyOf、inverseOf、
  propertyChainAxiom、带数据类型字面量。规则、互斥属性组、唯一性约束以注释块
  记录（**外部约束，非 OWL 公理**）。
- 生成自包含单页 HTML 报告（用户偏好）：概览（含一致性/硬冲突/提示/规则派生/
  lint 统计）、类层次 SVG、属性表、个体浏览器、关系断言表、**校验明细**
  （硬冲突/提示/lint/结构错误/规则表）、能力验收（带诊断列）、本体全文。
  若本体描述"过程"，用 `display.timeline` 渲染阶段时间线。
- 声明边界：轻量推理器不等同于 HermiT/Pellet；要完整推理可把 TTL 导入 Protégé
  或接 owlready2。引擎不支持消解性析取推理、反向规则回溯（带 ∃ 头的规则只能查询重写）。

---

## 常见坑清单（Checklist）

| 坑 | 表现 | 规避 |
|---|---|---|
| 域/值域定义错位 | 推理推出荒谬类型 | domain/range 严格按语义，先画草图再写 |
| 传递闭包污染直接查询 | "直接相邻"查询返回所有后继 | 直接关系查询设 inference:false |
| 把 ∃ 未见证当矛盾 | 误报不一致 | 区分 violations（硬冲突）与 warnings（开世界提示） |
| UNA 与 OWA 混用 | max/functional 误报或漏报 | 用 `reasoning.unique_names` 显式声明假设 |
| 把 ∃ 当 ⊑ 存在公理 | OWL 不推出新个体 | `some` 只作为限制+提示，不自动造个体 |
| 传递属性做子属性被质疑 | `immediatelyBefore` 被当成传递 | 显式 `subPropertyOf`，并用 `inference:false` CQ 验证非传递性 |
| 数量约束挂在非简单角色 | 导出到外部推理机异常 | 另设非传递的“直接”属性；留意 `simple_role_violation` lint |
| 传递角色上声明 asymmetric/irreflexive | 违反 OWL 2 DL 全局限制（简单角色要求），外部推理机拒收 | 反对称/反自反只放在非传递的简单子属性上；传递角色只留 transitive+inverse；看 `simple_role_violation` lint |
| 规则变量只出现在类原子 | DL-safe 被破坏，推理不健全 | 变量必须至少出现在一个关系（ABox）原子；看 `rule_not_dl_safe` |
| Allen 13 关系同一对命中多个 | 区间关系矛盾 | 用 `exclusive_property_groups` 声明，靠引擎检出 |
| 同一对象同一时刻两个位置 | 状态定位冲突 | 用 `uniqueness_constraints` 声明 |
| 多列 CQ 验收只比第一列 | 误判 FAIL | 引擎已按整行拼接比较 |
| 注入冲突被覆盖 | 检出不交=False | 叠加错误类型到 extra_classes，不替换 |
| 术语无出处 | 幻觉公理 | 语料锚定阶段强制 hasSource |
| 类族孤立 | CQ 查不到 | ABox 填充时保证关系连通 |
| 越界到 OWL Full | 推理不可判定（不是“不终止”） | 不用逆转属性链等越界构造子，守 DL 子集 |

---

## 与描述逻辑（DL）理论的对应

- TBox / ABox 分离 → 描述逻辑知识库 K = ⟨T, A⟩。
- 一致性、不交、不可满足类 → 标准 DL 推理服务（satisfiability / consistency）。
- 子类传递 → 包含判定（subsumption）。
- 域值域推断 → 角色域/值域公理诱导的概念成员关系。
- `∀R.C` + `R(i,j)` → 推出 `C(j)`（引擎已物化）。
- `¬∃R.C` + `R(i,j)` 且 `C(j)` → 矛盾（引擎检出）。
- 属性链 / 传递 / 逆 / 对称 → 角色包含与角色运算；`subPropertyOf` → 角色包含。
- 外部规则 → DL-safe 规则（变量受限到 ABox 原子），对应经典的“理论层 → 规约 →
  物化”三步法；规则不是 OWL 公理，因而不抬高本体本身的表达力。
- 表达力/复杂度权衡 → 本流水线限制构造子，换取可判定与可审计：
  **OWL 2 DL 对应 SROIQ(D)**（OWL 1 DL 才是 SHOIN(D)）；轻量引擎实现的闭包
  是 SROIQ(D) 的一个**有界子集**（不含消解、不含名义量词参与的公理网络推理），
  完整判定需交给 HermiT/Pellet 等 DL 推理机。

---

## 新增能力与理论对应（v3）

以下能力把引擎从"轻量 TBox+ABox 闭包"补齐为"标准 OWL 2 DL 子集 + 标准互操作"。

### 1. 等价类定义（`equivalent`，OWL `owl:equivalentClass`）
- `equivalent` 是**正限制的合取**（`some` / `min` / `hasValue`），语义为
  `C ≡ R1.C1 ⊓ R2.C2 ...`。引擎做**正向识别**：当个体同时满足全部限制时，
  自动归入 `C`（provenance = `definition`）。不实现"不满足则不属于"的反向封闭
  （那需要否定作为失败，属 OWA 禁区）。
- 用途：把"由能力/状态定义的类"写成可判定定义（如 `ShippedOrder ≡ hasStatus.SHIPPED`），
  避免把定义类当原始类用。

### 2. 名义类枚举（`oneOf`，OWL `owl:oneOf`）
- `oneOf` 把类定义为有限个体集合 `{a, b, c}`，引擎自动把枚举成员归入该类。
- 开启 UNA 时，若某个体被断定为该类成员却不在枚举中，报硬冲突 `nominal_violation`。
  这对应 DL 中的名义量词（nominal）与 `{a,b,c}` 概念。

### 3. 键约束（`hasKey`，OWL `owl:hasKey`）
- `hasKey` 声明一组对象/数据属性为键。引擎在 UNA 下检查：同一类中两个不同个体
  若键值全部相同（且键值均已给出），报硬冲突 `key_violation`。
- 注意：`hasKey` 是**唯一性约束**，不是 OWL 公理化的主键推断；开世界下缺失键值不报错。

### 4. Profile 边界检查（`meta.profile`）
- 在 `meta` 中声明 `profile: "EL" | "QL" | "RL" | "DL"`，`validate_data` 会给出
  `profile_violation` 提示（advisory，不阻断）：
  - EL：只允许 `some` / `hasValue` / `min 0/1` 等受限构造，不允许 `allValuesFrom`、`max`、`not`、并覆盖、逆、不相交（按 profile 规则逐条检查）。
  - QL：限制在查询重写可用的构造（限定存在、基本角色）。
  - RL：限制在规则可实现的存在/值构造。
  - DL：不做额外限制（默认）。
- 目的：当本体要交给 ELK/QL 引擎/RL 规则引擎时，先做静态体检。

### 5. 标准格式导入（`scripts/import_rdf.py`）
- 基于 rdflib 读取 Turtle / RDF-XML / JSON-LD / N-Triples，映射回 `data.json`：
  类、`subClassOf`、`equivalentClass`（限制/交）、`oneOf`、`hasKey`、对象/数据属性、
  domain/range、特征（functional/inverse/transitive/symmetric/...）、`inverseOf`、
  `propertyChainAxiom`、个体与断言；可选 `--follow-imports` 递归本地 `owl:imports`。
  跳过的构造会在 stderr 列出，便于人工补齐。

### 6. 多格式导出（`scripts/export_formats.py`）
- 一次产出 `ontology.ttl` / `.rdf`（RDF-XML）/ `.jsonld` / `.nt` / `.omn`（Manchester）
  与 `shapes.ttl`（SHACL 形状，覆盖类、必填属性、基数、不交）。Turtle 与 `onto_engine.to_turtle` 一致。

### 7. 第三方推理机交叉验证（`scripts/verify_external.py`）
- 用 rdflib 把 TTL 转 N-Triples，交给 owlready2 + HermiT（默认）或 Pellet 做完整
  DL 一致性检查，返回退出码：0 一致 / 1 不一致 / 2 环境不可用。
- 定位：引擎做**快速、可解释、可审计**的闭包推理；HermiT/Pellet 做**完整判定**交叉验证。
  两者都一致才算通过；不一致时以外部推理机为准并回溯公理。

### 8. 插件（`scripts/plugin_api.py` + `plugins/`）
- 插件是接收 `(data, out_dir)` 的函数 `export(data, out_dir)`，可把本体转成领域交付物
  （CSV 表、配置、文档等）。`python scripts/plugin_api.py list` 列出，`run NAME DATA.json OUT_DIR` 执行。
- 示例 `plugins/csv_tables.py` 输出 classes/properties/individuals/relations 四张 CSV。
- 插件只读取 `data.json`，不修改引擎，保证核心可审计。
