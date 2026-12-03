"""Adaptive destroy/repair search of feasible emergency resource allocations.

Four destroy operators and two competing repair operators act on actual integer
allocations. Operator weights learn from improvement/acceptance rewards. Repair
uses only resource arithmetic and objective evaluations, never an LP/MIP solver.
"""
import copy
import math
import numpy as np
from .medical_search import SearchSession, SearchDeadline, accept_move
from .medical_decision_ga import emergency_decode
from .medical_emergency_resources import resource_rates, treatment_capacity, validate_allocation

DESTROY_NAMES=['随机撤点','低贡献撤点','相邻区域撤点','释放部分点的增配资源']
REPAIR_NAMES=['边际收益补回','随机补回与资源调整']


def update_weights(weights,rewards,uses,reaction):
    changed=weights.copy();mask=uses>0
    changed[mask]=(1-reaction)*weights[mask]+reaction*rewards[mask]/uses[mask]
    return np.maximum(.05,changed)


def emergency_alns(extra,config,score,progress):
    sites=extra['candidates'];m=len(sites);budgets=np.asarray(config['resources'],dtype=int)
    rates=resource_rates(config['hours']);limit=min(m,config['max_sites'])
    def objective(decision):
        allocation,opened=decision
        validate_allocation(allocation,opened,sites,config)
        return score(treatment_capacity(allocation,config['hours']))
    run=SearchSession(config,objective,progress);rng=run.rng
    zero=(np.zeros((m,6,3),dtype=int),np.zeros(m,dtype=bool))
    value=run.evaluate(zero,force=True);current=zero
    relevance=extra['g'][:,-m:,:].sum(axis=(0,2))
    coordinates=np.array([[site['lon'],site['lat']] for site in sites])
    dw=np.ones(4);rw=np.ones(2);dscore=np.zeros(4);rscore=np.zeros(2)
    dsegment=np.zeros(4,dtype=int);rsegment=np.zeros(2,dtype=int)
    dtotal=np.zeros(4,dtype=int);rtotal=np.zeros(2,dtype=int)
    weight_updates=0;reason='iteration_limit';stall=0
    temperature=config['sa_temperature'];initial_temperature=temperature

    def minimum_bundle(j,remaining,randomized=False):
        genes=np.ones(26)*.5;genes[0]=1;genes[-6:]=0
        if randomized:genes[2:20]=rng.rand(18)
        local={**config,'resources':np.asarray(remaining,dtype=int).tolist(),'max_sites':1}
        allocation,opened=emergency_decode(genes,[sites[j]],local)
        return allocation[0] if opened[0] else None

    def destroy(decision,operator):
        allocation,opened=copy.deepcopy(decision);selected=np.flatnonzero(opened)
        if not len(selected):return (allocation,opened),0
        count=max(1,int(math.ceil(len(selected)*config['alns_remove_fraction'])))
        if operator==0:
            removed=rng.choice(selected,count,replace=False)
        elif operator==1:
            contributions=[]
            original=run.evaluate(decision)
            for j in selected:
                trial=allocation.copy();trial[j]=0;flags=opened.copy();flags[j]=False
                contributions.append((original-run.evaluate((trial,flags)),int(j)))
            removed=[j for _,j in sorted(contributions)[:count]]
        elif operator==2:
            pivot=int(rng.choice(selected))
            distance=((coordinates[selected]-coordinates[pivot])**2).sum(axis=1)
            removed=selected[np.argsort(distance,kind='stable')[:count]]
        else:
            removed=rng.choice(selected,count,replace=False)
            for j in removed:
                run.check()
                bundle=minimum_bundle(j,allocation[j].sum(axis=1),randomized=True)
                if bundle is None:raise ValueError('ALNS 最低配置重建失败')
                allocation[j]=bundle
            return (allocation,opened),0
        allocation[removed]=0;opened[removed]=False
        return (allocation,opened),len(removed)

    def fill_resources(decision,randomized):
        allocation,opened=decision
        for _ in range(min(60,max(3,3*int(opened.sum())))):
            run.check();base=run.evaluate((allocation,opened))
            free=budgets-allocation.sum(axis=(0,2));capacity=treatment_capacity(allocation,config['hours'])
            candidates=[]
            for j in np.flatnonzero(opened):
                site_free=free.copy()
                site_free[0]=min(site_free[0],max(0,int((sites[j]['area']-1000)//20)-int(allocation[j,0].sum())))
                for k in range(3):
                    active=rates[:,k]>0
                    upper=float(np.min(rates[active,k]*(allocation[j,active,k]+site_free[active])))
                    if upper<=capacity[j,k]+1e-8:continue
                    for fraction in (1.,.25):
                        target=capacity[j,k]+fraction*(upper-capacity[j,k])
                        needs=np.zeros(6,dtype=int)
                        needs[active]=np.maximum(0,np.ceil(target/rates[active,k]-1e-9).astype(int)-allocation[j,active,k])
                        if not needs.any() or (needs>site_free).any():continue
                        trial=allocation.copy();trial[j,:,k]+=needs
                        val=run.evaluate((trial,opened));gain=val-base
                        if gain<=1e-12:continue
                        expense=float(np.sum(needs/np.maximum(1,budgets)))
                        candidates.append((gain/max(expense,1e-12),val,trial))
            if not candidates:break
            if randomized:
                subset=rng.choice(len(candidates),min(3,len(candidates)),replace=False)
                chosen=max((candidates[i] for i in subset),key=lambda entry:entry[1])
            else:chosen=max(candidates,key=lambda entry:entry[0])
            allocation=chosen[2]
        return allocation,opened

    def repair(decision,removed,operator):
        allocation,opened=decision;slots=limit-int(opened.sum())
        target=min(slots,max(1,removed)) if operator==0 else int(rng.randint(slots+1))
        for _ in range(target):
            run.check();remaining=budgets-allocation.sum(axis=(0,2));available=np.flatnonzero(~opened)
            if not len(available):break
            count=min(len(available),config['alns_candidates'])
            ranked=available[np.argsort(-relevance[available],kind='stable')]
            core=ranked[:max(1,count//2)]
            rest=np.setdiff1d(available,core)
            pool=list(core)+rng.choice(rest,min(count-len(core),len(rest)),replace=False).tolist()
            candidates=[]
            for j in pool:
                for random_bundle in (False,True):
                    run.check();bundle=minimum_bundle(j,remaining,random_bundle)
                    if bundle is None:continue
                    trial=allocation.copy();trial[j]=bundle;flags=opened.copy();flags[j]=True
                    val=run.evaluate((trial,flags));candidates.append((val,trial,flags))
            if not candidates:break
            chosen=max(candidates,key=lambda entry:entry[0]) if operator==0 else candidates[int(rng.randint(len(candidates)))]
            allocation,opened=chosen[1:]
        return fill_resources((allocation,opened),operator==1)

    try:
        # Feasible seeds include the empty plan and several one-site/full plans.
        length=1+19*m+6;seeds=[np.ones(length)]
        for j in np.argsort(-relevance)[:min(m,config['alns_candidates'])]:
            member=np.ones(length)*.5;member[0]=1.5/(limit+1);member[1+j]=1;member[-6:]=1;seeds.append(member)
        for genes in seeds:run.evaluate(emergency_decode(genes,sites,config))
        current=copy.deepcopy(run.best);value=run.best_score
        if temperature==0:temperature=max(1e-4,.05*abs(value))
        initial_temperature=temperature;run.record(0,value)
        for iteration in range(1,config['search_iterations']+1):
            run.check();previous_best=run.best_score
            d=int(rng.choice(4,p=dw/dw.sum()));r=int(rng.choice(2,p=rw/rw.sum()))
            dtotal[d]+=1;rtotal[r]+=1;dsegment[d]+=1;rsegment[r]+=1
            partial,removed=destroy(current,d)
            proposed=repair(partial,removed,r);candidate=run.evaluate(proposed)
            improved=candidate>value+1e-12;accepted=accept_move(candidate-value,temperature,rng)
            reward=8 if run.best_score>previous_best+1e-12 else 4 if improved else 1 if accepted else 0
            dscore[d]+=reward;rscore[r]+=reward
            if accepted:
                run.accepted+=1;run.worse_accepted+=int(candidate<value-1e-12)
                current=proposed;value=candidate
            if iteration%config['alns_segment']==0:
                dw=update_weights(dw,dscore,dsegment,config['alns_reaction'])
                rw=update_weights(rw,rscore,rsegment,config['alns_reaction'])
                dscore[:]=0;rscore[:]=0;dsegment[:]=0;rsegment[:]=0;weight_updates+=1
            temperature*=config['sa_cooling']
            stall=0 if run.best_score>previous_best+1e-12 else stall+1
            run.record(iteration,value)
            if config['search_stall'] and stall>=config['search_stall']:
                reason='stall_limit';break
    except SearchDeadline:reason='time_limit'
    if dsegment.sum():
        dw=update_weights(dw,dscore,dsegment,config['alns_reaction'])
        rw=update_weights(rw,rscore,rsegment,config['alns_reaction']);weight_updates+=1
    return run.result(reason,initial_temperature=initial_temperature,final_temperature=temperature,
        weight_updates=weight_updates,operators=dict(
            destroy=[dict(name=name,uses=int(uses),weight=float(weight)) for name,uses,weight in zip(DESTROY_NAMES,dtotal,dw)],
            repair=[dict(name=name,uses=int(uses),weight=float(weight)) for name,uses,weight in zip(REPAIR_NAMES,rtotal,rw)]))
