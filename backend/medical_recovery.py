"""Hospital repair scheduling and event-based functional recovery (days).

Zero repair demand takes no crew time. Positive repair demand retains the
existing nearest-day convention, with a one-day minimum only for real work.
Functional recovery and the completion of all physical repairs are distinct.
"""
import numpy as np

FUNCTION_TOLERANCE = 1e-10


def repair_durations(structural, nonstructural, needs_repair=None):
    total = np.asarray(structural, dtype=float) + np.asarray(nonstructural, dtype=float)
    if not np.isfinite(total).all() or (total < 0).any():
        raise ValueError('医院修复需求须为非负有限数')
    required = total > 0
    if needs_repair is not None:
        # A clipped random coefficient can be zero even when rooms are lost.
        # Damage, rather than the sampled duration alone, determines real work.
        required = required | np.asarray(needs_repair, dtype=bool)
    return np.where(required, np.maximum(np.round(total), 1.0), 0.0)


def importance_order(pre, post, repair):
    repair = np.asarray(repair, dtype=float)
    gain = np.maximum(np.asarray(pre, dtype=float) - np.asarray(post, dtype=float), 0)
    score = np.full(repair.shape, -np.inf)
    np.divide(gain, repair, out=score, where=repair > 0)
    return np.argsort(-score, axis=0, kind='stable')


def repair_schedule(order, teams, repair):
    """Assign positive-duration jobs to the earliest available crew.

    Ties use the lowest crew index. Zero-duration hospitals never join a queue.
    Each entry uses a zero-based hospital and crew index.
    """
    durations = np.asarray(repair, dtype=float).reshape(-1)
    priority = np.asarray(order, dtype=int).reshape(-1)
    if int(teams) != teams or teams < 1:
        raise ValueError('修复队伍数量须为正整数')
    if not np.isfinite(durations).all() or (durations < 0).any():
        raise ValueError('医院修复时间须为非负有限数')
    if sorted(priority.tolist()) != list(range(len(durations))):
        raise ValueError('医院修复排序须包含所有医院且不重复')
    available = np.zeros(int(teams))
    schedule = []
    for hospital in priority:
        duration = float(durations[hospital])
        if duration == 0:
            continue
        team = int(np.argmin(available))
        start = float(available[team])
        available[team] = start + duration
        schedule.append(dict(hospital=int(hospital), team=team, start=start,
                             duration=duration, end=float(available[team])))
    return schedule


def recovery(order, teams, repair, population, post, pre, travel, radius, horizon, hospital_count,
             *, return_details=False, restore_zero_duration=False):
    from .medical_original import Accessibility_2SFCA

    pre = np.asarray(pre, dtype=float).reshape(hospital_count, 1)
    current = np.asarray(post, dtype=float).reshape(hospital_count, 1).copy()
    if int(horizon) != horizon or horizon <= 0:
        raise ValueError('恢复控制期须为正整数天')
    baseline, _ = Accessibility_2SFCA(population, pre, travel, radius)
    if not np.isfinite(baseline) or baseline <= 0:
        raise ValueError('震前系统可达性须大于0')

    def level():
        value, _ = Accessibility_2SFCA(population, current, travel, radius)
        ratio = float(value / baseline)
        if not np.isfinite(ratio):
            raise ValueError('系统功能产生非有限值')
        return float(np.clip(ratio, 0, 1))

    schedule = repair_schedule(order, teams, repair)
    events = sorted(schedule, key=lambda item: (item['end'], item['hospital']))
    initial_function = level()
    if restore_zero_duration:
        # Structural-only timing: nonstructural losses add no delay. Hospitals
        # with zero structural work regain capacity at 0+, without using crews.
        zero_work = np.asarray(repair, dtype=float).reshape(hospital_count) == 0
        current[zero_work] = pre[zero_work]
    times, levels = [0.0], [level()]
    functional_time = 0.0 if levels[0] >= 1 - FUNCTION_TOLERANCE else np.inf
    k = 0
    while k < len(events):
        completion = events[k]['end']
        # Apply simultaneous completions together before measuring functionality.
        while k < len(events) and events[k]['end'] == completion:
            hospital = events[k]['hospital']
            current[hospital] = pre[hospital]
            k += 1
        times.append(completion)
        levels.append(level())
        if not np.isfinite(functional_time) and levels[-1] >= 1 - FUNCTION_TOLERANCE:
            functional_time = completion

    times, levels = np.asarray(times), np.asarray(levels)
    days = np.arange(int(horizon) + 1, dtype=float)
    curve = np.vstack((days, levels[np.searchsorted(times, days, side='right') - 1]))
    # Exact integral of the right-continuous event curve over [0, horizon].
    inside = times < horizon
    area = float(np.dot(np.diff(np.r_[times[inside], float(horizon)]), levels[inside]) / horizon)
    all_repairs_time = max((item['end'] for item in schedule), default=0.0)
    result = (area, curve, float(functional_time))
    if return_details:
        details = dict(all_repairs_days=all_repairs_time, schedule=schedule)
        if restore_zero_duration:
            details['initial_function'] = initial_function
        return (*result, details)
    return result
