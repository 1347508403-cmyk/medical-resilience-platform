"""Recovery-only adapter for the approved 14-软件设计 medical model.

Original equations live in medical_original; this module handles validated input,
local RNG, uncertainty propagation, and platform serialization.
"""
from __future__ import annotations
import csv
import hashlib
import html
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
import multiprocessing as mp
from pathlib import Path
import numpy as np
import pandas as pd
from . import medical_original as original
from .medical_joint_edp import compile_fragility, batch_failure
from .medical_recovery import repair_durations, importance_order, repair_schedule
from .medical_common import clean, write_json, stats, validate_criteria, mean_grade

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / 'backend' / 'medical-original-data'
FILES = ('1 医疗系统基础信息.xlsx', '2 震后医院修复时间.xlsx', '3 其他输入数据.xlsx', '构件地震易损性数据.xlsx')
MODEL_VERSION = 'medical-faulttree-recovery-v7-joint-edp'
MAX_MCS_WORKERS = 8
SOURCE_SHA = '0425c73d7faad216b6452e1bf60c9331c81269fcbf5611ad027bc10eaacc8b38'
DEFAULT_CRITERIA = dict(count=3, lossTarget=.3, recoveryTarget=100, targetGrade=2,
                        rl=[.8, 1.1], rt=[.9, 1.2], matrix=[[1,2,3],[2,2,3],[3,3,3]])
GROUPS = np.array([3,1,3,3,2,2,1,1,2,1,2,2,2,2,1,1,1,1,2] + [1]*11 + [2] + [1]*5 + [2,2] + [1]*8)
WARNINGS = [
    '当前口径：轻伤救治能力直接取资源瓶颈，不做额外折减；震前、震后统一。中伤、重伤公式及伤情权重沿用原模型。',
    '仅评价恢复期：故障树→科室/人员→医院能力→25分钟服务范围内两步移动搜索可达性→修复→恢复期指标；不计算应急救治或患者分配。',
    '同一地震情景的多条地震动响应记录，不是0.1g–0.4g四个PGA情景。输入未注明情景PGA，不推定或外推PGA。',
    '结构损伤与科室故障树使用同一次模拟的EDP：先按全部记录的对数协方差扩充，再逐样本计算故障概率及科室状态。',
    '不确定性沿用对数EDP协方差扩样、科室逐个伯努利试验及DS关联人员损失；医院工期仅按结构损伤计算，非结构修复时间不计入，结构修复标准差仍为0。',
    '功能损失为1−震后第0天功能值；平台输出逐样本指标均值及逐时刻平均恢复曲线，平均恢复时间不等于平均曲线达到100%的时刻。',
    'TRT为系统功能首次恢复到震前水平的事件时刻（数值容差1e-10）；全部结构修复完成时间单独统计。结构完好的医院取0天且不占用队伍，结构受损医院按原四舍五入规则取整、最少1天，不另加检查时间。',
    '本版假设非结构功能损失不造成额外恢复延迟：结构完好的医院在0+时刻恢复震前功能；结构受损医院在结构修复完成时恢复震前功能。非结构损伤仍计入震后即时功能损失。',
    '恢复曲线保留震后即时0点和零工期恢复后的0+点，两点横坐标均为0；零时刻的竖向跳升不产生时间面积。',
    '修复队按实际累计工期分配；功能曲线包含第0天及控制期终点，面积按事件阶梯曲线在完整控制期内精确积分。72小时能力仍用于原恢复期功能计算。',
    '默认目标0.3/100天和三级规则来自原算例分级工作簿，可编辑；不是对所有工程通用的规范限值。区间按原代码左闭右开。',
    '原易损性表冷水管/污水管的所选参数为空，原函数得到NaN；两构件未接入当前科室故障树，保留为空，不补造参数。',
]

