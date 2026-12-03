"""Bind conversation tools to the same checked services used by the platform UI."""
from copy import deepcopy
import hashlib
import json
from .case_service import CaseError, request_hash, valid_id
from .medical_faulttree_service import MODEL_VERSION

_LATEST = object()

def context(case_id, run_id=_LATEST):
    from . import server
    cases=server.get_case_service()
    with cases.lock:
        case=cases.get(case_id)
        if case['system']!='medical':raise CaseError('对话计算目前支持医疗案例')
        dataset=case.get('dataset_id')
        if not dataset or dataset=='resource-example':raise CaseError('请先为医疗案例接入当前模型的四个输入工作簿',409)
        source=server.dataset_path(dataset)
        metadata=server.describe_dataset(source)
        hashes={name:hashlib.sha256((source/'模型文件'/name).read_bytes()).hexdigest() for name in server.FILES}
        settings=deepcopy(case.get('settings',{}))
        config={'mode':'uncertain','samples':1000,'seed':0,'teams':3,'control_days':500,'workers':0,'strategy':'importance','idr_unit':'ratio','method_confirmed':False}
        config.update({k:v for k,v in settings.items() if k in config or k=='accept_legacy_mapping'})
        criteria=deepcopy(settings.get('criteria') or server.DEFAULT_CRITERIA)
        chosen=case.get('latest_run_id') if run_id is _LATEST else run_id
        output={'case_id':case_id,'dataset_id':dataset,'model_version':MODEL_VERSION,'config':config,'criteria':criteria,
                'input_hashes':hashes,'read_only':case['status']=='archived','run_id':chosen,'assessment_id':None,
                'hospital_count':metadata.get('hospital_count'),'node_count':metadata.get('node_count'),
                'warnings':metadata.get('warnings',[]),'result_summary':None}
        output['context_version']=request_hash({'dataset':dataset,'model':MODEL_VERSION,'hashes':hashes,'settings':settings})
        if chosen:
            run=cases.get_run(case_id,chosen)
            output['run_status']=run['status']
            output['run_available']=run.get('availability')=='current'
            if run.get('availability')=='current' and run['status']=='completed':
                result=json.loads((server.STORE/chosen/'result.json').read_text(encoding='utf-8'))
                r=result['scenarios'][0]['strategies']['importance']
                output['result_summary']={'run_id':chosen,'sample_count':result.get('sample_count'),
                    'loss':r.get('loss'),'recovery_days':r.get('t100_days'),'all_repairs_days':r.get('all_repairs_days'),
                    'resilience_area':r.get('resilience_area')}
                assessments=sorted((server.STORE/chosen).glob('assessment-*.json'),key=lambda p:p.stat().st_mtime_ns)
                if assessments:
                    assessment=json.loads(assessments[-1].read_text(encoding='utf-8'))
                    if assessment.get('run_id')==chosen and assessment.get('case_id')==case_id:
                        output['assessment_id']=assessment.get('id')
        return output

def run(case_id, config, idempotency_key, expected_context):
    from . import server
    cases=server.get_case_service()
    with cases.lock:
        cases.require_writable(case_id,'medical')
        current=context(case_id)
        if not isinstance(expected_context,dict) or expected_context.get('case_id')!=case_id or any(
            expected_context.get(k)!=current.get(k) for k in ('dataset_id','model_version','input_hashes','context_version')):
            raise CaseError('案例输入或草稿参数已改变，请重新读取当前案例后提交',409)
        allowed={'mode','samples','seed','teams','control_days','workers','strategy','idr_unit','method_confirmed','accept_legacy_mapping'}
        if not isinstance(config,dict) or set(config)-allowed:raise CaseError('包含当前医疗模型不支持的计算参数')
        body={'case_id':case_id,'system':'medical','dataset':current['dataset_id'],**deepcopy(config)}
        # Validate before reserving a new immutable run, exactly as the UI does.
        response,_=server.submit_job('medical',body,idempotency_key)
        return response

def status(run_id):
    from . import server
    valid_id(run_id)
    path=server.STORE/run_id/'status.json'
    if not path.is_file():raise CaseError('计算任务不存在',404)
    return json.loads(path.read_text(encoding='utf-8'))

def assess(case_id, run_id, criteria):
    from . import server
    cases=server.get_case_service()
    with cases.lock:
        cases.get_run(case_id,run_id)
        return server.save_assessment('medical',run_id,criteria)

def report(case_id, run_ids, assessment_ids):
    from . import server
    return server.get_academic_report_service().create({'case_id':case_id,'run_ids':run_ids,'assessment_ids':assessment_ids})

def actions():
    return {'context':context,'run':run,'status':status,'assess':assess,'report':report}
