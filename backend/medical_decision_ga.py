"""Feasible chromosome decoders for hospital retrofit and emergency resources."""
import numpy as np
from .medical_genetic import genetic_search, vector_offspring
from .medical_emergency_resources import MINIMA, resource_rates, treatment_capacity, validate_allocation

BITS = {'不加固':(0,0), '结构加固':(1,0), '非结构加固':(0,1), '综合加固':(1,1)}


def retrofit_ga(groups, coef, indices, weights, config, progress):
    h = len(groups)
    costs = [np.array([a['cost'] for a in group]) for group in groups]
    scores = [np.array([coef[i]*float(weights@a['post'][indices]) for a in group]) for i,group in enumerate(groups)]
    lookup = [{BITS[a['label']]:j for j,a in enumerate(group)} for group in groups]

    def decode(bits):
        chosen = [lookup[i].get(tuple(int(v) for v in bits[2*i:2*i+2]),0) for i in range(h)]
        total = sum(costs[i][a] for i,a in enumerate(chosen))
        while total > config['budget'] + 1e-9:
            alternatives = [(float((scores[i][a]-scores[i][b])/(costs[i][a]-costs[i][b])), i,b)
                for i,a in enumerate(chosen) for b in range(len(groups[i])) if costs[i][b] < costs[i][a]]
            if not alternatives:
                raise ValueError('加固预算修复失败')
            _,i,b = min(alternatives)
            total -= costs[i][chosen[i]]-costs[i][b]; chosen[i] = b
        return sum(scores[i][a] for i,a in enumerate(chosen)), chosen

    greedy = [0]*h
    while True:
        remaining = config['budget']-sum(costs[i][a] for i,a in enumerate(greedy))
        options = [(float((scores[i][b]-scores[i][a])/max(costs[i][b]-costs[i][a],1e-12)),i,b)
            for i,a in enumerate(greedy) for b in range(len(groups[i]))
            if scores[i][b]>scores[i][a]+1e-12 and costs[i][b]-costs[i][a] <= remaining+1e-9]
        if not options:
            break
        _,i,b = max(options); greedy[i] = b
    seeds = [np.zeros(2*h, dtype=int), np.array([v for i,a in enumerate(greedy) for v in BITS[groups[i][a]['label']]])]
    return genetic_search(config, seeds, lambda rng:rng.randint(2,size=2*h),
        lambda a,b,rng:vector_offspring(a,b,rng,config,binary=True), decode, progress)


def apportion(total, weights, caps):
    """Largest-remainder proportional integer allocation with upper bounds."""
    caps = np.asarray(caps, dtype=int); weights = np.asarray(weights, dtype=float)
    assigned = np.zeros_like(caps); left = min(int(total), int(caps.sum()))
    while left > 0:
        remaining = caps-assigned; active = remaining>0
        w = np.where(active, weights, 0)
        if w.sum() <= 1e-15:
            w = active.astype(float)
        shares = left*w/w.sum()
        chunk = np.minimum(np.floor(shares).astype(int), remaining)
        if not chunk.any():
            order = np.argsort(-np.where(active,shares,-1), kind='stable')
            chunk[order[:min(left,int(active.sum()))]] = 1
        assigned += chunk; left -= int(chunk.sum())
    return assigned


def emergency_decode(genes, candidates, config):
    m = len(candidates); limit = min(m,config['max_sites'])
    requested = min(limit,int(genes[0]*(limit+1)))
    priorities = genes[1:1+m]
    preferences = genes[1+m:1+19*m].reshape(m,6,3)**2
    preferences[:,resource_rates(config['hours'])<=0] = 0
    usage = genes[1+19*m:]
    budgets = np.array(config['resources'],dtype=int); remaining = budgets.copy()
    totals = np.zeros((m,6),dtype=int); opened = np.zeros(m,dtype=bool)
    for j in np.argsort(-priorities,kind='stable'):
        if opened.sum() >= requested:
            break
        if (remaining<MINIMA).any() or remaining[1:3].sum()<35 or remaining[3:].sum()<5:
            break
        if candidates[j]['area'] < 1600:
            continue
        row = MINIMA.copy(); free = remaining-row
        row[1:3] += apportion(25,preferences[j,1:3].sum(axis=1),free[1:3])
        row[3:] += apportion(2,preferences[j,3:].sum(axis=1),free[3:])
        totals[j] = row; remaining -= row; opened[j] = True
    allocation = np.zeros((m,6,3),dtype=int)
    selected = np.flatnonzero(opened)
    for j in selected:
        for r in range(6):
            caps = np.where(resource_rates(config['hours'])[r]>0,totals[j,r],0)
            allocation[j,r] = apportion(totals[j,r],preferences[j,r],caps)
    if len(selected):
        for r in range(6):
            amount = int(round(float(usage[r])*remaining[r]))
            if r == 0:
                caps = np.array([max(0,int(np.floor((candidates[j]['area']-1000)/20))-totals[j,0]) for j in selected])
                additional = apportion(amount,preferences[selected,0].sum(axis=1),caps)
                for j,total in zip(selected,additional):
                    caps = np.where(resource_rates(config['hours'])[r]>0,total,0)
                    allocation[j,r] += apportion(total,preferences[j,r],caps)
            else:
                caps = np.tile(np.where(resource_rates(config['hours'])[r]>0,amount,0), (len(selected),1))
                allocation[selected,r] += apportion(amount,preferences[selected,r].ravel(),caps.ravel()).reshape(-1,3)
    return allocation, opened


def emergency_ga(extra, config, score, progress):
    m = len(extra['candidates']); length = 1+19*m+6; limit = min(m,config['max_sites'])
    zero = np.zeros(length); broad = np.ones(length)
    seeds = [zero,broad]
    # Include single-site plans so location and resource searches both start
    # with usable feasible candidates, even if a multi-site budget is too small.
    attractiveness = extra['g'][:,-m:,:].sum(axis=(0,2))
    for j in np.argsort(-attractiveness)[:min(m,config['ga_population']//3)]:
        member = np.ones(length)*.5; member[0] = 1.5/(limit+1)
        member[1+j] = 1; member[-6:] = 1; seeds.append(member)

    def evaluate(genes):
        allocation, opened = emergency_decode(genes,extra['candidates'],config)
        validate_allocation(allocation,opened,extra['candidates'],config)
        added = treatment_capacity(allocation,config['hours'])
        return score(added), (allocation,opened)

    return genetic_search(config,seeds,lambda rng:rng.rand(length),
        lambda a,b,rng:vector_offspring(a,b,rng,config),evaluate,progress)
