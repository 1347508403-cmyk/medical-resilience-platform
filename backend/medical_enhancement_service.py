"""Case-isolated persistence, workbook imports and asynchronous optimization."""
import base64
import csv
import hashlib
import html
import io
import json
import re
import shutil
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
from openpyxl import load_workbook
from .case_service import atomic_json, now, CaseError, request_hash
from .medical_common import clean, read_json
from .medical_enhancement_models import STAGES, LABELS, OD_INPUT_VERSIONS, base_arrays, validate_config, prepare_retrofit, prepare_emergency, validate_emergency_input, solve
from .medical_linear_solver import solver_path
from .medical_search import ALGORITHMS
from .medical_retrofit import validate_parameters, generate_responses, component_catalog
from .medical_faulttree_service import FILES, load_data
from .medical_enhancement_report import report_html
from .medical_emergency_inputs import route_candidates, distances_m

ID = re.compile(r'^[a-f0-9]{32}$')


def valid_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise ValueError('案例、运行或数据编号无效')
    return value


def read(path):
    return read_json(Path(path))


def parse_workbook(raw, stage, base):
    if len(raw)>12*1024*1024: raise ValueError('决策输入工作簿不能超过12MB')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if len(archive.infolist())>3000 or sum(f.file_size for f in archive.infolist())>150*1024*1024:
            raise ValueError('工作簿展开体积过大')
    wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
    def rows(sheet,headers,optional=False):
        if sheet not in wb.sheetnames:
            if optional:return []
            raise ValueError(f'缺少工作表：{sheet}')
        it=wb[sheet].iter_rows(values_only=True); head=next(it,())
        if list(head[:len(headers)])!=headers:raise ValueError(f'{sheet}表头应为：'+ '、'.join(headers))
        result=[]
        for index,row in enumerate(it,2):
            if index>650000:raise ValueError('工作表行数超过上限')
            value=list(row[:len(headers)])
            if not any(x is not None for x in value):continue
            if len(value)!=len(headers) or any(x is None for x in value):raise ValueError(f'{sheet}第{index}行存在空值')
            result.append(value)
        return result
    def key(value):
        return str(int(value)) if isinstance(value,float) and value.is_integer() else str(value).strip()
    try:
        n,h=base['n'],base['h']
        if stage=='retrofit':
            parameters=[]
            for hospital,cost_s,alpha,cost_n,gamma in rows('加固参数',['医院编号','结构加固费用（万元）','EDP折减系数','非结构加固费用（万元）','中位值放大系数']):
                parameters.append(dict(hospital=key(hospital),structural_cost=cost_s,edp_factor=alpha,
                    nonstructural_cost=cost_n,median_factor=gamma,component_factors={}))
            lookup={r['hospital']:r for r in parameters};seen=set()
            for hospital,component,factor in rows('构件系数',['医院编号','构件编号','中位值放大系数'],True):
                hospital,component=key(hospital),key(component)
                if hospital not in lookup or (hospital,component) in seen:raise ValueError('构件系数存在未知医院或重复行')
                seen.add((hospital,component));lookup[hospital]['component_factors'][component]=factor
            return dict(parameters=validate_parameters(parameters,base['ids']))
        node_ids=[str(x['id']) for x in base['meta']['nodes']]; d=len(node_ids); node_map={v:i for i,v in enumerate(node_ids)}
        if '伤员比例' in wb.sheetnames:
            parameters=np.full((d,6),np.nan);seen=set()
            for node,*values in rows('伤员比例',['需求点编号','轻伤比例均值','轻伤比例标准差','中伤比例均值','中伤比例标准差','重伤比例均值','重伤比例标准差']):
                node=key(node)
                if node not in node_map or node in seen:raise ValueError('伤员比例存在未知或重复需求点')
                parameters[node_map[node]]=values;seen.add(node)
            if len(seen)!=d:raise ValueError(f'伤员比例须包含当前案例全部{d}个需求点')
            candidates=[];seen=set(); hospitals=base['meta']['hospitals']
            for node,area in rows('候选医疗点',['需求点编号','可用面积平方米']):
                node=key(node)
                if node not in node_map or node in seen:raise ValueError('候选医疗点必须是当前案例中不重复的需求点编号')
                source=base['meta']['nodes'][node_map[node]]
                same_location=distances_m([[source['lon'],source['lat']]],[[x['lon'],x['lat']] for x in hospitals]).min()<10
                if node in base['ids'] or same_location:raise ValueError(f'需求点{node}与现有医院重合，不能作为新增临时医疗点')
                candidates.append(dict(id=node,lon=source['lon'],lat=source['lat'],area=area));seen.add(node)
            return dict(input_version='proportions-road-v1',proportion_parameters=parameters.tolist(),candidates=candidates)
        demand=np.full((d,3),np.nan); seen=set()
        for node,*counts in rows('伤员需求',['需求点编号','轻伤人数','中伤人数','重伤人数']):
            node=key(node)
            if node not in node_map or node in seen:raise ValueError('伤员需求包含其他案例节点或重复节点')
            demand[node_map[node]]=counts;seen.add(node)
        if len(seen)!=d:raise ValueError(f'伤员需求须包含当前案例全部{d}个需求点，零需求也请填写0')
        candidates=[dict(id=key(i),lon=lon,lat=lat,area=area) for i,lon,lat,area in rows('候选医疗点',['编号','经度','纬度','可用面积平方米'])]
        mapping={x['id']:i for i,x in enumerate(candidates)}
        if len(mapping)!=len(candidates):raise ValueError('候选医疗点编号重复')
        travel=np.full((d,len(candidates)),np.nan); seen=set()
        for node,site,minutes in rows('转运时间',['需求点编号','候选点编号','分钟']):
            node,site=key(node),key(site)
            if node not in node_map or site not in mapping or (node,site) in seen:
                raise ValueError('转运时间存在未知或重复节点对')
            travel[node_map[node],mapping[site]]=minutes;seen.add((node,site))
        scenario_rows=rows('场景伤员',['场景编号','需求点编号','轻伤人数','中伤人数','重伤人数'],True)
        result=dict(demand=demand.tolist(),candidates=candidates,travel=travel.tolist())
        if scenario_rows:
            array=np.full((n,d,3),np.nan);seen=set()
            for scenario,node,*counts in scenario_rows:
                node=key(node)
                if type(scenario) not in (int,float) or int(scenario)!=scenario or not 1<=scenario<=n or node not in node_map or (scenario,node) in seen:
                    raise ValueError('场景伤员的场景或节点编号无效/重复')
                array[int(scenario)-1,node_map[node]]=counts;seen.add((scenario,node))
            result['scenario_demand']=array.tolist()
        return result
    finally:wb.close()


