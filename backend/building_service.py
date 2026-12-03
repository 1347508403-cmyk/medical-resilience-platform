"""Building-stock adapter for the supplied feature-based damage/recovery model.

The supplied model predicts damage from building and ground-motion features.
It is not a structural time-history solver and does not generate floor EDP.
"""
from __future__ import annotations

import ast
import hashlib
import html
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'1-代码相关'/'8-建筑群系统'/'code'
DEFAULT_DATA=SOURCE.parent/'数据'/'算例1'
MODEL_VERSION='building-stock-recovery-v1'
BUILDING_FILES=('1 建筑群基础信息.xlsx','2 建筑修复时间.xlsx','3 其他输入数据.xlsx')
SCENE_FILE='输出文件-地震动-含PGA_PGV.xlsx'
PARAMETER_FILES=('建筑修复费用.xlsx','建筑人员伤亡.xlsx','韧性指标目标值及韧性等级划分.xlsx')
FILES=BUILDING_FILES+(SCENE_FILE,)+PARAMETER_FILES
CONDA=Path('D:/ProgramData/anaconda3/python.exe')
VENDOR=ROOT/'backend'/'_vendor_buildings'
STATES=['基本完好','轻微破坏','中等破坏','严重破坏','完全破坏']
STRUCTURES=['砌体结构(未设防)','砌体结构','混凝土框架结构','混凝土剪力墙结构','混凝土框剪结构','混凝土框筒结构']
FUNCTION_STATES=['完整功能','基准功能','就地避难','禁止使用','禁止进入']
WARNINGS=[
    '建筑损伤采用原有机器学习模型：建筑属性与 PGA 调幅后的地震动特征 → 损伤概率 → 概率等效损伤状态；不是结构时程分析，也不输出楼层 EDP。',
    '地震动特征从既有 1500 条特征库无放回抽样。抽样数不是独立系统恢复样本数，结果不提供系统恢复置信区间。',
    '原修复模型按建筑修复时间并行恢复，不含维修队伍竞争；基础设施可用性只影响初始功能，未包含独立设施恢复时程。',
    '沿用原费用与伤亡表，包括基本完好建筑的非零修复费用比、伤亡率保留三位小数、白天/夜晚平均伤亡比。',
]


def upload_kind(name):
    name=Path(str(name).replace('\\','/')).name
    if not name.lower().endswith('.xlsx'):return None
    tokens={'建筑群基础信息':BUILDING_FILES[0],'建筑修复时间':BUILDING_FILES[1],
            '其他输入数据':BUILDING_FILES[2],'地震动':SCENE_FILE,'地震场景':SCENE_FILE,
            '建筑修复费用':PARAMETER_FILES[0],'建筑人员伤亡':PARAMETER_FILES[1],
            '韧性指标目标值':PARAMETER_FILES[2]}
    found={value for token,value in tokens.items() if token in name}
    return next(iter(found)) if len(found)==1 else None


def _folder(path):
    path=Path(path)
    return path/'模型文件' if (path/'模型文件').is_dir() else path


def _files(path):
    folder=_folder(path);out={}
    for file in folder.glob('*.xlsx'):
        kind=upload_kind(file.name)
        if kind:
            if kind in out:raise ValueError('同类建筑工作簿重复：'+kind)
            out[kind]=file
    for name in BUILDING_FILES:
        if name not in out:raise ValueError('缺少建筑输入工作簿：'+name)
    for name in PARAMETER_FILES:
        if name not in out:out[name]=SOURCE/name
    return out


def _number(value,label,minimum=0,maximum=math.inf,integer=False):
    if isinstance(value,(bool,np.bool_)):raise ValueError(label+'须为有效数值')
    try:value=float(value)
    except (ValueError,TypeError):raise ValueError(label+'须为有效数值') from None
    if not math.isfinite(value) or not minimum<=value<=maximum or (integer and value!=int(value)):
        raise ValueError(f'{label}须在{minimum}～{maximum}范围内'+('且为整数' if integer else ''))
    return int(value) if integer else value


