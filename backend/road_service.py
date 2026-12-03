"""Uncertainty-aware road traffic resilience adapter.

The platform retains the workbook inputs and Monte Carlo damage sampling, while
using the legacy road script's BPR traffic assignment and total travel time (TTT)
for the recovery-period function-loss and resilience calculations.
"""
from __future__ import annotations

import csv
import heapq
import hashlib
import html
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from .medical_common import clean, stats, validate_criteria, write_json, mean_grade


ROOT = Path(__file__).resolve().parents[1]
ROAD_ROOT = ROOT / "1-代码相关" / "4-道路交通系统"
DEFAULT_DATA = ROAD_ROOT / "数据"
FRAGILITY_FILE = ROAD_ROOT / "code" / "道路交通系统组件地震易损性数据.xlsx"
CRITERIA_FILE = ROAD_ROOT / "code" / "韧性指标目标值及韧性等级划分.xlsx"
MODEL_VERSION = "road-traffic-uncertainty-v2"

# Process-level parallelism is used for independent MCS samples.  Keep the
# default bounded so a web request cannot consume every logical CPU on a
# shared workstation; callers can override it with ``workers``.
MAX_MCS_WORKERS = 8

INFO_CANDIDATES = (
    "1 道路交通系统基础信息.xlsx",
    "杨浦区__道路交通系统基础信息.xlsx",
)
REPAIR_CANDIDATES = (
    "2 组件修复时间.xlsx",
    "杨浦区__组件修复时间.xlsx",
)
FRAGILITY_CANDIDATES = (
    "道路交通系统组件地震易损性数据.xlsx",
)
CRITERIA_CANDIDATES = (
    "韧性指标目标值及韧性等级划分.xlsx",
)
SCENARIO_CANDIDATES = ("道路地震场景输入.xlsx", "道路地震动场景.xlsx", "地震场景输入.xlsx")
ROAD_FILES = INFO_CANDIDATES[:1] + REPAIR_CANDIDATES[:1]

STATE_LABELS = ["基本完好", "轻微破坏", "中等破坏", "严重破坏", "完全破坏"]
STATE_STATUS = ["normal", "minor", "moderate", "severe", "destroyed"]

# The current road workbook contains means only.  The adapter therefore samples
# damage states and keeps the conditional repair duration at the supplied table
# mean; uncertainty from repair scheduling still propagates through each sample.
TRAFFIC_FUNCTION_FACTORS = np.array([1.0, 0.7, 0.3, 0.01, 0.01])
TRAFFIC_ASSIGNMENT_FACTORS = np.array([0.2, 0.15, 0.15, 0.1, 0.1, 0.01, 0.05, 0.05, 0.05, 0.05])
BPR_ALPHA = 0.15
BPR_BETA = 4

WARNINGS = [
    "道路基础信息工作簿的易损性需求参数为 RGD(m)，当前示例没有 RGD 空间场；若未另行输入，按原道路程序以统一 PGA 数值作为 RGD 代理。",
    "桥梁使用统一 PGA(g) 计算对数正态易损性；组件状态按超越概率转化为五状态概率后逐组件抽样。",
    "修复时间工作簿只有状态均值，没有标准差；本版本不臆造条件修复时间分布，样本差异来自损伤状态和修复队伍调度。",
    "系统功能仅评价恢复期交通流服务；震前、震后及各修复时刻均按 BPR 交通分配计算总出行时间 TTT。",
    "路段损伤状态按原道路程序的容量和自由流时间折减系数处理，并在每个修复时刻重新执行交通分配。",
]


def _model_dir(data_dir: str | Path) -> Path:
    root = Path(data_dir)
    candidate = root / "模型文件"
    return candidate if candidate.is_dir() else root


def _find_file(folder: Path, names: tuple[str, ...], required: bool = True) -> Path | None:
    for name in names:
        path = folder / name
        if path.is_file():
            return path
    # Uploaded datasets may retain a user-facing prefix.  Match the semantic
    # suffix only after checking the explicit names above.
    for path in sorted(folder.glob("*.xlsx")):
        if any(token in path.name for token in ("道路交通系统基础信息", "组件修复时间", "易损性", "韧性指标")):
            if any("基础信息" in name for name in names) and "基础信息" in path.name:
                return path
            if any("修复时间" in name for name in names) and "修复时间" in path.name:
                return path
            if any("易损性" in name for name in names) and "易损性" in path.name:
                return path
            if any("韧性指标" in name for name in names) and "韧性指标" in path.name:
                return path
    if required:
        raise ValueError(f"缺少道路输入工作簿：{names[0]}")
    return None


def _finite_rows(frame: pd.DataFrame, first_column: int = 0) -> pd.DataFrame:
    frame = frame.dropna(how="all").copy()
    if first_column < frame.shape[1]:
        frame = frame[frame.iloc[:, first_column].notna()]
    return frame.reset_index(drop=True)


def _numeric(value: Any) -> float | None:
    try:
        if value is None or (isinstance(value, str) and value.strip() in {"", "-", "—"}):
            return None
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + math.erf(value / math.sqrt(2.0)))


def _read_fragility(path: Path) -> dict[int, dict[str, Any]]:
    raw = pd.read_excel(path, sheet_name="易损性参数", header=None)
    if raw.shape[0] < 3 or raw.shape[1] < 9:
        raise ValueError("道路易损性工作簿的易损性参数表不完整")
    values: dict[int, dict[str, Any]] = {}
    for row_index in range(2, raw.shape[0]):
        type_id = _numeric(raw.iloc[row_index, 1])
        if type_id is None:
            continue
        type_id = int(type_id)
        demand = str(raw.iloc[row_index, 2]).strip() if raw.shape[1] > 2 else "PGA(g)"
        thresholds = []
        for pair_start in (3, 5, 7, 9):
            median = _numeric(raw.iloc[row_index, pair_start]) if pair_start < raw.shape[1] else None
            beta = _numeric(raw.iloc[row_index, pair_start + 1]) if pair_start + 1 < raw.shape[1] else None
            thresholds.append((median, beta))
        values[type_id] = {"demand": demand, "thresholds": thresholds}
    if not values:
        raise ValueError("易损性参数表没有有效组件类型")
    return values


def _demand_kind(value: Any, type_id: int | None = None) -> str:
    """Normalize the fragility demand label to the available input channels.

    Road workbooks identify the engineering demand parameter in the table
    itself (normally ``RGD(m)`` for roads and ``PGA(g)`` for bridges).  Keep a
    type-based fallback for older sheets that left that column blank.
    """
    label = str(value or "").strip().upper().replace(" ", "")
    if "RGD" in label:
        return "rgd"
    if "PGA" in label:
        return "pga"
    # Some legacy files call the ground-motion column PGV.  The platform has
    # no PGV input channel, so retain the explicit PGA fallback rather than
    # silently treating it as a road RGD value.
    if "PGV" in label:
        return "pga"
    return "rgd" if int(type_id or 0) == 1 else "pga"


