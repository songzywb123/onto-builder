# 数据契约（data.json 字段规范）

onto-builder 的引擎完全领域无关：它只认下面的 JSON 结构。任何领域只要按此契约
提供数据包，即可跑通完整流水线。空白模板见 `assets/data_template.json`；完整示例
见 `examples/order-fulfillment/data.json`（事件/过程本体）与
`examples/library/data.json`（非事件领域）。

## 顶层结构

```json
{
  "meta": {...},
  "reasoning": {...},                 // 可选，推理假设
  "classes": [...],
  "object_properties": [...],
  "data_properties": [...],
  "disjoint": [...],
  "disjoint_properties": [...],       // 可选
  "exclusive_property_groups": [...], // 可选
  "rules": [...],                     // 可选
  "uniqueness_constraints": [...],    // 可选
  "instances": [...],
  "relations": [...],
  "competency_questions": [...],
  "demo_injection": {...},            // 可选
  "display": {...}                    // 可选
}
```

前 8 个字段是必需的（部分可为空数组）；其余均为可选。**所有新增字段都是
增量的：只写旧字段的数据包（如 assets/data_template.json）行为不变。**

> 语义分层很重要：引擎把结果分为两级。
> - **硬冲突（violations / 不可满足类）**：真正的逻辑矛盾，令 `consistent=false`，必须修复。
> - **开世界提示（warnings）**：ABox 尚未见证的存在性/覆盖要求，不矛盾，仅提示补全。
> 这一区分直接源自描述逻辑的开放世界语义（OWA）：`∃r.C` 在 ABox 里找不到
> 填充者不是矛盾，只是未知；相反 `¬∃r.C` 碰到填充者、`A ⊓ B`（A⊥B）才是矛盾。

## 字段详解

### meta
| 字段 | 类型 | 说明 |
|---|---|---|
| domain | string | 领域名称，显示在报告标题 |
| namespace | string | OWL 命名空间 IRI，如 `http://example.org/x#` |
| source_label | string | 语料来源标注（标准/术语表/章节），体现锚定 |
| description | string | 覆盖范围与用途的一句话说明 |
| profile | string | 可选，`DL`（默认，不限制）/`EL`/`QL`/`RL`；声明后 `validate_data` 对越出该 OWL 2 profile 的构造给出建议性 lint（`profile_violation`），不阻止构建 |

### classes — 类层次（含描述逻辑构造子）
每项：`{"id","parent","label","desc"}`，另均为可选：

| 字段 | 类型 | 说明 |
|---|---|---|
| `parents` | string[] | 多父类（`parent` 可同时给出，二者合并）。`C ⊑ A ⊓ B` |
| `restrictions` | object[] | 类限制公理，见下表 |
| `cover` | string[] | 并覆盖公理 `C ⊑ A ⊔ B`（如 `OrderEvent ⊑ OrderPlaced ⊔ PaymentReceived ⊔ PackageShipped ⊔ PackageDelivered`） |
| `disjoint_with` | string[] | 等价于在 `disjoint` 中写类对的简写 |
| `equivalent` | object[] | 定义类 `C ≡ ⊓ 限制`（限制项格式同 `restrictions`）。限制全为正类（`some`/`min`/`hasValue`）时做**充分条件识别**：满足全部限制的个体推出属于 `C`（provenance 记 `definition`）；含 `only`/`notSome`/`max` 时只作必要约束，不做闭世界识别 |
| `oneOf` | string[] | 名义类 `C ≡ {a, b, …}`（`owl:oneOf`）：列举个体自动获得类型（provenance 记 `nominal`）；在 UNA 下其他个体被归入 `C` → 硬冲突 `nominal_violation` |
| `hasKey` | string[] | 键约束 `owl:hasKey`（对象属性或数据属性 id 列表）：UNA 下同类两个不同个体键值全同 → 硬冲突 `key_violation`；键值不全的个体不参与比较 |

`restrictions` 每项：`{"type","prop","fill","n","ind"}`

