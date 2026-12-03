"""Deterministic academic exports from explicitly selected, frozen medical results.

This service never invokes the calculation or assessment functions. Reading a
historical result is independent of the case's current draft and archive state.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import uuid

from .case_service import CaseError, CaseService, VERSIONS, atomic_json, now, valid_id
from .medical_common import validate_criteria
from .medical_academic_export import export_artifacts


DOWNLOADS = ('academic-report.html', 'academic-report.docx', 'academic-report.pdf', 'facts.json')
METRICS = ('loss', 't100_days', 'all_repairs_days', 'resilience_area')


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _read(path):
    try:
        raw = path.read_bytes()
        value = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        if not isinstance(value, dict):
            raise ValueError('object expected')
        return value, hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, UnicodeError) as exc:
        raise CaseError(f'报告来源文件不存在或无效：{path.name}', 409) from exc


def _inside(root, *parts):
    root = root.resolve()
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root):
        raise CaseError('报告路径超出允许目录')
    return path


def _number(value, nullable=False):
    return nullable and value is None or type(value) in (int, float) and math.isfinite(value)


def _validate_frozen(result, assessment):
    """Reject stale or incomplete snapshots; do not repair or re-grade them."""
    config = result.get('config')
    if not isinstance(config, dict):
        raise CaseError('冻结运行配置无效，不能生成学术报告', 409)
    if (result.get('model_version') != VERSIONS['medical'] or result.get('schema_version') != 2
            or result.get('system') != 'medical' or result.get('scope') != 'recovery_only'
            or result.get('mode') != 'uncertain'
            or result.get('hospital_function_method', 'simplified') != 'simplified'
            or config.get('hospital_function_method', 'simplified') != 'simplified'):
        raise CaseError('学术报告仅支持当前 v7 医疗恢复期不确定性结果，旧结果须重新计算', 409)
    if (assessment.get('model_version') != result['model_version']
            or assessment.get('assessment_version') != 2 or assessment.get('mode') != 'uncertain'
            or assessment.get('scope') != 'recovery_only'
            or assessment.get('sample_count') != result.get('sample_count')):
        raise CaseError('所选评价版本或样本数与运行不一致', 409)
    try:
        count = result['sample_count']
        if type(count) is not int or count < 1:
            raise ValueError('样本数无效')
        criteria = assessment['criteria']
        validate_criteria(criteria)
        scenarios = result['scenarios']
        rows = assessment['rows']
        if not scenarios or len(rows) != len(scenarios):
            raise ValueError('情景数量不一致')
        config = result['config']
        for key in ('teams', 'control_days'):
            if type(config[key]) is not int or config[key] < 1:
                raise ValueError('运行参数缺失')
        if type(result['seed']) is not int:
            raise ValueError('随机种子缺失')
        if config.get('samples', count) != count or config.get('seed', result['seed']) != result['seed']:
            raise ValueError('配置与结果中的样本数或随机种子不一致')
        for scenario, row in zip(scenarios, rows):
            strategy = scenario['strategies']['importance']
            if row['scenario'] != scenario['label'] or row['strategy'] != 'importance':
                raise ValueError('评价情景或策略不匹配')
            if len(strategy['samples']) != count or len(row['samples']) != count:
                raise ValueError('逐样本记录不完整')
            mean = row['deterministic']
            if not isinstance(mean, dict) or type(mean.get('available')) is not bool:
                raise ValueError('缺少冻结的均值评价')
            if mean['available'] and (not all(_number(mean.get(k)) for k in ('rl','rt'))
                    or type(mean.get('grade')) is not int or not 1 <= mean['grade'] <= criteria['count']
                    or type(mean.get('meets_target')) is not bool):
                raise ValueError('冻结均值评价无效')
            if (len(row['counts']) != criteria['count'] or len(row['probabilities']) != criteria['count']
                    or any(type(v) is not int or v < 0 for v in row['counts'])
                    or type(row['unresolved']) is not int or row['unresolved'] < 0
                    or sum(row['counts']) + row['unresolved'] != count):
                raise ValueError('分级记录不完整')
            if any(not _number(p) or not math.isclose(p,n/count,abs_tol=1e-10)
                   for p,n in zip(row['probabilities'],row['counts'])):
                raise ValueError('分级频率与样本数不一致')
            if not _number(row['meets_target_probability']) or not 0 <= row['meets_target_probability'] <= 1:
                raise ValueError('达标频率无效')
            if not math.isclose(row['meets_target_probability'],sum(row['probabilities'][:criteria['targetGrade']]),abs_tol=1e-10):
                raise ValueError('达标频率与所选目标不一致')
            for metric in METRICS:
                if not all(_number(strategy[metric][stat], nullable=True) for stat in ('mean', 'p05', 'p95')):
                    raise ValueError('统计指标无效')
            days = strategy['days']
            if not days or any(not _number(v) or v < 0 for v in days) or days != sorted(days):
                raise ValueError('曲线时间无效')
            for key in ('curve_mean', 'curve_p05', 'curve_p95'):
                if len(strategy[key]) != len(days) or any(not _number(v) for v in strategy[key]):
                    raise ValueError('恢复曲线不完整')
            for sample in strategy['samples']:
                if (not _number(sample['loss']) or not 0 <= sample['loss'] <= 1
                        or not _number(sample['recovery_days'], nullable=True)
                        or sample['recovery_days'] is not None and sample['recovery_days'] < 0):
                    raise ValueError('逐样本指标无效')
    except (KeyError, ValueError, TypeError, IndexError, AttributeError) as exc:
        raise CaseError(f'冻结结果或评价不完整，不能生成学术报告：{exc}', 409) from exc


class AcademicReportService:
    def __init__(self, root: Path, cases: CaseService, run_store: Path):
        self.root = Path(root)
        self.cases = cases
        self.run_store = Path(run_store)

    def create(self, payload):
        if not isinstance(payload, dict) or set(payload) - {'case_id', 'run_ids', 'assessment_ids'}:
            raise CaseError('报告请求只接受 case_id、run_ids、assessment_ids')
        case_id = valid_id(payload.get('case_id'))
        run_ids, assessment_ids = payload.get('run_ids'), payload.get('assessment_ids')
        if (not isinstance(run_ids, list) or not isinstance(assessment_ids, list)
                or not 1 <= len(run_ids) <= 5 or len(run_ids) != len(assessment_ids)):
            raise CaseError('报告须指定 1 至 5 组一一对应的运行和评价 ID')
        for ident in run_ids + assessment_ids:
            valid_id(ident)
        if len(set(run_ids)) != len(run_ids):
            raise CaseError('同一报告不能重复选择运行')
        case = self.cases.get(case_id)
        if case['system'] != 'medical':
            raise CaseError('学术报告首期仅支持医疗系统')
        frozen = []
        for run_id, assessment_id in zip(run_ids, assessment_ids):
            run = self.cases.get_run(case_id, run_id)
            if run.get('status') != 'completed' or run.get('availability') != 'current':
                raise CaseError('所选运行未完成或不是当前可用的医疗模型结果', 409)
            folder = _inside(self.run_store, run_id)
            request, _ = _read(_inside(folder, 'request.json'))
            if request.get('case_id') != case_id:
                raise CaseError('运行的冻结请求不属于指定案例', 409)
            result, result_sha = _read(_inside(folder, 'result.json'))
            assessment, assessment_sha = _read(_inside(folder, f'assessment-{assessment_id}.json'))
            if (assessment.get('id') != assessment_id or assessment.get('run_id') != run_id
                    or assessment.get('case_id') != case_id):
                raise CaseError('评价 ID 不属于指定运行或案例', 409)
            _validate_frozen(result, assessment)
            metadata = result.get('metadata', {})
            if not isinstance(metadata, dict):
                raise CaseError('冻结输入元数据无效', 409)
            files = metadata.get('files', [])
            if (not files or any(not isinstance(f, dict) or not isinstance(f.get('name'), str)
                    or not isinstance(f.get('sha256'), str) or not re.fullmatch(r'[a-fA-F0-9]{64}', f['sha256']) for f in files)
                    or len({f['name'] for f in files}) != len(files)):
                raise CaseError('运行缺少完整输入文件哈希，无法固定报告来源', 409)
            input_hashes = {f['name']: f['sha256'] for f in files}
            fixed_config = {k: v for k, v in result['config'].items()
                            if k not in {'teams', 'workers', 'parallel_backend'}}
            # Same seed alone is insufficient if a result was copied or replaced.
            # Where the v7 audit is available, also compare its sampled physical state.
            audit = result.get('audit', {})
            if not isinstance(audit, dict):
                raise CaseError('冻结抽样审计记录无效', 409)
            state = {k: audit[k] for k in ('sampled_edp_sha256', 'ds', 'midr', 'departments', 'weighted_post', 'repair') if k in audit}
            state['sample_losses'] = [[s['loss'] for s in scene['strategies']['importance']['samples']]
                                      for scene in result['scenarios']]
            comparison = dict(model_version=result['model_version'], input_hashes=input_hashes,
                              source_sha256=result.get('source_sha256'), sample_count=result['sample_count'],
                              seed=result['seed'], control_days=result['config']['control_days'],
                              fixed_config=fixed_config, criteria=assessment['criteria'],
                              scenarios=[s['label'] for s in result['scenarios']], sample_state_hash=_digest(state))
            if frozen:
                mismatches = [key for key, value in comparison.items() if value != frozen[0]['comparison'][key]]
                if mismatches:
                    raise CaseError('队伍比较条件不一致，仅允许改变修复队伍数量；不一致字段：' + '、'.join(mismatches), 409)
            frozen.append(dict(run_id=run_id, assessment_id=assessment_id, result_sha256=result_sha,
                               assessment_sha256=assessment_sha, model_version=result['model_version'],
                               dataset_id=request.get('dataset'),
                               sample_count=result['sample_count'], seed=result['seed'], config=deepcopy(result['config']),
                               metadata=deepcopy(metadata), input_hashes=input_hashes,
                               assessment=deepcopy(assessment), comparison=comparison,
                               scenarios=[dict(label=s['label'], hospitals=deepcopy(s.get('hospitals', [])),
                                   metrics={k: deepcopy(s['strategies']['importance'][k]) for k in METRICS},
                                   curves={k: deepcopy(s['strategies']['importance'][k])
                                           for k in ('days', 'curve_mean', 'curve_p05', 'curve_p95')},
                                   representative=deepcopy(s['strategies']['importance'].get('representative', {})),
                                   unresolved_count=sum(v['recovery_days'] is None for v in s['strategies']['importance']['samples']),
                                   sample_count=len(s['strategies']['importance']['samples'])) for s in result['scenarios']]))
        ident = uuid.uuid4().hex
        folder = _inside(self.root, ident)
        facts = dict(schema_version=1, report_id=ident, case_id=case_id, case_name=case['name'], created_at=now(),
                     report_type='team_comparison' if len(frozen) > 1 else 'resilience_assessment',
                     narration='deterministic_template', data_provenance='legacy_unknown',
                     criteria=deepcopy(frozen[0]['assessment']['criteria']),
                     criteria_hash=_digest(frozen[0]['assessment']['criteria']), runs=frozen,
                     limitations=[
                         '输入来源按历史快照记录；现有文件没有逐字段证据，来源标记为 legacy_unknown，未进行联网核验。',
                         '本报告仅覆盖恢复期。非结构损伤影响震后即时功能，但不增加修复延迟；修复工期仅计结构修复。',
                         'P05–P95 是样本分位区间，不是均值置信区间。平均 TRT 不等于平均曲线达到 100% 的时刻。',
                         '均值指标查表等级不等于样本等级的平均值。0 与 0+ 为相同横坐标下的不同功能状态。',
                         '分级目标为所选评价的工程假设，不能直接视为通用规范限值。模型没有输入情景 PGA 时不推定 PGA。',
                         '报告固定已有结果与评价，不重新计算；人工编辑导出的文档后应另行核对，原始事实包保持不变。'])
        status = dict(id=ident, case_id=case_id, run_ids=run_ids, assessment_ids=assessment_ids,
                      status='running', created_at=facts['created_at'], links={})
        atomic_json(folder/'status.json', status)
        try:
            atomic_json(folder/'facts.json', facts)
            export_artifacts(facts, folder)
            status.update(status='completed', completed_at=now(), links={
                name: f'/api/medical/reports/{ident}/download/{name}' for name in DOWNLOADS})
            atomic_json(folder/'status.json', status)
        except Exception as exc:
            status.update(status='failed', error='报告导出失败：' + str(exc), completed_at=now())
            atomic_json(folder/'status.json', status)
            raise CaseError(status['error'], 500) from exc
        return status

    def get(self, report_id):
        valid_id(report_id)
        path = _inside(self.root, report_id, 'status.json')
        if not path.is_file():
            raise CaseError('学术报告不存在', 404)
        return _read(path)[0]

    def download(self, report_id, filename):
        valid_id(report_id)
        if filename not in DOWNLOADS:
            raise CaseError('不允许下载此报告文件', 404)
        status = self.get(report_id)
        if status['status'] != 'completed':
            raise CaseError('报告尚未成功完成', 409)
        path = _inside(self.root, report_id, filename)
        if not path.is_file():
            raise CaseError('报告文件不存在', 404)
        return path