def _read_criteria(path: Path | None) -> dict[str, Any]:
    # The workbook is a three-level legacy table.  Keep its target values while
    # using the platform's editable 4-level matrix as the default UI contract.
    loss_target, recovery_target = 0.30, 15.0
    if path and path.is_file():
        try:
            target = pd.read_excel(path, sheet_name="韧性指标目标值")
            names = target.iloc[:, 0].astype(str).tolist()
            vals = target.iloc[:, 1].astype(float).tolist()
            for name, value in zip(names, vals):
                if "流量" in name:
                    loss_target = float(value)
                elif "恢复" in name:
                    recovery_target = float(value)
        except (ValueError, IndexError, KeyError):
            pass
    return {
        "count": 4,
        "lossTarget": loss_target,
        "recoveryTarget": recovery_target,
        "targetGrade": 2,
        "rl": [0.8, 1.0, 1.2],
        "rt": [0.9, 1.1, 1.3],
        "matrix": [[1, 1, 2, 3], [1, 2, 3, 4], [2, 3, 4, 4], [3, 4, 4, 4]],
    }

def _read_scenario(path: Path | None, component_ids: np.ndarray) -> dict[str, Any] | None:
    if not path or not path.is_file():
        return None
    raw = pd.read_excel(path, sheet_name=0)
    cols = {str(c).strip().lower(): c for c in raw.columns}
    def find(*names):
        for name in names:
            for key, value in cols.items():
                if name in key: return value
        return None
    cid, pga, rgd = find("组件编号", "component", "id"), find("pga"), find("rgd")
    if cid is None or pga is None:
        raise ValueError("非一致道路地震场景表必须包含组件编号和 PGA(g) 列")
    values = {}
    for _, row in raw.iterrows():
        key = _numeric(row[cid]); pv = _numeric(row[pga]); rv = _numeric(row[rgd]) if rgd is not None else None
        if key is None or pv is None or pv <= 0 or (rgd is not None and (rv is None or rv <= 0)):
            continue
        values[int(key)] = {"pga_g": pv, "road_rgd_m": rv if rv is not None else pv}
    missing = [int(v) for v in component_ids if int(v) not in values]
    if missing: raise ValueError(f"非一致道路地震场景缺少组件编号：{missing[:8]}")
    return {"path": str(path.name), "values": values}