| type | DL 读法 | 必需字段 | 引擎行为 |
|---|---|---|---|
| `some` | `∃prop.fill` | `prop`,`fill` | 未见证者 → 开世界提示 `some_not_witnessed` |
| `only` | `∀prop.fill` | `prop`,`fill` | 对已有填充者**物化**类型 `fill`（`∀R.C + R(i,j) ⊨ C(j)`） |
| `notSome` | `¬∃prop.fill` | `prop`,`fill` | 有填充者 → **硬冲突** `forbidden_filler` |
| `min` | `≥n prop.fill` | `prop`,`n`,`fill` 可省 | 不足 → 提示 `min_not_witnessed` |
| `max` | `≤n prop.fill` | `prop`,`n`,`fill` 可省 | 超过且 `unique_names=true` → **硬冲突** `max_cardinality` |
| `hasValue` | `∃prop.{ind}` | `prop`,`ind` | 未断言 → 提示 `hasValue_not_witnessed` |

**可判定性规则**：以下公理只允许**简单角色**（非传递、非链目标、无非简单子属性）：
`min`/`max`（数量约束）、属性不交（见 `disjoint_properties`）、以及对象属性的
`asymmetric` / `irreflexive` / `functional` / `inverseFunctional`。用于非简单角色会进入
`validation.lint`（`simple_role_violation`），因为越出 OWL 2 DL（SROIQ）全局限制
（W3C OWL 2 结构规范 §11.2 Restriction on Simple Roles）。

### object_properties — 对象属性
每项：`{"id","domain","range","label"}`，另均为可选：

| 字段 | 类型 | 语义 |
|---|---|---|
| `transitive` | bool | 传递闭包（`before∘before ⊑ before`） |
| `subPropertyOf` | string/string[] | 子属性公理 `direct ⊑ general`；断言与推理结果都向上传播 |
| `inverse` | string | 逆属性 `hasState` ⇄ `isStateOf`（双向自动登记） |
| `symmetric` | bool | 对称（等价于 `inverse` 为自己） |
| `asymmetric` | bool | 反对称：`p(a,b)` 与 `p(b,a)` 共存 → 硬冲突（须为**简单角色**，否则 lint） |
| `irreflexive` | bool | 反自反：`p(a,a)` → 硬冲突（须为**简单角色**，否则 lint） |
| `functional` | bool | 函数属性：同一主语的多个**不同**宾语 → 硬冲突（需 `unique_names=true`；须为**简单角色**） |
| `inverseFunctional` | bool | 逆函数属性：同一宾语的多个主语 → 硬冲突（需 UNA；须为**简单角色**） |
| `chains` | string[][] | 属性链 `p ∘ q ⊑ r`，写在**目标属性**上，如 `{"id":"intervalBefore","chains":[["intervalMeets","intervalMeets"]]}` |

典型事件本体用法：`immediatelyBefore ⊑ before`（子属性）、`before` 传递 + 逆 `after`
（传递角色是非简单角色，**不得**再声明 `asymmetric`/`irreflexive`；这两个公理放在
简单子属性 `immediatelyBefore` 上）、Allen 区间的 `intervalMeets ∘ intervalMeets ⊑ intervalBefore`。

### data_properties — 数据属性
每项：`{"id","domain","datatype","label"}`，可选 `functional: bool`。
- `datatype`：`xsd:string` / `xsd:integer` / `xsd:decimal` / `xsd:boolean` 等。
- 数值/布尔属性在 Turtle 中会带 `^^xsd:...` 数据类型；词法形式不符会在校验阶段告警。

### disjoint — 不交公理
`[[a, b], ...]`，每对是类 id。语义互斥的类对（如类 A 与类 B 互斥）。推理器据此
检出"个体同时属两个不交类"与"不可满足类"。

### disjoint_properties — 可选，属性不交
`[[p, q], ...]`，同一 `(subject, object)` 同时成立 `p` 与 `q` → **硬冲突**
（`disjoint_property`）。注意：OWL 2 DL 要求二者是简单角色，否则会记入 lint。

