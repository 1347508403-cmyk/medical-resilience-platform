"""License-free simulated annealing and tabu search with auditable stopping.

All objectives are maximized. Adapters generate feasible decisions; the common
runner retains the best feasible decision even when accepting a worse move.
"""
import copy
import math
import time
import numpy as np

ALGORITHMS = dict(retrofit=['gurobi','ga','ts'], emergency=['gurobi','ga','alns'],
                  recovery=['gurobi','ga','sa','ts'])
NAMES = dict(gurobi='Gurobi',ga='GA 遗传算法',ts='TS 禁忌搜索',
             sa='SA 模拟退火',alns='ALNS 自适应大邻域搜索')
DEFAULTS = dict(search_seed=0,search_iterations=1000,search_stall=200,
    ts_tenure=10,ts_candidates=80,sa_temperature=0.,sa_cooling=.995,
    alns_remove_fraction=.35,alns_reaction=.2,alns_segment=20,alns_candidates=8)


class SearchDeadline(Exception):
    pass


def decision_key(value):
    if isinstance(value,np.ndarray):
        return (value.shape,value.dtype.str,value.tobytes())
    if isinstance(value,(tuple,list)):
        return tuple(decision_key(x) for x in value)
    return value


class SearchSession:
    def __init__(self,config,score,progress):
        self.config=config;self.score=score;self.progress=progress
        self.rng=np.random.RandomState(config['search_seed'])
        self.started=time.monotonic();self.deadline=self.started+config['solve_seconds']
        self.cache={};self.evaluated=0;self.best=None;self.best_score=-math.inf
        self.trace=[];self.iterations=0;self.accepted=0;self.worse_accepted=0

    def check(self):
        if time.monotonic()>=self.deadline:raise SearchDeadline()

    def evaluate(self,decision,force=False):
        if not force:self.check()
        key=decision_key(decision)
        if key not in self.cache:
            score=float(self.score(decision))
            if not math.isfinite(score):raise ValueError('搜索算法目标值无效')
            if len(self.cache)>=20000:self.cache.pop(next(iter(self.cache)))
            self.cache[key]=score;self.evaluated+=1
        value=self.cache[key]
        if value>self.best_score+1e-12:
            self.best_score=value;self.best=copy.deepcopy(decision)
        return value

    def record(self,iteration,current):
        self.iterations=iteration
        stride=max(1,self.config['search_iterations']//1000)
        if iteration<=20 or iteration%stride==0:
            self.trace.append(dict(iteration=iteration,objective=self.best_score,current_objective=float(current)))
        if iteration and iteration%25==0:
            self.progress(f"{NAMES[self.config['algorithm']]}：第 {iteration} 次，最佳目标 {self.best_score:.8g}，已评价 {self.evaluated} 个方案")

    def result(self,reason,**details):
        if self.best is None:raise ValueError('搜索未获得可行方案')
        # A deadline can interrupt a neighborhood after a better feasible
        # decision has been evaluated, but before the iteration is completed.
        if not self.trace:
            self.record(self.iterations,self.best_score)
        elif self.trace[-1]['objective']!=self.best_score or self.trace[-1]['iteration']!=self.iterations:
            self.trace.append(dict(iteration=self.iterations,objective=self.best_score))
        info=dict(name=NAMES[self.config['algorithm']],algorithm=self.config['algorithm'],status='heuristic',
            termination_reason=reason,elapsed_seconds=time.monotonic()-self.started,
            time_limit_seconds=self.config['solve_seconds'],iterations=self.iterations,evaluated=self.evaluated,
            seed=self.config['search_seed'],accepted=self.accepted,worse_accepted=self.worse_accepted,
            objective=self.best_score,mip_gap=None,convergence=self.trace,**details)
        return self.best,info


def accept_move(delta,temperature,rng):
    return delta>=0 or (temperature>0 and rng.rand()<math.exp(max(-745.,delta/temperature)))


def simulated_annealing(initial,score,neighbor,config,progress):
    run=SearchSession(config,score,progress);current=copy.deepcopy(initial)
    value=run.evaluate(current,force=True);temperature=config['sa_temperature'];initial_temperature=temperature
    reason='iteration_limit';stall=0
    try:
        if temperature==0:
            changes=[]
            for _ in range(20):
                proposal=neighbor(current,run.rng)
                if proposal is None:break
                changes.append(abs(run.evaluate(proposal)-value))
            nonzero=[d for d in changes if d>1e-12]
            temperature=(float(np.mean(nonzero)) if nonzero else 1e-4)/-math.log(.8)
            initial_temperature=temperature
            current=copy.deepcopy(run.best);value=run.best_score
        run.record(0,value)
        for iteration in range(1,config['search_iterations']+1):
            run.check();previous_best=run.best_score
            proposal=neighbor(current,run.rng)
            if proposal is None:reason='no_feasible_moves';break
            candidate=run.evaluate(proposal);delta=candidate-value
            if accept_move(delta,temperature,run.rng):
                run.accepted+=1;run.worse_accepted+=int(delta < -1e-12)
                current=proposal;value=candidate
            temperature*=config['sa_cooling']
            stall=0 if run.best_score>previous_best+1e-12 else stall+1
            run.record(iteration,value)
            if config['search_stall'] and stall>=config['search_stall']:
                reason='stall_limit';break
    except SearchDeadline:reason='time_limit'
    return run.result(reason,initial_temperature=initial_temperature,final_temperature=temperature)


def tabu_search(initial,score,neighbors,config,progress):
    run=SearchSession(config,score,progress);current=tuple(initial)
    value=run.evaluate(current,force=True);run.record(0,value)
    forbidden={};reason='iteration_limit';stall=0;aspirations=0;relaxations=0;tabu_rejections=0
    try:
        for iteration in range(1,config['search_iterations']+1):
            run.check();previous_best=run.best_score;admissible=[];blocked=[]
            forbidden={key:expiry for key,expiry in forbidden.items() if expiry>=iteration}
            for proposal,forward,reverse in neighbors(current,run.rng,config['ts_candidates']):
                candidate=run.evaluate(proposal)
                expiry=max((forbidden.get(key,0) for key in forward),default=0)
                entry=(candidate,tuple(proposal),forward,reverse,expiry)
                if expiry<iteration or candidate>previous_best+1e-12:
                    if expiry>=iteration:aspirations+=1
                    admissible.append(entry)
                else:
                    blocked.append(entry);tabu_rejections+=1
            if not admissible:
                if not blocked:reason='no_feasible_moves';break
                # If every feasible move is tabu, relax the earliest expiry.
                expiry=min(entry[4] for entry in blocked)
                admissible=[entry for entry in blocked if entry[4]==expiry];relaxations+=1
            selected=max(admissible,key=lambda entry:entry[0])
            candidate,proposal,forward,reverse,_=selected
            run.accepted+=1;run.worse_accepted+=int(candidate<value-1e-12)
            current=proposal;value=candidate
            for key in forward:forbidden.pop(key,None)
            for key in reverse:forbidden[key]=iteration+config['ts_tenure']
            stall=0 if run.best_score>previous_best+1e-12 else stall+1
            run.record(iteration,value)
            if config['search_stall'] and stall>=config['search_stall']:
                reason='stall_limit';break
    except SearchDeadline:reason='time_limit'
    return run.result(reason,aspirations=aspirations,tabu_relaxations=relaxations,tabu_rejections=tabu_rejections)


def permutation_neighbor(order,rng):
    if len(order)<2:return None
    a=list(order);i,j=rng.choice(len(a),2,replace=False)
    if rng.rand()<.5:a[i],a[j]=a[j],a[i]
    else:a.insert(int(j),a.pop(int(i)))
    return tuple(a)


def permutation_neighbors(order,rng,limit):
    n=len(order);seen=set();result=[]
    if n<2:return result
    if n*(n-1)*2<=limit*4:
        candidates=[]
        for i in range(n):
            for j in range(n):
                if i==j:continue
                a=list(order);a[i],a[j]=a[j],a[i];candidates.append(tuple(a))
                a=list(order);a.insert(j,a.pop(i));candidates.append(tuple(a))
        rng.shuffle(candidates)
    else:candidates=[permutation_neighbor(order,rng) for _ in range(limit*4)]
    before={hospital:position for position,hospital in enumerate(order)}
    for a in candidates:
        if a==tuple(order) or a in seen:continue
        seen.add(a)
        changes=[(hospital,position) for position,hospital in enumerate(a) if before[hospital]!=position]
        result.append((a,changes,[(hospital,before[hospital]) for hospital,_ in changes]))
        if len(result)>=limit:break
    return result


def retrofit_tabu(groups,coef,indices,weights,config,progress):
    costs=[np.array([a['cost'] for a in group]) for group in groups]
    scores=[np.array([coef[i]*float(weights@a['post'][indices]) for a in group]) for i,group in enumerate(groups)]
    budget=config['budget'];h=len(groups)
    def score(decision):
        if sum(costs[i][a] for i,a in enumerate(decision))>budget+1e-8:
            raise ValueError('禁忌搜索生成超预算方案')
        return sum(scores[i][a] for i,a in enumerate(decision))
    def neighbors(current,rng,limit):
        total=sum(costs[i][a] for i,a in enumerate(current));moves=[]
        singles=[(i,b) for i,a in enumerate(current) for b in range(len(groups[i])) if b!=a]
        rng.shuffle(singles)
        # One-hospital changes plus paired downgrades/upgrades can cross a
        # fully spent budget without ever evaluating an infeasible solution.
        for i,b in singles:
            delta=costs[i][b]-costs[i][current[i]]
            if total+delta<=budget+1e-8:
                a=list(current);a[i]=b;moves.append((tuple(a),[(i,b)],[(i,current[i])]))
        paired=[]
        for i,b in singles:
            saving=costs[i][current[i]]-costs[i][b]
            if saving<=0:continue
            for j,d in singles:
                if i==j or costs[j][d]<=costs[j][current[j]]:continue
                if total-saving+costs[j][d]-costs[j][current[j]]<=budget+1e-8:
                    a=list(current);a[i]=b;a[j]=d
                    paired.append((tuple(a),[(i,b),(j,d)],[(i,current[i]),(j,current[j])]))
        rng.shuffle(paired)
        # Reserve half the candidate list for paired budget transfers.
        result=moves[:limit//2]+paired[:limit-limit//2]
        if len(result)<limit:result+=(moves[limit//2:]+paired[limit-limit//2:])[:limit-len(result)]
        return result
    return tabu_search(tuple(0 for _ in groups),score,neighbors,config,progress)