def load_data(data_dir: str | Path) -> dict[str, Any]:
    folder = _model_dir(data_dir)
    info_path = _find_file(folder, INFO_CANDIDATES)
    repair_path = _find_file(folder, REPAIR_CANDIDATES)
    fragility_path = _find_file(folder, FRAGILITY_CANDIDATES, required=False) or FRAGILITY_FILE
    criteria_path = _find_file(folder, CRITERIA_CANDIDATES, required=False) or CRITERIA_FILE

    nodes_frame = _finite_rows(pd.read_excel(info_path, sheet_name="节点信息"))
    links_frame = _finite_rows(pd.read_excel(info_path, sheet_name="线路信息"))
    components_frame = _finite_rows(pd.read_excel(info_path, sheet_name="组件信息"))
    demand_raw = pd.read_excel(info_path, sheet_name="交通需求矩阵", header=None)
    demand_raw = demand_raw.dropna(how="all").dropna(axis=1, how="all")
    demand = demand_raw.iloc[1:, 1:].to_numpy(dtype=float)

    if nodes_frame.empty or links_frame.empty or components_frame.empty:
        raise ValueError("道路节点、线路或组件表为空")
    node_ids = nodes_frame.iloc[:, 0].astype(int).to_numpy()
    node_index = {int(value): index for index, value in enumerate(node_ids)}
    if len(node_index) != len(node_ids):
        raise ValueError("道路节点编号重复")
    n = len(node_ids)
    if demand.shape != (n, n):
        # Some Excel exports leave a trailing blank row/column.  Crop only if
        # the matrix is otherwise compatible; silently padding would hide errors.
        if demand.shape[0] >= n and demand.shape[1] >= n:
            demand = demand[:n, :n]
        else:
            raise ValueError(f"交通需求矩阵应为 {n}×{n}，实际为 {demand.shape[0]}×{demand.shape[1]}")
    demand = np.nan_to_num(demand, nan=0.0)
    np.fill_diagonal(demand, 0.0)

    def endpoints(frame: pd.DataFrame, start_column: int, end_column: int) -> tuple[np.ndarray, np.ndarray]:
        starts, ends = [], []
        for row in frame.itertuples(index=False, name=None):
            try:
                starts.append(node_index[int(row[start_column])])
                ends.append(node_index[int(row[end_column])])
            except (KeyError, TypeError, ValueError, IndexError):
                raise ValueError("线路/组件端点必须引用已定义的节点编号")
        return np.asarray(starts, dtype=int), np.asarray(ends, dtype=int)

    link_starts, link_ends = endpoints(links_frame, 1, 2)
    component_starts, component_ends = endpoints(components_frame, 2, 3)
    links = {
        "ids": links_frame.iloc[:, 0].astype(int).to_numpy(),
        "starts": link_starts,
        "ends": link_ends,
        "lengths": links_frame.iloc[:, 3].astype(float).to_numpy(),
        "capacities": links_frame.iloc[:, 4].astype(float).to_numpy(),
        "speeds": links_frame.iloc[:, 5].astype(float).to_numpy(),
    }
    components = {
        "ids": components_frame.iloc[:, 0].astype(int).to_numpy(),
        "types": components_frame.iloc[:, 1].astype(int).to_numpy(),
        "starts": component_starts,
        "ends": component_ends,
        "lon": components_frame.iloc[:, 4].astype(float).to_numpy(),
        "lat": components_frame.iloc[:, 5].astype(float).to_numpy(),
    }
    repair_raw = pd.read_excel(repair_path, sheet_name="组件修复时间")
    repair_rows = _finite_rows(repair_raw)
    repair_means: dict[int, np.ndarray] = {}
    for row in repair_rows.itertuples(index=False, name=None):
        type_id = _numeric(row[0])
        if type_id is None:
            continue
        values = [_numeric(value) for value in row[1:5 + 1]]
        if len(values) < 5 or any(value is None or value < 0 for value in values):
            raise ValueError("组件修复时间须包含五个非负状态均值")
        repair_means[int(type_id)] = np.asarray(values[:5], dtype=float)
    if not repair_means:
        raise ValueError("组件修复时间表没有有效数据")

    fragility = _read_fragility(fragility_path)
    for type_id in np.unique(components["types"]):
        if int(type_id) not in fragility:
            raise ValueError(f"组件类型 {int(type_id)} 缺少易损性参数")
        if int(type_id) not in repair_means:
            raise ValueError(f"组件类型 {int(type_id)} 缺少修复时间参数")

    pair_to_links: dict[tuple[int, int], list[int]] = {}
    for index, (start, end) in enumerate(zip(link_starts, link_ends)):
        pair_to_links.setdefault((min(start, end), max(start, end)), []).append(index)
    component_links = []
    unmatched = []
    for index, (start, end) in enumerate(zip(component_starts, component_ends)):
        matches = pair_to_links.get((min(start, end), max(start, end)), [])
        component_links.append(matches[0] if matches else -1)
        if not matches:
            unmatched.append(int(components["ids"][index]))
    if unmatched:
        raise ValueError(f"组件端点无法匹配线路：{unmatched[:8]}")

    population = nodes_frame.iloc[:, 4].astype(float).to_numpy()
    if (population < 0).any() or population.sum() <= 0:
        raise ValueError("节点人口必须为非负且总量大于0")
    free_time = np.zeros((n, n), dtype=float)
    base_capacity = np.zeros((n, n), dtype=float)
    free_time[link_starts, link_ends] = links["lengths"] * 60.0 / links["speeds"]
    free_time[link_ends, link_starts] = links["lengths"] * 60.0 / links["speeds"]
    base_capacity[link_starts, link_ends] = links["capacities"]
    base_capacity[link_ends, link_starts] = links["capacities"]
    od_origins, od_destinations = np.nonzero(demand > 0)
    scenario_path = _find_file(folder, SCENARIO_CANDIDATES, required=False)
    return {
        "path": folder,
        "info_path": info_path,
        "repair_path": repair_path,
        "fragility_path": fragility_path,
        "criteria_path": criteria_path,
        "node_ids": node_ids,
        "lon": nodes_frame.iloc[:, 1].astype(float).to_numpy(),
        "lat": nodes_frame.iloc[:, 2].astype(float).to_numpy(),
        "population": population,
        "links": links,
        "components": components,
        "demand": demand,
        "od_origins": od_origins,
        "od_destinations": od_destinations,
        "base_free_time": free_time,
        "base_capacity": base_capacity,
        "repair_means": repair_means,
        "fragility": fragility,
        "component_links": np.asarray(component_links, dtype=int),
        "criteria": _read_criteria(criteria_path),
        "warnings": list(WARNINGS),
        "scenario": _read_scenario(scenario_path, components["ids"]),
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def describe_dataset(data_dir: str | Path) -> dict[str, Any]:
    data = load_data(data_dir)
    links, components = data["links"], data["components"]
    files = []
    for path in (data["info_path"], data["repair_path"], data["fragility_path"], data["criteria_path"], (Path(data["path"])/SCENARIO_CANDIDATES[0])):
        if path and path.is_file():
            files.append({"name": path.name, "sha256": _sha(path), "bytes": path.stat().st_size})
    return clean({
        "model_version": MODEL_VERSION,
        "system": "road",
        "node_count": len(data["node_ids"]),
        "link_count": len(links["ids"]),
        "component_count": len(components["ids"]),
        "od_pair_count": int(len(data["od_origins"])),
        "component_type_counts": {str(int(k)): int(v) for k, v in zip(*np.unique(components["types"], return_counts=True))},
        "nodes": [
            {"id": int(i), "lon": float(lon), "lat": float(lat), "population": float(pop)}
            for i, lon, lat, pop in zip(data["node_ids"], data["lon"], data["lat"], data["population"])
        ],
        "links": [
            {"id": int(i), "source": int(data["node_ids"][u]), "target": int(data["node_ids"][v]), "length_km": float(length), "capacity_pcu_h": float(capacity)}
            for i, u, v, length, capacity in zip(links["ids"], links["starts"], links["ends"], links["lengths"], links["capacities"])
        ],
        "components": [
            {"id": int(i), "type": int(t), "source": int(data["node_ids"][u]), "target": int(data["node_ids"][v]), "link_id": int(links["ids"][li])}
            for i, t, u, v, li in zip(components["ids"], components["types"], components["starts"], components["ends"], data["component_links"])
        ],
        "scenario_labels": ["统一场景：统一 PGA / RGD", "非一致场景：按组件输入 PGA / RGD"] if data.get("scenario") else ["统一场景：统一 PGA / RGD"],
        "scenario": ({"path": data["scenario"]["path"], "component_count": len(data["scenario"]["values"])}
                     if data.get("scenario") else None),
        "coordinate_system": "WGS84 / EPSG:4326",
        "metric": "bpr_traffic_assignment_ttt_ratio",
        "warnings": data["warnings"],
        "files": files,
        "default_criteria": data["criteria"],
    })


def parse_config(payload: dict[str, Any], data: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("道路计算参数须为 JSON 对象")
    if payload.get("mode", "uncertain") != "uncertain":
        raise ValueError("道路交通系统当前仅支持不确定性分析（uncertain）")
    scenario_mode = payload.get("scenario_mode", "uniform")
    if scenario_mode not in {"uniform", "nonuniform"}:
        raise ValueError("道路地震场景须选择 uniform 或 nonuniform")
    if scenario_mode == "nonuniform" and (not data or not data.get("scenario")):
        raise ValueError("非一致场景须先上传包含组件编号、PGA(g)的道路地震场景工作簿")

    def number(key: str, default: float, lo: float, hi: float) -> float:
        value = payload.get(key, default)
        if isinstance(value, bool):
            raise ValueError(f"{key}须为有限数值")
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key}须为有限数值")
        if not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f"{key}须在 {lo}–{hi} 范围内")
        return value

    def integer(key: str, default: int, lo: int, hi: int) -> int:
        value = payload.get(key, default)
        if type(value) is not int or not lo <= value <= hi:
            raise ValueError(f"{key}须为 {lo}–{hi} 的整数")
        return value

    # Nonuniform workbooks already supply every component's demand. Keep the
    # unused global channels empty instead of inventing a representative PGA.
    if scenario_mode == "nonuniform":
        pga = rgd = None
    else:
        pga = number("pga_g", None, 0.000001, 5.0)
        rgd = number("road_rgd_m", pga, 0.000001, 20.0)
    teams = integer("teams", 6, 1, 200)
    samples = integer("samples", 1000, 1, 2000)
    seed = integer("seed", 0, 0, 2147483647)
    control_days = integer("control_days", 120, 1, 1000)
    requested_workers = payload.get("workers")
    if requested_workers is None:
        workers = _default_mcs_workers()
    else:
        workers = integer("workers", 0, 0, 32)
        workers = _default_mcs_workers() if workers == 0 else workers
    strategy = payload.get("strategy", "importance")
    if strategy not in {"importance", "optimization"}:
        raise ValueError("strategy 只支持 importance 或 optimization")
    # optimization is represented by the same deterministic importance ordering
    # until a solver is supplied; it must not silently alter the physics.
    if payload.get("demand_mapping_confirmed") is not True:
        raise ValueError("请确认道路 RGD 缺失时按 PGA 代理的输入口径")
    return {
        "mode": "uncertain", "scenario_mode": scenario_mode, "pga_g": pga, "road_rgd_m": rgd,
        "teams": teams, "samples": samples, "seed": seed,
        "workers": min(workers, samples), "parallel_backend": "process",
        "control_days": control_days, "strategy": strategy,
        "metric": "bpr_traffic_assignment_ttt_ratio",
        "demand_mapping": "road_RGD_or_PGA_proxy",
    }


