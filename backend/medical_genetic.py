"""Seeded elitist genetic search. Only NumPy is required, never Gurobi.

Problem adapters supply a feasible decoder and the same objective used by the
mathematical model. A GA result is a feasible heuristic, not an optimality proof.
"""
import time
import numpy as np


DEFAULTS = dict(ga_population=64, ga_generations=200, ga_seed=0,
                ga_crossover=.9, ga_mutation=.15, ga_stall=40)


def genetic_search(config, seeds, random_member, offspring, evaluate, progress):
    rng = np.random.RandomState(config['ga_seed'])
    started = time.monotonic(); deadline = started + config['solve_seconds']
    size = config['ga_population']; population = []
    cache = {}; evaluations = 0; best = None; trace = []; stalled = 0

    def assess(member):
        nonlocal evaluations, best
        member = np.asarray(member).copy()
        key = (member.shape, member.dtype.str, member.tobytes())
        if key not in cache:
            score, decision = evaluate(member)
            if not np.isfinite(score):
                raise ValueError('遗传算法目标值无效')
            if len(cache) >= 20000:
                cache.pop(next(iter(cache)))
            cache[key] = (float(score), decision)
            evaluations += 1
        score, decision = cache[key]
        entry = (score, member, decision)
        if best is None or score > best[0] + 1e-12:
            best = entry
        return entry

    # Always assess the explicitly feasible baseline, even on a tight deadline.
    for member in seeds[:size]:
        population.append(assess(member))
        if time.monotonic() >= deadline:
            break
    while len(population) < size and time.monotonic() < deadline:
        population.append(assess(random_member(rng)))
    if not population:
        raise ValueError('遗传算法缺少初始可行方案')
    trace.append(dict(generation=0, objective=best[0]))
    reason = 'generation_limit'; generation = 0
    for generation in range(1, config['ga_generations'] + 1):
        if time.monotonic() >= deadline:
            reason = 'time_limit'; generation -= 1; break
        previous = best[0]
        population.sort(key=lambda entry: entry[0], reverse=True)
        next_population = population[:max(1, size // 10)]

        def tournament():
            choices = rng.randint(len(population), size=3)
            return max((population[i] for i in choices), key=lambda entry: entry[0])[1]

        while len(next_population) < size and time.monotonic() < deadline:
            child = offspring(tournament(), tournament(), rng)
            next_population.append(assess(child))
        population = next_population
        trace.append(dict(generation=generation, objective=best[0]))
        stalled = 0 if best[0] > previous + 1e-12 else stalled + 1
        if generation == 1 or generation % 10 == 0:
            progress(f'遗传算法：第 {generation} 代，最佳目标 {best[0]:.8g}，已评价 {evaluations} 个个体')
        if time.monotonic() >= deadline:
            reason = 'time_limit'; break
        if config['ga_stall'] and stalled >= config['ga_stall']:
            reason = 'stall_limit'; break
    info = dict(name='GA 遗传算法', algorithm='ga', status='heuristic',
                termination_reason=reason, elapsed_seconds=time.monotonic()-started,
                time_limit_seconds=config['solve_seconds'], generations=generation,
                evaluated=evaluations, population_size=size, seed=config['ga_seed'],
                mip_gap=None, objective=best[0], convergence=trace)
    return best[2], info


def vector_offspring(a, b, rng, config, binary=False):
    child = a.copy()
    if rng.rand() < config['ga_crossover']:
        mask = rng.rand(len(a)) < .5
        child[mask] = b[mask]
    mask = rng.rand(len(a)) < config['ga_mutation']
    if binary:
        child[mask] = 1 - child[mask]
    else:
        child[mask] = rng.rand(int(mask.sum()))
    return child


def permutation_offspring(a, b, rng, config):
    child = a.copy(); n = len(a)
    if n > 1 and rng.rand() < config['ga_crossover']:
        lo, hi = sorted(rng.choice(n, 2, replace=False)); hi += 1
        segment = set(a[lo:hi].tolist())
        positions = list(range(hi, n)) + list(range(lo))
        remainder = [int(v) for v in np.concatenate((b[hi:], b[:hi])) if v not in segment]
        child[positions] = remainder
    if n > 1 and rng.rand() < config['ga_mutation']:
        i, j = rng.choice(n, 2, replace=False)
        child[i], child[j] = child[j], child[i]
    return child
