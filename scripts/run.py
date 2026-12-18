# -*- coding: utf-8 -*-
"""
run.py — 一键运行完整本体工程流水线（build + report）

用法:
    python run.py <data.json> <output_dir> [report.html]

执行：领域数据包 -> 构建/校验/验收 -> ontology.ttl + run_summary.json
      -> 自包含 HTML 报告。所有领域内容来自 data.json。
"""
import os, sys
from build import main as build_main
from render_report import render

def run(data_path, out_dir, report_name="report.html"):
    build_main(data_path, out_dir)
    render(data_path, out_dir, report_name)
    print(f"\n完成。产物：")
    print(f"  {os.path.join(out_dir,'ontology.ttl')}")
    print(f"  {os.path.join(out_dir,'run_summary.json')}")
    print(f"  {os.path.join(out_dir,report_name)}")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法: python run.py <data.json> <output_dir> [report.html]")
        sys.exit(1)
    name = sys.argv[3] if len(sys.argv) > 3 else "report.html"
    run(sys.argv[1], sys.argv[2], name)