def load_data(data_dir):
    p = Path(data_dir) / '模型文件'
    book = pd.read_excel(p / FILES[0], sheet_name=None, header=None)
    def table(name, skip=1):
        return book[name].iloc[skip:].reset_index(drop=True)
    h = table('区域医疗医院基本信息')
    ids = h.iloc[:,0].astype(str).tolist()
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('医院编号为空或重复')
    n = len(ids)
    def align_hospital_rows(df, name):
        """Align auxiliary hospital tables to the base-information order.

        Some project workbooks retain rows for hospitals that are not present in
        the selected base-information workbook. Those extra rows cannot affect
        this run; missing or duplicate rows remain hard validation errors.
        """
        values = [str(v).strip() for v in df.iloc[:,0].tolist()]
        if len(set(values)) != len(values):
            raise ValueError(name + '表医院编号为空或重复')
        positions = {value: i for i, value in enumerate(values)}
        missing = [hospital for hospital in ids if hospital not in positions]
        if missing:
            raise ValueError(name + '表医院编号/顺序须与基本信息一致')
        return df.iloc[[positions[hospital] for hospital in ids]].reset_index(drop=True)
    departments = table('区域医疗医疗科室数量')
    staff = table('区域医疗医务人员数量')
    repair = pd.read_excel(p / FILES[1], sheet_name='医院修复时间', header=None).iloc[1:]
    infra = pd.read_excel(p / FILES[2], sheet_name='区域基础设施可用性', header=None).iloc[1:]
    departments = align_hospital_rows(departments, '科室')
    staff = align_hospital_rows(staff, '人员')
    repair = align_hospital_rows(repair, '修复')
    infra = align_hospital_rows(infra, '基础设施')
    def numbers(df, start, end=None, positive=False, integer=False):
        a = df.iloc[:,start:end].to_numpy(dtype=float)
        if not np.isfinite(a).all() or (a < 0).any() or (positive and (a <= 0).any()) or (integer and (a != np.floor(a)).any()):
            raise ValueError('数值存在空值、非有限值、负值或不符合正数/整数要求')
        return a
    coords = h.iloc[:,2:4].to_numpy(dtype=float)
    floors = numbers(h,4,5,positive=True,integer=True).flatten().astype(int)
    a1 = numbers(departments,1,5,integer=True)
    a2 = numbers(staff,1,5,integer=True)
    rt = numbers(repair,1,6)
    external = numbers(infra,1,2).flatten()
    if rt.shape != (n,5) or a1.shape != (n,4) or a2.shape != (n,4) or (external > 1).any():
        raise ValueError('科室/人员须各4列，修复须5个损伤等级，基础设施概率须在0–1')
    dedis = table('区域医疗医院科室分布')
    edp_table = table('区域医疗医院楼层工程需求参数',2)
    # Excel editors often leave formatted but empty rows at the end of a sheet;
    # they are layout, not hospital-floor records.
    dedis = dedis[dedis.iloc[:,0].notna()].reset_index(drop=True)
    edp_table = edp_table[edp_table.iloc[:,0].notna()].reset_index(drop=True)
    expected_ids = [h for h,f in zip(ids,floors) for _ in range(f)]
    expected_floors = [j+1 for f in floors for j in range(f)]
    if dedis.iloc[:,0].astype(str).tolist() != expected_ids or edp_table.iloc[:,0].astype(str).tolist() != expected_ids:
        raise ValueError(f'科室分布和EDP须按医院顺序逐层排列（基本信息要求{len(expected_ids)}层，科室分布{len(dedis)}行，EDP{len(edp_table)}行）')
    if dedis.iloc[:,2].tolist() != expected_floors or edp_table.iloc[:,1].tolist() != expected_floors:
        raise ValueError('科室分布/EDP楼层编号须完整且从1递增')
    counts = numbers(dedis,3,7,integer=True)
    edps = numbers(edp_table,2,positive=True)
    if edps.shape[1] < 8 or edps.shape[1] % 4:
        raise ValueError('EDP至少需要2条同情景记录，每条为PFA/PFV/PFD/IDR四列')
    offsets = np.r_[0,np.cumsum(floors)]
    for i in range(n):
        if not np.array_equal(counts[offsets[i]:offsets[i+1]].sum(axis=0),a1[i]):
            raise ValueError(f'{ids[i]}逐层科室合计与医院科室总数不一致')
    nodes = table('人口数据')
    node_ids = nodes.iloc[:,0].astype(str).tolist()
    pop = numbers(nodes,3,4,positive=True)
    node_xy = nodes.iloc[:,1:3].to_numpy(dtype=float)
    all_xy = np.vstack((coords,node_xy))
    if len(set(node_ids)) != len(node_ids) or not np.isfinite(all_xy).all() or (np.abs(all_xy[:,0])>180).any() or (np.abs(all_xy[:,1])>85).any():
        raise ValueError('需求点编号重复或经纬度超出有效范围')
    travel = table('区域医院通行距离（时间）')
    if travel.shape[0] != len(nodes)*n or travel.iloc[:,0].astype(str).tolist() != [k for k in node_ids for _ in ids] or travel.iloc[:,1].astype(str).tolist() != ids*len(nodes):
        raise ValueError('通行时间须按人口点顺序×医院顺序完整排列')
    tt = numbers(travel,2,3).reshape(len(nodes),n)
    fragility = pd.read_excel(p / FILES[3],sheet_name='Sheet4',header=None)
    if fragility.shape[0] < 48 or fragility.shape[1] < 10:
        raise ValueError('易损性Sheet4须包含2行表头及46类构件')
    for i,num in enumerate(GROUPS):
        if fragility.iloc[i+2,2] not in ('PFA','PFV','PFD','IDR'):
            raise ValueError('易损性需求类型必须为PFA/PFV/PFD/IDR')
        for j in range(1,int(num)+1):
            vals = [original.parse_value_from_raw(fragility.iloc[i+2,k-j]) for k in (10,7)]
            # Original Sheet4 has '-' in selected columns for unused cold-water
            # and sewage components (indices 7/9). Keep their NaN, never impute.
            if i in (7,9) and all(math.isnan(x) for x in vals):
                continue
            if any(not math.isfinite(x) or x<=0 for x in vals):
                raise ValueError(f'构件{i+1}的theta/beta须为有效正数')
    return dict(path=p,ids=ids,coords=coords,floors=floors,a1=a1,a2=a2,repair=rt,external=external,
                counts=counts,edps=edps,offsets=offsets,node_ids=node_ids,node_xy=node_xy,pop=pop,tt=tt,fragility=fragility)

