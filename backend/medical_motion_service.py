"""Case-bound execution of supplied conditional-spectrum matching and real record scaling."""
from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
import threading
import uuid

from .case_service import CaseError, atomic_json, now, valid_id, request_hash
from .earthquake_service import number, integer


def selection_parameters(value):
    if not isinstance(value, dict):
        raise ValueError('选波参数须为对象')
    allowed={'record_count','conditioning_period_s','max_scale','seed','magnitude','distance_km','vs30',
             'epsilon','damping_ratio','target_pga_g','use_variance','period_min_s','period_max_s'}
    if set(value)-allowed:raise ValueError('存在不支持的选波参数')
    out={'record_count':integer(value.get('record_count',7),'记录数',2,30),
         'conditioning_period_s':number(value.get('conditioning_period_s',.5),'条件周期',.01,10),
         'max_scale':number(value.get('max_scale',4),'最大调幅系数',1,20),
         'seed':integer(value.get('seed',1),'种子',1,2147483647),
         'magnitude':number(value.get('magnitude',6),'震级',.1,10),
         'distance_km':number(value.get('distance_km',10),'距离',.001,1000),
         'vs30':number(value.get('vs30',360),'Vs30',50,3000),
         'epsilon':number(value.get('epsilon',1),'条件谱ε',-5,5),
         'damping_ratio':number(value.get('damping_ratio',.05),'阻尼比',.05,.05),
         'period_min_s':number(value.get('period_min_s',.1),'最小周期',.01,10),
         'period_max_s':number(value.get('period_max_s',10),'最大周期',.01,10)}
    out['use_variance']=value.get('use_variance',True)
    if type(out['use_variance']) is not bool:raise ValueError('目标方差开关须为布尔值')
    if not out['period_min_s']<=out['conditioning_period_s']<=out['period_max_s'] or out['period_min_s']>=out['period_max_s']:
        raise ValueError('周期范围须递增且包含条件周期')
    if value.get('target_pga_g') is not None:out['target_pga_g']=number(value['target_pga_g'],'后续调幅 PGA',.000001,10)
    return out