def parse_location(value):
    try:
        points=ast.literal_eval(value) if isinstance(value,str) else value
        points=np.asarray(points,dtype=float)
        if points.ndim!=2 or points.shape[1]!=2 or not 1<=len(points)<=10000 or not np.isfinite(points).all():raise ValueError()
        if (np.abs(points[:,0])>180).any() or (np.abs(points[:,1])>90).any():raise ValueError()
        return tuple(float(x) for x in points.mean(axis=0))
    except (ValueError,SyntaxError,TypeError,MemoryError):raise ValueError('建筑位置信息须为有效经纬度坐标数组') from None


def encode_design_pga(values):
    allowed=np.array([.05,.1,.15,.2,.3,.4]);values=np.asarray(values,dtype=float)
    match=np.isclose(values.reshape(-1,1),allowed,atol=1e-8,rtol=0)
    if not np.all(match.sum(axis=1)==1):raise ValueError('设计基本地震加速度须为0.05、0.1、0.15、0.2、0.3或0.4 g')
    return np.argmax(match,axis=1)+1


def _read(path,sheet=0,columns=()):
    try:frame=pd.read_excel(path,sheet_name=sheet).dropna(how='all')
    except Exception as exc:raise ValueError(f'读取工作簿失败：{Path(path).name} / {sheet}：{exc}') from exc
    missing=set(columns)-set(frame.columns)
    if missing:raise ValueError(f'{Path(path).name}缺少列：'+','.join(sorted(missing)))
    return frame


def _lookup(frame,key,columns,label,lower=0,upper=math.inf):
    out={}
    for _,row in frame.iterrows():
        name=str(row[key]).strip()
        if not name or name=='nan' or name in out:raise ValueError(label+'有空白或重复类别')
        out[name]=[_number(row[c],label+' / '+name+' / '+c,lower,upper) for c in columns]
    return out


def validate_criteria(value):
    if not isinstance(value,dict):raise ValueError('建筑韧性评价准则须为对象')
    keys=['functionalLossTarget','repairCostTarget','casualtyTarget','recoveryTarget']
    out={key:_number(value.get(key),key,1e-12,1e9) for key in keys}
    for key in ['lossThresholds','recoveryThresholds']:
        values=value.get(key)
        if not isinstance(values,list) or len(values)!=2:raise ValueError(key+'须包含两个阈值')
        pair=[_number(v,key,0,1e9) for v in values]
        if pair[0]>=pair[1]:raise ValueError(key+'须严格递增')
        out[key]=pair
    return out


def _read_criteria(path):
    targets=_read(path,'韧性指标目标值',['指标名称','目标值'])
    if targets['指标名称'].duplicated().any():raise ValueError('韧性指标目标值有重复指标')
    source=dict(zip(targets['指标名称'],targets['目标值']))
    mapping={'functionalLossTarget':'显著功能损失','repairCostTarget':'修复费用比','casualtyTarget':'人员伤亡比','recoveryTarget':'恢复时间'}
    out={key:source.get(name) for key,name in mapping.items()}
    grades=_read(path,'韧性等级划分',['韧性等级','功能损失韧性指标','恢复时间韧性指标']).set_index('韧性等级')
    for key,column in [('lossThresholds','功能损失韧性指标'),('recoveryThresholds','恢复时间韧性指标')]:
        try:
            first=str(grades.at['一级',column]);last=str(grades.at['三级',column])
            if not first.startswith('≤') or not last.startswith('>'):raise ValueError()
            out[key]=[float(first[1:]),float(last[1:])]
        except (KeyError,TypeError,ValueError):raise ValueError('建筑韧性等级表须给出一级≤阈值、三级>阈值') from None
    return validate_criteria(out)