### exclusive_property_groups — 可选，互斥属性组
```json
{"id":"allen13", "note":"Allen 13 关系在同一对区间上互斥",
 "members":["intervalBefore","intervalMeets","intervalOverlaps", ...]}
```
同一 `(subject, object)` 上命中组内**两个及以上**成员 → **硬冲突**
（`exclusive_property_group`）。比逐对写 `disjoint_properties` 更简洁，且能容纳不可能
在 OWL 2 DL 中两两公理化的非简单角色。导出 TTL 时以注释块记录（外部约束，非 OWL 公理）。

### rules — 可选，外部 DL-safe 规则层
```json
{"id":"r2", "note":"规则链：订单关联运单且运单指定承运方 → 导出订单的发货承运商",
 "body":[{"p":"hasShipment","s":"?o","o":"?s"}, {"p":"hasCarrier","s":"?s","o":"?c"}],
 "head":{"p":"shippedBy","s":"?o","o":"?c"}}
```
- 原子两种写法：关系原子 `{"p":"prop","s":"?x","o":"?y"}`，类原子 `{"c":"Class","x":"?x"}`。
- 变量以 `?` 开头；也可写常量个体/类 id。
- **DL-safe 判定**：每个变量必须至少出现在一个**关系原子**中（ABox 原子）。
  不满足的规则不会物化，并记入 `validation.lint`（`rule_not_dl_safe`）。
- 语义定位：规则是**外部层**，不属于 OWL 公理；按通用原则「本体纯 DL、规则外置」，
  前向物化在闭包不动点内迭代，派生事实带 provenance（`rule:<id>`）参与后续
  冲突检出与 CQ 验收；导出 TTL 时以注释块保留，不写成 owl 公理。
- `enabled: false` 可临时关闭某条规则。

### uniqueness_constraints — 可选，键唯一性约束
```json
{"id":"U1", "subject_class":"Order", "link":"hasState",
 "key":"atTime", "value":"stateStatus",
 "label":"同一订单在同一时刻只能记录一种状态（状态记录冲突）"}
```
语义：主语（属 `subject_class`）通过 `link` 关联的状态个体，若共享同一 `key` 值
却给出不同的 `value` → **硬冲突**（`uniqueness_conflict`）。用于过程/状态本体中
「同一对象同一时刻只能处于一种状态」这类状态记录冲突检测。

### reasoning — 可选，推理假设开关
```json
{"unique_names": true, "domain_range": true, "all_value": true}
```
- `unique_names`（默认 `true`）：**唯一名假设 UNA**。开启时不同个体名视为不同个体，
  故 `functional` / `inverseFunctional` / `max` 的「多个不同填充者」才算冲突。
  关闭时按纯 OWA 处理（不同名可能指同一对象），这些检查会降级。
- `domain_range`（默认 `true`）：由 domain/range 推出隐含类型并真正物化。
- `all_value`（默认 `true`）：`∀prop.fill` 对已有填充者传播类型。

### instances — 个体
每项：`{"id","class","label","data"}`
- `id`：个体标识符。
- `class`：主类 id；**也可直接给数组实现多类型断言**（如 `["Order","Trackable"]`），
  或用 `classes` 字段补充。引擎会合并两者。
- `data`：数据属性字典，如 `{"hasCode":"X-001"}`。建议含 `hasSource` 标注出处。

### relations — 关系断言
`[[prop, subject, object], ...]`，三元组。prop 是对象属性 id，subject/object 是个体 id。

### competency_questions — 能力问题
每项：
```json
{
  "id":"CQ1",
  "zh":"自然语言问题",
  "meaning":"检验点",
  "sparql":"SELECT ?x WHERE { ?x a :ClassName }",
  "expect":["inst1","inst2"],
  "inference": true
}
```
- `sparql`：支持 `SELECT ?v WHERE { 三元组模式. 三元组模式 }`。
  - 变量 `?x`，类用 `a`，常量个体/类/属性用 `:id` 前缀。
  - 支持多模式变量联接；数据属性值可写裸字面量（如 `?x :orderCode SO1001`）。
- `expect`：期望的答案 id 列表（**顺序无关**，引擎排序后比较）；FAIL 时在摘要与
  报告中给出 `missing`/`extra` 诊断。
