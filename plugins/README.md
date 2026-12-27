# 领域导出器插件（plugins/）

通用内核只负责"本体建模 → 推理校验 → Turtle / run_summary / HTML 报告"。
面向具体领域格式（表格、图数据库、文档等）的**导出器**属于领域扩展，放在本目录，
不进入 `scripts/onto_engine.py` 等通用内核。

## 插件协议

`plugins/` 下的每个 `.py` 文件就是一个插件（不需要把 `plugins` 做成 Python 包，
`plugin_api.py` 用 `importlib.util` 按文件路径加载）。模块级需要定义：

```python
NAME = "my_exporter"          # 插件名（str，唯一；默认取文件名）
DESCRIPTION = "一句话说明"     # 插件说明（str）
def export(data: dict, out_dir: str, **kwargs) -> dict:
    """把 data.json（dict）导出到 out_dir。
    返回 {"files": [导出的文件路径, ...], "notes": "可选说明"}。"""
```

约定：

- `export` 只读取 `data`（即 `data.json` 的完整 dict），不得修改它；
- 输出目录 `out_dir` 由调用方传入，插件负责在其中写文件；
- 返回值至少包含 `files` 列表；`notes`、`counts` 等附加字段可选；
- 加载/运行失败由 `plugin_api.py` 包装成 `PluginError`，不会破坏内核。

## 管理接口

```bash
# 列出可用插件
python scripts/plugin_api.py list

# 运行指定插件：插件名 data.json 输出目录
python scripts/plugin_api.py run csv_tables DATA.json OUT_DIR
```

也可以作为库使用：

```python
import sys
sys.path.insert(0, "scripts")
import plugin_api

plugin_api.list_plugins()                                  # [{"name", "description", "file", "error"}, ...]
mod = plugin_api.load_plugin("csv_tables")                 # 返回模块对象
plugin_api.run_plugin("csv_tables", data_dict, "out_dir")  # 返回 {"files": [...], "notes": ...}
```

## 如何写一个新插件（3 步）

1. 在 `plugins/` 下新建 `<名字>.py`，定义模块级 `NAME`、`DESCRIPTION` 和 `export(data, out_dir, **kwargs)`。
2. 在 `export` 里按需读取 `data` 的字段（`meta`、`classes`、`object_properties`、
   `data_properties`、`instances`、`relations` 等，完整契约见 `references/data_contract.md`），
   用 `os.makedirs(out_dir, exist_ok=True)` 保证目录存在，写出你的文件并收集路径。
3. 返回 `{"files": files, "notes": "..."}`；然后运行
   `python scripts/plugin_api.py list` 确认能被发现，
   `python scripts/plugin_api.py run <你的插件> examples/order-fulfillment/data.json out_plugin` 验证产物。

## 示例：`csv_tables.py`

`csv_tables` 是随仓库提供的最小示例，把 `data.json` 摊平为 4 张 CSV
（统一用 `utf-8-sig` 编码，Excel 直接双击打开不乱码）：

| 文件 | 表头 | 数据来源 |
| --- | --- | --- |
| `classes.csv` | `id,parent,label,desc` | `data["classes"]`（多父类用 `;` 连接） |
| `properties.csv` | `id,kind,domain,range,label,flags` | `object_properties`（`kind=object`，`range` 取 `range`）+ `data_properties`（`kind=data`，`range` 取 `datatype`）；`flags` 汇总 transitive/symmetric/inverse/subPropertyOf/chains 等 |
| `instances.csv` | `id,class,label` | `data["instances"]`（多类型用 `;` 连接） |
| `relations.csv` | `prop,subject,object` | `data["relations"]` 的 `[prop, subject, object]` 三元组 |

核心写法可参考：

```python
import csv, os

NAME = "my_exporter"
DESCRIPTION = "导出我的领域格式"

def export(data, out_dir, **kwargs):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "classes.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "label"])
        for cls in data.get("classes", []):
            writer.writerow([cls.get("id", ""), cls.get("label", "")])
    return {"files": [os.path.abspath(path)], "notes": "ok"}
```

更多细节直接看 `plugins/csv_tables.py`。