def load_data(path):
    files=_files(path)
    required=['建筑编号','建筑名称','建筑结构类型','建筑功能类型','建筑位置信息','占地面积(m2)','层数','建筑宽度(m)',
              '高度(m)','底层层高','标准层层高','顶层层高','建造年代','设计基本地震加速度','设计地震分组','场地类型']
    frame=_read(files[BUILDING_FILES[0]],columns=required)
    if not 1<=len(frame)<=5000:raise ValueError('建筑数量须为1～5000栋')
    buildings=[];features=[];ids=set()
    groups={'无':1,'近场':2,'远场':3,'第一组':4,'第二组':5,'第三组':6}
    for _,row in frame.iterrows():
        ident=_number(row['建筑编号'],'建筑编号',1,2147483647,True)
        if ident in ids:raise ValueError('建筑编号重复：'+str(ident))
        ids.add(ident)
        structure=str(row['建筑结构类型']).strip();function=str(row['建筑功能类型']).strip()
        if structure not in STRUCTURES:raise ValueError(f'建筑{ident}结构类型不受原模型支持：{structure}')
        group=str(row['设计地震分组']).strip()
        if group not in groups:raise ValueError(f'建筑{ident}设计地震分组无效：{group}')
        floors=_number(row['层数'],'层数',1,300,True);area=_number(row['占地面积(m2)'],'占地面积',1e-9,1e8)
        coords=parse_location(row['建筑位置信息'])
        year=_number(row['建造年代'],'建造年代',1,2200,True)
        width=_number(row['建筑宽度(m)'],'建筑宽度',1e-9,1e5)
        height=_number(row['高度(m)'],'高度',1e-9,1e4)
        stories=[_number(row[col],col,1e-9,100) for col in ['底层层高','标准层层高','顶层层高']]
        dpga=int(encode_design_pga([row['设计基本地震加速度']])[0])
        site=_number(row['场地类型'],'场地类型',1,4,True)
        features.append([floors,area,width,1 if year<=1978 else 2 if year<1989 else 3,STRUCTURES.index(structure)+1,height,*stories,dpga,groups[group],site])
        buildings.append({'id':ident,'name':str(row['建筑名称']),'longitude':coords[0],'latitude':coords[1],
                          'structure_type':structure,'function_type':function,'floors':floors,'footprint_area_m2':area,'floor_area_m2':floors*area})
    availability_frame=_read(files[BUILDING_FILES[2]],'基础设施可用性',['建筑编号','基础设施可用性系数'])
    availability={}
    for _,row in availability_frame.iterrows():
        ident=_number(row['建筑编号'],'基础设施建筑编号',1,2147483647,True)
        if ident in availability:raise ValueError('基础设施可用性建筑编号重复')
        availability[ident]=_number(row['基础设施可用性系数'],'基础设施可用性',0,1)
    if set(availability)!=ids:raise ValueError('基础设施可用性的建筑编号须与基础信息完全一致')
    repair=_lookup(_read(files[BUILDING_FILES[1]],'建筑修复时间',['建筑功能类型',*STATES]),'建筑功能类型',STATES,'修复时间')
    costs=_lookup(_read(files[PARAMETER_FILES[0]],'建筑单位面积重置成本',['结构类型','重置成本(元/m2)']),'结构类型',['重置成本(元/m2)'],'重置成本',1e-9)
    ratios=_lookup(_read(files[PARAMETER_FILES[0]],'建筑修复费用比率',['结构类型',*STATES]),'结构类型',STATES,'修复费用比率',0,1)
    casualty_path=files[PARAMETER_FILES[1]]
    population=_read(casualty_path,'区域人口总数',['区域人口'])
    if len(population)!=1:raise ValueError('区域人口总数须有且仅有一行')
    total_population=_number(population.iloc[0]['区域人口'],'区域人口',0,1e10)
    distribution=_lookup(_read(casualty_path,'人口密度和在室率',['建筑功能类型','人口密度(人/m2)','白天在室率','夜晚在室率']),
                         '建筑功能类型',['人口密度(人/m2)','白天在室率','夜晚在室率'],'人口分布',0)
    for name,values in distribution.items():
        if any(value>1 for value in values[1:]):raise ValueError('白天与夜晚在室率不能超过1：'+name)
    casualty_frame=_read(casualty_path,'人员伤亡比率',['建筑结构类型','破坏状态','1级','2级','3级','4级'])
    casualty_frame['建筑结构类型']=casualty_frame['建筑结构类型'].ffill()
    casualties={name:[0.]*5 for name in STRUCTURES};seen=set()
    for _,row in casualty_frame.iterrows():
        structure=str(row['建筑结构类型']).strip();state=str(row['破坏状态']).strip()
        if structure not in STRUCTURES or state not in STATES:raise ValueError('人员伤亡比率含未知结构或破坏状态')
        if (structure,state) in seen:raise ValueError('人员伤亡比率含重复结构/状态')
        seen.add((structure,state))
        rate=sum(_number(row[key],'人员伤亡率',0,1) for key in ['1级','2级','3级','4级'])
        if rate>1:raise ValueError('人员伤亡率合计不能超过1')
        casualties[structure][STATES.index(state)]=round(rate,3)
    for b in buildings:
        if b['function_type'] not in repair or b['function_type'] not in distribution:raise ValueError('缺少建筑功能类型参数：'+b['function_type'])
        if b['structure_type'] not in costs or b['structure_type'] not in ratios:raise ValueError('缺少建筑结构类型费用参数：'+b['structure_type'])
        absent=[state for state in STATES[1:] if (b['structure_type'],state) not in seen]
        if absent:raise ValueError('人员伤亡比率缺少'+b['structure_type']+'的状态：'+','.join(absent))
    if sum(b['floor_area_m2']*distribution[b['function_type']][0] for b in buildings)<=0:raise ValueError('建筑名义人口总数须大于0')
    scene=None
    if SCENE_FILE in files:
        scene_frame=_read(files[SCENE_FILE],columns=['场点经度','场点纬度','PGA (g)'])
        if not 1<=len(scene_frame)<=100000:raise ValueError('地震场点数须为1～100000')
        scene=np.array([[_number(row['场点经度'],'场点经度',-180,180),_number(row['场点纬度'],'场点纬度',-90,90),
                         _number(row['PGA (g)'],'场点PGA',1e-9,10)] for _,row in scene_frame.iterrows()])
    return {'files':files,'buildings':buildings,'features':np.asarray(features,dtype=np.float32),'availability':availability,
            'repair_times':repair,'replacement_costs':costs,'repair_ratios':ratios,'population_distribution':distribution,
            'casualty_rates':casualties,'total_population':total_population,'scene':scene,'default_criteria':_read_criteria(files[PARAMETER_FILES[2]])}