- `inference`：默认 `true`（展开子类 + 属性闭包 + 传递闭包 + 规则物化）。查直接关系
  时设 `false`：此时不算传递闭包，但子属性/逆/对称/规则仍生效。
- `expect_literal`：默认 `false`。数据属性查询（`SELECT ?v WHERE { :i :prop ?v }`）的
  期望值是字面量而不是个体 id，设 `true` 可跳过"期望答案不在个体集合中"的校验提示。

### demo_injection — 可选，修复回路演示
```json
{
  "instance":"inst1",
  "wrong_class":"WrongClass",
  "wrong_label":"错误类（演示用）",
  "correct_class":"RightClass",
  "reason":"依据锚定语料，实例应属 RightClass"
}
```
引擎会：叠加 wrong_class（不覆盖原有类型）→ 推理检出与正确类的不交冲突 →
移除错误类并把 `correct_class` 并入 `classes`（保留其它已声明类型，支持多类型个体）→ 复验。
报告里展示这个过程。不需要可删除整个字段。

### 硬冲突与提示的种类一览

| 类别 | kind | 触发 |
|---|---|---|
| 硬冲突 | `disjoint_types` | 个体同时属两个不交类 |
| 硬冲突 | `forbidden_filler` | `¬∃r.C` 却存在 `C` 填充者 |
| 硬冲突 | `max_cardinality` / `functional` / `inverseFunctional` | 不同填充者超过上限（需 UNA） |
| 硬冲突 | `asymmetric` / `irreflexive` | 反对称/反自反被破坏 |
| 硬冲突 | `disjoint_property` / `exclusive_property_group` | 属性不交 / 互斥组被同时命中 |
| 硬冲突 | `uniqueness_conflict` | 同键对应多个值（状态定位冲突） |
| 硬冲突 | `unsatisfiable`（类级） | 不交祖先、`some` 与 `notSome` 冲突、`min>max`、`only` 与 `some` 不相容 |
| 提示 | `some_not_witnessed` / `min_not_witnessed` / `hasValue_not_witnessed` | ABox 未见证存在性 |
| 提示 | `cover_not_witnessed` | `C ⊑ A ⊔ B` 的个体未归入任一分支 |

### display.timeline — 可选，阶段时间线
用于描述"过程/事件"类本体。结构：
```json
"display": {
  "timeline": [
    {"name":"阶段一 名称","time":"T0~T1",
     "fields":{
       "green":{"label":"环节A","text":"..."},
       "blue":{"label":"环节B","text":"..."},
       "amber":{"label":"关注点","text":"..."},
       "purple":{"label":"产出","text":"..."}
     }}
  ]
}
```
fields 的 key 决定标签配色（green/blue/amber/purple）。非过程型本体可删除 display。

---

## 命名约定

- 类 / 属性 / 个体 id：CamelCase 或 snake_case 均可，但同一数据包内保持一致。
- 中文内容用 label 字段，不要写进 id。
- 命名空间以 `#` 结尾。

## 从已有本体迁移

若已有 Python 形式的数据模型（如 `CLASS_HIERARCHY`、`INSTANCES`、`RELATIONS`
等列表），按本契约逐字段转成 JSON 即可：
- `(class, parent, label, desc)` 元组 → classes 项
- `(id, class, label, data)` 元组 → instances 项
- `(prop, subj, obj)` 元组 → relations 项

若已有 RDF/OWL 文件（Turtle / RDF/XML / JSON-LD / N-Triples），用标准输入前端自动转换：

```bash
python scripts/import_rdf.py ontology.ttl data.json --follow-imports --verify
```

映射范围：类层次（含多父类）、限制（some/only/notSome/min/max/hasValue）、等价定义、
并覆盖、名义类、hasKey、类不交、对象/数据属性公理、个体与断言、`owl:imports`（本地文件）。
不在映射范围的构造（命名类等价、`owl:sameAs`、数据属性限制、`disjointUnionOf` 等）会打印
`[warn] skipped ...` 并跳过，不会静默丢失。
