"""Immutable, case/run-bound OD selections and verifiable emergency inputs.

This layer persists evidence; it never recalculates routes or changes hospital
times. Old selections and validations remain readable as historical evidence,
but only the current selection and current injury input may start a new job.
"""
import base64
from collections import Counter
import copy
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import uuid

from .case_service import atomic_json, now, CaseError
from .medical_common import read_json
from .medical_emergency_od import (load_builtin, parse_od_workbook, candidate_routes,
                                   validate_payload, STATUSES)
from .medical_enhancement_models import base_arrays, prepare_emergency, OD_INPUT_VERSIONS


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ident(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{32}',value):
        raise ValueError('案例、基准、OD 或校验编号无效')
    return value


def read(path):
    return read_json(Path(path))


def state_counts(statuses):
    c=Counter(x for row in statuses for x in row)
    return dict(points=len(statuses),destinations=len(statuses[0]) if statuses else 0,
        pairs=sum(c.values()),unavailable=sum(v for k,v in c.items() if k!='reachable'),
        **{s:c.get(s,0) for s in STATUSES})


def hospital_source(metadata, baseline_sha):
    files={f['name']:f['sha256'] for f in metadata.get('files',[])}
    value=dict(kind='original_hospital_table',source_label='当前基准原需求点→医院输入表',
        time_unit='min',files=files,unchanged=True,
        travel_matrix_sha256=digest(metadata['travel_times']),baseline_sha256=baseline_sha)
    value['version']=digest(value)
    return value


class EmergencyODWorkflow:
    def __init__(self, service):
        self.service=service
        self.root=service.root/'emergency-od'

    def source(self, case_id, run_id, writable=False):
        ident(case_id);ident(run_id)
        case,result,path=self.service.source(case_id,run_id,writable)
        binding=dict(case_id=case_id,baseline_run_id=run_id,dataset_id=case.get('dataset_id'),
            baseline_sha256=file_digest(path),metadata_sha256=digest(result['metadata']))
        return case,result,binding

    def state_path(self, binding):
        return self.root/'selections'/binding['case_id']/(binding['baseline_run_id']+'.json')

    def state(self, binding):
        p=self.state_path(binding)
        return read(p) if p.exists() else None

    def active(self, binding, case, metadata, *, verify_source=True):
        state=self.state(binding)
        if not state or state.get('binding')!=binding:return None
        p=self.root/'items'/(ident(state.get('od_id'))+'.json')
        if file_digest(p)!=state.get('entry_sha256'):
            raise CaseError('OD 保存内容已改变，原校验失效，请重新选择或上传',409)
        entry=read(p)
        if entry.get('binding')!=binding:raise CaseError('OD 不属于当前案例或基准版本',409)
        data=validate_payload(entry['payload'])
        if data['kind']=='builtin' and verify_source:
            fresh=load_builtin(case,metadata)
            if fresh['version']!=data['version']:
                raise CaseError('内置 OD 来源版本已改变，须重新加载并校验',409)
        if data['kind']=='custom':
            raw_path=self.root/'items'/(entry['id']+'.xlsx')
            if file_digest(raw_path)!=entry.get('raw_sha256'):
                raise CaseError('自定义 OD 原始文件校验失败，请重新上传',409)
        return entry

    @staticmethod
    def public(entry):
        return dict(**entry['payload'],id=entry['id'],name=entry['name'],created_at=entry['created_at'],
            baseline_run_id=entry['binding']['baseline_run_id'])

    def store(self, binding, data, name, raw=None):
        key=uuid.uuid4().hex
        entry=dict(id=key,binding=binding,payload=validate_payload(data),
            name=str(name)[:200],created_at=now())
        p=self.root/'items'/(key+'.json');p.parent.mkdir(parents=True,exist_ok=True)
        if raw is not None:
            entry['raw_sha256']=hashlib.sha256(raw).hexdigest()
            (self.root/'items'/(key+'.xlsx')).write_bytes(raw)
        atomic_json(p,entry)
        atomic_json(self.state_path(binding),dict(binding=binding,od_id=key,entry_sha256=file_digest(p)))
        # Existing injury/candidate data and resources are untouched; validation
        # against an earlier selection is no longer current.
        drafts=self.service.drafts(binding['case_id'],binding['baseline_run_id'])
        emergency=drafts.get('emergency',{})
        emergency.update(od_id=key,od_version=data['version'],updated_at=now())
        emergency.pop('validation_id',None);emergency.pop('validation_sha256',None)
        drafts['emergency']=emergency
        atomic_json(self.service.draft_path(binding['case_id'],binding['baseline_run_id']),drafts)
        return entry

    def context(self, case_id, run_id):
        case,result,binding=self.source(case_id,run_id)
        hs=hospital_source(result['metadata'],binding['baseline_sha256'])
        builtin=None;error=None
        try:builtin=load_builtin(case,result['metadata'])
        except (ValueError,OSError,KeyError) as exc:error=str(exc)
        with self.service.lock:
            old=self.state(binding)
            try:entry=self.active(binding,case,result['metadata'])
            except (ValueError,OSError,KeyError,CaseError) as exc:
                return dict(available=False,selected=None,builtin_available=builtin is not None,
                    error=str(exc),hospital_source=hs,capabilities={'directed_od':True})
            # GET may initialize a verified built-in once. An obsolete binding
            # is not silently replaced; the operator must make a fresh choice.
            if entry is None and old is None and builtin is not None and case.get('status')!='archived':
                _,_,latest=self.source(case_id,run_id,True)
                if latest!=binding:raise CaseError('案例输入在加载中改变，请刷新后重试',409)
                entry=self.store(binding,builtin,builtin['source_label'])
            if old is not None and old.get('binding')!=binding:
                error='案例或基准版本已改变，旧 OD 与校验失效，请重新选择'
        return dict(available=entry is not None,selected=self.public(entry) if entry else None,
            builtin_available=builtin is not None,error=error if entry is None else None,
            hospital_source=hs,capabilities={'directed_od':True})

    def select(self, payload):
        case_id,run_id=payload['case_id'],payload['baseline_run_id']
        case,result,binding=self.source(case_id,run_id,True)
        if 'expected_od_id' not in payload:raise ValueError('缺少当前 OD 选择版本，请刷新后重试')
        expected=payload['expected_od_id']
        if expected is not None:ident(expected)
        mode=payload.get('mode');raw=None
        if mode=='builtin':
            data=load_builtin(case,result['metadata']);name=data['source_label']
        elif mode=='custom':
            content=payload.get('content','')
            if not isinstance(content,str) or len(content)>17*1024*1024:raise ValueError('OD 工作簿内容无效或超过12MB')
            raw=base64.b64decode(content,validate=True)
            data=parse_od_workbook(raw,case,result['metadata'],payload.get('confirmed_case_id'))
            name=payload.get('name','自定义需求点间 OD.xlsx')
        else:raise ValueError('请选择内置 OD 或明确绑定当前案例的自定义工作簿')
        with self.service.lock:
            _,_,latest=self.source(case_id,run_id,True)
            if binding!=latest:raise CaseError('案例输入在上传中改变，请刷新后重试',409)
            state=self.state(binding)
            current=state.get('od_id') if state and state.get('binding')==binding else None
            if expected!=current:raise CaseError('OD 已被另一次选择替换；本次迟到上传未覆盖新版本，请刷新',409)
            entry=self.store(binding,data,name,raw)
        return dict(available=True,selected=self.public(entry),
            builtin_available=data['kind']=='builtin' or bool(data.get('source_slug')),
            hospital_source=hospital_source(result['metadata'],binding['baseline_sha256']),
            capabilities={'directed_od':True},error=None)

    def input(self, binding, data_id, *, require_current=True):
        p=self.service.root/'inputs'/(ident(data_id)+'.json');entry=read(p)
        if (entry.get('case_id'),entry.get('baseline_run_id'),entry.get('stage'))!=(binding['case_id'],binding['baseline_run_id'],'emergency'):
            raise ValueError('伤员与候选输入不属于当前案例和基准运行')
        if entry['data'].get('input_version') not in OD_INPUT_VERSIONS:
            raise ValueError('请使用当前独立 OD 模式重新导入原伤员比例或人数与候选点表')
        if require_current and self.service.drafts(binding['case_id'],binding['baseline_run_id']).get('emergency',{}).get('data_id')!=data_id:
            raise CaseError('伤员与候选文件已替换，旧校验失效，请重新校验',409)
        return entry,file_digest(p)

    def selected(self, payload, case, result, binding):
        entry=self.active(binding,case,result['metadata'])
        if entry is None:raise CaseError('当前案例尚无有效 OD，请选择并校验',409)
        if (entry['id'],entry['payload']['version'])!=(payload.get('od_id'),payload.get('od_version')):
            raise CaseError('OD 选择或版本已改变，旧校验失效，请重新校验',409)
        return entry

    def validate(self, payload):
        case_id,run_id=payload['case_id'],payload['baseline_run_id']
        case,result,binding=self.source(case_id,run_id,True)
        with self.service.lock:
            entry=self.selected(payload,case,result,binding)
            decision,decision_sha=self.input(binding,payload.get('data_id'))
            # Revalidating identical immutable evidence preserves its identity.
            # selected() above still rechecks the original source before reuse.
            draft=self.service.drafts(case_id,run_id).get('emergency',{})
            previous=draft.get('validation_id')
            if isinstance(previous,str) and re.fullmatch('[a-f0-9]{32}',previous):
                previous_path=self.root/'validations'/(previous+'.json')
                if previous_path.exists() and file_digest(previous_path)==draft.get('validation_sha256'):
                    saved=read(previous_path)
                    expected=(binding,decision['id'],decision_sha,entry['id'],entry['payload']['version'])
                    actual=tuple(saved.get(k) for k in ('binding','data_id','decision_input_sha256','od_id','od_version'))
                    if actual==expected:return saved
            data=copy.deepcopy(decision['data']);od=entry['payload']
            times,statuses=candidate_routes(od,data['candidates'])
            data.update(travel=times,travel_status=statuses)
            prepared=prepare_emergency(data,base_arrays(result),dict(hours=72,demand_cv=.1,demand_seed=result['seed']))
            excluded=prepared.get('excluded_isolated_sites',[])
            counts=state_counts(statuses)
            checklist=copy.deepcopy(od['validation_rows'])+[
                dict(check='candidate_columns',status='pass',message=f"保留全部{len(times)}个需求起点，读取{len(data['candidates'])}个候选列"),
                dict(check='isolated_sites',status='warning' if excluded else 'pass',message=(
                    '无其他需求点可到达，退出临时点选址（需求仍保留）：'+ '、'.join(excluded)
                    if excluded else '所有候选临时点均可从至少一个其他需求点到达')),
                dict(check='hospital_default',status='pass',message='既有需求→医院时间保留原输入表，未被 OSM 或自定义 OD 替换'),
                dict(check='candidate_unavailable',status='warning' if counts['unavailable'] else 'pass',message=f"候选关系中{counts['unavailable']}对不可分配；无路、未吸附、未填、未确认分别记录"),
                dict(check='time_basis',status='warning',message='分钟基准时间；未计实际震损与拥堵，不代表震后通行路径')]
            hs=hospital_source(result['metadata'],binding['baseline_sha256'])
            temporary={k:od.get(k) for k in ('kind','version','source_label','source_snapshot','source_sha256',
                'time_basis','binding_basis','time_unit','distance_definition','limitations')}
            key=uuid.uuid4().hex
            routing=dict(case_id=case_id,case_name=case['name'],baseline_run_id=run_id,data_id=decision['id'],
                od_id=entry['id'],od_version=od['version'],validation_id=key,hospital_source=hs,
                temporary_source=temporary,counts=od['counts'],candidate_counts=counts,
                traffic_state=od['time_basis'],access_assumption='按来源接入定义；保留真实零值，所有非可达状态禁止分配',
                thresholds_min=dict(light=30,moderate=15,severe=10),threshold_comparison='<=',time_unit='min')
            rows=[dict(origin_id=od['ids'][i],destination_id=str(site['id']),minutes=times[i][j],status=statuses[i][j])
                for i in range(len(times)) for j,site in enumerate(data['candidates'])]
            value=dict(validation_id=key,binding=binding,data_id=decision['id'],decision_input_sha256=decision_sha,
                od_id=entry['id'],od_version=od['version'],counts=od['counts'],candidate_counts=counts,
                checklist=checklist,hospital_source=hs,temporary_source=temporary,routing=routing,
                candidate_rows=rows,created_at=now())
            path=self.root/'validations'/(key+'.json');atomic_json(path,value)
            drafts=self.service.drafts(case_id,run_id)
            drafts['emergency'].update(validation_id=key,validation_sha256=file_digest(path),updated_at=now())
            atomic_json(self.service.draft_path(case_id,run_id),drafts)
            return value

    def resolve(self, payload, *, writable=True):
        """Recheck active versions and return a frozen candidate routing snapshot."""
        case,result,binding=self.source(payload['case_id'],payload['baseline_run_id'],writable)
        with self.service.lock:
            entry=self.selected(payload,case,result,binding)
            decision,decision_sha=self.input(binding,payload.get('data_id'))
            key=ident(payload.get('validation_id'));p=self.root/'validations'/(key+'.json')
            draft=self.service.drafts(binding['case_id'],binding['baseline_run_id']).get('emergency',{})
            if draft.get('validation_id')!=key or not p.exists() or draft.get('validation_sha256')!=file_digest(p):
                raise CaseError('校验清单已失效或内容改变，请重新校验',409)
            validation=read(p)
            expected=(binding,decision['id'],decision_sha,entry['id'],entry['payload']['version'])
            actual=tuple(validation.get(k) for k in ('binding','data_id','decision_input_sha256','od_id','od_version'))
            if actual!=expected:raise CaseError('案例、医院基准、伤员输入或 OD 版本变化，请重新校验',409)
            data=copy.deepcopy(decision['data'])
            times,statuses=candidate_routes(entry['payload'],data['candidates'])
            data.update(travel=times,travel_status=statuses,routing=validation['routing'])
            return data,validation

    @staticmethod
    def csv_bytes(rows, routing=None):
        stream=io.StringIO(newline='');writer=csv.writer(stream)
        writer.writerow(['出发需求点ID','目的需求点ID','分钟（空白为不可用）','状态',
            '案例ID','基准运行ID','伤员输入ID','OD编号','OD版本','校验编号'])
        proof=routing or {}
        for r in rows:
            # IDs are restricted by the OD parser; quote formula-leading text
            # for spreadsheet opening without changing the JSON source IDs.
            def safe(v):return "'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v
            writer.writerow([safe(r['origin_id']),safe(r['destination_id']),r['minutes'],r['status'],
                *[proof.get(k,'') for k in ('case_id','baseline_run_id','data_id','od_id','od_version','validation_id')]])
        return stream.getvalue().encode('utf-8-sig')

    def download(self, query):
        case,result,binding=self.source(query['case_id'],query['baseline_run_id'])
        entry=self.active(binding,case,result['metadata'])
        if entry is None or entry['id']!=query.get('od_id'):raise CaseError('OD 选择已变化，请刷新后下载',409)
        if query.get('validation_id'):
            validation=read(self.root/'validations'/(ident(query['validation_id'])+'.json'))
            if validation.get('binding')!=binding or validation.get('od_id')!=entry['id']:
                raise CaseError('校验清单不属于当前 OD',409)
            _,validation=self.resolve(dict(case_id=binding['case_id'],baseline_run_id=binding['baseline_run_id'],
                data_id=validation['data_id'],od_id=entry['id'],od_version=entry['payload']['version'],
                validation_id=validation['validation_id']),writable=False)
            return self.csv_bytes(validation['candidate_rows'],validation['routing'])
        od=entry['payload']
        rows=[dict(origin_id=a,destination_id=b,minutes=od['times'][i][j],status=od['statuses'][i][j])
            for i,a in enumerate(od['ids']) for j,b in enumerate(od['ids'])]
        return self.csv_bytes(rows,dict(**binding,od_id=entry['id'],od_version=od['version']))

    def result_validity(self, result):
        routing=result.get('routing') or {}
        if not routing.get('od_id'):return None
        try:
            self.resolve(dict(case_id=routing['case_id'],baseline_run_id=routing['baseline_run_id'],
                data_id=routing['data_id'],od_id=routing['od_id'],od_version=routing['od_version'],
                validation_id=routing['validation_id']),writable=False)
            return dict(current=True)
        except (ValueError,OSError,KeyError,CaseError) as exc:
            return dict(current=False,reason=str(exc))