def describe_dataset(data_dir):
    d=load_data(data_dir)
    return clean(dict(model_version=MODEL_VERSION,hospital_count=len(d['ids']),node_count=len(d['node_ids']),
        hospitals=[dict(id=h,name=h,lon=d['coords'][i,0],lat=d['coords'][i,1],floors=d['floors'][i]) for i,h in enumerate(d['ids'])],
        nodes=[dict(id=h,lon=d['node_xy'][i,0],lat=d['node_xy'][i,1],population=d['pop'][i,0]) for i,h in enumerate(d['node_ids'])],
        travel_times=d['tt'][:,:,None],scenario_labels=[f"原始情景（{d['edps'].shape[1]//4}条地震动）"],
        pga_reference_g=[],coordinate_system='WGS84 / EPSG:4326',requires_legacy_mapping=False,
        parameter_mapping=[dict(hospital=h,repair_source=h,infra_source=h,staff_source=h) for h in d['ids']],
        warnings=WARNINGS,source_sha256=SOURCE_SHA,files=[dict(name=f,sha256=hashlib.sha256((d['path']/f).read_bytes()).hexdigest(),bytes=(d['path']/f).stat().st_size) for f in FILES]))

def parse_config(payload,data_dir=None,output_dir=None):
    if payload.get('hospital_function_method', 'simplified') != 'simplified':
        raise ValueError('该功能评估方法已移除，当前仅支持原简化方法')
    def integer(key,default,lo,hi):
        v=payload.get(key,default)
        if type(v) is not int or not lo<=v<=hi:
            raise ValueError(f'{key}须为{lo}–{hi}整数')
        return v
    if payload.get('method_confirmed') is not True:
        raise ValueError('请确认恢复期计算口径')
    if payload.get('mode','uncertain') != 'uncertain':
        raise ValueError('医疗系统仅支持不确定性分析（uncertain），请更新参数后重新计算')
    if payload.get('idr_unit','ratio') != 'ratio' or payload.get('strategy','importance') != 'importance':
        raise ValueError('本模型沿用原无量纲IDR及重要度优先修复策略')
    samples=integer('samples',1000,1,2000)
    requested=integer('workers',0,0,32)
    cpu_count=os.cpu_count() or 1
    automatic=max(1,min(MAX_MCS_WORKERS,cpu_count-1 if cpu_count>1 else 1))
    return dict(mode='uncertain',teams=integer('teams',3,1,50),control_days=integer('control_days',500,2,1000),
                samples=samples,seed=integer('seed',0,0,2147483647),
                workers=min(samples,automatic if requested==0 else requested),parallel_backend='process')