def describe_dataset(path):
    data=load_data(path);scene=data['scene']
    return {'system':'buildings','model_version':MODEL_VERSION,'building_count':len(data['buildings']),
            'total_floor_area_m2':sum(b['floor_area_m2'] for b in data['buildings']),'total_population':data['total_population'],
            'files':[p.name for p in data['files'].values()],'buildings':data['buildings'],'has_scene':scene is not None,
            'scene_pga_min_g':float(scene[:,2].min()) if scene is not None else None,
            'scene_pga_max_g':float(scene[:,2].max()) if scene is not None else None,
            'parameter_sources':{name:('原代码默认参数表' if data['files'][name].parent==SOURCE else '本案例上传参数表') for name in PARAMETER_FILES},
            'default_criteria':data['default_criteria'],'warnings':WARNINGS}


def parse_config(payload,data=None):
    if not isinstance(payload,dict):raise ValueError('建筑运行参数须为对象')
    if payload.get('mode','uncertain')!='uncertain':raise ValueError('建筑群当前仅支持地震动特征抽样模式')
    mode=payload.get('scenario_mode','uniform')
    if mode not in {'uniform','workbook'}:raise ValueError('场景方式须为uniform或workbook')
    if data is not None and mode=='workbook' and data['scene'] is None:raise ValueError('请先上传场点PGA工作簿，或使用统一PGA场景')
    confirmed=payload.get('method_confirmed',False)
    if type(confirmed) is not bool:raise ValueError('计算口径确认须为布尔值')
    return {'mode':'uncertain','samples':_number(payload.get('samples',100),'地震动特征抽样数',1,1500,True),
            'seed':_number(payload.get('seed',0),'随机种子',0,2147483647,True),
            'pga':_number(payload.get('pga',.2),'统一PGA',.001,3),'scenario_mode':mode,'method_confirmed':confirmed}


