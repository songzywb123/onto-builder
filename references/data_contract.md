# 数据契约（data.json 字段规范）

onto-builder 的引擎完全领域无关：它只认下面的 JSON 结构。任何领域只要按此契约
提供数据包，即可跑通完整流水线。空白模板见 `assets/data_template.json`。

## 顶层结构

```json
{
  "meta": {...},
  "classes": [...],
  "object_properties": [...],
  "data_properties": [...],
  "disjoint": [...],
  "instances": [...],
  "relations": [...],
  "competency_questions": [...],
  "demo_injection": {...},   // 可选
  "display": {...}           // 可选
}
```

前 8 个字段是必需的（部分可为空数组）；后两个可选。

## 字段详解

### meta
| 字段 | 类型 | 说明 |
|---|---|---|
| domain | string | 领域名称，显示在报告标题 |
| namespace | string | OWL 命名空间 IRI，如 `http://example.org/x#` |
| source_label | string | 语料来源标注（标准/术语表/章节），体现锚定 |
| description | string | 覆盖范围与用途的一句话说明 |

### classes — 类层次
每项：`{"id","parent","label","desc"}`
- `id`：英文标识符（字母/数字/下划线），不带冒号。如 `Person`。
- `parent`：父类 id；顶层类填 `null`。**只能有一个父类**（单继承树）。
- `label`：中文显示名。
- `desc`：可选说明，写入 Turtle 的 rdfs:comment。

### object_properties — 对象属性
每项：`{"id","domain","range","label","transitive"}`
- `domain` / `range`：必须是已定义的类 id。
- `transitive`：布尔，`true` 时声明为 owl:TransitiveProperty 并计算传递闭包。
  典型传递属性：`partOf`、`locatedIn`（视语义）。

### data_properties — 数据属性
每项：`{"id","domain","datatype","label"}`
- `datatype`：`xsd:string` / `xsd:integer` / `xsd:decimal` 等。

### disjoint — 不交公理
`[[a, b], ...]`，每对是类 id。语义互斥的类对（如类 A 与类 B 互斥）。推理器据此
检出"个体同时属两个不交类"与"不可满足类"。

### instances — 个体
每项：`{"id","class","label","data"}`
- `id`：个体标识符。
- `class`：**一个**主类 id（多类型需求可用 demo_injection 的叠加机制）。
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
  - 支持多模式变量联接。
- `expect`：期望的答案 id 列表（**顺序无关**，引擎排序后比较）。
- `inference`：默认 `true`（展开子类 + 传递闭包）。查直接关系时设 `false`。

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
引擎会：叠加 wrong_class → 推理检出与正确类的不交冲突 → 移除错误类型并恢复
correct_class → 复验。报告里展示这个过程。不需要可删除整个字段。

### display.timeline — 可选，阶段时间线
用于描述"过程/行动"类本体。结构：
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