_RECOVERY_CONTEXT = None

def _init_recovery_worker(pop,weighted_pre,tt,hos_r,teams,control_days,h):
    global _RECOVERY_CONTEXT
    _RECOVERY_CONTEXT=(pop,weighted_pre,tt,hos_r,teams,control_days,h)

def _evaluate_recovery_sample(task):
    index,order,repair,weighted_post=task
    pop,weighted_pre,tt,hos_r,teams,control_days,h=_RECOVERY_CONTEXT
    area,curve,trt,details=original.RECOVERY(order,teams,repair,pop,weighted_post[:,None],weighted_pre,tt,hos_r,control_days,h,return_details=True,restore_zero_duration=True)
    return index,area,curve,trt,details['all_repairs_days'],details['initial_function']

def _evaluate_recovery_samples(d,c,order,repair,weighted_post,weighted_pre,hos_r):
    n=c['samples'];h=len(d['ids'])
    args=(d['pop'],weighted_pre,d['tt'],hos_r,c['teams'],c['control_days'],h)
    tasks=((sample,order[:,sample],repair[:,sample],weighted_post[:,sample]) for sample in range(n))
    workers=c['workers']
    if workers<=1:
        _init_recovery_worker(*args)
        return [_evaluate_recovery_sample(task) for task in tasks]
    context=mp.get_context('spawn')
    with ProcessPoolExecutor(max_workers=workers,mp_context=context,
                             initializer=_init_recovery_worker,initargs=args) as executor:
        return list(executor.map(_evaluate_recovery_sample,tasks,chunksize=max(1,n//(workers*4))))

def extend_edp(edp,n,rng):
    logs=np.log(edp)
    mean=logs.mean(axis=0)
    cov=np.cov(logs,rowvar=False)
    rank=np.linalg.matrix_rank(cov,tol=1e-10)
    if rank==0:  # Explicit zero-covariance limit; original rank-zero slice cannot multiply.
        return np.tile(np.exp(mean),(n,1))
    eigen,vectors=np.linalg.eigh(cov)
    return np.exp(vectors[:,-rank:] @ np.diag(np.sqrt(np.maximum(eigen[-rank:],0))) @ rng.randn(rank,n) + mean[:,None]).T

def calculate_response(d,c,edp_factors=None,median_factors=None):
    if c.get('hospital_function_method', 'simplified') != 'simplified':
        raise ValueError('该功能评估方法已移除，当前仅支持原简化方法')
    if c['mode'] != 'uncertain':
        raise ValueError('医疗系统仅支持不确定性分析（uncertain）')
    rng=np.random.RandomState(c['seed'])
    n=c['samples']; h=len(d['ids']); offsets=d['offsets']
    midr=np.zeros((h,n))
    alpha=np.ones(h) if edp_factors is None else np.asarray(edp_factors,dtype=float)
    gamma=np.ones((h,46)) if median_factors is None else np.asarray(median_factors,dtype=float)
    if alpha.shape!=(h,) or not np.isfinite(alpha).all() or (alpha<=0).any() or (alpha>1).any():
        raise ValueError('EDP折减系数须在(0,1]，每所医院一个')
    if gamma.shape!=(h,46) or not np.isfinite(gamma).all() or (gamma<1).any():
        raise ValueError('构件中位值放大系数须不小于1，每所医院46类构件')
    all_responses=np.zeros((int(sum(d['floors'])),n,4))
    parameters=compile_fragility(d['fragility'],GROUPS)
    for i,f in enumerate(d['floors']):
        block=d['edps'][offsets[i]:offsets[i+1]]
        records=np.hstack([block[:,j::4].T for j in range(4)])
        responses=extend_edp(records,n,rng)*alpha[i]
        midr[i]=responses[:,3*f:4*f].max(axis=1)
        all_responses[offsets[i]:offsets[i+1]]=responses.reshape(n,4,f).transpose(2,0,1)
    ds=1+sum(midr>=v for v in (1/550,1/250,1/120,1/50))
    departments=np.zeros((h,4,n)); traces=[]
    for i in range(h):
        for row in range(offsets[i],offsets[i+1]):
            trace={}
            failure=batch_failure(parameters,all_responses[row],d['external'][i],gamma[i])
            # Detailed component trace is explicitly the first sampled EDP,
            # while failure_probability below is the mean of all N evaluations.
            detail=d['fragility'].copy()
            for component,count in enumerate(GROUPS):
                for j in range(1,int(count)+1):
                    detail.iloc[component+2,7-j]=parameters[component][1][j-1]*gamma[i,component]
            original.DepartmentAvailability(detail,GROUPS,*all_responses[row,0],d['external'][i],trace=trace)
            if not np.isfinite(failure).all() or (failure<0).any() or (failure>1).any():
                raise ValueError('故障树产生无效概率')
            counts=d['counts'][row].astype(int)
            post=np.zeros((4,n))
            # Same sample-kind-unit draw order as the original scalar loops.
            uniforms=rng.rand(n,int(counts.sum()))
            starts=np.r_[0,np.cumsum(counts)]
            for kind in range(4):
                post[kind]=np.sum(uniforms[:,starts[kind]:starts[kind+1]] < 1-failure[:,kind,None],axis=1)
            departments[i]+=post
            traces.append(dict(hospital=d['ids'][i],floor=int(row-offsets[i]+1),edp=all_responses[row,0],edp_mean=all_responses[row].mean(axis=0),detail_sample_index=0,
                probability_basis='逐样本故障树概率的均值；构件详情对应第1个扩充样本',
                failure_probability=failure.mean(axis=0),pre_counts=counts,expected_counts=counts*(1-failure.mean(axis=0)),post_mean=post.mean(axis=1),**trace))
    casualty=np.array([[0,0],[.0005,.00005],[.001,.0001],[.005,.0005],[.01,.005]])
    working=np.zeros((h,n))
    for sample in range(n):
        for i in range(h):
            a,b=casualty[ds[i,sample]-1]
            working[i,sample]=1-rng.normal(a,0)-rng.normal(b,0)
    staff=np.floor(d['a2'][:,:,None]*np.clip(working,0,1)[:,None,:])
    pre=np.c_[d['a2'],d['a1'][:,0]+d['a1'][:,1],d['a1'][:,2:4]]
    post=np.concatenate((staff,departments[:,0:1]+departments[:,1:2],departments[:,2:4]),axis=1)
    severity=np.array([.2,.3,.5])
    pre72=original.Hospitaltreatmentcapability(pre,72,h)
    weighted_pre=(pre72@severity)[:,None]
    hos_r=np.full((h,1),25.)
    acc_pre,_=original.Accessibility_2SFCA(d['pop'],weighted_pre,d['tt'],hos_r)
    if acc_pre<=0 or not math.isfinite(acc_pre):
        raise ValueError('震前系统可达性为0，无法归一化评价')
    weighted_post=np.zeros((h,n))
    for sample in range(n):
        capacity=original.Hospitaltreatmentcapability(post[:,:,sample],72,h)
        capacity[ds[:,sample]>=4]=0
        weighted_post[:,sample]=capacity@severity
    rt1=np.zeros((h,n)); rt2=np.zeros((h,n))
    for sample in range(n):
        for i in range(h):
            center=0.0 if ds[i,sample]==1 else d['repair'][i,ds[i,sample]-1]
            rt1[i,sample]=abs(rng.normal(center,0))
    # Nonstructural damage still affects initial capacity, but contributes no
    # repair duration under the user-selected structural-only model.
    needs_repair=ds>1
    repair=repair_durations(rt1,rt2,needs_repair)
    return dict(midr=midr,ds=ds,departments=departments,staff=staff,pre_resources=pre,post_resources=post,
        weighted_pre=weighted_pre,weighted_post=weighted_post,structural_repair=rt1,nonstructural_repair=rt2,
        repair=repair,needs_repair=needs_repair,fault_tree=traces,
        sampled_edp_sha256=hashlib.sha256(all_responses.tobytes()).hexdigest())


def calculate(d,c):
    response=calculate_response(d,c)
    n=c['samples'];h=len(d['ids']);hos_r=np.full((h,1),25.)
    weighted_pre=response['weighted_pre'];weighted_post=response['weighted_post'];repair=response['repair']
    order=importance_order(weighted_pre,weighted_post,repair)
    curves=np.zeros((n,2,c['control_days']+1)); area=np.zeros(n); trt=np.zeros(n); all_repair_time=np.zeros(n)
    initial_function=np.zeros(n)
    for sample, sample_area, sample_curve, sample_trt, all_repairs, initial in _evaluate_recovery_samples(d,c,order,repair,weighted_post,weighted_pre,hos_r):
        area[sample],curves[sample],trt[sample]=sample_area,sample_curve,sample_trt
        all_repair_time[sample]=all_repairs
        initial_function[sample]=initial
    finite=np.flatnonzero(np.isfinite(trt))
    representative=int(finite[np.argmin(abs(trt[finite]-trt[finite].mean()))]) if len(finite) else 0
    return dict(**response,order=order,curves=curves,initial_function=initial_function,area=area,trt=trt,
        all_repair_time=all_repair_time,representative=representative)


def run_case(payload,data_dir,output_dir):
    c=parse_config(payload); d=load_data(data_dir); meta=describe_dataset(data_dir); a=calculate(d,c)
    idx=a['representative']; loss=1-a['initial_function']
    # Export both the immediate post-event point (0) and the post-instant-repair
    # point (0+). A vertical jump at zero has no duration and no area penalty.
    initial_points=np.stack((np.zeros(c['samples']),a['initial_function']),axis=1)[:,:,None]
    curves=np.concatenate((initial_points,a['curves']),axis=2)
    representative=dict(index=idx,loss=loss[idx],recovery_days=a['trt'][idx],all_repairs_days=a['all_repair_time'][idx],resilience_area=a['area'][idx])
    r=dict(loss=stats(loss),t100_days=stats(a['trt']),all_repairs_days=stats(a['all_repair_time']),resilience_area=stats(a['area']),days=curves[0,0],
        curve_mean=curves[:,1].mean(axis=0),curve_p05=np.quantile(curves[:,1],.05,axis=0),
        curve_p95=np.quantile(curves[:,1],.95,axis=0),curve_representative=curves[idx,1],representative=representative,
        samples=[dict(loss=loss[k],recovery_days=a['trt'][k],all_repairs_days=a['all_repair_time'][k],resilience_area=a['area'][k]) for k in range(c['samples'])],
        schedule_first_sample=repair_schedule(a['order'][:,0],c['teams'],a['repair'][:,0]))
    hospitals=[]
    for i,h in enumerate(d['ids']):
        hospitals.append(dict(id=h,name=h,state=int(a['ds'][i,idx]-1),state_label=['完好','轻微','中等','严重','完全破坏'][a['ds'][i,idx]-1],
            damage_state_counts=[int(np.sum(a['ds'][i]==k)) for k in range(1,6)],max_idr_ratio=a['midr'][i,idx],
            function_ratio=float(np.mean(a['weighted_post'][i]/a['weighted_pre'][i,0])) if a['weighted_pre'][i,0]>0 else None,
            repair_days=stats(a['repair'][i]),department_pre=d['a1'][i],department_post_mean=a['departments'][i].mean(axis=1)))
    output=clean(dict(schema_version=2,model_version=MODEL_VERSION,system='medical',scope='recovery_only',mode=c['mode'],
        sample_count=c['samples'],seed=c['seed'],config=c,metadata=meta,status='calculated',
        summary_basis='sample_mean',loss_basis='immediate_post_event',recovery_time_basis='first_full_function_event',
        repair_time_basis='structural_only',nonstructural_repair_included=False,zero_duration_recovery='instant_full_capacity_at_0plus',curve_time_origin='immediate_0_then_0plus',
        integration='exact_step_0_to_control_days',scenarios=[dict(label=meta['scenario_labels'][0],loss=stats(loss),strategies=dict(importance=r),hospitals=hospitals)],
        fault_tree=a['fault_tree'],audit={k:v for k,v in a.items() if k not in ('curves','fault_tree')},
        units=dict(repair_time='days',travel_time='minutes',idr='ratio'),source_sha256=SOURCE_SHA))
    output_dir=Path(output_dir); output_dir.mkdir(parents=True,exist_ok=True)
    write_json(output_dir/'result.json',output)
    with (output_dir/'samples.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f);writer.writerow(['模式','样本','震后初始功能损失','功能恢复时间TRT(天，空白表示未完全恢复)','全部结构修复完成时间(天)','完整控制期精确面积指标','代表样本'])
        for k,s in enumerate(r['samples']): writer.writerow([c['mode'],k+1,s['loss'],s['recovery_days'],s['all_repairs_days'],s['resilience_area'],k==idx])
    return output

def assess(result,criteria):
    if (result.get('hospital_function_method', 'simplified') != 'simplified'
            or result.get('config', {}).get('hospital_function_method', 'simplified') != 'simplified'):
        raise ValueError('该功能评估方法已移除，历史结果仅供下载，不能重新评价')
    if result.get('mode') != 'uncertain':
        raise ValueError('旧确定性结果不再支持评价，请重新运行不确定性分析')
    if result.get('model_version')!=MODEL_VERSION:
        raise ValueError('旧模型结果不能用于本恢复期故障树评价，请重新计算')
    validate_criteria(criteria)
    validation=dict(criteria=criteria,mode=result['mode'],sample_count=result['sample_count'],rows=[])
    for scenario in result['scenarios']:
        r=scenario['strategies']['importance']
        row=dict(scenario=scenario['label'],strategy='importance',counts=[0]*criteria['count'],unresolved=0)
        validation['rows'].append(row)
        def classify(sample):
            rl=sample['loss']/criteria['lossTarget']
            if sample.get('recovery_days') is None or not math.isfinite(sample['recovery_days']):
                return dict(rl=rl,rt=None,grade=None)
            rt=sample['recovery_days']/criteria['recoveryTarget']
            i=int(np.searchsorted(criteria['rl'],rl,side='right')); j=int(np.searchsorted(criteria['rt'],rt,side='right'))
            return dict(rl=rl,rt=rt,grade=criteria['matrix'][i][j])
        row['samples']=[classify(s) for s in r['samples']]
        for s in row['samples']:
            if s['grade'] is None: row['unresolved']+=1
            else: row['counts'][s['grade']-1]+=1
        row['probabilities']=[v/len(row['samples']) for v in row['counts']]
        row['meets_target_probability']=sum(row['probabilities'][:criteria['targetGrade']])
        row['representative']=classify(r['representative'])
        row['representative_index']=r['representative']['index']
        row['deterministic']=mean_grade(r['samples'],criteria)
    validation.update(assessment_version=2,model_version=MODEL_VERSION,scope='recovery_only',interval_convention='left_closed_right_open')
    return validation

def report_html(result,assessment):
    from .report_template import document, e, number, recovery_chart, table, mean_assessment_block
    from .medical_report_charts import service_map, histogram, gantt_chart, grading_chart
    r=result['scenarios'][0]['strategies']['importance']; row=assessment['rows'][0]
    meta=result['metadata']; config=result['config']; criteria=assessment['criteria']
    files=table(['输入文件','大小 KB','SHA256'],[(f['name'],number(f['bytes']/1024,1),f['sha256']) for f in meta['files']],'表 1 输入数据文件')
    metrics=table(['指标','样本均值','P05','P95','单位'],[
        ('震后初始功能损失',number(r['loss']['mean'],4),number(r['loss']['p05'],4),number(r['loss']['p95'],4),'比例'),
        ('功能恢复时间 TRT',number(r['t100_days']['mean'],2),number(r['t100_days']['p05'],2),number(r['t100_days']['p95'],2),'天'),
        ('全部结构修复完成时间',number(r['all_repairs_days']['mean'],2),number(r['all_repairs_days']['p05'],2),number(r['all_repairs_days']['p95'],2),'天'),
        ('控制期内恢复面积',number(r['resilience_area']['mean'],4),number(r['resilience_area']['p05'],4),number(r['resilience_area']['p95'],4),'比例')
    ],'表 2 医疗系统恢复期指标')
    hospitals=sorted(result['scenarios'][0]['hospitals'],key=lambda h: h['repair_days']['mean'] or 0,reverse=True)
    hospital_table=table(['医院','震后功能比','平均结构修复工期 天','代表性损伤状态'],[
        (h['name'],number(h['function_ratio'],3),number(h['repair_days']['mean'],1),h['state_label']) for h in hospitals
    ],'表 3 单体医院结果摘要')
    grades=table(['韧性等级','样本数','样本频率'],[(f'{i+1}级',count,f'{prob*100:.2f}%') for i,(count,prob) in enumerate(zip(row['counts'],row['probabilities']))],'表 4 逐样本韧性分级')
    mean_block=mean_assessment_block(row.get('deterministic') or mean_grade(r['samples'],criteria),criteria)
    lead=hospitals[0] if hospitals else None
    observation=(f"在本次计算中，{e(lead['name'])}的平均修复时间为 {number(lead['repair_days']['mean'],1)} 天，"
                 "可优先核查其修复资源需求与关键科室构件。" if lead else "本次结果未返回单体医院信息。")
    sections=[
        ('1 工程与基础数据',f"<p class='lead'>评价对象为 {meta['hospital_count']} 所医院及 {meta['node_count']} 个人口点组成的区域医疗系统。情景：{e(result['scenarios'][0]['label'])}。</p>{service_map(meta)}{files}"),
        ('2 计算情景与方法',f"<p>采用故障树估计医院科室可用性，结合医院修复和人口点服务关系计算恢复期功能。分析方法为不确定性抽样；样本数 {result['sample_count']}，随机种子 {result['seed']}，修复队伍 {config['teams']} 组，曲线控制期 {config['control_days']} 天。</p><p>本报告采用仅结构修复工期：非结构损伤仍影响震后初始功能，但不增加恢复延迟；结构完好医院在0+恢复功能，结构受损医院在结构修复完成时恢复功能。曲线的即时0点与0+点横坐标相同。本报告仅评价恢复期。震后初始功能损失、功能恢复时间、全部结构修复完成时间和面积指标均以逐样本结果统计。</p>"),
        ('3 医疗系统功能损失',f"<p>震后初始平均功能损失为 {number(r['loss']['mean']*100,2)}%。下图的医院颜色表示恢复时间最接近样本均值的代表样本（第 {r['representative']['index']+1} 个样本）中的损伤状态。</p>{service_map(meta,result['scenarios'][0]['hospitals'])}{histogram([s['loss'] for s in r['samples']],'震后初始功能损失','比例')}{metrics}{hospital_table}"),
        ('4 功能恢复推演',f"<p>功能恢复时间 TRT 的样本均值为 {number(r['t100_days']['mean'],2)} 天，全部结构修复完成时间均值为 {number(r['all_repairs_days']['mean'],2)} 天。图中各时刻功能值按样本求均值；平均 TRT 不等于平均曲线达到 100% 的时刻。</p>{histogram([s['recovery_days'] for s in r['samples']],'功能恢复时间','天')}{recovery_chart(r['days'],r['curve_mean'],r['curve_p05'],r['curve_p95'])}<p>下图依据代表样本的医院修复优先级、所需修复时间和 {config['teams']} 组队伍，按本次模型的队伍分配规则重现排程；代表样本功能恢复时间为 {number(r['representative']['recovery_days'],1)} 天，全部结构修复完成时间为 {number(r['representative']['all_repairs_days'],1)} 天。</p>{gantt_chart(result)}"),
        ('5 恢复期韧性评价',f"{mean_block}<h3>随机性韧性评估</h3><p>功能损失目标 {number(criteria['lossTarget'],3)}，恢复时间目标 {number(criteria['recoveryTarget'],1)} 天，目标为 {criteria['targetGrade']} 级以内。逐样本计算 RL 和 RT 后查分级矩阵，达标样本比例为 {number(row['meets_target_probability']*100,2)}%。</p>{grading_chart(criteria,row)}{grades}<p class='meta'>RL＝震后初始功能损失÷功能损失目标；RT＝功能恢复时间÷恢复时间目标。RL 分界：{e(criteria['rl'])}；RT 分界：{e(criteria['rt'])}。分界相等时进入后一档。</p>"),
        ('6 结果分析与建议',f"<p>{observation}建议结合表 3 核查医院结构修复安排；本版未计入非结构修复延迟，并在不同队伍数量下重新计算，比较恢复时间变化。上述建议基于本次模型输出，具体加固和资源配置仍需工程核查。</p>"),
        ('7 计算依据与限制',"<ul>"+''.join(f'<li>{e(w)}</li>' for w in WARNINGS if '应急' not in w)+"</ul>"),
        ('附录 输入与结果溯源',f"<p class='meta'>模型版本：{e(result['model_version'])}；原始基准文件校验值：{e(result['source_sha256'])}；输入文件哈希见表 1。原始结果 JSON 与逐样本 CSV 可在同一任务中下载。</p>")
    ]
    return document('医疗系统抗震韧性工程计算报告','区域医疗系统 · 恢复期不确定性评价',sections)
