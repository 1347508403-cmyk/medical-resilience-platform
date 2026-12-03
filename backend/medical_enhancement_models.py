"""Single-healthcare stochastic decision models.

The reference models are adapted explicitly, not presented as byte-identical
ports: retrofit is a budgeted expected-function model using platform-generated joint
action responses; emergency is expected casualty accessibility with integer
resource allocation; recovery searches a common hospital priority across K
scenarios. All solutions are reevaluated on the original Monte Carlo samples.
"""
from pathlib import Path
import numpy as np
from .medical_faulttree_service import MODEL_VERSION
from .medical_original import Hospitaltreatmentcapability
from .medical_linear_solver import LinearModel, solver_path
from .medical_genetic import DEFAULTS, genetic_search, permutation_offspring
from .medical_search import ALGORITHMS, DEFAULTS as SEARCH_DEFAULTS
from .medical_emergency_resources import MINIMA, resource_rates, validate_allocation, treatment_capacity
from .medical_scenario_reduction import reduce_scenarios
from .medical_common import clean, validate_criteria
from .medical_emergency_inputs import sample_demands

STAGES = ('retrofit', 'emergency', 'recovery')
LABELS = dict(retrofit='灾前加固', emergency='灾中应急', recovery='灾后恢复')
OD_INPUT_VERSIONS = ('proportions-od-v1','counts-od-v1')