def _default_mcs_workers() -> int:
    """Return a bounded worker count for sample-level MCS parallelism."""
    cpu_count = os.cpu_count() or 1
    return max(1, min(MAX_MCS_WORKERS, cpu_count - 1 if cpu_count > 1 else 1))


def _probabilities(im: float, thresholds: list[tuple[float | None, float | None]]) -> np.ndarray:
    exceed = []
    for median, beta in thresholds:
        if median is None or beta is None or median <= 0 or beta <= 0 or im <= 0:
            exceed.append(0.0)
        else:
            exceed.append(_normal_cdf(math.log(im / median) / beta))
    # A fragility table is an exceedance table.  Clip small numerical inversions
    # and normalize so every component has a valid categorical distribution.
    exceed = np.clip(np.asarray(exceed, dtype=float), 0.0, 1.0)
    for i in range(1, len(exceed)):
        exceed[i] = min(exceed[i], exceed[i - 1])
    probs = np.r_[1.0 - exceed[0], np.diff(exceed) * -1.0, exceed[-1]]
    probs = np.clip(probs, 0.0, 1.0)
    total = probs.sum()
    return probs / total if total > 0 else np.array([1.0, 0, 0, 0, 0], dtype=float)


def _line_states(data: dict[str, Any], component_states: np.ndarray) -> np.ndarray:
    lines = data["links"]
    components = data["components"]
    states = np.zeros(len(lines["ids"]), dtype=int)
    for component_state, component_type, line_index in zip(component_states, components["types"], data["component_links"]):
        states[line_index] = max(states[line_index], int(component_state))
    return states


def _line_factors(data: dict[str, Any], component_states: np.ndarray) -> np.ndarray:
    factors = np.ones(len(data["links"]["ids"]), dtype=float)
    for component_state, line_index in zip(component_states, data["component_links"]):
        factors[line_index] = min(factors[line_index], float(TRAFFIC_FUNCTION_FACTORS[int(component_state)]))
    return factors


