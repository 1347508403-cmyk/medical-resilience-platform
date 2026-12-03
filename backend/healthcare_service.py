"""Healthcare-only platform adapter. Original engineering workbooks are read-only."""
from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / "1-代码相关" / "1-医疗系统" / "code"
DEFAULT_DATA = CODE.parent / "数据"
sys.path.insert(0, str(CODE))
from healthcare_resilience import RunConfig, run_healthcare_system
from healthcare_resilience.data_loader import load_scenario_input
from healthcare_resilience.models import SCENARIOS, DAMAGE_LABELS

FILES = ("0 地震动水准.xlsx", "1 医院基本信息.xlsx", "2 震后建筑修复时间.xlsx", "3 其他.xlsx")
DEFAULT_CRITERIA = {"count": 4, "lossTarget": .45, "recoveryTarget": 18,
                    "targetGrade": 2, "rl": [.8, 1, 1.2], "rt": [.9, 1.1, 1.3],
                    "matrix": [[1, 1, 2, 2], [2, 2, 2, 3], [2, 3, 3, 4], [3, 3, 4, 4]]}


def clean(value):
    if isinstance(value, np.ndarray):
        return clean(value.tolist())
    if isinstance(value, np.generic):
        return clean(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(clean(value), ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def describe_dataset(data_dir):
    data = load_scenario_input(data_dir)
    p = data.model_dir
    repair = pd.read_excel(p / FILES[2]).iloc[1:, 0].astype(str).tolist()
    infra = pd.read_excel(p / FILES[3], sheet_name="区域基础设施可用性").iloc[1:, 0].astype(str).tolist()
    staff = data.staff_loss_rate.iloc[:, 0].astype(str).tolist()
    ids = [name.split()[0] for name in data.hospital_names]
    def aligned(names):
        return len(names) >= len(ids) and all(names[i] == data.hospital_names[i] or names[i].split()[0] == ids[i] for i in range(len(ids)))
    mismatches = [name for name, labels in [("修复参数", repair), ("基础设施可用性", infra), ("人员伤亡率", staff)] if not aligned(labels)]
    population = pd.read_excel(p / FILES[3], sheet_name="人口数据")
    nodes = [{"id": str(row.iloc[0]), "lon": float(row.iloc[1]), "lat": float(row.iloc[2]), "population": float(row.iloc[3])} for _, row in population.iterrows()]
    if any(not math.isfinite(v) for node in nodes for v in (node["lon"], node["lat"])) or any(abs(n["lon"]) > 180 or abs(n["lat"]) > 85 for n in nodes):
        raise ValueError("人口需求点经纬度无效")
    if len({n["id"] for n in nodes}) != len(nodes):
        raise ValueError("人口需求点编号重复")
    # Preserve original row convention, but verify each demand block and hospital column.
    raw = data.travel_time.reshape(data.num_nodes, data.num_hospitals, 6)
    if not all(str(float(raw[i, 0, 0])) == str(float(population.iloc[i, 0])) and np.all(raw[i, :, 0] == raw[i, 0, 0]) for i in range(data.num_nodes)):
        raise ValueError("通行时间表需求点顺序与人口数据不一致")
    if not np.all(raw[:, :, 1] == raw[0, :, 1]):
        raise ValueError("通行时间表各需求点的医院列顺序不一致")
    hospitals = [{"id": ids[i], "name": name, "lon": float(data.hospital_info.iloc[i, 2]), "lat": float(data.hospital_info.iloc[i, 3]), "floors": int(data.floor_counts[i])} for i, name in enumerate(data.hospital_names)]
    warnings = [
        "本地工程输入为上海杨浦医院；试算报告医疗案例为宜兴，不能直接比对绝对结果。" if data_dir == DEFAULT_DATA else "地理位置及参数应由上传者核验。",
        "计算采用工程需求参数表的 0.1g/0.2g/0.3g/0.4g 四组响应；PGA文件单值仅作来源展示，不参与响应缩放。",
        "IDR表头标为 (%)，历史代码按无量纲比值解释；运行前必须明确选择单位。",
        "不确定性仅包含修复时间正态抽样和可配置资源扰动；结构状态固定，基础设施概率沿用期望折减，未实现全概率损伤链。",
        "系统功能沿用原代码的两步移动搜索可达性及距离衰减；通行时间按分钟、服务阈值15分钟。",
        "医院修复完成后整体救治能力恢复的假设沿用原代码；零修复时长且存在资源损失时不虚构恢复，T100不可判定。",
    ]
    if mismatches:
        warnings.insert(0, "医院名称不匹配：" + "、".join(mismatches) + "。仅可在确认后按历史代码的前N行位置映射用于兼容性测试。")
    return clean({"hospital_count": data.num_hospitals, "node_count": data.num_nodes,
        "hospitals": hospitals, "nodes": nodes, "travel_times": raw[:, :, 2:6],
        "scenario_labels": list(SCENARIOS), "pga_reference_g": data.pga.iloc[:, 0].tolist(),
        "coordinate_system": "WGS84 / EPSG:4326", "requires_legacy_mapping": bool(mismatches),
        "parameter_mapping": [{"hospital": h["name"], "repair_source": repair[i], "infra_source": infra[i], "staff_source": staff[i]} for i, h in enumerate(hospitals)],
        "warnings": warnings, "files": [{"name": name, "sha256": hashlib.sha256((p / name).read_bytes()).hexdigest(), "bytes": (p / name).stat().st_size} for name in FILES]})


def parse_config(payload, data_dir, output_dir):
    def integer(name, default, low, high):
        v = payload.get(name, default)
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise ValueError(f"{name} 须为 {low}–{high} 的整数")
        return v
    if payload.get("method_confirmed") is not True:
        raise ValueError("请先确认地震情景、IDR单位和当前模型范围")
    if payload.get("idr_unit") not in {"ratio", "percent"}:
        raise ValueError("请明确选择IDR单位")
    return RunConfig(data_dir=data_dir, output_dir=output_dir, export_reports=False,
        mode=payload.get("mode", "deterministic"), team_count=integer("teams", 2, 1, 50),
        control_time=integer("control_days", 365, 2, 2000), mcs=integer("samples", 100, 1, 2000),
        strategy=payload.get("strategy", "importance"), seed=integer("seed", 42, 0, 2147483647),
        ga_population=integer("ga_population", 16, 2, 64), ga_generations=integer("ga_generations", 20, 1, 100),
        idr_unit=payload["idr_unit"], resource_noise_std=float(payload.get("resource_noise_std", .03)))


def stats(values):
    a = np.asarray(values, dtype=float)
    valid = a[np.isfinite(a)]
    return {"mean": float(valid.mean()) if len(valid) == len(a) else None,
            "p05": float(np.quantile(valid, .05)) if len(valid) == len(a) else None,
            "p95": float(np.quantile(valid, .95)) if len(valid) == len(a) else None,
            "unresolved": int(len(a) - len(valid))}


def run_case(payload, data_dir, output_dir):
    meta = describe_dataset(data_dir)
    if meta["requires_legacy_mapping"] and payload.get("accept_legacy_mapping") is not True:
        raise ValueError("存在跨案例参数名称不一致，请先核对并确认位置映射，仅用于兼容性测试")
    config = parse_config(payload, data_dir, output_dir)
    result = run_healthcare_system(config)
    scenarios = []
    for s, label in enumerate(SCENARIOS):
        loss = result.system.recovery_initial_loss[s]
        strategies = {}
        for name, recovery in result.recovery.strategies.items():
            curves = recovery.function_curve[s, :, 1, :]
            strategies[name] = {"loss": stats(loss), "t100_days": stats(recovery.total_recovery_time[s]),
                "resilience_area": stats(recovery.resilience_index[s]), "days": recovery.function_curve[s, 0, 0],
                "curve_mean": curves.mean(axis=0), "curve_p05": np.quantile(curves, .05, axis=0), "curve_p95": np.quantile(curves, .95, axis=0),
                "samples": [{"loss": loss[i], "recovery_days": recovery.total_recovery_time[s, i], "resilience_area": recovery.resilience_index[s, i]} for i in range(config.mcs)],
                "schedule_first_sample": recovery.repair_schedule[s][0].to_dict("records")}
        scenarios.append({"label": label, "loss": stats(loss), "strategies": strategies,
            "hospitals": [{"id": h["id"], "name": h["name"], "state": int(result.structural.damage_state[s, i, 0]),
                "state_label": DAMAGE_LABELS[int(result.structural.damage_state[s, i, 0])],
                "max_idr_ratio": result.structural.max_idr[s, i], "function_ratio": float(result.hospital.function_ratio[s, i].mean()),
                "repair_days": stats(result.structural.repair_time[s, i])} for i, h in enumerate(meta["hospitals"])]})
    output = clean({"schema_version": 1, "system": "medical", "mode": config.mode, "sample_count": config.mcs,
        "seed": config.seed, "config": payload, "metadata": meta, "scenarios": scenarios,
        "status": "compatibility_test" if meta["requires_legacy_mapping"] else "calculated",
        "model_version": "healthcare-platform-v1", "units": {"repair_time": "days", "travel_time": "minutes", "idr": config.idr_unit}})
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "result.json", output)
    with (output_dir / "samples.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["情景", "模式", "策略", "样本", "功能损失", "T100(天，空白为未恢复)", "曲线面积指标"])
        for scenario in output["scenarios"]:
            for strategy, r in scenario["strategies"].items():
                for i, sample in enumerate(r["samples"]):
                    writer.writerow([scenario["label"], config.mode, strategy, i + 1, sample["loss"], sample["recovery_days"], sample["resilience_area"]])
    return output


def assess(result, criteria):
    c = criteria
    n = c.get("count")
    if type(n) is not int or not 2 <= n <= 6:
        raise ValueError("等级数量须为2–6")
    for field in ("lossTarget", "recoveryTarget"):
        if isinstance(c.get(field), bool) or not isinstance(c.get(field), (int, float)) or not math.isfinite(c[field]) or c[field] <= 0:
            raise ValueError("功能损失目标和恢复时间目标须为正的有限数")
    if c["lossTarget"] > 1:
        raise ValueError("功能损失目标应不大于1")
    if type(c.get("targetGrade")) is not int or not 1 <= c["targetGrade"] <= n:
        raise ValueError("目标等级超出范围")
    for axis in ("rl", "rt"):
        a = c.get(axis, [])
        if len(a) != n - 1 or any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in a) or any(a[i] >= a[i + 1] for i in range(len(a) - 1)):
            raise ValueError("分界系数须为递增正数，且比等级数量少1")
    matrix = c.get("matrix", [])
    if len(matrix) != n or any(len(row) != n or any(type(v) is not int or not 1 <= v <= n for v in row) for row in matrix):
        raise ValueError("等级矩阵尺寸或单元值无效")
    def bucket(v, bounds):
        return next((i for i, b in enumerate(bounds) if v <= b or math.isclose(v, b, rel_tol=0, abs_tol=8 * np.finfo(float).eps * max(1, abs(v), abs(b)))), len(bounds))
    rows = []
    for s in result["scenarios"]:
        for name, r in s["strategies"].items():
            counts, records = [0] * n, []
            for sample in r["samples"]:
                rl = sample["loss"] / c["lossTarget"]
                rt = sample["recovery_days"] / c["recoveryTarget"] if sample["recovery_days"] is not None else None
                grade = matrix[bucket(rl, c["rl"])][bucket(rt, c["rt"])] if rt is not None else None
                if grade is not None:
                    counts[grade - 1] += 1
                records.append({"rl": rl, "rt": rt, "grade": grade})
            total = len(records)
            rows.append({"scenario": s["label"], "strategy": name, "counts": counts, "probabilities": [v / total for v in counts],
                "unresolved": total - sum(counts), "meets_target_probability": sum(counts[:c["targetGrade"]]) / total,
                "samples": records})
    return {"criteria": c, "mode": result["mode"], "sample_count": result["sample_count"], "rows": rows}


def report_html(result, assessment):
    e = lambda value: html.escape(str(value))
    fmt = lambda value: "未完全恢复 / 无法判定" if value is None else f"{value:.4f}"
    rows = ""
    for s in result["scenarios"]:
        for name, r in s["strategies"].items():
            rows += f"<tr><td>{e(s['label'])}</td><td>{e(name)}</td><td>{fmt(r['loss']['mean'])}</td><td>{fmt(r['t100_days']['mean'])}</td><td>{fmt(r['resilience_area']['mean'])}</td></tr>"
    grades = "".join(f"<tr><td>{e(row['scenario'])}</td><td>{e(row['strategy'])}</td><td>{e(row['counts'])}</td><td>{row['unresolved']}</td><td>{row['meets_target_probability']:.2%}</td></tr>" for row in assessment["rows"])
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>医疗系统韧性计算报告</title>
    <style>body{{font:16px/1.7 'Microsoft YaHei',sans-serif;max-width:1000px;margin:40px auto;padding:25px;color:#21354d}}table{{width:100%;border-collapse:collapse}}td,th{{border:1px solid #ccd5dd;padding:10px;text-align:left}}th{{background:#edf2f7}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}h1,h2{{color:#172f50}}@media print{{body{{margin:0;font-size:11pt}}}}</style>
    <h1>医疗系统韧性计算报告</h1><p>模式：{e(result['mode'])}；样本数：{result['sample_count']}；种子：{result['seed']}；状态：{e(result['status'])}。</p>
    <h2>计算范围与数据来源</h2><ul>{''.join('<li>'+e(w)+'</li>' for w in result['metadata']['warnings'])}</ul>
    <h2>运行配置</h2><pre>{e(json.dumps(result['config'], ensure_ascii=False, indent=2))}</pre>
    <h2>功能与恢复结果</h2><table><tr><th>情景</th><th>策略</th><th>功能损失均值</th><th>T100均值 天</th><th>曲线面积指标</th></tr>{rows}</table>
    <p>T100表示在当前恢复模型下完全恢复的时间。存在未恢复样本时不报告有限均值；面积指标为指定控制期内归一化阶梯曲线的精确积分。</p>
    <h2>用户配置的分级规则</h2><pre>{e(json.dumps(assessment['criteria'], ensure_ascii=False, indent=2))}</pre>
    <table><tr><th>情景</th><th>策略</th><th>各级样本数</th><th>未分级</th><th>达标比例</th></tr>{grades}</table>
    <p>逐样本分级后统计概率；未完全恢复的样本单独列示，不能以均值等级替代等级概率。默认目标为界面测试值，不是医疗系统规范目标。</p>
    <h2>参数行映射</h2><pre>{e(json.dumps(result['metadata']['parameter_mapping'], ensure_ascii=False, indent=2))}</pre>
    <h2>输入文件校验值</h2><pre>{e(json.dumps(result['metadata']['files'], ensure_ascii=False, indent=2))}</pre></html>'''