def number(value, name, low=0, high=1e12, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        raise ValueError(f'{name}须为有效数值')
    if not low <= value <= high or (integer and int(value) != value):
        raise ValueError(f'{name}须在 {low}–{high} 范围内' + ('，且为整数' if integer else ''))
    return int(value) if integer else float(value)


def matrix(value, shape, name):
    try:
        a = np.asarray(value, dtype=float)
    except (TypeError, ValueError):
        raise ValueError(f'{name}须为数值矩阵')
    if a.shape != tuple(shape) or not np.isfinite(a).all() or (a < 0).any():
        raise ValueError(f'{name}维度须为 {shape}，且数据须为非负有限值')
    return a


def base_arrays(result):
    if result.get('model_version') != MODEL_VERSION or result.get('mode') != 'uncertain':
        raise ValueError('请先用当前医疗模型完成蒙特卡洛功能分析，再开展韧性提升')
    meta = result['metadata']; n = result['sample_count']; h = len(meta['hospitals'])
    a = result.get('audit', {})
    pre = matrix(a.get('weighted_pre'), (h, 1), '震前医院能力')[:, 0]
    post = matrix(a.get('weighted_post'), (h, n), '逐场景医院能力').T
    repair = matrix(a.get('repair'), (h, n), '逐场景修复时间').T
    tt = np.asarray(meta['travel_times'], dtype=float).reshape(len(meta['nodes']), h)
    pop = np.asarray([x['population'] for x in meta['nodes']], dtype=float)
    covered = tt <= 25
    denominator = covered.T @ pop
    f = np.where(covered, np.exp(-.5 * (tt / 25)**2) / (1 - np.exp(-.5)), 0)
    coef = np.divide(f.sum(axis=0), denominator, out=np.zeros(h), where=denominator > 0)
    total = float(pre @ coef)
    if total <= 0:
        raise ValueError('当前案例震前医疗可达性为零')
    return dict(n=n, h=h, seed=result['seed'], pre=pre, post=post, repair=repair, coef=coef / total,
                meta=meta, ids=[str(x['id']) for x in meta['hospitals']], tt=tt, audit=a)


def validate_config(stage, config, base, reduction_only=False):
    if stage not in STAGES:
        raise ValueError('未知医疗提升阶段')
    c = dict(config)
    c['reduced_count'] = number(c.get('reduced_count'), '缩减后场景数 K', 1, base['n'], True)
    c['reduction_seed'] = number(c.get('reduction_seed', 0), '缩减随机种子', 0, 2147483647, True)
    c['teams'] = number(c.get('teams', 3), '修复队伍数', 1, 50, True)
    c['control_days'] = number(c.get('control_days', 500), '恢复控制期', 2, 1000, True)
    c['solve_seconds'] = number(c.get('solve_seconds', 3600), '求解时间上限（秒）', 5, 86400, True)
    c['algorithm'] = c.get('algorithm', 'gurobi' if solver_path() else 'ga')
    if c['algorithm'] not in ALGORITHMS[stage]:
        raise ValueError(f"{LABELS[stage]}支持的算法为："+', '.join(ALGORITHMS[stage]).upper())
    if c['algorithm'] == 'gurobi':
        c['mip_gap'] = number(c.get('mip_gap', .005), 'Gurobi 最优性差距', 0, .2)
    elif c['algorithm']=='ga':
        ranges = dict(ga_population=(8,500,True), ga_generations=(1,10000,True),
            ga_seed=(0,2147483647,True), ga_crossover=(0,1,False),
            ga_mutation=(0,1,False), ga_stall=(0,10000,True))
        names = dict(ga_population='GA 种群规模', ga_generations='GA 最大代数',
            ga_seed='GA 随机种子',ga_crossover='GA 交叉概率',ga_mutation='GA 变异概率',ga_stall='GA 停滞代数')
        for key,(low,high,integer) in ranges.items():
            c[key] = number(c.get(key,DEFAULTS[key]),names[key],low,high,integer)
    else:
        fields=dict(search_seed=('搜索随机种子',0,2147483647,True),
            search_iterations=('最大搜索次数',1,100000,True),search_stall=('连续无改进停止次数',0,100000,True))
        if c['algorithm']=='ts':
            fields.update(ts_tenure=('禁忌长度',1,1000,True),ts_candidates=('每次候选方案数',4,500,True))
        if c['algorithm'] in ('sa','alns'):
            fields.update(sa_temperature=('初始温度（0为自动）',0,10,False),sa_cooling=('降温系数',.8,.99999,False))
        if c['algorithm']=='alns':
            fields.update(alns_remove_fraction=('移除比例',.05,1,False),alns_reaction=('权重更新系数',.01,1,False),
                alns_segment=('权重更新间隔',1,1000,True),alns_candidates=('补回候选点数量',2,50,True))
        for key,(name,low,high,integer) in fields.items():
            c[key]=number(c.get(key,SEARCH_DEFAULTS[key]),name,low,high,integer)
    c['criteria'] = c.get('criteria') or dict(count=3,lossTarget=.3,recoveryTarget=100,targetGrade=2,
        rl=[.8,1.1],rt=[.9,1.2],matrix=[[1,2,3],[2,2,3],[3,3,3]])
    validate_criteria(c['criteria'])
    if stage == 'retrofit' and not reduction_only:
        c['budget'] = number(c.get('budget'), '新增加固预算（万元）')
    if stage == 'emergency':
        c['hours'] = number(c.get('hours', 72), '应急分析时长', 1, 168)
        c['demand_seed'] = number(c.get('demand_seed', base['seed']), '伤员需求随机种子', 0, 2147483647, True)
        c['demand_cv'] = number(c.get('demand_cv', .1), '伤员需求变异系数', 0, 1)
        if not reduction_only:
            c['max_sites'] = number(c.get('max_sites'), '临时医疗点数量上限', 1, 30, True)
            c['resources'] = [number(v, '资源总量', 0, 100000, True) for v in c.get('resources', [])]
            if len(c['resources']) != 6 or sum(c['resources']) == 0:
                raise ValueError('请填写床位、医生、护士、检查设备、手术设备、保障设备六类资源总量')
    return c


def expected_order(base, post=None, repair=None):
    post = base['post'] if post is None else post
    repair = base['repair'] if repair is None else repair
    gain = np.maximum(base['pre'] - post, 0) * base['coef']
    score = np.divide(gain.mean(axis=0), repair.mean(axis=0), out=np.zeros(base['h']), where=repair.mean(axis=0) > 0)
    return np.argsort(-score, kind='stable').tolist()


def completion_times(order, repair, teams):
    n, h = repair.shape
    available = np.zeros((n, teams)); ends = np.zeros((n, h)); starts = np.zeros((n, h))
    crews = np.full((n, h), -1, dtype=int); row = np.arange(n)
    for hospital in order:
        team = np.argmin(available, axis=1)
        start = available[row, team]
        active = repair[:, hospital] > 0
        ends[:, hospital] = np.where(active, start + repair[:, hospital], 0)
        starts[:, hospital] = np.where(active, start, 0)
        crews[:, hospital] = np.where(active, team, -1)
        available[row, team] = np.where(active, ends[:, hospital], start)
    return ends, starts, crews


def recovery_samples(base, post, repair, order, config):
    ends, starts, crews = completion_times(order, repair, config['teams'])
    gain = np.maximum(base['pre'] - post, 0) * base['coef']
    area = 1 - np.sum(gain * np.minimum(ends, config['control_days']), axis=1) / config['control_days']
    loss = gain.sum(axis=1)
    trt = np.max(np.where(gain > 1e-10, ends, 0), axis=1)
    all_repairs = ends.max(axis=1)
    criteria = config['criteria']
    ri = np.searchsorted(criteria['rl'], loss / criteria['lossTarget'], side='right')
    ti = np.searchsorted(criteria['rt'], trt / criteria['recoveryTarget'], side='right')
    grade = np.asarray(criteria['matrix'])[ri, ti]
    return dict(loss=loss, recovery_days=trt, all_repairs_days=all_repairs, resilience_area=area,
                meets_target=(grade <= criteria['targetGrade']).astype(float),
                ends=ends, starts=starts, crews=crews, gain=gain)


def recovery_summary(base, post, repair, order, config, weights=None, representative=0):
    r = recovery_samples(base, post, repair, order, config)
    w = np.ones(len(post)) / len(post) if weights is None else np.asarray(weights)
    metrics = {key:float(w @ r[key]) for key in ('loss','recovery_days','all_repairs_days','resilience_area','meets_target')}
    # Exact metrics above; sampled plotting grid is explicitly separate.
    grid = np.linspace(0, config['control_days'], min(config['control_days'] + 1, 201))
    curve = [float(1 - w @ r['loss'])]
    for day in grid:
        curve.append(float(1 - w @ np.sum(r['gain'] * (r['ends'] > day), axis=1)))
    metrics['days'] = [0.] + grid.tolist(); metrics['curve'] = curve
    s = representative
    metrics['schedule'] = [dict(hospital=base['ids'][i], hospital_index=i,
        team=int(r['crews'][s,i])+1,start=float(r['starts'][s,i]),end=float(r['ends'][s,i]),
        duration=float(repair[s,i])) for i in order if r['crews'][s,i] >= 0]
    return metrics


def prepare_retrofit(data, base):
    h, n = base['h'], base['n']; groups = [[dict(label='不加固',cost=0.,post=base['post'][:,i],repair=base['repair'][:,i])] for i in range(h)]
    seen = set()
    for action in data.get('actions', []):
        hospital = str(action.get('hospital'))
        if hospital not in base['ids']:
            raise ValueError(f'加固措施医院 {hospital} 不属于当前案例')
        label = action.get('label')
        if label not in ('结构加固','非结构加固','综合加固') or (hospital,label) in seen:
            raise ValueError('加固措施名称无效或重复')
        seen.add((hospital,label)); i = base['ids'].index(hospital)
        post = matrix(action.get('capacity'), (n,), f'{hospital} {label}逐样本能力')
        repair = matrix(action.get('repair_days'), (n,), f'{hospital} {label}逐样本工期')
        if (post > base['pre'][i] + 1e-8).any():
            raise ValueError('加固后能力不能超过当前模型震前能力，请检查能力口径/单位')
        groups[i].append(dict(label=label,cost=number(action.get('cost'), '新增加固成本（万元）'),post=post,repair=repair,edp_factor=action.get('edp_factor',1.),median_factors=action.get('median_factors',[1.]*46)))
    if not seen:
        raise ValueError('请提供医院加固费用与系数，由平台计算逐场景响应')
    features = []; names = []
    for i, group in enumerate(groups):
        for action in group:
            features.extend([action['post'],action['repair']])
            names.extend([f"{base['ids'][i]}:{action['label']}:能力",f"{base['ids'][i]}:{action['label']}:工期"])
    return groups, np.asarray(features).T, names


def validate_emergency_input(data, base, config):
    """Validate unchanged injury/candidate fields without inventing OD values."""
    n, h = base['n'], base['h']; nodes = base['meta']['nodes']; d = len(nodes)
    demand_audit=None
    if data.get('input_version') in ('proportions-road-v1','proportions-od-v1'):
        seed=number(config.get('demand_seed',base['seed']),'伤员需求随机种子',0,2147483647,True)
        demand,demand_audit=sample_demands(data['proportion_parameters'],[x['population'] for x in nodes],n,seed)
    else:
        # Historical inputs remain reproducible; new templates use proportions.
        demand0 = matrix(data.get('demand'), (d,3), '各需求点轻中重伤员数')
        if demand0.sum() <= 0:raise ValueError('伤员需求总量须大于零')
        rng = np.random.RandomState(base['seed'])
        if data.get('scenario_demand') is not None:
            demand = matrix(data['scenario_demand'], (n,d,3), '原始场景伤员需求')
        else:
            demand = np.round(np.maximum(0, demand0[None,:,:] * (1 + config['demand_cv'] * rng.randn(n,d,3))))
    candidates = data.get('candidates', [])
    if not 1 <= len(candidates) <= 200:
        raise ValueError('请导入 1–200 个候选临时医疗点及到达时间')
    seen = set(base['ids'])
    for site in candidates:
        ident = str(site.get('id','')).strip()
        if not ident or ident in seen:
            raise ValueError('候选点编号不得重复或与现有医院编号相同')
        seen.add(ident)
        number(site.get('area'), '候选点可用场地面积', 1600, 1e8)
        number(site.get('lon'), '候选点经度', -180,180); number(site.get('lat'), '候选点纬度',-90,90)
        if data.get('input_version') in OD_INPUT_VERSIONS:
            from .medical_emergency_inputs import distances_m
            source=next((x for x in nodes if str(x['id'])==ident),None)
            if source is None or (source['lon'],source['lat'])!=(site['lon'],site['lat']):
                raise ValueError('独立 OD 候选点必须是当前需求点的原编号和坐标')
            if distances_m([[site['lon'],site['lat']]],[[x['lon'],x['lat']] for x in base['meta']['hospitals']]).min()<10:
                raise ValueError('需求点与现有医院重合，不能作为新增临时医疗点')
    return demand,demand_audit,candidates


def prepare_emergency(data, base, config):
    n,h=base['n'],base['h'];d=len(base['meta']['nodes'])
    demand,demand_audit,candidates=validate_emergency_input(data,base,config)
    excluded_sites=[]
    if data.get('input_version') in OD_INPUT_VERSIONS:
        from .medical_emergency_od import STATUSES
        values=data.get('travel');states=data.get('travel_status')
        if not isinstance(values,list) or not isinstance(states,list) or len(values)!=d or len(states)!=d:
            raise ValueError('独立 OD 必须保留当前案例的全部需求起点与状态')
        travel=np.full((d,len(candidates)),np.inf)
        for i,(row,status_row) in enumerate(zip(values,states)):
            if not isinstance(row,list) or not isinstance(status_row,list) or len(row)!=len(candidates) or len(status_row)!=len(candidates):
                raise ValueError('独立 OD 候选列与状态维度不一致')
            for j,(value,status) in enumerate(zip(row,status_row)):
                if status not in STATUSES:raise ValueError('独立 OD 含未知状态')
                if status=='reachable':travel[i,j]=number(value,'可达 OD 分钟',0,1e12)
                elif value is not None:raise ValueError('非可达 OD 必须保留空值及明确状态，不能以数值替代')
        node_ids=[str(node['id']) for node in base['meta']['nodes']]
        eligible=[]
        for j,site in enumerate(candidates):
            # A site reachable solely from itself cannot serve a surrounding
            # demand area; keep its origin in demand but bar it from siting.
            if any(node_ids[i]!=str(site['id']) and np.isfinite(travel[i,j])
                   for i in range(d)):
                eligible.append(j)
            else:
                excluded_sites.append(str(site['id']))
        if not eligible:raise ValueError('没有能从其他需求点到达的候选临时医疗点；请检查 OD 路网连通性')
        candidates=[candidates[j] for j in eligible]
        travel=travel[:,eligible]
    elif data.get('input_version')=='proportions-road-v1':
        travel=np.asarray(data.get('travel'),dtype=float)
        if travel.shape!=(d,len(candidates)) or (travel<0).any() or np.isinf(travel).any():raise ValueError('路网转运矩阵无效')
        # JSON null explicitly denotes an unreachable pair, never zero minutes.
        travel=np.where(np.isnan(travel),np.inf,travel)
    else:
        travel = matrix(data.get('travel'), (d,len(candidates)), '需求点至临时医疗点转运时间（分钟）')
    combined = np.concatenate((base['tt'],travel),axis=1)
    post = matrix(base['audit'].get('post_resources'), (h,7,n), '逐场景医院资源')
    ds = matrix(base['audit'].get('ds'), (h,n), '医院损伤状态')
    capacity = np.zeros((n,h,3))
    for s in range(n):
        capacity[s] = Hospitaltreatmentcapability(post[:,:,s],config['hours'],h)
        capacity[s,ds[:,s]>=4] = 0
    radius = np.array([30.,15.,10.])
    g = np.where(combined[:,:,None] <= radius, (1 + combined[:,:,None] / radius)**-2, 0)
    catchment = np.einsum('djk,ndk->njk',g>0,demand)
    features = np.concatenate((capacity.reshape(n,-1),demand.reshape(n,-1)),axis=1)
    return dict(demand=demand,capacity=capacity,candidates=candidates,g=g,catchment=catchment,features=features,
                excluded_isolated_sites=excluded_sites,
                radius=radius,travel=combined,demand_audit=demand_audit,routing=data.get('routing'),
                travel_status=data.get('travel_status'),
                source=('比例×人口独立抽样；临时点采用已校验独立有向 OD，医院时间保留原表' if data.get('input_version')=='proportions-od-v1'
                    else '比例×人口独立抽样，既有路网计算临时点时间') if demand_audit else
                    ('原人数/逐场景人数输入保持；临时点采用已校验独立有向 OD，原转运表仅保留审计，医院时间保留原表'
                     if data.get('input_version')=='counts-od-v1' else '历史人数输入模式'))


def prepare(stage, config, result, data=None, reduction_only=False):
    base=base_arrays(result); c=validate_config(stage,config,base,reduction_only); extra={}; names=None
    if stage=='retrofit':
        groups,features,names=prepare_retrofit(data or {},base); extra['groups']=groups
    elif stage=='emergency':
        extra=prepare_emergency(data or {},base,c); features=extra['features']
    else:
        features=np.concatenate((base['post'],base['repair']),axis=1)
        names=[f'{i}:能力' for i in base['ids']]+[f'{i}:工期' for i in base['ids']]
    reduction=reduce_scenarios(features,c['reduced_count'],c['reduction_seed'],names=names)
    return base,c,extra,reduction


def optimize_recovery(base,c,extra,red,folder,progress):
    idx=np.asarray(red['representative_indices']); w=np.asarray(red['weights'])
    post=base['post'][idx]; repair=base['repair'][idx]
    baseline=expected_order(base)
    def score(order):
        return float(w @ recovery_samples(base,post,repair,order,c)['resilience_area'])
    if c['algorithm'] == 'ga':
        best,solver=genetic_search(c,[np.asarray(baseline),np.asarray(baseline[::-1])],
            lambda rng:rng.permutation(base['h']),
            lambda a,b,rng:permutation_offspring(a,b,rng,c),
            lambda order:(score(order),order.tolist()),progress)
    elif c['algorithm'] in ('sa','ts'):
        from .medical_search import simulated_annealing,tabu_search,permutation_neighbor,permutation_neighbors
        if c['algorithm']=='sa':
            best,solver=simulated_annealing(tuple(baseline),score,permutation_neighbor,c,progress)
        else:
            best,solver=tabu_search(tuple(baseline),score,permutation_neighbors,c,progress)
    else:
        from .medical_recovery_milp import solve_priority
        progress('正在构建并求解共同医院优先次序的 Gurobi 模型')
        gain=np.maximum(base['pre']-post,0)*base['coef']
        best,solver=solve_priority(repair,gain,w,c['teams'],c['control_days'],baseline,folder,c)
        if abs(score(best)-solver['objective'])>1e-5:
            raise ValueError('恢复模型目标与原排程规则重评不一致，请检查求解精度')
    best_score=score(best)
    if sorted(best)!=list(range(base['h'])):
        raise ValueError('医院修复次序含重复或遗漏')
    representative=int(idx[np.argmax(w)])
    return dict(baseline=recovery_summary(base,base['post'],base['repair'],baseline,c,representative=representative),
        optimized=recovery_summary(base,base['post'],base['repair'],best,c,representative=representative),
        reduced_baseline=score(baseline),reduced_objective=best_score,
        plan=[dict(hospital=base['ids'][i],priority=k+1) for k,i in enumerate(best)],
        representative_index=representative,solver=solver,
        objective='最大化概率加权恢复期韧性',baseline_label='原样本期望重要度形成的统一次序',
        notes=['所有代表场景共享同一医院优先次序；各场景按实际工期分配最早空闲队伍。',
               'Gurobi、GA、SA、TS 使用相同的共同优先次序和最早空闲队伍规则；启发式算法不宣称全局最优。',
               '保留当前仅结构修复工期与0+瞬时恢复假设。'])


def choose_retrofit_gurobi(base,c,extra,red,folder,progress):
    groups=extra['groups']; idx=np.asarray(red['representative_indices']); w=np.asarray(red['weights'])
    model=LinearModel(); decisions=[]; costs=[]
    one=model.var('one',upper=1);model.constrain([(1,one)],'=',1)
    model.objective.append((sum(base['coef'][i]*float(w@g[0]['post'][idx]) for i,g in enumerate(groups)),one))
    labels={(0,0):'不加固',(1,0):'结构加固',(0,1):'非结构加固',(1,1):'综合加固'}
    for i,group in enumerate(groups):
        by_label={a['label']:a for a in group}
        xs=model.var('structural',binary=True)
        xn=model.var('nonstructural',binary=True)
        both=model.var('combined',binary=True)
        # both = xs*xn. This auxiliary preserves the computed interaction:
        # combined response is never approximated by adding individual gains.
        model.constrain([(1,both),(-1,xs)],'<=',0)
        model.constrain([(1,both),(-1,xn)],'<=',0)
        model.constrain([(1,xs),(1,xn),(-1,both)],'<=',1)
        if '结构加固' not in by_label:model.constrain([(1,xs),(-1,both)],'<=',0)
        if '非结构加固' not in by_label:model.constrain([(1,xn),(-1,both)],'<=',0)
        if '综合加固' not in by_label:model.constrain([(1,both)],'=',0)
        actions=[by_label.get(labels[k],by_label['不加固']) for k in ((0,0),(1,0),(0,1),(1,1))]
        q00,qs,qn,qsn=[base['coef'][i]*float(w@a['post'][idx]) for a in actions]
        model.objective.extend([(qs-q00,xs),(qn-q00,xn),(qsn-qs-qn+q00,both)])
        _,cs,cn,csn=[a['cost'] for a in actions]
        # Generated alternatives have csn=cs+cn, so the last term is zero:
        # budget is sum(Cs*xs + Cn*xn). Retain legacy internal fixtures too.
        costs.extend([(cs,xs),(cn,xn),(csn-cs-cn,both)])
        decisions.append((xs,xn,both,by_label))
    model.constrain(costs,'<=',c['budget'])
    values,solver=model.solve(folder,c['solve_seconds'],mip_gap=c['mip_gap'],
        start={v:0 for xs,xn,both,_ in decisions for v in (xs,xn,both)})
    chosen=[];selected=[]
    for xs,xn,both,by_label in decisions:
        raw=[values.get(v,0) for v in (xs,xn,both)]
        bits=[int(round(v)) for v in raw]
        if any(b not in (0,1) or abs(v-b)>1e-5 for v,b in zip(raw,bits)) or bits[2]!=bits[0]*bits[1]:
            raise ValueError('求解器返回的加固选择不是有效的0/1组合')
        label=labels[tuple(bits[:2])]
        if label not in by_label:raise ValueError('求解器选择了未计算的加固组合')
        chosen.append(by_label[label]);selected.append(bits[:2])
    return chosen,selected,solver


def optimize_retrofit(base,c,extra,red,folder,progress):
    idx=np.asarray(red['representative_indices']);w=np.asarray(red['weights'])
    if c['algorithm'] in ('ga','ts'):
        from .medical_decision_ga import retrofit_ga, BITS
        from .medical_search import retrofit_tabu
        groups=extra['groups']
        optimizer=retrofit_ga if c['algorithm']=='ga' else retrofit_tabu
        choices,solver=optimizer(groups,base['coef'],idx,w,c,progress)
        chosen=[groups[i][a] for i,a in enumerate(choices)]
        selected=[BITS[a['label']] for a in chosen]
    else:
        chosen,selected,solver=choose_retrofit_gurobi(base,c,extra,red,folder,progress)
    cost=sum(a['cost'] for a in chosen)
    if cost>c['budget']+1e-6: raise ValueError('求解器返回的方案超过预算')
    post=np.stack([a['post'] for a in chosen],axis=1); repair=np.stack([a['repair'] for a in chosen],axis=1)
    baseline=expected_order(base)
    selected_order=expected_order(base,post,repair)
    return dict(baseline=recovery_summary(base,base['post'],base['repair'],baseline,c),
        optimized=recovery_summary(base,post,repair,selected_order,c),
        reduced_objective=float(w@(post[idx]@base['coef'])),cost=cost,
        plan=[dict(hospital=base['ids'][i],measure=a['label'],structural_selected=selected[i][0],nonstructural_selected=selected[i][1],cost=a['cost'],edp_factor=a.get('edp_factor',1.),median_factors=a.get('median_factors',[1.]*46)) for i,a in enumerate(chosen)],
        solver=solver,objective='在新增加固预算内最大化期望震后初始功能',baseline_label='不加固',
        notes=['每家医院的结构加固和非结构加固分别由两个0/1决策变量选择；00不加固，10结构，01非结构，11综合。',
               '加固措施为情景无关决策；由费用、EDP折减系数和构件中位值系数自动计算同一组蒙特卡洛样本下各措施响应。',
               '综合加固费用等于结构费用与非结构费用之和；所有EDP统一折减是本平台的简化假设，系数需有工程依据。',
               '构件中位值放大不改变离散性参数及外部基础设施；工期仍仅由结构损伤状态决定。',
               '恢复指标是选定加固方案的重评结果，不是本模型优化目标。',
               '费用为新增加固费用（万元），不能将参考代码的建筑总造价直接当作加固费用。'])


def emergency_evaluate(extra,added,indices=None,weights=None):
    idx=np.arange(len(extra['demand'])) if indices is None else np.asarray(indices)
    demand=extra['demand'][idx]; existing=extra['capacity'][idx]
    capacities=np.concatenate((existing,np.repeat(added[None,:,:],len(idx),axis=0)),axis=1)
    catch=extra['catchment'][idx]
    r=np.minimum(1,np.divide(capacities,catch,out=np.zeros_like(capacities),where=catch>0))
    a=np.minimum(1,np.einsum('djk,njk->ndk',extra['g'],r))
    totals=demand.sum(axis=1)
    severity=np.array([.2,.3,.5])[None,:]*(totals>0)
    sw=severity.sum(axis=1,keepdims=True)
    severity=np.divide(severity,sw,out=np.zeros_like(severity),where=sw>0)
    per=np.divide((demand*a).sum(axis=1),totals,out=np.zeros_like(totals,dtype=float),where=totals>0)
    q=(per*severity).sum(axis=1)
    w=np.ones(len(idx))/len(idx) if weights is None else np.asarray(weights)
    return dict(accessibility=float(w@q),severity_accessibility=(w@per).tolist(),
        demand=float(w@totals.sum(axis=1)),accessibility_gap=float(w@(demand*(1-a)).sum(axis=(1,2))),
        node_accessibility=np.einsum('n,ndk->dk',w,a).tolist())


def choose_emergency_gurobi(base,c,extra,red,folder,progress):
    idx=np.asarray(red['representative_indices']); w=np.asarray(red['weights']); m=len(extra['candidates']); h=base['h']
    model=LinearModel(); selected=[]; allocations=[]; capacities=[]
    # Rows: beds, doctors, nurses, examination, surgery, support. All capacities
    # are patients over the same explicitly configured emergency horizon.
    rates=resource_rates(c['hours'])
    budgets=c['resources']; minima=MINIMA
    for j,site in enumerate(extra['candidates']):
        y=model.var('open',binary=True);selected.append(y); block=[]
        for r in range(6):
            row=[]
            for k in range(3):
                v=model.var('resource',upper=budgets[r] if rates[r,k]>0 else 0,integer=True);row.append(v)
            model.constrain([(1,v) for v in row]+[(-budgets[r],y)],'<=',0)
            model.constrain([(1,v) for v in row]+[(-minima[r],y)],'>=',0)
            block.append(row)
        model.constrain([(20,v) for v in block[0]]+[(1000-site['area'],y)],'<=',0)
        model.constrain([(1,v) for row in block[1:3] for v in row]+[(-35,y)],'>=',0)
        model.constrain([(1,v) for row in block[3:] for v in row]+[(-5,y)],'>=',0)
        cap=[]
        for k in range(3):
            cv=model.var('capacity');cap.append(cv)
            for r in range(6):
                if rates[r,k]>0:model.constrain([(1,cv),(-rates[r,k],block[r][k])],'<=',0)
        allocations.append(block);capacities.append(cap)
    model.constrain([(1,y) for y in selected],'<=',c['max_sites'])
    for r in range(6): model.constrain([(1,v) for block in allocations for v in block[r]],'<=',budgets[r])
    for pos,s in enumerate(idx):
        demand=extra['demand'][s]; totals=demand.sum(axis=0); severity=np.array([.2,.3,.5])*(totals>0)
        if severity.sum()==0:continue
        severity/=severity.sum(); rvar={}
        for k in range(3):
            for j in range(m):
                b=extra['catchment'][s,h+j,k]
                if b>0:
                    v=model.var('supply_ratio',upper=1);rvar[j,k]=v
                    model.constrain([(b,v),(-1,capacities[j][k])],'<=',0)
            existing=np.minimum(1,np.divide(extra['capacity'][s,:,k],extra['catchment'][s,:h,k],
                out=np.zeros(h),where=extra['catchment'][s,:h,k]>0))
            for i in range(len(demand)):
                if demand[i,k]<=0:continue
                av=model.var('access',upper=1)
                rhs=float(extra['g'][i,:h,k]@existing)
                terms=[(1,av)]+[(-extra['g'][i,h+j,k],rvar[j,k]) for j in range(m) if (j,k) in rvar and extra['g'][i,h+j,k]>0]
                model.constrain(terms,'<=',rhs)
                model.objective.append((w[pos]*severity[k]*demand[i,k]/totals[k],av))
    progress('正在求解临时医疗点选址与分伤情资源配置（随机优化）')
    values,solver=model.solve(folder,c['solve_seconds'],mip_gap=c['mip_gap'],
        start={v:0 for v in selected+ [v for block in allocations for row in block for v in row]})
    allocation=np.array([[[values.get(v,0) for v in row] for row in block] for block in allocations])
    raw=np.array([values.get(v,0) for v in selected])
    if np.max(np.abs(raw-np.round(raw)),initial=0)>1e-5 or ((raw < -1e-5)|(raw > 1+1e-5)).any():
        raise ValueError('Gurobi 返回的临时点选择无效')
    return allocation,raw>.5,solver


def optimize_emergency(base,c,extra,red,folder,progress):
    idx=np.asarray(red['representative_indices']);w=np.asarray(red['weights'])
    if c['algorithm']=='ga':
        from .medical_decision_ga import emergency_ga
        (allocation,opened),solver=emergency_ga(extra,c,
            lambda added:emergency_evaluate(extra,added,idx,w)['accessibility'],progress)
    elif c['algorithm']=='alns':
        from .medical_emergency_alns import emergency_alns
        (allocation,opened),solver=emergency_alns(extra,c,
            lambda added:emergency_evaluate(extra,added,idx,w)['accessibility'],progress)
    else:
        allocation,opened,solver=choose_emergency_gurobi(base,c,extra,red,folder,progress)
    allocation=validate_allocation(allocation,opened,extra['candidates'],c)
    added=treatment_capacity(allocation,c['hours']);plan=[]
    for j,site in enumerate(extra['candidates']):
        resources=allocation[j]
        if opened[j]:
            plan.append(dict(id=str(site['id']),lon=site['lon'],lat=site['lat'],area=site['area'],
                resources=resources.sum(axis=1).tolist(),by_severity=resources.tolist(),capacity=added[j].tolist()))
    return dict(baseline=emergency_evaluate(extra,np.zeros_like(added)),optimized=emergency_evaluate(extra,added),
        excluded_isolated_sites=extra.get('excluded_isolated_sites',[]),
        reduced_objective=emergency_evaluate(extra,added,idx,w)['accessibility'],
        plan=plan,solver=solver,demand_audit=extra.get('demand_audit'),routing=extra.get('routing'),
        objective='最大化概率加权伤员导向医疗可达性',baseline_label='仅现有医院',
        notes=['临时点选址及医疗资源分配为所有场景共享的事前决策。',
               '按参考 SO 的资源瓶颈和分伤情服务半径（30/15/10分钟）计算可达性。',
               '平台适配采用资源数量上限及场地约束，不含原模型的空间分区、配比下限和公平差异惩罚。',
               '可达性及加权需求缺口不是实际救治率、存活率或患者转运清单；本模型不计算这些指标。',
               '最终指标在全部原始场景上重评；土地面积必须由工程数据提供。',
               extra['source'],
               ('路网：'+extra['routing']['case_name']+'；'+extra['routing']['traffic_state']+'；'+extra['routing']['access_assumption']) if extra.get('routing') else '历史输入：转运时间来自原上传矩阵。',
               ('需求样本：独立抽样后与同序号医院能力配对，原始需求种子 '+str(extra['demand_audit']['seed'])+'；输入均值/标准差为截断前正态参数。') if extra.get('demand_audit') else '历史输入：伤员人数基数/逐场景人数。'])


def solve(stage, config, result, data, folder, progress=lambda message:None, reduction_only=False):
    import time
    started=time.monotonic()
    selected=config.get('algorithm','gurobi' if solver_path() else 'ga')
    if not reduction_only and selected=='gurobi' and not solver_path():
        raise ValueError('本机未找到 Gurobi，请选择 GA 遗传算法后重新提交')
    progress('正在构建原始场景特征并缩减场景')
    base,c,extra,reduction=prepare(stage,config,result,data,reduction_only)
    if reduction_only:
        reduced=dict(stage=stage,config=c,reduction=reduction)
        if stage=='emergency':reduced.update(routing=extra.get('routing'),metadata=base['meta'])
        return clean(reduced)
    progress(f"场景已由 {base['n']} 缩减为 {c['reduced_count']}，正在进行随机优化")
    optimization=dict(retrofit=optimize_retrofit,emergency=optimize_emergency,recovery=optimize_recovery)[stage](base,c,extra,reduction,folder,progress)
    optimization['notes'].append('本阶段各算法在相同的代表场景、概率、目标和约束下搜索；求解时间上限不含前置响应计算和最终重评。')
    optimization['solver']['pipeline_seconds']=time.monotonic()-started
    key={'retrofit':'loss','emergency':'accessibility','recovery':'resilience_area'}[stage]
    sign=-1 if stage=='retrofit' else 1
    change=sign*(optimization['optimized'][key]-optimization['baseline'][key])
    validation=dict(sample_count=base['n'],objective_change=change,
        status='decreased' if change < -1e-10 else 'improved' if change > 1e-10 else 'unchanged')
    if validation['status']=='decreased':
        optimization['notes'].append('原始样本重评的目标未优于基准。当前方案只对缩减场景优化，建议增大K并重新计算比较，不能据此认定获得提升。')
    return clean(dict(schema_version=3,model_version='medical-enhancement-so-v5-multi-search',system='medical',stage=stage,
        stage_label=LABELS[stage],config=c,reduction=reduction,metadata=base['meta'],
        evaluation_basis='全部原始蒙特卡洛样本重新评价',full_sample_validation=validation,**optimization))