def _traffic_matrices(data: dict[str, Any], line_states: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    free_time = data["base_free_time"].copy()
    capacity = data["base_capacity"].copy()
    if line_states is None:
        return free_time, capacity
    factors = TRAFFIC_FUNCTION_FACTORS[np.asarray(line_states, dtype=int)]
    links = data["links"]
    damaged_time = links["lengths"] * 60.0 / links["speeds"] / factors
    damaged_capacity = links["capacities"] * factors
    starts, ends = links["starts"], links["ends"]
    free_time[starts, ends] = damaged_time
    free_time[ends, starts] = damaged_time
    capacity[starts, ends] = damaged_capacity
    capacity[ends, starts] = damaged_capacity
    return free_time, capacity


def _shortest_paths(free_time: np.ndarray, capacity: np.ndarray) -> np.ndarray:
    n = free_time.shape[0]
    open_edges = (capacity > 0) & np.isfinite(free_time)
    distance = np.where(open_edges, free_time, np.inf)
    np.fill_diagonal(distance, 0.0)
    next_hop = np.full((n, n), -1, dtype=int)
    starts, ends = np.nonzero(open_edges)
    next_hop[starts, ends] = ends
    np.fill_diagonal(next_hop, np.arange(n))
    for via in range(n):
        candidate = distance[:, via, None] + distance[None, via, :]
        improved = candidate < distance
        if improved.any():
            first_hop = np.broadcast_to(next_hop[:, via, None], (n, n))
            next_hop[improved] = first_hop[improved]
            distance = np.minimum(distance, candidate)
    return next_hop


def _single_source_dijkstra_paths(weights: np.ndarray, valid_edges: np.ndarray, origin: int) -> dict[int, list[int]]:
    """Return shortest paths from ``origin`` without an external graph package.

    ``weights`` is the current BPR travel-time matrix.  The implementation is
    intentionally equivalent to NetworkX's single-source Dijkstra for the
    non-negative directed matrices used by the legacy traffic assignment.
    """
    n = int(weights.shape[0])
    distances = [math.inf] * n
    paths: dict[int, list[int]] = {origin: [origin]}
    distances[origin] = 0.0
    queue: list[tuple[float, int]] = [(0.0, origin)]
    while queue:
        distance, node = heapq.heappop(queue)
        if distance > distances[node]:
            continue
        for target in np.flatnonzero(valid_edges[node]):
            weight = float(weights[node, target])
            if weight <= 0.0 or not math.isfinite(weight):
                continue
            candidate = distance + weight
            if candidate < distances[int(target)]:
                target = int(target)
                distances[target] = candidate
                paths[target] = paths[node] + [target]
                heapq.heappush(queue, (candidate, target))
    return paths


def _traffic_assignment(data: dict[str, Any], line_states: np.ndarray | None = None) -> tuple[float, np.ndarray, np.ndarray]:
    """Port the legacy ``traassign_simple`` assignment order exactly.

    The legacy implementation assigns one origin at a time.  It rebuilds the
    shortest-path graph using the current BPR times, loads all destinations for
    that origin, then updates congested travel times before moving to the next
    origin.  Keeping that order is material: updating only once per increment
    (after all origins) produces a different pre-event TTT and therefore a
    different recovery-period loss.
    """
    free_time, capacity = _traffic_matrices(data, line_states)
    valid_edges = capacity > 0
    current_flow = np.zeros_like(capacity)
    current_time = free_time.copy()

    demand = data["demand"]
    n = len(data["node_ids"])
    # np.where returns the same row-major edge order as the legacy script.
    valid_edge_indices = np.where(valid_edges)
    valid_edges_zip = list(zip(valid_edge_indices[0], valid_edge_indices[1]))

    for factor in TRAFFIC_ASSIGNMENT_FACTORS:
        for origin in range(n):
            targets = np.where(demand[origin, :] > 0)[0]
            if len(targets) == 0:
                continue

            # All destinations for one origin share the same graph and edge
            # weights. Compute one shortest-path tree, then load only the OD
            # targets; this preserves the legacy origin/update order while
            # avoiding a separate search for every destination.  The service
            # deliberately uses a small local Dijkstra implementation here:
            # the optional NetworkX package is not required to start the
            # platform (medical-only runs must not be blocked by a road
            # visualization dependency).
            paths = _single_source_dijkstra_paths(current_time, valid_edges, int(origin))
            flow_changed = False
            for target in targets:
                if origin == int(target):
                    continue
                path = paths.get(int(target))
                if path is None:
                    continue
                if len(path) <= 1:
                    continue
                amount = float(demand[origin, target]) * float(factor)
                for start, end in zip(path[:-1], path[1:]):
                    current_flow[start, end] += amount
                flow_changed = True

            if flow_changed:
                loaded = (current_flow > 0) & valid_edges
                if loaded.any():
                    ratio = current_flow[loaded] / capacity[loaded]
                    current_time[loaded] = free_time[loaded] * (1.0 + BPR_ALPHA * ratio ** BPR_BETA)
    ttt = float(np.sum(current_time[valid_edges] * current_flow[valid_edges]))
    links = data["links"]
    starts, ends = links["starts"], links["ends"]
    link_ttt = current_time[starts, ends] * current_flow[starts, ends]
    link_ttt += current_time[ends, starts] * current_flow[ends, starts]
    return ttt, current_flow, link_ttt


def _importance(data: dict[str, Any], baseline_link_ttt: np.ndarray) -> np.ndarray:
    components = data["components"]
    importance = np.asarray([baseline_link_ttt[index] for index in data["component_links"]], dtype=float)
    importance[components["types"] == 2] *= 1.15
    # Stable nonzero tie breakers preserve workbook order for zero-flow components.
    return importance + np.arange(len(importance), dtype=float) * 1e-12


def _schedule(data: dict[str, Any], states: np.ndarray, durations: np.ndarray, teams: int, importance: np.ndarray) -> np.ndarray:
    completion = np.zeros(len(states), dtype=float)
    damaged = [index for index, state in enumerate(states) if int(state) > 0]
    damaged.sort(key=lambda index: (-importance[index], -int(states[index]), index))
    available = np.zeros(max(1, teams), dtype=float)
    for index in damaged:
        team = int(np.argmin(available))
        completion[index] = available[team] + max(0.0, float(durations[index]))
        available[team] = completion[index]
    return completion


def _function_ratio(baseline_ttt: float, current_ttt: float) -> float:
    if baseline_ttt <= 0 or not math.isfinite(baseline_ttt):
        return 1.0
    if current_ttt <= 0 or not math.isfinite(current_ttt):
        return 0.0
    return float(np.clip(baseline_ttt / current_ttt, 0.0, 1.0))


def _curve(data: dict[str, Any], states: np.ndarray, completion: np.ndarray, baseline_ttt: float, initial_ttt: float, control_days: int, horizon: int) -> tuple[np.ndarray, float, float]:
    events = sorted({float(t) for t in completion if t > 0})
    event_times = [0.0] + events
    event_values = []
    current = states.copy()
    current[(completion <= 1e-10) & (states > 0)] = 0
    ttt = initial_ttt if np.array_equal(current, states) else _traffic_assignment(data, _line_states(data, current))[0]
    event_values.append(_function_ratio(baseline_ttt, ttt))
    for time_value in events:
        current = states.copy()
        current[completion <= time_value + 1e-10] = 0
        event_values.append(_function_ratio(baseline_ttt, _traffic_assignment(data, _line_states(data, current))[0]))
    times = np.arange(horizon + 1, dtype=float)
    curve = np.empty(len(times), dtype=float)
    for i, time_value in enumerate(times):
        event_index = int(np.searchsorted(event_times, time_value, side="right") - 1)
        curve[i] = event_values[min(event_index, len(event_values) - 1)]
    curve = np.clip(curve, 0.0, 1.0)
    # Exact step-function integral over the requested control period.
    end = min(float(control_days), float(horizon))
    integral = 0.0
    previous = 0.0
    for t, value in zip(event_times[1:], event_values[:-1]):
        if previous >= end:
            break
        integral += max(0.0, min(t, end) - previous) * value
        previous = t
    if previous < end:
        integral += (end - previous) * event_values[-1]
    area = integral / end if end > 0 else float(curve[0])
    recovery = float(max(completion)) if len(completion) else 0.0
    # First event at which 90% functionality is reached.
    t90 = 0.0 if curve[0] >= 0.9 else float(next((t for t, value in zip(event_times[1:], event_values[1:]) if value >= 0.9), recovery))
    return curve, area, t90


def _percentile(values: np.ndarray, p: float) -> float:
    return float(np.quantile(values, p)) if len(values) else 0.0


_MCS_WORKER_CONTEXT: dict[str, Any] | None = None


def _init_mcs_worker(
    data: dict[str, Any],
    baseline_ttt: float,
    importance: np.ndarray,
    teams: int,
    control_days: int,
    horizon: int,
) -> None:
    """Cache immutable calculation inputs once in each spawned worker."""
    global _MCS_WORKER_CONTEXT
    _MCS_WORKER_CONTEXT = {
        "data": data,
        "baseline_ttt": baseline_ttt,
        "importance": importance,
        "teams": teams,
        "control_days": control_days,
        "horizon": horizon,
    }


def _evaluate_mcs_sample(task: tuple[int, np.ndarray, np.ndarray, np.ndarray]) -> tuple[Any, ...]:
    """Evaluate one already-sampled MCS state in a worker process.

    Sampling and repair scheduling remain in the parent process, so the
    RandomState sequence and the legacy scheduling order are unchanged.  Only
    the expensive traffic assignments and recovery curve are parallelized.
    """
    if _MCS_WORKER_CONTEXT is None:
        raise RuntimeError("MCS worker context was not initialized")
    index, states, durations, completion = task
    context = _MCS_WORKER_CONTEXT
    data = context["data"]
    baseline_ttt = float(context["baseline_ttt"])
    line_states = _line_states(data, states)
    post_ttt = _traffic_assignment(data, line_states)[0]
    flow_loss = 1.0 - _function_ratio(baseline_ttt, post_ttt)
    curve, area, t90 = _curve(
        data,
        states,
        completion,
        baseline_ttt,
        post_ttt,
        int(context["control_days"]),
        int(context["horizon"]),
    )
    return (
        index,
        line_states,
        float(post_ttt),
        float(flow_loss),
        curve,
        float(area),
        float(t90),
    )


def _evaluate_mcs_samples(
    data: dict[str, Any],
    baseline_ttt: float,
    importance: np.ndarray,
    teams: int,
    control_days: int,
    horizon: int,
    states_samples: list[np.ndarray],
    duration_samples: list[np.ndarray],
    completion_samples: list[np.ndarray],
    workers: int,
) -> list[tuple[Any, ...]]:
    """Run independent samples in parallel while retaining input order."""
    tasks = list(zip(
        range(len(states_samples)), states_samples, duration_samples, completion_samples,
    ))
    if workers <= 1 or len(tasks) <= 1:
        _init_mcs_worker(data, baseline_ttt, importance, teams, control_days, horizon)
        return [_evaluate_mcs_sample(task) for task in tasks]

    # ``spawn`` is explicit for Windows and prevents accidental inheritance of
    # the HTTP server's mutable state.  ``map`` preserves sample order even as
    # workers finish at different times.
    context = mp.get_context("spawn")
    chunksize = max(1, len(tasks) // (workers * 4))
    with ProcessPoolExecutor(
        max_workers=workers,
        mp_context=context,
        initializer=_init_mcs_worker,
        initargs=(data, baseline_ttt, importance, teams, control_days, horizon),
    ) as executor:
        return list(executor.map(_evaluate_mcs_sample, tasks, chunksize=chunksize))


def calculate(data: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    rng = np.random.RandomState(config["seed"])
    components = data["components"]
    component_count = len(components["ids"])
    probabilities = []
    for component_id, type_id in zip(components["ids"], components["types"]):
        fragility = data["fragility"][int(type_id)]
        demand_kind = _demand_kind(fragility.get("demand"), int(type_id))
        local = data.get("scenario", {}).get("values", {}).get(int(component_id), {}) if config.get("scenario_mode") == "nonuniform" else {}
        im = local.get("road_rgd_m", config["road_rgd_m"]) if demand_kind == "rgd" else local.get("pga_g", config["pga_g"])
        probabilities.append(_probabilities(im, fragility["thresholds"]))
    probabilities = np.asarray(probabilities, dtype=float)

    baseline_ttt, _, baseline_link_ttt = _traffic_assignment(data)
    if baseline_ttt <= 0 or not math.isfinite(baseline_ttt):
        raise ValueError("交通需求矩阵未形成有效的震前基准 TTT，无法计算道路交通流功能损失")
    importance = _importance(data, baseline_link_ttt)
    sample_count = config["samples"]
    horizon = max(config["control_days"], 1)
    state_samples: list[np.ndarray] = []
    duration_samples: list[np.ndarray] = []
    completion_samples: list[np.ndarray] = []
    flow_losses: list[float] = []
    post_ttt_values: list[float] = []
    recovery_days: list[float] = []
    areas: list[float] = []
    t90_days: list[float] = []
    # Draw states and repair durations in the parent process.  This preserves
    # the legacy RandomState sequence exactly; expensive traffic calculations
    # for these independent samples are dispatched below.
    for _ in range(sample_count):
        states = np.asarray([int(rng.choice(5, p=probability)) for probability in probabilities], dtype=int)
        durations = np.asarray([
            data["repair_means"].get(int(type_id), np.zeros(5))[int(state)]
            for type_id, state in zip(components["types"], states)
        ], dtype=float)
        state_samples.append(states)
        duration_samples.append(durations)
        completion = _schedule(data, states, durations, config["teams"], importance)
        completion_samples.append(completion)
        horizon = max(horizon, int(math.ceil(float(completion.max(initial=0.0)))))
        recovery_days.append(float(completion.max(initial=0.0)))

    evaluated = _evaluate_mcs_samples(
        data,
        baseline_ttt,
        importance,
        config["teams"],
        config["control_days"],
        horizon,
        state_samples,
        duration_samples,
        completion_samples,
        config["workers"],
    )
    # ProcessPoolExecutor.map preserves sample order, but sort defensively so
    # a future executor implementation cannot change result alignment.
    evaluated.sort(key=lambda item: int(item[0]))
    line_state_samples = [item[1] for item in evaluated]
    post_ttt_values = [float(item[2]) for item in evaluated]
    flow_losses = [float(item[3]) for item in evaluated]
    curves = [item[4] for item in evaluated]
    areas = [float(item[5]) for item in evaluated]
    t90_days = [float(item[6]) for item in evaluated]

    curve_matrix = np.asarray(curves, dtype=float)
    flow_arr = np.asarray(flow_losses, dtype=float)
    post_ttt_arr = np.asarray(post_ttt_values, dtype=float)
    recovery_arr = np.asarray(recovery_days, dtype=float)
    area_arr = np.asarray(areas, dtype=float)
    t90_arr = np.asarray(t90_days, dtype=float)
    representative = int(np.argmin(np.abs(recovery_arr - recovery_arr.mean()))) if len(recovery_arr) else 0
    component_state_counts = np.zeros((component_count, 5), dtype=int)
    for states in state_samples:
        for index, state in enumerate(states):
            component_state_counts[index, int(state)] += 1
    days = np.arange(horizon + 1, dtype=int)
    return {
        "baseline_ttt": baseline_ttt,
        "probabilities": probabilities,
        "states": state_samples,
        "line_states": line_state_samples,
        "durations": duration_samples,
        "completion": completion_samples,
        "flow_loss": flow_arr,
        "post_ttt": post_ttt_arr,
        "recovery_days": recovery_arr,
        "t90_days": t90_arr,
        "area": area_arr,
        "curves": curve_matrix,
        "days": days,
        "representative": representative,
        "importance": importance,
        "component_state_counts": component_state_counts,
    }


def _sample_dict(data: dict[str, Any], calc: dict[str, Any], index: int) -> dict[str, Any]:
    traffic_loss = float(calc["flow_loss"][index])
    return {
        "index": index,
        "baseline_ttt": float(calc["baseline_ttt"]),
        "post_ttt": float(calc["post_ttt"][index]),
        "traffic_loss": traffic_loss,
        "flow_loss": traffic_loss,
        "loss": traffic_loss,
        "recovery_days": float(calc["recovery_days"][index]),
        "t90_days": float(calc["t90_days"][index]),
        "resilience_area": float(calc["area"][index]),
        "component_states": [int(v) for v in calc["states"][index]],
        "line_states": [int(v) for v in calc["line_states"][index]],
        "repair_completion_days": [float(v) for v in calc["completion"][index]],
    }


def run_case(payload: dict[str, Any], data_dir: str | Path, output_dir: str | Path) -> dict[str, Any]:
    data = load_data(data_dir)
    config = parse_config(payload, data)
    calc = calculate(data, config)
    n = config["samples"]
    samples = [_sample_dict(data, calc, index) for index in range(n)]
    representative = calc["representative"]
    meta = describe_dataset(data_dir)
    warnings = list(data["warnings"])
    if config["scenario_mode"] == "nonuniform":
        warnings = ["非一致地震场景按组件编号读取 PGA(g)/RGD(m)；未提供 RGD 列时按已确认口径采用该组件的 PGA 数值代理。"] + [
            warning for warning in warnings if warning not in WARNINGS[:2]]
        meta["warnings"] = warnings
    traffic_loss_stats = stats(calc["flow_loss"])
    result = clean({
        "schema_version": 2,
        "model_version": MODEL_VERSION,
        "system": "road",
        "scope": "road_network_recovery",
        "mode": "uncertain",
        "sample_count": n,
        "seed": config["seed"],
        "config": config,
        "metadata": meta,
        "status": "calculated",
        "summary_basis": "sample_mean",
        "metric_definition": "BPR incremental traffic assignment. baseline_ttt is pre-event total travel time; post_ttt is damaged-state total travel time. traffic_loss = flow_loss = clamp(1 - baseline_ttt / post_ttt, 0, 1); recovery_function(t) = clamp(baseline_ttt / TTT(t), 0, 1). Resilience uses recovery-period traffic service only.",
        "summary": {
            "traffic_loss": traffic_loss_stats,
            "flow_loss": traffic_loss_stats,
            "baseline_ttt": stats(np.full(n, calc["baseline_ttt"], dtype=float)),
            "post_ttt": stats(calc["post_ttt"]),
            "recovery_days": stats(calc["recovery_days"]),
            "t90_days": stats(calc["t90_days"]),
            "resilience_area": stats(calc["area"]),
            "post_function": stats(1.0 - calc["flow_loss"]),
        },
        "scenario": {
            "label": (f"非一致场景：按组件输入 PGA/RGD（{data.get('scenario', {}).get('path', '道路地震场景输入.xlsx')}）" if config.get("scenario_mode") == "nonuniform" else f"一致场景：统一 PGA {config['pga_g']:g} g；道路 RGD {config['road_rgd_m']:g} m（代理口径）"),
            "mode": config.get("scenario_mode", "uniform"),
            "pga_g": config["pga_g"], "road_rgd_m": config["road_rgd_m"],
            "component_damage_probabilities": calc["probabilities"],
        },
        "curve": {
            "days": calc["days"],
            "mean": calc["curves"].mean(axis=0),
            "p05": np.quantile(calc["curves"], 0.05, axis=0),
            "p95": np.quantile(calc["curves"], 0.95, axis=0),
            "representative": calc["curves"][representative],
        },
        "representative": {
            "index": representative,
            "baseline_ttt": float(calc["baseline_ttt"]),
            "post_ttt": float(calc["post_ttt"][representative]),
            "traffic_loss": float(calc["flow_loss"][representative]),
            "flow_loss": float(calc["flow_loss"][representative]),
            "recovery_days": float(calc["recovery_days"][representative]),
            "resilience_area": float(calc["area"][representative]),
        },
        "components": [
            {
                "id": int(component_id),
                "type": int(type_id),
                "link_id": int(data["links"]["ids"][line_index]),
                "state": int(calc["states"][representative][index]),
                "state_probabilities": [float(v) for v in calc["probabilities"][index]],
                "state_counts": [int(v) for v in calc["component_state_counts"][index]],
                "importance": float(calc["importance"][index]),
                "repair_days": stats([duration[index] for duration in calc["durations"]]),
            }
            for index, (component_id, type_id, line_index) in enumerate(zip(data["components"]["ids"], data["components"]["types"], data["component_links"]))
        ],
        "lines": [
            {"id": int(line_id), "source": int(data["node_ids"][start]), "target": int(data["node_ids"][end]), "state": int(calc["line_states"][representative][index]), "function": float(_line_factors(data, calc["states"][representative])[index])}
            for index, (line_id, start, end) in enumerate(zip(data["links"]["ids"], data["links"]["starts"], data["links"]["ends"]))
        ],
        "samples": samples,
        "warnings": warnings,
        "audit": {
            "baseline_ttt": calc["baseline_ttt"],
            "repair_time_source": str(data["repair_path"].name),
            "fragility_source": str(data["fragility_path"].name),
            "strategy_note": "optimization currently uses the auditable importance ordering until a solver is supplied; no hidden pseudo-random UI result is used",
        },
        "units": {"pga": "g", "road_rgd": "m", "length": "km", "repair_time": "days", "ttt": "minutes × traffic-flow unit", "traffic_function": "relative to baseline TTT"},
    })
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "result.json", result)
    with (output / "samples.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["样本", "基准TTT", "损伤后TTT", "交通流功能损失", "90%功能恢复时间(天)", "完全恢复时间(天)", "恢复面积指标", "代表样本"])
        for sample in samples:
            writer.writerow([sample["index"] + 1, sample["baseline_ttt"], sample["post_ttt"], sample["traffic_loss"], sample["t90_days"], sample["recovery_days"], sample["resilience_area"], sample["index"] == representative])
    return result


def _classify(sample: dict[str, Any], criteria: dict[str, Any]) -> dict[str, Any]:
    loss = sample["traffic_loss"]
    rl = loss / criteria["lossTarget"]
    rt = sample["recovery_days"] / criteria["recoveryTarget"]
    row = int(np.searchsorted(criteria["rl"], rl, side="right"))
    col = int(np.searchsorted(criteria["rt"], rt, side="right"))
    return {"rl": float(rl), "rt": float(rt), "grade": int(criteria["matrix"][row][col]), "row": row, "col": col}


def validate_result(result: dict[str, Any]) -> dict[str, Any]:
    """Reject road results that do not follow the recovery-period traffic contract."""
    if (
        not isinstance(result, dict)
        or result.get("system") != "road"
        or result.get("mode") != "uncertain"
        or result.get("model_version") != MODEL_VERSION
        or result.get("schema_version") != 2
        or result.get("scope") != "road_network_recovery"
    ):
        raise ValueError("道路接口只提供当前恢复期 BPR/TTT 结果；旧版任务请重新运行道路分析")

    summary = result.get("summary") or {}
    if not isinstance(summary, dict):
        raise ValueError("道路结果缺少恢复期交通流/TTT 指标，请重新运行道路分析")
    for key in ("traffic_loss", "baseline_ttt", "post_ttt"):
        values = summary.get(key)
        if not isinstance(values, dict):
            raise ValueError("道路结果缺少恢复期交通流/TTT 指标，请重新运行道路分析")
        try:
            mean = float(values["mean"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("道路结果缺少有效的恢复期交通流/TTT 指标，请重新运行道路分析")
        if not math.isfinite(mean):
            raise ValueError("道路结果含无效的恢复期交通流/TTT 指标，请重新运行道路分析")
        if key == "traffic_loss" and not 0 <= mean <= 1:
            raise ValueError("道路交通流功能损失超出有效范围，请重新运行道路分析")
        if key != "traffic_loss" and mean <= 0:
            raise ValueError("道路结果的 TTT 指标无效，请重新运行道路分析")

    samples = result.get("samples")
    if (
        not isinstance(samples, list)
        or not samples
        or result.get("sample_count") != len(samples)
    ):
        raise ValueError("道路逐样本恢复期结果不完整，请重新运行道路分析")

    for sample in samples:
        if not isinstance(sample, dict) or "traffic_loss" not in sample or "recovery_days" not in sample:
            raise ValueError("道路逐样本结果缺少交通流损失或恢复时间，请重新运行道路分析")
        try:
            loss, recovery_days = float(sample["traffic_loss"]), float(sample["recovery_days"])
        except (TypeError, ValueError, OverflowError):
            raise ValueError("道路逐样本结果含无效的交通流损失或恢复时间，请重新运行道路分析")
        if not math.isfinite(loss) or not 0 <= loss <= 1 or not math.isfinite(recovery_days) or recovery_days < 0:
            raise ValueError("道路逐样本结果含无效的交通流损失或恢复时间，请重新运行道路分析")
    return result


def assess(result: dict[str, Any], criteria: dict[str, Any]) -> dict[str, Any]:
    validate_result(result)
    validate_criteria(criteria)
    samples = result.get("samples", [])
    classified = [_classify(sample, criteria) for sample in samples]
    counts = [0] * criteria["count"]
    for item in classified:
        counts[item["grade"] - 1] += 1
    total = len(classified)
    representative_index = int(result.get("representative", {}).get("index", 0))
    representative = classified[representative_index] if classified and representative_index < total else None
    return clean({
        "assessment_version": 2,
        "model_version": MODEL_VERSION,
        "system": "road",
        "mode": "uncertain",
        "criteria": criteria,
        "sample_count": total,
        "rows": [{
            "scenario": result.get("scenario", {}).get("label", "道路交通情景"),
            "strategy": result.get("config", {}).get("strategy", "importance"),
            "counts": counts,
            "probabilities": [count / total for count in counts] if total else [0.0] * len(counts),
            "meets_target_probability": sum(counts[:criteria["targetGrade"]]) / total if total else 0.0,
            "samples": classified,
            # Road samples always carry a finite recovery time (the horizon is
            # extended to the last scheduled repair), so every sample can be
            # classified.  Keep the field for parity with the medical result
            # contract and make the invariant explicit to clients.
            "unresolved": 0,
            "representative": representative,
            "representative_index": representative_index,
            "deterministic": mean_grade(samples, criteria, 'traffic_loss'),
        }],
        "summary": {
            "mean_RL": float(np.mean([item["rl"] for item in classified])) if classified else None,
            "mean_RT": float(np.mean([item["rt"] for item in classified])) if classified else None,
            "most_likely_grade": int(np.argmax(counts) + 1) if counts and total else None,
        },
        "interval_convention": "left_closed_right_open",
    })


def report_html(result: dict[str, Any], assessment: dict[str, Any]) -> str:
    from .report_template import document, e, number, recovery_chart, table, mean_assessment_block
    row = assessment["rows"][0]
    summary = result["summary"]
    curve = result["curve"]
    meta = result["metadata"]
    config = result["config"]
    criteria = assessment["criteria"]
    files = table(["输入文件", "大小 KB", "SHA256"], [
        (item.get("name", "—"), number(item.get("bytes", 0) / 1024, 1), item.get("sha256", "—")) for item in meta.get("files", [])
    ], "表 1 输入数据文件")
    metrics = table(["指标", "样本均值", "P05", "P95", "单位"], [
        (label, number(summary[key]["mean"], digits), number(summary[key]["p05"], digits), number(summary[key]["p95"], digits), unit)
        for label, key, digits, unit in [
            ("震后交通流功能损失", "traffic_loss", 4, "比例"),
            ("基准总出行时间 TTT", "baseline_ttt", 2, "分钟×交通流单位"),
            ("震后总出行时间 TTT", "post_ttt", 2, "分钟×交通流单位"),
            ("完全恢复时间", "recovery_days", 2, "天"),
            ("T90 恢复时间", "t90_days", 2, "天"),
            ("控制期内恢复面积", "resilience_area", 4, "比例"),
        ]
    ], "表 2 道路交通系统恢复期指标")
    components = sorted(result["components"], key=lambda item: item.get("importance") or 0, reverse=True)[:8]
    component_table = table(["组件编号", "类型", "所属线路", "重要度", "代表样本状态"], [
        (item["id"], "桥梁" if item["type"] == 2 else "道路", item["link_id"], number(item["importance"], 3), item["state"])
        for item in components
    ], "表 3 重要组件摘要")
    grades = table(["韧性等级", "样本数", "样本频率"], [
        (f"{i + 1}级", count, f"{prob * 100:.2f}%") for i, (count, prob) in enumerate(zip(row["counts"], row["probabilities"]))
    ], "表 4 逐样本韧性分级")
    mean_block = mean_assessment_block(row.get('deterministic') or mean_grade(result['samples'], criteria, 'traffic_loss'), criteria)
    focus = ", ".join(str(item["id"]) for item in components[:3])
    scenario_description = (
        f"本次采用非一致场景，按组件编号读取 {e((meta.get('scenario') or {}).get('path', '道路地震场景输入.xlsx'))} 中的 PGA(g)/RGD(m)"
        if config.get("scenario_mode") == "nonuniform" else
        f"本次输入统一 PGA {number(config['pga_g'],3)} g、道路 RGD {number(config['road_rgd_m'],3)} m"
    )
    sections = [
        ("1 工程与基础数据", f"<p class='lead'>评价对象为 {meta.get('node_count', '—')} 个节点、{meta.get('link_count', '—')} 条线路、{meta.get('component_count', '—')} 个组件构成的道路网络，包含 {meta.get('od_pair_count', '—')} 个 OD 需求对。</p>{files}"),
        ("2 计算情景与方法", f"<p>{scenario_description}，抽样 {result['sample_count']} 次，随机种子 {result['seed']}，修复队伍 {config['teams']} 组，控制期 {config['control_days']} 天。道路 RGD 缺失时以 PGA 数值作为代理的输入口径已经确认。</p><p>震前、震后和各修复时刻均采用 BPR 交通分配计算总出行时间 TTT。功能值为基准 TTT 与当前 TTT 的比值，并限制在 0–1。报告评价范围为恢复期交通流功能。</p>"),
        ("3 震后交通流功能损失", f"<p>震后交通流功能损失的样本均值为 {number(summary['traffic_loss']['mean']*100,2)}%；基准 TTT 均值为 {number(summary['baseline_ttt']['mean'],2)}，震后 TTT 均值为 {number(summary['post_ttt']['mean'],2)}。损失为逐样本比值计算后再求均值。</p>{metrics}{component_table}"),
        ("4 交通流功能恢复", f"<p>完全恢复时间均值为 {number(summary['recovery_days']['mean'],2)} 天，T90 均值为 {number(summary['t90_days']['mean'],2)} 天。下图反映各时刻样本平均功能及分位区间。</p>{recovery_chart(curve['days'],curve['mean'],curve.get('p05'),curve.get('p95'))}"),
        ("5 恢复期韧性评价", f"{mean_block}<h3>随机性韧性评估</h3><p>功能损失目标 {number(criteria['lossTarget'],3)}，恢复时间目标 {number(criteria['recoveryTarget'],1)} 天，目标为 {criteria['targetGrade']} 级以内。逐样本计算 RL 和 RT 后查分级矩阵，达标比例为 {number(row['meets_target_probability']*100,2)}%。</p>{grades}<p class='meta'>RL＝交通流功能损失÷功能损失目标；RT＝完全恢复时间÷恢复时间目标。分界相等时进入后一档。</p>"),
        ("6 结果分析与建议", f"<p>按模型重要度排序，组件 {e(focus)} 位于本次结果的前列。建议结合表 3 核查这些组件的震损状态、绕行条件和修复次序，并对修复队伍数量开展敏感性计算。重要度排序是当前网络及需求条件下的模型结果，工程加固顺序仍需现场核查。</p>"),
        ("7 计算依据与限制", "<ul>" + "".join(f"<li>{e(warning)}</li>" for warning in result["warnings"]) + "</ul>"),
        ("附录 输入与结果溯源", f"<p class='meta'>模型版本：{e(result['model_version'])}；输入文件哈希见表 1。原始结果 JSON 与逐样本 CSV 可在同一任务中下载。</p>"),
    ]
    return document("道路交通系统抗震韧性工程计算报告", "道路交通网络 · 恢复期不确定性评价", sections)