def equivalent_damage(probabilities):
    values=np.asarray(probabilities,dtype=float)
    if values.ndim!=2 or values.shape[1]!=5 or not np.isfinite(values).all() or (values<0).any() or not np.allclose(values.sum(axis=1),1):
        raise ValueError('每栋建筑需要和为1的五级损伤概率')
    theta=values[:,:4]@np.array([.001,.0035,.0075,.015])+values[:,4]*(1+values[:,4])*.02
    return np.searchsorted([.002,.005,.01,.02],theta,side='left')+1


def site_pga(data,config):
    if config['scenario_mode']=='uniform':return np.full(len(data['buildings']),config['pga'])
    scene=data['scene'];points=np.array([[b['longitude'],b['latitude']] for b in data['buildings']])
    # Same nearest geographic coordinate rule as the source, without building-ID indexing.
    return np.array([scene[np.argmin(np.sum((scene[:,:2]-point)**2,axis=1)),2] for point in points])


def calculate_result(data,config,predictions,pga,selected_gm):
    predictions=np.asarray(predictions)
    if predictions.shape!=(len(data['buildings']),config['samples']) or not np.isfinite(predictions).all() or not np.isin(predictions,[0,1,2,3,4]).all():
        raise ValueError('机器学习模型须输出每栋建筑每条特征样本的0～4级损伤分类')
    probabilities=np.stack([(predictions==i).mean(axis=1) for i in range(5)],axis=1)
    states=equivalent_damage(probabilities)
    total_area=sum(b['floor_area_m2'] for b in data['buildings'])
    nominal=sum(b['floor_area_m2']*data['population_distribution'][b['function_type']][0] for b in data['buildings'])
    rows=[];replacement_total=repair_total=day_total=night_total=loss_area=0.
    for b,prob,state,intensity in zip(data['buildings'],probabilities,states,pga):
        structure=b['structure_type'];function=b['function_type'];area=b['floor_area_m2']
        functional=1 if data['availability'][b['id']]==1 else 2
        if state==2:functional=3
        elif state>=3:functional=4
        replacement=area*data['replacement_costs'][structure][0]
        cost=replacement*data['repair_ratios'][structure][state-1]
        density,day_fraction,night_fraction=data['population_distribution'][function]
        allocated=area*density/nominal*data['total_population']
        rate=data['casualty_rates'][structure][state-1]
        day=allocated*day_fraction*rate;night=allocated*night_fraction*rate
        days=data['repair_times'][function][state-1]
        loss_area+=area if functional>=2 else 0
        replacement_total+=replacement;repair_total+=cost;day_total+=day;night_total+=night
        rows.append({**b,'pga_g':float(intensity),'damage_probabilities':prob.tolist(),'damage_state':int(state),'damage_label':STATES[state-1],
                     'functional_state':FUNCTION_STATES[functional],'functional_index':functional,'repair_days':days,
                     'repair_cost_yuan':cost,'day_casualties':day,'night_casualties':night,'mean_casualties':(day+night)/2,
                     'utility_availability':data['availability'][b['id']]})
    flr=loss_area/total_area;rcr=repair_total/replacement_total
    cr=(day_total+night_total)/2/data['total_population'] if data['total_population'] else 0.
    recovery_days=max(row['repair_days'] for row in rows)
    times=[0.]+sorted(set(row['repair_days'] for row in rows))
    functionality=[1-flr]+[1-sum(row['floor_area_m2'] for row in rows if row['functional_index']>=2 and row['repair_days']>t)/total_area for t in times[1:]]
    summary={'functional_loss_ratio':flr,'repair_cost_ratio':rcr,'casualty_ratio':cr,'system_loss':max(flr,rcr,cr),
             'recovery_days':recovery_days,'total_floor_area_m2':total_area,'total_repair_cost_yuan':repair_total,
             'day_casualties':day_total,'night_casualties':night_total}
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [SOURCE/'model',SOURCE/'GM_params.csv',SOURCE/'jianzhu_main.py',SOURCE/'buil_cal_damage_state_ct.py']}
    return {'schema_version':2,'system':'buildings','model_version':MODEL_VERSION,'mode':'uncertain','scope':'building_stock_recovery',
            'config':config,'sample_count':config['samples'],'summary':summary,'buildings':rows,
            'metadata':{'building_count':len(rows),'total_floor_area_m2':total_area,'total_population':data['total_population']},
            'recovery':{'days':times,'functionality':functionality},'default_criteria':data['default_criteria'],
            'warnings':WARNINGS,'provenance':{'source_files_sha256':hashes,'ground_motion_feature_rows_1based':[int(i)+1 for i in selected_gm],
            'input_workbooks_sha256':{name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in data['files'].items()},
            'damage_method':'feature_model_probability_equivalent_damage','edp_generated':False,'structural_time_history_analysis':False,
            'model_features':25,'runtime':sys.executable,'parameter_sources':{name:str(data['files'][name]) for name in PARAMETER_FILES},
            'adaptations':['使用literal_eval解析坐标，移除原eval执行。','建筑编号按ID映射，不再作为行号。',
            '设计基本地震加速度改用原get_coding_dpga六档编码；原cal误调用年代编码会把各档都编码为1。',
            '固定本地随机种子、分批模型预测，输入输出隔离到本任务目录。',
            '逐楼平均伤亡人数保留期望小数；原导出对逐楼人数取整数，总体伤亡比口径不变。',
            '保留原概率等效损伤、费用/伤亡及并行恢复口径；不构造每样本系统统计。']}}