class MedicalMotionService:
    def __init__(self, root, cases, selection_runner=None, waveform_runner=None):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.cases=cases;self.selection_runner=selection_runner;self.waveform_runner=waveform_runner
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='medical-motion')
        self.lock=threading.RLock();self.active={}
        for path in self.root.glob('*/status.json'):
            try:
                saved=json.loads(path.read_text(encoding='utf-8'))
                if saved.get('status') in {'queued','running'}:
                    atomic_json(path,{**saved,'status':'failed','message':'服务已重启，原任务中断；可重新运行。','finished_at':now()})
            except (OSError,ValueError):pass

    def _context(self,payload):
        case=self.cases.require_writable(payload.get('case_id'),'medical')
        dataset=payload.get('dataset_id')
        if not dataset or dataset!=case.get('dataset_id'):
            raise CaseError('任务须绑定当前医疗案例已保存的数据集',409)
        return case,dataset

    def create(self,payload):
        case,dataset=self._context(payload)
        params=selection_parameters(payload.get('parameters',{}))
        return self._submit(case,dataset,'selection',{'parameters':params})

    def scale(self,selection_id,payload):
        case,dataset=self._context(payload)
        parent=self.job(selection_id)
        if parent['kind']!='selection' or parent['case_id']!=case['id'] or parent['dataset_id']!=dataset:
            raise CaseError('原始波形只能用于本案例、同一基础数据集的选波任务',409)
        self.result(selection_id)
        params=payload.get('parameters',{})
        if not isinstance(params,dict) or set(params)-{'mode','target_pga_g'}:raise ValueError('调幅参数格式无效')
        if params.get('mode','conditional') not in {'conditional','pga'}:raise ValueError('不支持的调幅方式')
        params={**params,'mode':params.get('mode','conditional')}
        if params['mode']=='pga':params['target_pga_g']=number(params.get('target_pga_g'),'目标 PGA(g)',.000001,10)
        files=payload.get('files')
        if not isinstance(files,list) or not 1<=len(files)<=30:raise ValueError('请上传1～30个选中记录对应的 AT2 或 CSV')
        if any(not isinstance(f,dict) or set(f)-{'name','content'} or not isinstance(f.get('name'),str) or len(f['name'])>240 or
               not isinstance(f.get('content'),str) for f in files):raise ValueError('原始波形文件格式无效')
        if sum(len(f['content']) for f in files)>28*1024*1024:raise ValueError('原始波形总大小超出本次上传限制（原文件约20 MiB）；每次独立处理，要完成整组选波须一次上传对应全部记录')
        return self._submit(case,dataset,'scale',{'parameters':params,'selection_job_id':selection_id,'files':files})

    def _submit(self,case,dataset,kind,data):
        digest=request_hash({'case_id':case['id'],'dataset_id':dataset,'kind':kind,**data})
        with self.lock:
            for ident,key in self.active.items():
                if key==digest:return self.job(ident)
            if len(self.active)>=4:raise CaseError('地震动任务队列已满，请等待当前任务完成',429)
            ident=uuid.uuid4().hex;folder=self.root/ident;folder.mkdir()
            job={'id':ident,'case_id':case['id'],'dataset_id':dataset,'kind':kind,'status':'queued',
                 'created_at':now(),'stage':'queued','message':'任务已排队','progress':0}
            atomic_json(folder/'request.json',{'case_id':case['id'],'dataset_id':dataset,'kind':kind,**data})
            atomic_json(folder/'status.json',job)
            self.active[ident]=digest
            self.executor.submit(self._run,ident,data)
            return job

    def _update(self,ident,**changes):
        path=self.root/ident/'status.json'
        with self.lock:
            job=json.loads(path.read_text(encoding='utf-8'))
            atomic_json(path,{**job,**changes})

    def _run(self,ident,data):
        folder=self.root/ident
        def progress(message='',fraction=None,**kwargs):
            # Runners report only status; they cannot change the case binding.
            changes={'stage':'computing','message':str(message)[:500]}
            if isinstance(fraction,(int,float)):changes['progress']=max(0,min(1,float(fraction)))
            self._update(ident,**changes)
        try:
            job=self.job(ident)
            self._update(ident,status='running',stage='computing',started_at=now(),message='正在执行条件谱匹配选波' if job['kind']=='selection' else '正在读取并调幅原始记录')
            if job['kind']=='selection':
                if self.selection_runner is None:
                    from .medical_motion_selection import run_selection
                    runner=run_selection
                else:runner=self.selection_runner
                result=runner(data['parameters'],folder,progress_callback=progress)
                result={**result,'waveforms_generated':False,
                        'workflow_note':'已执行条件谱均值/方差匹配选波；原始加速度记录另行导入，未计算楼层 EDP。'}
                with (folder/'selected-records.csv').open('w',encoding='utf-8-sig',newline='') as file:
                    writer=csv.DictWriter(file,fieldnames=['record_index','filename','scale_factor'])
                    writer.writeheader()
                    writer.writerows({k:r.get(k) for k in writer.fieldnames} for r in result['records'])
                files=['result.json','selected-records.csv']
            else:
                if self.waveform_runner is None:
                    from .medical_motion_waveforms import process_waveforms
                    runner=process_waveforms
                else:runner=self.waveform_runner
                result=runner(self.result(data['selection_job_id']),data['files'],data['parameters'],folder,progress_callback=progress)
                result={**result,'selection_job_id':data['selection_job_id'],
                        'waveforms_generated':bool(result.get('processed_records'))}
                files=['result.json']+(['scaled-records.zip'] if (folder/'scaled-records.zip').is_file() else [])
            result={**result,'job_id':ident,'case_id':job['case_id'],'dataset_id':job['dataset_id'],'kind':job['kind'],
                    'parameters':data['parameters'],'created_at':now(),
                    'downloads':{name:f'/api/earthquake/motion-jobs/{ident}/download/{name}' for name in files}}
            atomic_json(folder/'result.json',result)
            self._update(ident,status='completed',stage='completed',progress=1,finished_at=now(),
                         message='条件谱匹配选波已完成' if job['kind']=='selection' else '原始记录处理结束，请核对缺失清单和谱误差')
        except Exception as error:
            self._update(ident,status='failed',stage='failed',finished_at=now(),message=str(error)[:1000])
        finally:
            with self.lock:self.active.pop(ident,None)

    def job(self,ident):
        valid_id(ident);path=self.root/ident/'status.json'
        if not path.is_file():raise CaseError('地震动任务不存在',404)
        result=json.loads(path.read_text(encoding='utf-8'))
        self.cases.get(result['case_id'])
        return result

    def result(self,ident):
        job=self.job(ident)
        if job['status']!='completed':raise CaseError('地震动结果尚未完成',409)
        return json.loads((self.root/ident/'result.json').read_text(encoding='utf-8'))

    def download(self,ident,name):
        result=self.result(ident)
        if name not in result['downloads'] or name not in {'result.json','selected-records.csv','scaled-records.zip'}:
            raise CaseError('成果文件不存在',404)
        path=self.root/ident/name
        if not path.is_file():raise CaseError('成果文件不存在',404)
        return path
