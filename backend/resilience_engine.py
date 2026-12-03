"""确定性/不确定性工程系统韧性计算内核。

计算口径对应《城市生命线工程系统抗震韧性工程试算报告》：
组件状态 -> 震后功能 -> 系统功能 -> 恢复时间 -> RL/RT 分级。
系统专用代码可通过 ``model_runner`` 注入；本文件只负责统一输入、抽样、
统计和结果格式，避免平台界面直接复制各系统算法。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from math import isfinite
from random import Random
from statistics import mean
from typing import Any, Callable, Mapping, Sequence


@dataclass
class Component:
    id: str
    state_probabilities: Sequence[float]
    functionality: Sequence[float]
    repair_mean_days: Sequence[float] = field(default_factory=list)
    repair_std_days: Sequence[float] = field(default_factory=list)
    importance: float = 1.0
    deterministic_state: int | None = None


@dataclass
class Criteria:
    loss_target: float = 0.15
    recovery_target_days: float = 30.0
    rl_boundaries: Sequence[float] = (0.8, 1.0, 1.2)
    rt_boundaries: Sequence[float] = (0.9, 1.1, 1.3)
    matrix: Sequence[Sequence[int]] = ((1, 1, 2, 2), (2, 2, 2, 3),
                                       (2, 3, 3, 4), (3, 3, 4, 4))


@dataclass
class AnalysisRequest:
    system: str
    mode: str
    components: Sequence[Component]
    criteria: Criteria = field(default_factory=Criteria)
    samples: int = 1000
    seed: int = 42
    model_runner: Callable[[Sequence[Mapping[str, Any]], str], Mapping[str, Any]] | None = None


@dataclass
class AnalysisResult:
    system: str
    mode: str
    sample_count: int
    scenarios: list[dict[str, Any]]
    summary: dict[str, Any]


def _validate(request: AnalysisRequest) -> None:
    if not callable(request.model_runner):
        raise ValueError("必须接入系统专用功能与恢复模型；不提供组件均值替代网络功能")
    if request.mode not in {"deterministic", "uncertain"}:
        raise ValueError("mode must be 'deterministic' or 'uncertain'")
    if not request.components:
        raise ValueError("components cannot be empty")
    if request.mode == "uncertain" and not 1 <= request.samples <= 100_000:
        raise ValueError("samples must be between 1 and 100000")
    c = request.criteria
    if not (0 < c.loss_target <= 1 and c.recovery_target_days > 0):
        raise ValueError("criteria targets must be positive")
    if len(c.matrix) != len(c.rl_boundaries) + 1:
        raise ValueError("matrix rows do not match RL boundaries")
    if any(len(row) != len(c.rt_boundaries) + 1 for row in c.matrix):
        raise ValueError("matrix columns do not match RT boundaries")
    for boundaries in (c.rl_boundaries, c.rt_boundaries):
        if any(not isfinite(v) or v <= 0 or (i and v <= boundaries[i-1]) for i,v in enumerate(boundaries)):
            raise ValueError("boundaries must be finite, positive and strictly increasing")
    if any(not isinstance(g,int) or isinstance(g,bool) or not 1 <= g <= len(c.matrix) for row in c.matrix for g in row):
        raise ValueError("invalid matrix grade")
    if len({component.id for component in request.components}) != len(request.components):
        raise ValueError("duplicate component IDs")
    for component in request.components:
        p = _normalise_probabilities(component.state_probabilities)
        if len(component.functionality) != len(p) or any(not isfinite(f) or not 0 <= f <= 1 for f in component.functionality):
            raise ValueError("functionality must match damage states and be within [0,1]")
        if len(component.repair_mean_days) != len(p) or any(not isfinite(t) or t < 0 for t in component.repair_mean_days):
            raise ValueError("repair means must match damage states and be nonnegative")
        if component.repair_std_days and (len(component.repair_std_days) != len(p) or any(not isfinite(t) or t < 0 for t in component.repair_std_days)):
            raise ValueError("repair standard deviations must match damage states")
        if request.mode == 'deterministic' and (type(component.deterministic_state) is not int or not 0 <= component.deterministic_state < len(p)):
            raise ValueError("确定性模式须显式提供按系统方法确定的 deterministic_state")


def _normalise_probabilities(values: Sequence[float]) -> list[float]:
    if not values or any((not isfinite(float(v)) or float(v) < 0) for v in values):
        raise ValueError("state probabilities must be non-negative")
    total = sum(float(v) for v in values)
    if abs(total - 1.0) > 1e-8:
        raise ValueError("state probabilities must sum to 1; exceedance probabilities must be converted first")
    return [float(v) / total for v in values]


def _state_from_probabilities(probabilities: Sequence[float], rng: Random | None) -> int:
    p = _normalise_probabilities(probabilities)
    if rng is None:
        return max(range(len(p)), key=p.__getitem__)
    u, cumulative = rng.random(), 0.0
    for index, value in enumerate(p):
        cumulative += value
        if u <= cumulative:
            return index
    return len(p) - 1


def _repair_time(component: Component, state: int, rng: Random | None) -> float:
    if state >= len(component.repair_mean_days):
        return 0.0
    mean_days = max(0.0, float(component.repair_mean_days[state]))
    std_days = (float(component.repair_std_days[state])
                if state < len(component.repair_std_days) else 0.0)
    if rng is None or std_days <= 0:
        return mean_days
    return max(0.0, rng.gauss(mean_days, std_days))


def _bin(value: float, boundaries: Sequence[float]) -> int:
    for index, boundary in enumerate(boundaries):
        if value <= boundary + 8 * 2.220446049250313e-16 * max(1.0, abs(value), abs(boundary)):
            return index
    return len(boundaries)


def _grade(rl: float, rt: float, criteria: Criteria) -> int:
    return int(criteria.matrix[_bin(rl, criteria.rl_boundaries)][_bin(rt, criteria.rt_boundaries)])


def _evaluate_scenario(request: AnalysisRequest, rng: Random | None) -> dict[str, Any]:
    states, functions, repairs = [], [], []
    for component in request.components:
        state = component.deterministic_state if rng is None else _state_from_probabilities(component.state_probabilities, rng)
        states.append(state)
        values = list(component.functionality)
        functions.append(float(values[state] if state < len(values) else values[-1]))
        repairs.append(_repair_time(component, state, rng))

    payload = [{"id": c.id, "state": s, "function": f, "repair_days": t}
               for c, s, f, t in zip(request.components, states, functions, repairs)]
    extra = dict(request.model_runner(payload, request.mode))
    pre_function = float(extra['pre_function'])
    absolute_post = float(extra['post_function'])
    recovery_time = float(extra['recovery_time_days'])
    if not all(isfinite(v) for v in (pre_function, absolute_post, recovery_time)) or pre_function <= 0 or not 0 <= absolute_post <= pre_function or recovery_time < 0:
        raise ValueError('系统模型须返回有效震前/震后功能和完全恢复时间')
    post_function = absolute_post / pre_function
    loss = max(0.0, 1.0 - post_function)
    rl, rt = loss / request.criteria.loss_target, recovery_time / request.criteria.recovery_target_days
    return {"components": payload, "model_result": extra, "post_function": post_function,
            "loss": loss, "recovery_time_days": recovery_time,
            "RL": rl, "RT": rt, "grade": _grade(rl, rt, request.criteria)}


def run_analysis(request: AnalysisRequest) -> AnalysisResult:
    """运行一次确定性或不确定性分析并返回 JSON 可序列化结果。"""
    _validate(request)
    count = 1 if request.mode == "deterministic" else request.samples
    rng = None if request.mode == "deterministic" else Random(request.seed)
    scenarios = [_evaluate_scenario(request, rng) for _ in range(count)]
    losses = [s["loss"] for s in scenarios]
    recovery = [s["recovery_time_days"] for s in scenarios]
    grades = [s["grade"] for s in scenarios]
    grade_counts = {str(g): grades.count(g) for g in range(1, len(request.criteria.matrix) + 1)}
    summary = {
        "mean_post_function": mean(s["post_function"] for s in scenarios),
        "mean_loss": mean(losses),
        "mean_recovery_time_days": mean(recovery),
        "mean_RL": mean(s["RL"] for s in scenarios),
        "mean_RT": mean(s["RT"] for s in scenarios),
        "grade_counts": grade_counts,
        "grade_probabilities": {g: n / count for g, n in grade_counts.items()},
    }
    if count > 1:
        def percentile(values, p):
            values = sorted(values)
            position = (len(values)-1)*p
            lo = int(position)
            hi = min(lo+1,len(values)-1)
            return values[lo]+(position-lo)*(values[hi]-values[lo])
        summary["P05_P95_loss"] = [percentile(losses,.05),percentile(losses,.95)]
        summary["P05_P95_recovery_days"] = [percentile(recovery,.05),percentile(recovery,.95)]
    return AnalysisResult(request.system, request.mode, count, scenarios, summary)


def result_to_dict(result: AnalysisResult) -> dict[str, Any]:
    return asdict(result)