def validate_result(result):
    if not isinstance(result,dict) or result.get('system')!='buildings' or result.get('model_version')!=MODEL_VERSION or result.get('schema_version')!=2 or result.get('scope')!='building_stock_recovery' or result.get('mode')!='uncertain':
        raise ValueError('需要当前版本建筑群计算结果')
    summary=result.get('summary',{})
    for key in ['functional_loss_ratio','repair_cost_ratio','casualty_ratio','system_loss']:_number(summary.get(key),key,0,1)
    _number(summary.get('recovery_days'),'恢复时间',0,1e9)
    return result


def assess(result,criteria):
    validate_result(result);criteria=validate_criteria(criteria);s=result['summary']
    indicators={'functional_loss':s['functional_loss_ratio']/criteria['functionalLossTarget'],
                'repair_cost':s['repair_cost_ratio']/criteria['repairCostTarget'],'casualty':s['casualty_ratio']/criteria['casualtyTarget'],
                'recovery':s['recovery_days']/criteria['recoveryTarget']}
    indicators['loss']=max(indicators[key] for key in ['functional_loss','repair_cost','casualty'])
    def grade(value,thresholds):return 1 if value<=thresholds[0] else 3 if value>thresholds[1] else 2
    lg=grade(indicators['loss'],criteria['lossThresholds']);rg=grade(indicators['recovery'],criteria['recoveryThresholds']);overall=max(lg,rg)
    return {'system':'buildings','model_version':MODEL_VERSION,'criteria':criteria,'indicators':indicators,
            'loss_grade':lg,'recovery_grade':rg,'grade':overall,'grade_label':['一级','二级','三级'][overall-1],
            'method':'max_normalized_loss_and_recovery'}


