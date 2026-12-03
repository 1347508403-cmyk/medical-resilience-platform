"""Exact MILP for a shared priority list with earliest-free-team dispatch.

The permutation is common to all scenarios; team loads are scenario dependent.
Ties between equal loads only relabel identical teams, leaving completion times
unchanged. Zero-duration jobs keep the platform's instantaneous 0+ convention.
"""
import numpy as np
from .medical_linear_solver import LinearModel


def solve_priority(repair, gain, weights, teams, horizon, baseline, folder, config):
    n, h = repair.shape; teams = min(teams, h)
    model = LinearModel()
    x = [[model.var('priority', binary=True) for _ in range(h)] for _ in range(h)]
    for row in x:
        model.constrain([(1, v) for v in row], '=', 1)
    for i in range(h):
        model.constrain([(1, x[p][i]) for p in range(h)], '=', 1)
    one = model.var('one', upper=1); model.constrain([(1, one)], '=', 1)
    model.objective.append((1, one))
    start = {x[p][i]: int(baseline[p] == i) for p in range(h) for i in range(h)}
    for s in range(n):
        big = float(repair[s].sum())
        if big <= 0:
            continue
        loads = [model.var('load', upper=0) for _ in range(teams)]
        finishes = [model.var('finish', upper=big if repair[s, i] > 0 else 0) for i in range(h)]
        warm_loads = np.zeros(teams)
        for p in range(h):
            begin = model.var('begin', upper=big)
            end = model.var('end', upper=big)
            dispatch = [model.var('team', binary=True) for _ in range(teams)]
            model.constrain([(1, v) for v in dispatch], '=', 1)
            warm_team = int(np.argmin(warm_loads))
            warm_loads[warm_team] += repair[s, baseline[p]]
            next_loads = []
            for t in range(teams):
                start[dispatch[t]] = int(t == warm_team)
                # begin = min(loads); selected team attains this minimum.
                model.constrain([(1, begin), (-1, loads[t])], '<=', 0)
                model.constrain([(1, begin), (-1, loads[t]), (-big, dispatch[t])], '>=', -big)
                v = model.var('load', upper=big); next_loads.append(v)
                # Selected team's new load is end, all others are unchanged.
                model.constrain([(1, v), (-1, end), (big, dispatch[t])], '<=', big)
                model.constrain([(1, v), (-1, end), (-big, dispatch[t])], '>=', -big)
                model.constrain([(1, v), (-1, loads[t]), (-big, dispatch[t])], '<=', 0)
                model.constrain([(1, v), (-1, loads[t]), (big, dispatch[t])], '>=', 0)
            model.constrain([(1, end), (-1, begin)] + [(-repair[s, i], x[p][i]) for i in range(h)], '=', 0)
            for i in range(h):
                if repair[s, i] <= 0:
                    continue
                model.constrain([(1, finishes[i]), (-1, end), (big, x[p][i])], '<=', big)
                model.constrain([(1, finishes[i]), (-1, end), (-big, x[p][i])], '>=', -big)
            loads = next_loads
        for i, finish in enumerate(finishes):
            if gain[s, i] <= 0 or repair[s, i] <= 0:
                continue
            if big <= horizon:
                clipped = finish
            else:
                clipped = model.var('clipped', upper=horizon)
                after = model.var('after_horizon', binary=True)
                model.constrain([(1, clipped), (-1, finish)], '<=', 0)
                model.constrain([(1, clipped), (-1, finish), (big, after)], '>=', 0)
                model.constrain([(1, clipped), (-horizon, after)], '>=', 0)
            model.objective.append((-float(weights[s] * gain[s, i] / horizon), clipped))
    values, info = model.solve(folder, config['solve_seconds'], mip_gap=config['mip_gap'], start=start)
    order = [int(np.argmax([values.get(v, 0) for v in row])) for row in x]
    if sorted(order) != list(range(h)) or any(values.get(x[p][i], 0) < 1-1e-5 for p, i in enumerate(order)):
        raise ValueError('恢复求解器未返回有效的医院优先次序')
    info['formulation'] = 'shared-priority-earliest-free-team'
    return order, info