class EnhancementService:
    def __init__(self, root, case_service, medical_store, road_resolver=None):
        self.root=Path(root);self.cases=case_service;self.medical_store=Path(medical_store)
        self.road_resolver=road_resolver
        self.lock=threading.RLock();self.executor=ThreadPoolExecutor(max_workers=1)
        for path in (self.root/'jobs').glob('*/status.json'):
            try:
                status=read(path)
                if status['status'] in ('queued','running'):
                    atomic_json(path,{**status,'status':'failed','message':'服务重启导致任务中断，请重新提交','finished_at':now()})
            except (OSError,ValueError,KeyError):pass

    def source(self,case_id,run_id,writable=False):
        valid_id(case_id);valid_id(run_id)
        case=self.cases.require_writable(case_id,'medical') if writable else self.cases.get(case_id)
        if case['system']!='medical':raise ValueError('韧性提升仅支持医疗系统案例')
        run=self.cases.get_run(case_id,run_id)
        if run['status']!='completed' or run['availability']!='current':raise ValueError('请先完成当前版本医疗模型计算')
        path=self.medical_store/run_id/'result.json';result=read(path);base_arrays(result)
        return case,result,path

    def draft_path(self,case_id,run_id):
        return self.root/'drafts'/valid_id(case_id)/(valid_id(run_id)+'.json')

    def drafts(self,case_id,run_id):
        path=self.draft_path(case_id,run_id)
        return read(path) if path.exists() else {}

    def od_workflow(self):
        from .medical_emergency_od_workflow import EmergencyODWorkflow
        return EmergencyODWorkflow(self)

    def emergency_od_context(self,case_id,run_id):
        return self.od_workflow().context(case_id,run_id)

    def emergency_od_upload(self,payload):
        return self.od_workflow().select(payload)

    def emergency_validation(self,payload):
        return self.od_workflow().validate(payload)

    def emergency_od_download(self,query):
        return self.od_workflow().download(query)

    def emergency_workbook_inspect(self,payload):
        from .medical_emergency_workbook import inspect_workbook
        self.source(payload.get('case_id'),payload.get('baseline_run_id'))
        content=payload.get('content','')
        if not isinstance(content,str) or len(content)>17*1024*1024:
            raise ValueError('工作簿内容无效或超过12MB')
        return inspect_workbook(base64.b64decode(content,validate=True))

    def emergency_template(self,query):
        from .medical_emergency_workbook import combined_template
        case_id,run_id=query.get('case_id'),query.get('baseline_run_id')
        workflow=self.od_workflow()
        case,result,binding=workflow.source(case_id,run_id)
        with self.lock:
            draft=self.drafts(case_id,run_id).get('emergency',{})
            data={}
            if draft.get('data_id'):
                entry=read(self.root/'inputs'/(valid_id(draft['data_id'])+'.json'))
                if entry.get('case_id')==case_id and entry.get('baseline_run_id')==run_id:
                    data=entry.get('data',{})
            selected=workflow.active(binding,case,result['metadata'])
        return combined_template(result['metadata'],data,selected['payload'] if selected else None)

    def context(self,case_id,run_id):
        case,result,source_path=self.source(case_id,run_id)
        drafts=self.drafts(case_id,run_id);history=[]
        emergency_preview=None
        emergency_draft=drafts.get('emergency',{})
        if emergency_draft.get('data_id'):
            try:
                entry=read(self.root/'inputs'/(valid_id(emergency_draft['data_id'])+'.json'))
                if entry.get('case_id')==case_id and entry.get('baseline_run_id')==run_id:
                    emergency_preview=self.demand_preview(entry['data'],base_arrays(result),emergency_draft.get('config',{}),entry['id'])
            except (OSError,ValueError,KeyError):
                # An unavailable legacy preview must not block the three decision stages.
                emergency_preview=None
        for path in (self.root/'jobs').glob('*/status.json'):
            try:
                status=read(path)
                if status.get('case_id')==case_id and status.get('baseline_run_id')==run_id:history.append(status)
            except (ValueError,OSError):pass
        history.sort(key=lambda x:x['created_at'],reverse=True)
        return dict(case_id=case_id,case_name=case['name'],baseline_run_id=run_id,
            emergency_od_supported=True,
            emergency_demand_preview=emergency_preview,
            emergency_input_version='proportions-road-v1',road_sources=self.road_sources(),
            region=case.get('region',''),retrofit_model='joint-edp-v2-five-columns',sample_count=result['sample_count'],seed=result['seed'],metadata=result['metadata'],
            retrofit_components=component_catalog(load_data(source_path.parent/'input')),
            baseline_config=result['config'],criteria=case.get('settings',{}).get('criteria'),drafts=drafts,
            algorithm_version='multi-search-v5', algorithms=ALGORITHMS,
            solver_available=bool(solver_path()),history=history[:100],read_only=case['status']=='archived')

    def demand_preview(self,data,base,config,data_id):
        """Read-only MC means for the map, using the solver's exact demand sampler."""
        settings=dict(hours=72,demand_cv=config.get('demand_cv',.1),
            demand_seed=config.get('demand_seed',base['seed']))
        cache_key=(data_id,base['n'],settings['demand_seed'],settings['demand_cv'])
        cache=getattr(self,'_demand_preview_cache',None)
        if cache is None:self._demand_preview_cache=cache={}
        if cache_key not in cache:
            demand,audit,candidates=validate_emergency_input(data,base,settings)
            means=demand.mean(axis=0)
            cache[cache_key]=dict(data_id=data_id,sample_count=base['n'],
                seed=settings['demand_seed'],demand_cv=settings['demand_cv'],
                basis='原始蒙特卡洛伤员需求样本均值',
                points=[dict(id=str(p['id']),lon=p['lon'],lat=p['lat'],population=p['population'],
                    light=float(means[i,0]),moderate=float(means[i,1]),severe=float(means[i,2]),
                    total=float(means[i].sum())) for i,p in enumerate(base['meta']['nodes'])],
                candidates=[dict(id=str(p['id']),lon=p['lon'],lat=p['lat'],area=p['area']) for p in candidates])
            while len(cache)>32:cache.pop(next(iter(cache)))
        return cache[cache_key]

    def road_sources(self):
        return []  # Medical edition uses the independent OD workflow.

    def complete_emergency_routes(self,data,config):
        from .road_service import load_data as load_road, DEFAULT_DATA
        source=config.get('road_case_id')
        if not source:raise ValueError('请选择覆盖当前医疗需求点的道路案例；没有同地区路网时请先在道路系统中导入')
        if source=='example':
            folder=DEFAULT_DATA;name='内置道路交通示例（上海）'
        else:
            road_case=self.cases.get(valid_id(source))
            if road_case['system']!='road' or not road_case.get('dataset_id'):raise ValueError('所选案例没有道路数据')
            if self.road_resolver is None:raise ValueError('道路数据接口未配置，请重启平台')
            folder=self.road_resolver(road_case['dataset_id']);name=road_case['name']
        snap=config.get('road_snap_m',500)
        if isinstance(snap,bool) or not isinstance(snap,(int,float)) or not np.isfinite(snap) or not 1<=snap<=5000:raise ValueError('路网接入距离须为1–5000米')
        road=load_road(folder)
        travel,audit=route_candidates(road,data.pop('_nodes'),data['candidates'],snap)
        audit.update(case_id=source,case_name=name,info_sha256=hashlib.sha256(road['info_path'].read_bytes()).hexdigest())
        data.update(travel=travel,routing=audit)

    def save_draft(self,payload):
        case_id,run_id=payload['case_id'],payload['baseline_run_id']
        self.source(case_id,run_id,True);stage=payload['stage']
        if stage not in STAGES:raise ValueError('阶段无效')
        config=payload.get('config',{})
        if not isinstance(config,dict) or len(json.dumps(config))>100000:raise ValueError('配置格式无效或过大')
        with self.lock:
            drafts=self.drafts(case_id,run_id)
            drafts[stage]={**drafts.get(stage,{}),'config':config,'updated_at':now()}
            atomic_json(self.draft_path(case_id,run_id),drafts)
        return drafts[stage]

    def upload(self,payload):
        case_id,run_id,stage=payload['case_id'],payload['baseline_run_id'],payload['stage']
        _,result,_=self.source(case_id,run_id,True);base=base_arrays(result)
        if stage not in ('retrofit','emergency'):raise ValueError('该阶段无需另行上传决策数据')
        independent=False;expected_data_id=None
        if stage=='emergency':
            independent=payload.get('use_independent_od',False)
            if not isinstance(independent,bool):raise ValueError('独立 OD 模式标记无效')
            if independent:
                if 'expected_data_id' not in payload:raise ValueError('缺少当前伤员与候选输入版本，请刷新后重新上传')
                expected_data_id=payload['expected_data_id']
                if expected_data_id is not None:valid_id(expected_data_id)
                with self.lock:
                    if self.drafts(case_id,run_id).get('emergency',{}).get('data_id')!=expected_data_id:
                        raise CaseError('伤员与候选输入已更新；迟到上传未覆盖新版本，请刷新后重试',409)
        raw=base64.b64decode(payload.get('content',''),validate=True)
        data=parse_workbook(raw,stage,base)
        # Full structural validation before retaining an input. Resource budgets
        # are independent of input validation and can be edited subsequently.
        if stage=='retrofit':validate_parameters(data['parameters'],base['ids'])
        else:
            if independent:
                if data.get('input_version')=='proportions-road-v1':
                    data['input_version']='proportions-od-v1'
                else:
                    data['input_version']='counts-od-v1'
                    data['legacy_travel']=data.pop('travel')
                validate_emergency_input(data,base,dict(hours=72,demand_cv=.1,
                    demand_seed=payload.get('config',{}).get('demand_seed',base['seed'])))
            elif data.get('input_version')=='proportions-road-v1':
                config=payload.get('config',{})
                data['_nodes']=base['meta']['nodes']
                self.complete_emergency_routes(data,config)
            if not independent:
                prepare_emergency(data,base,dict(hours=72,reduction_seed=0,demand_cv=.1,demand_seed=payload.get('config',{}).get('demand_seed',base['seed'])))
        ident=uuid.uuid4().hex
        entry=dict(id=ident,case_id=case_id,baseline_run_id=run_id,stage=stage,name=str(payload.get('name','决策数据.xlsx'))[:200],
            sha256=hashlib.sha256(raw).hexdigest(),created_at=now(),data=clean(data))
        if not independent:
            atomic_json(self.root/'inputs'/(ident+'.json'),entry)
            (self.root/'inputs'/(ident+'.xlsx')).write_bytes(raw)
        with self.lock:
            drafts=self.drafts(case_id,run_id)
            if independent:
                if drafts.get('emergency',{}).get('data_id')!=expected_data_id:
                    raise CaseError('伤员与候选输入已更新；迟到上传未覆盖新版本，请刷新后重试',409)
                self.source(case_id,run_id,True)
                atomic_json(self.root/'inputs'/(ident+'.json'),entry)
                (self.root/'inputs'/(ident+'.xlsx')).write_bytes(raw)
            drafts[stage]={**drafts.get(stage,{}),'data_id':ident,'data_name':entry['name'],'updated_at':now()}
            if stage=='emergency':
                drafts[stage].pop('validation_id',None);drafts[stage].pop('validation_sha256',None)
            if stage=='retrofit':
                drafts[stage]['config']={**drafts[stage].get('config',{}),'retrofit_parameters':data['parameters']}
            atomic_json(self.draft_path(case_id,run_id),drafts)
        return {**{k:v for k,v in entry.items() if k!='data'},**({'parameters':data['parameters']} if stage=='retrofit' else {'routing':data.get('routing'),'input_version':data.get('input_version','legacy'),
            'demand_preview':self.demand_preview(data,base,payload.get('config',{}),ident)})}

    def submit(self,payload):
        case_id,run_id,stage=payload['case_id'],payload['baseline_run_id'],payload['stage']
        _,result,source_path=self.source(case_id,run_id,True)
        if not isinstance(payload.get('reduction_only',False),bool):raise ValueError('计算模式无效')
        base=base_arrays(result);config=validate_config(stage,payload.get('config',{}),base,payload.get('reduction_only',False))
        if not payload.get('reduction_only',False) and config['algorithm']=='gurobi' and not solver_path():
            raise ValueError('本机未找到 Gurobi，请选择 GA 遗传算法；GA 无需商业求解器许可')
        data=None;data_id=payload.get('data_id');od_validation=None
        if stage=='retrofit':
            config['retrofit_parameters']=validate_parameters(config.get('retrofit_parameters'),base['ids'])
            data_id=None
            data=dict(parameters=config['retrofit_parameters'])
            snapshot=source_path.parent/'input'/'模型文件'
            expected={f['name']:f['sha256'] for f in result['metadata']['files']}
            for name in FILES:
                if hashlib.sha256((snapshot/name).read_bytes()).hexdigest()!=expected.get(name):
                    raise ValueError('基准输入快照校验失败，请重新运行功能分析')
        if stage=='emergency':
            valid_id(data_id);entry=read(self.root/'inputs'/(data_id+'.json'))
            if (entry['case_id'],entry['baseline_run_id'],entry['stage'])!=(case_id,run_id,stage):raise ValueError('决策输入不属于当前案例、基准运行或阶段')
            data=entry['data']
            if data.get('input_version') in OD_INPUT_VERSIONS:
                data,od_validation=self.od_workflow().resolve(payload)
            elif data.get('input_version')=='proportions-road-v1':
                if data['routing']['case_id']!=config.get('road_case_id') or data['routing']['max_snap_m']!=config.get('road_snap_m',500):
                    raise ValueError('路网选择或接入距离已更改，请重新导入比例表以计算新转运矩阵')
            prepare_emergency(data,base,config)
        if not isinstance(payload.get('reduction_only',False),bool):raise ValueError('计算模式无效')
        token=payload.get('submission_token','')
        if not isinstance(token,str) or not 1<=len(token)<=100:raise ValueError('缺少计算提交标识')
        signature=request_hash(payload)
        with self.lock:
            if od_validation is not None:
                # Recheck after waiting for the write lock: no replacement may
                # slip between validation and the immutable job snapshot.
                data,od_validation=self.od_workflow().resolve(payload)
            active=0
            for file in (self.root/'jobs').glob('*/status.json'):
                state=read(file)
                if state.get('submission_token')==token and state.get('case_id')==case_id:
                    if state.get('request_hash')!=signature:raise ValueError('相同提交标识对应不同参数')
                    return state
                active+=state['status'] in ('queued','running')
            if active>=3:raise CaseError('已有3个韧性提升任务，请等待完成',429)
            ident=uuid.uuid4().hex;folder=self.root/'jobs'/ident
            request={**payload,'data_id':data_id,'config':config,'created_at':now(),'source_sha256':hashlib.sha256(source_path.read_bytes()).hexdigest()}
            atomic_json(folder/'request.json',request)
            shutil.copyfile(source_path,folder/'baseline.json')
            if stage=='retrofit':
                target=folder/'input'/'模型文件';target.mkdir(parents=True,exist_ok=True)
                for name in FILES:shutil.copyfile(snapshot/name,target/name)
            atomic_json(folder/'decision-input.json',data)
            if od_validation is not None:
                atomic_json(folder/'od-validation.json',od_validation)
                (folder/'od-validation.csv').write_bytes(self.od_workflow().csv_bytes(
                    od_validation['candidate_rows'],od_validation['routing']))
            status=dict(id=ident,case_id=case_id,baseline_run_id=run_id,stage=stage,status='queued',created_at=now(),
                algorithm=config['algorithm'],
                reduced_count=config['reduced_count'],original_count=base['n'],reduction_only=request.get('reduction_only',False),
                submission_token=token,request_hash=signature,message='等待场景缩减与随机优化')
            if od_validation is not None:
                status.update(data_id=data_id,od_id=od_validation['od_id'],od_version=od_validation['od_version'],
                    validation_id=od_validation['validation_id'])
            atomic_json(folder/'status.json',status)
            self.executor.submit(self.execute,ident)
            return status

    def update(self,ident,**fields):
        with self.lock:
            path=self.root/'jobs'/valid_id(ident)/'status.json'
            status=read(path);status.update(fields);atomic_json(path,status)

    def execute(self,ident):
        import time
        started=time.monotonic()
        folder=self.root/'jobs'/ident;request=read(folder/'request.json')
        self.update(ident,status='running',message='正在准备蒙特卡洛样本',started_at=now())
        try:
            baseline=read(folder/'baseline.json');data=read(folder/'decision-input.json')
            if request['stage']=='retrofit':
                data=generate_responses(baseline,folder/'input',data['parameters'],lambda msg:self.update(ident,message=msg))
                atomic_json(folder/'generated-responses.json',clean(data))
            if request['stage']=='emergency' and data.get('input_version') in ('proportions-road-v1',*OD_INPUT_VERSIONS):
                extra=prepare_emergency(data,base_arrays(baseline),request['config'])
                atomic_json(folder/'generated-demand.json',dict(audit=extra['demand_audit'],
                    node_ids=[str(x['id']) for x in baseline['metadata']['nodes']],
                    scenario_demand=extra['demand'].tolist(),routing=data['routing']))
            result=solve(request['stage'],request['config'],baseline,data,folder,
                progress=lambda msg:self.update(ident,message=msg),reduction_only=request.get('reduction_only',False))
            if 'solver' in result:result['solver']['total_calculation_seconds']=time.monotonic()-started
            result.update(case_id=request['case_id'],baseline_run_id=request['baseline_run_id'],data_id=request.get('data_id'),source_sha256=request['source_sha256'],created_at=now())
            atomic_json(folder/'result.json',result)
            self.export(folder,result)
            self.update(ident,status='completed',message='场景缩减完成' if request.get('reduction_only') else '优化完成，已在全部原始样本上重评',finished_at=now())
        except Exception as exc:
            self.update(ident,status='failed',message=str(exc),finished_at=now())

    def export(self,folder,result):
        red=result['reduction']
        with (folder/'reduction.csv').open('w',newline='',encoding='utf-8-sig') as f:
            writer=csv.writer(f);writer.writerow(['代表场景','原始样本编号','簇样本数','概率权重'])
            writer.writerows((i+1,s+1,size,w) for i,(s,size,w) in enumerate(zip(red['representative_indices'],red['cluster_sizes'],red['weights'])))
        with (folder/'plan.csv').open('w',newline='',encoding='utf-8-sig') as f:
            plan=result.get('plan',[]);keys=list(plan[0]) if plan else ['说明'];writer=csv.writer(f);writer.writerow(keys)
            for row in plan:writer.writerow([str(row.get(k,'')) for k in keys])
        (folder/'report.html').write_text(report_html(result),encoding='utf-8')

    def job(self,ident):
        return read(self.root/'jobs'/valid_id(ident)/'status.json')

    def result(self,ident):
        folder=self.root/'jobs'/valid_id(ident)
        if self.job(ident)['status']!='completed':raise CaseError('结果尚未完成',409)
        result=read(folder/'result.json')
        validity=self.od_workflow().result_validity(result)
        if validity is not None:result['input_validity']=validity
        return result

    def download(self,ident,filename):
        if filename == 'recovery-playback.json':
            folder=self.root/'jobs'/valid_id(ident)
            from .medical_recovery_playback import build
            result=read(folder/'result.json')
            target=folder/'recovery-playback.json'
            if not target.exists():atomic_json(target,build(result,read(folder/'baseline.json')))
            return target
        if filename not in ('result.json','reduction.csv','plan.csv','report.html','request.json','generated-responses.json','od-validation.json','od-validation.csv'):
            raise ValueError('文件不可下载')
        return self.root/'jobs'/valid_id(ident)/filename