def _write_outputs(result,output_dir):
    output=Path(output_dir);output.mkdir(parents=True,exist_ok=True)
    (output/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    rows=[]
    for building in result['buildings']:
        row={k:v for k,v in building.items() if k!='damage_probabilities'}
        row.update({f'概率_{state}':p for state,p in zip(STATES,building['damage_probabilities'])});rows.append(row)
    frame=pd.DataFrame(rows)
    for column in frame.select_dtypes(include=['object']).columns:
        frame[column]=frame[column].map(lambda value:"'"+value if isinstance(value,str) and value.startswith(('=','+','-','@','\t','\r')) else value)
    frame.to_csv(output/'buildings.csv',index=False,encoding='utf-8-sig')
    recovery=pd.DataFrame({'时间(天)':result['recovery']['days'],'系统功能':result['recovery']['functionality']})
    recovery.to_csv(output/'recovery.csv',index=False,encoding='utf-8-sig')
    with pd.ExcelWriter(output/'building-result.xlsx',engine='openpyxl') as writer:
        frame.to_excel(writer,sheet_name='建筑逐项结果',index=False)
        recovery.to_excel(writer,sheet_name='系统恢复曲线',index=False)
        pd.DataFrame([result['summary']]).to_excel(writer,sheet_name='系统指标',index=False)
        pd.DataFrame([assess(result,result['default_criteria'])['indicators']]).to_excel(writer,sheet_name='默认准则评价',index=False)


def run_case(payload,data_dir,output_dir):
    data=load_data(data_dir);config=parse_config(payload,data)
    if not config['method_confirmed']:raise ValueError('请先核对并确认建筑群机器学习损伤及原恢复模型计算口径')
    output=Path(output_dir);output.mkdir(parents=True,exist_ok=True)
    request=output/'building-worker-request.json'
    request.write_text(json.dumps({'config':config,'data_dir':str(Path(data_dir).resolve()),'output_dir':str(output.resolve())},ensure_ascii=False),encoding='utf-8')
    if not CONDA.is_file():raise RuntimeError('未找到建筑模型所需的本机Conda Python运行环境')
    with (output/'building-worker.log').open('w',encoding='utf-8') as log:
        process=subprocess.run([str(CONDA),'-X','utf8','-m','backend.building_worker',str(request.resolve())],cwd=ROOT,
                               stdout=log,stderr=subprocess.STDOUT,timeout=600,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    result_path=output/'result.json'
    if process.returncode or not result_path.is_file():
        detail=(output/'building-worker.log').read_text(encoding='utf-8',errors='replace')[-1600:]
        raise RuntimeError('建筑模型运行失败：'+detail)
    return validate_result(json.loads(result_path.read_text(encoding='utf-8')))


def report_html(result,assessment):
    validate_result(result);esc=lambda value:html.escape(str(value))
    s=result['summary'];rows=''.join(f'<tr><td>{esc(b["id"])}</td><td>{esc(b["name"])}</td><td>{esc(b["damage_label"])}</td><td>{esc(b["functional_state"])}</td><td>{b["repair_days"]:.2f}</td></tr>' for b in result['buildings'])
    context=f'<h2>案例与场景</h2><p>建筑数量 {len(result["buildings"])} 栋；建筑总楼面面积 {s["total_floor_area_m2"]:.2f} m²。</p><pre>{esc(json.dumps(result["config"],ensure_ascii=False,indent=2))}</pre>'
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>建筑群抗震韧性评价报告</title><style>body{font:16px/1.7 sans-serif;max-width:1000px;margin:40px auto;color:#17324f}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ccd8e5;padding:8px}h1,h2{color:#1255a0}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>建筑群抗震韧性评价报告</h1>'+f'<p>计算版本：{MODEL_VERSION}；地震动特征抽样数：{result["sample_count"]}；综合韧性等级：{esc(assessment["grade_label"])}</p>'+context+'<h2>方法与边界</h2>'+''.join(f'<p>{esc(x)}</p>' for x in result['warnings'])+f'<h2>计算结果</h2><p>显著功能损失比 {s["functional_loss_ratio"]:.6f}；修复费用比 {s["repair_cost_ratio"]:.6f}；人员伤亡比 {s["casualty_ratio"]:.6f}；恢复时间 {s["recovery_days"]:.2f} 天。</p><h2>评价准则</h2><pre>{esc(json.dumps(assessment,ensure_ascii=False,indent=2))}</pre><h2>建筑明细</h2><table><tr><th>编号</th><th>建筑</th><th>等效损伤</th><th>初始功能</th><th>修复天数</th></tr>{rows}</table><h2>计算来源</h2><pre>{esc(json.dumps(result["provenance"],ensure_ascii=False,indent=2))}</pre></html>'
