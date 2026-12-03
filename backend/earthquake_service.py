"""Case-bound earthquake fields; site intensity never substitutes for hospital EDP."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import uuid
import zipfile

import numpy as np
import pandas as pd

from .case_service import CaseError, atomic_json, now, valid_id
from .fortification.matcher import connect, _rule, site_factor, match_parameters
from .medical_faulttree_service import load_data as load_medical
from .road_service import load_data as load_road, describe_dataset as describe_road
from .building_service import load_data as load_buildings, describe_dataset as describe_buildings, SCENE_FILE as BUILDING_SCENE_FILE

MODELS = Path(__file__).with_name('earthquake_models')
VERSION = 'earthquake-fields-v3'
SOURCE = json.loads((MODELS / 'provenance.json').read_text(encoding='utf-8'))


def number(value, name, low, high):
    if isinstance(value, bool):
        raise ValueError(name + '必须是数值')
    try:
        value = float(value)
    except (ValueError, TypeError):
        raise ValueError(name + '必须是数值')
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{name}须在 {low:g}～{high:g} 之间')
    return value


def integer(value, name, low, high):
    result = number(value, name, low, high)
    if result != int(result):
        raise ValueError(name + '必须是整数')
    return int(result)


def capabilities():
    from .medical_motion_selection import runtime_capabilities
    selection_runtime = runtime_capabilities()
    matlab_path = shutil.which('matlab')
    if not matlab_path:
        installed = Path('D:/Program Files/MATLAB/R2023a/bin/matlab.exe')
        matlab_path = str(installed) if installed.is_file() else None
    return {
        'version': VERSION,
        'uniform': {'available': True, 'direct_input_available': True,
                    'direct_parameters': {'pga_g': [.001, 3], 'pgv_cm_s': [.001, 1000]},
                    'site_classes': ['I0', 'I1', 'II', 'III', 'IV'],
                    'hazard_levels': ['frequent', 'basic', 'rare'],
                    'default_factors': {'frequent': 1 / 3, 'basic': 1, 'rare': 2},
                    'interpolation': '在目标水准Ⅱ类 PGA 处对 Fa 分段线性插值；采用用户表默认研究系数，可修改并记录依据。'},
        'attenuation': {'available': True, 'max_sites': 500,
                        'parameters': {'magnitude': [0.1, 10], 'longitude': [-180, 180],
                                       'latitude': [-85, 85], 'depth_km': [.1, 60], 'fault_type': [1, 2, 3],
                                       'strike': [0, 360], 'vs30': [50, 3000],
                                       'field_mode': ['median', 'sample'], 'seed': [0, 2147483647]},
                        'defaults': {'magnitude': 7, 'longitude': 118.2, 'latitude': 39.6, 'depth_km': 10,
                                     'fault_type': 1, 'strike': 30, 'vs30': 360,
                                     'field_mode': 'median', 'seed': 0},
                        'source': SOURCE['attenuation'],
                        'scope': '用户提供的经验模型；输入边界为数值检查，不代表模型适用性校核。'},
        'selection': {**selection_runtime, 'preparation_available': True,
                      'supported_systems': ['medical'], 'status': 'executable' if selection_runtime['available'] else 'runtime_unavailable',
                      'matlab_detected': bool(matlab_path), 'matlab_path': matlab_path,
                      'matlab_runtime_verified': False, 'octave_detected': bool(shutil.which('octave')),
                      'waveforms_available': False, 'waveform_matching_available': False,
                      'conditional_spectrum_matching_available': selection_runtime['available'],
                      'waveform_processing_available': True, 'raw_records_required': True,
                      'execution_endpoint': '/api/earthquake/motion-jobs',
                      'execution_parameters': ['record_count', 'conditioning_period_s', 'max_scale', 'seed',
                                               'magnitude', 'distance_km', 'vs30', 'epsilon', 'damping_ratio',
                                               'target_pga_g', 'use_variance', 'period_min_s', 'period_max_s'],
                      'parameters': ['record_count', 'conditioning_period_s', 'max_scale', 'seed',
                                     'magnitude', 'distance_km', 'vs30', 'epsilon', 'damping_ratio',
                                     'target_pga_g', 'target_spectrum', 'notes'],
                      'source': SOURCE['selection'],
                      'message': '执行原条件谱匹配选波算法的 Python 移植版，输出记录、系数和谱误差；上传对应原始加速度文件后可调幅并复算反应谱。原 MATLAB 批处理未通过运行验证。'},
        'medical_compute_scope': '场地 PGA/PGV 记录仅用于场景与后续选波；当前医疗模型仍读取已上传楼层 EDP。',
        'road_compute_scope': '按组件生成 PGA 场景表后可供道路模型计算；PGV 不替代道路 RGD。',
        'buildings_compute_scope': '按建筑位置生成 PGA 场景表，作为既有建筑群特征模型输入；不生成结构时程或楼层 EDP。',
    }


def uniform(payload):
    """Reproduce the supplied workbook: hazard multiplier first, site Fa second."""
    if payload.get('input_mode') == 'direct':
        pga = number(payload.get('pga_g'), '统一 PGA(g)', .001, 3)
        pgv = None if payload.get('pgv_cm_s') is None else number(payload['pgv_cm_s'], '统一 PGV(cm/s)', .001, 1000)
        return {'status':'computed', 'version':VERSION, 'input_mode':'direct', 'pga_g':pga,
                'pgv_cm_s':pgv, 'trace':['用户直接输入统一 PGA；不进行设防插值或场地放大。']}
    matched = None
    if payload.get('location_request') is not None:
        matched = match_parameters(payload['location_request'])
        if not matched.get('parameters'):
            return {'status': matched['status'], 'match': matched, 'pga_g': None}
        basic = matched['parameters']['basic_pga_ii_g']
    else:
        basic = number(payload.get('basic_pga_g'), 'Ⅱ类基本 PGA(g)', 0.001, 3)
    cls = payload.get('site_class', 'II')
    if cls not in {'I0', 'I1', 'II', 'III', 'IV'}:
        raise ValueError('场地类别须为 I0、I1、II、III 或 IV')
    level = payload.get('hazard_level', 'basic')
    defaults = {'frequent': 1 / 3, 'basic': 1., 'rare': 2.}
    if level not in defaults:
        raise ValueError('地震水准须为 frequent、basic 或 rare')
    factor = number(payload.get('hazard_factor', defaults[level]), '地震水准系数', 0.01, 10)
    if level == 'basic' and factor != 1:
        raise ValueError('基本地震水准的系数须为 1')
    sources = []
    with connect() as db:
        rule = _rule(db, 'site_fa', sources)
    target_ii = basic * factor
    fa = site_factor(target_ii, cls, rule)
    return {'status': 'computed', 'version': VERSION, 'basic_pga_g': basic,
            'hazard_level': level, 'hazard_factor': factor, 'site_class': cls,
            'target_pga_ii_g': target_ii, 'fa': fa, 'pga_g': target_ii * fa,
            'match': matched, 'sources': sources,
            'trace': ['目标水准Ⅱ类 PGA = Ⅱ类基本 PGA × 所选水准系数',
                      '按目标水准Ⅱ类 PGA 对附录 E 的 Fa 节点分段线性插值，区间外取端点',
                      '场地 PGA = 目标水准Ⅱ类 PGA × Fa'],
            'notes': ['默认多遇 1/3、罕遇 2 来自用户情景表的选值设置，罕遇 2 不是规范唯一取值。',
                      '所在地表参数不代表整个行政区；场地类别需有项目依据。'],
            'source_workbook': SOURCE['source_root'] + '/1-设计地震动参数/GB18306全国PGA情景表_五类场地_三水准.xlsx'}


class EarthquakeService:
    def __init__(self, root, cases, medical_resolver, road_resolver, road_uploads, validate_xlsx,
                 building_resolver=None, building_uploads=None):
        self.root = Path(root)
        self.cases = cases
        self.medical_resolver = medical_resolver
        self.road_resolver = road_resolver
        self.road_uploads = Path(road_uploads)
        self.validate_xlsx = validate_xlsx
        self.building_resolver = building_resolver
        self.building_uploads = Path(building_uploads) if building_uploads is not None else None

    def context(self, payload, system=None):
        case = self.cases.require_writable(payload.get('case_id'), system)
        key = payload.get('dataset_id', case.get('dataset_id'))
        if not key or key != case.get('dataset_id'):
            raise CaseError('场景数据集须与当前案例绑定的数据集一致；请先保存数据接入', 409)
        resolvers = {'medical': self.medical_resolver, 'road': self.road_resolver, 'buildings': self.building_resolver}
        if case['system'] not in resolvers:
            raise CaseError('该工程系统尚未接入地震场景')
        resolver = resolvers[case['system']]
        if resolver is None:
            raise CaseError('该工程系统的地震场景数据服务尚未配置', 503)
        return case, key, Path(resolver(key))

    def receivers(self, case, source):
        if case['system'] == 'road':
            data = load_road(source)['components']
            ids, coords = [str(int(x)) for x in data['ids']], np.column_stack((data['lon'], data['lat']))
        elif case['system'] == 'medical':
            data = load_medical(source)
            ids, coords = data['ids'], data['coords']
        elif case['system'] == 'buildings':
            buildings = load_buildings(source)['buildings']
            ids = [str(building['id']) for building in buildings]
            coords = np.array([[building['longitude'], building['latitude']] for building in buildings])
        else:
            raise CaseError('该工程系统尚未接入地震场景')
        if not 1 <= len(ids) <= 500:
            raise ValueError('场点数量须为 1～500；更大区域请分批处理')
        if not np.isfinite(coords).all() or (np.abs(coords[:, 0]) > 180).any() or (np.abs(coords[:, 1]) > 85).any():
            raise ValueError('场点经纬度无效，请检查基础信息')
        return ids, coords

    def save_field(self, case, key, records, method, parameters, provenance, **extra):
        ident = uuid.uuid4().hex
        folder = self.root / ident
        folder.mkdir(parents=True)
        geojson = {'type': 'FeatureCollection', 'features': [
            {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [r['longitude'], r['latitude']]},
             'properties': {k: v for k, v in r.items() if k not in {'longitude', 'latitude'}}} for r in records]}
        result = {'scenario_id': ident, 'version': VERSION, 'case_id': case['id'], 'system': case['system'],
                  'base_dataset_id': key, 'created_at': now(), 'method': method, 'parameters': parameters,
                  'records': records, 'geojson': geojson, 'provenance': provenance,
                  'compute_scope': {'medical': 'site_motion_only', 'road': 'road_component_intensity',
                                    'buildings': 'feature_model_input'}[case['system']],
                  'downloads': {name: f'/api/earthquake/scenarios/{ident}/{name}' for name in
                                ('result.json', 'field.csv', 'field.geojson')}, **extra}
        atomic_json(folder / 'field.geojson', geojson)
        with (folder / 'field.csv').open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)
        atomic_json(folder / 'result.json', result)
        return result

    def clone_road(self, source, raw):
        self.validate_xlsx(raw)
        # Validate duplicate/invalid PGA rows before the existing full component coverage check.
        frame = pd.read_excel(io.BytesIO(raw))
        keys = {str(c).strip().lower(): c for c in frame.columns}
        cid = next((v for k, v in keys.items() if '组件编号' in k or 'component' in k or k == 'id'), None)
        pga = next((v for k, v in keys.items() if 'pga' in k), None)
        if cid is None or pga is None or frame.empty:
            raise ValueError('道路地震场景表须包含组件编号和 PGA(g)')
        seen = set()
        for _, row in frame.iterrows():
            ident = integer(row[cid], '组件编号', 0, 2147483647)
            if ident in seen:
                raise ValueError(f'道路场景组件编号重复：{ident}')
            seen.add(ident)
            number(row[pga], 'PGA(g)', 0.000001, 10)
        key = uuid.uuid4().hex
        folder = self.road_uploads / key
        model = source / '模型文件' if (source / '模型文件').is_dir() else source
        shutil.copytree(model, folder / '模型文件')
        (folder / '模型文件' / '道路地震场景输入.xlsx').write_bytes(raw)
        metadata = describe_road(folder)
        return key, metadata

    def clone_buildings(self, source, raw):
        if self.building_uploads is None:
            raise CaseError('建筑群场景数据存储尚未配置', 503)
        self.validate_xlsx(raw)
        data = load_buildings(source)
        key = uuid.uuid4().hex
        folder = self.building_uploads / key
        model = folder / '模型文件'
        model.mkdir(parents=True)
        # Materialize every resolved workbook, including fallback parameter tables.
        # The new scenario owns its inputs; source cases and default tables stay unchanged.
        for name, file in data['files'].items():
            if name != BUILDING_SCENE_FILE:
                shutil.copy2(file, model / name)
        (model / BUILDING_SCENE_FILE).write_bytes(raw)
        metadata = describe_buildings(folder)
        return key, metadata

    def upload(self, payload):
        case, key, source = self.context(payload, 'road')
        item = payload.get('file')
        if not isinstance(item, dict) or not str(item.get('name', '')).lower().endswith('.xlsx'):
            raise ValueError('请上传道路地震场景 xlsx 表')
        try:
            raw = base64.b64decode(item.get('content', ''), validate=True)
        except (ValueError, TypeError):
            raise ValueError('场景表不是有效的 Base64 文件')
        new_key, metadata = self.clone_road(source, raw)
        data = load_road(self.road_resolver(new_key))
        has_rgd = any('rgd' in str(c).strip().lower() for c in pd.read_excel(io.BytesIO(raw), nrows=0).columns)
        rgd_origin = 'uploaded_column' if has_rgd else 'pga_proxy_existing_road_model'
        records = [dict(id=str(int(ident)), longitude=float(data['components']['lon'][i]),
                        latitude=float(data['components']['lat'][i]), **data['scenario']['values'][int(ident)],
                        road_rgd_source=rgd_origin)
                   for i, ident in enumerate(data['components']['ids'])]
        return self.save_field(case, key, records, 'uploaded_component_field', {},
                               {'filename': Path(item['name']).name, 'sha256': hashlib.sha256(raw).hexdigest(),
                                'rgd_input_origin': rgd_origin, 'rgd_proxy_used': not has_rgd,
                                'rgd_note': ('RGD 来自上传列；本平台不据此认定为实测值。' if has_rgd else
                                             '原表未提供 RGD；导出数值沿用既有道路模型的 PGA 数值代理规则，不是测得位移，也不是由 PGV 推导。')},
                               id=new_key, dataset_id=new_key, metadata=metadata)

    def generate(self, payload):
        try:
            from .earthquake_models import provided_attenuation as attenuation
        except ImportError as exc:
            raise ValueError('原地震动模型依赖未就绪：需要 geographiclib；统一场景和场景文件上传仍可使用') from exc
        case, key, source = self.context(payload)
        ids, coords = self.receivers(case, source)
        p = payload.get('parameters', {})
        if not isinstance(p, dict):
            raise ValueError('parameters 须为对象')
        expected = {'magnitude', 'longitude', 'latitude', 'depth_km', 'fault_type', 'strike', 'vs30', 'field_mode', 'seed'}
        if set(p) - expected:
            raise ValueError('未知衰减参数：' + ', '.join(sorted(set(p) - expected)))
        limits = {'magnitude': (0.1, 10), 'longitude': (-180, 180), 'latitude': (-85, 85),
                  'strike': (0, 360), 'vs30': (50, 3000)}
        config = {name: number(p.get(name), name, *bounds) for name, bounds in limits.items()}
        if 'depth_km' in p:
            config['depth_km'] = number(p['depth_km'], '震源深度(km)', .1, 60)
        config['fault_type'] = integer(p.get('fault_type', 1), '断层类型', 1, 3)
        config['seed'] = integer(p.get('seed', 0), '随机种子', 0, 2147483647)
        config['field_mode'] = p.get('field_mode', 'median')
        if config['field_mode'] not in {'median', 'sample'}:
            raise ValueError('场类型须为 median 或 sample')
        with np.errstate(all='raise'):
            try:
                outputs = np.asarray([attenuation.calculate(config['magnitude'], config['longitude'],
                    config['latitude'], config['fault_type'], config['strike'], lon, lat, config['vs30'],
                    **({'depth_km':config['depth_km']} if 'depth_km' in config else {}))
                    for lon, lat in coords], dtype=float)
            except (FloatingPointError, ZeroDivisionError, OverflowError) as exc:
                raise ValueError('指定震源与场点组合导致原模型数值失败，请检查参数和适用范围') from exc
        if not np.isfinite(outputs).all():
            raise ValueError('用户衰减模型产生非有限值，请核查模型适用范围')
        pga, pgv = np.exp(outputs[:, 0]), np.exp(outputs[:, 3])
        if config['field_mode'] == 'sample':
            rng = np.random.default_rng(config['seed'])
            corr = attenuation.correlation_model(attenuation.compute_distance_matrix(coords))
            fields = []
            for offset in (0, 3):
                sigma = outputs[:, offset + 2]
                covariance = corr * np.outer(sigma, sigma)
                residual_intra = rng.multivariate_normal(np.zeros(len(ids)), covariance, check_valid='raise')
                # Preserve the provided program's per-site inter-event draws, and disclose this choice.
                residual_inter = rng.normal(0, outputs[:, offset + 1])
                fields.append(np.exp(outputs[:, offset] + residual_intra + residual_inter))
            pga, pgv = fields
        if not np.isfinite(pga).all() or not np.isfinite(pgv).all() or (pga <= 0).any() or (pgv <= 0).any():
            raise ValueError('生成场强无效，请核查参数')
        coincident_sites = 0
        if case['system'] == 'buildings':
            # Building input resolves PGA by nearest coordinates. Coincident buildings
            # must therefore share the same field value, including sampled fields.
            first_at_site = {}
            for i, coordinate in enumerate(coords):
                first = first_at_site.setdefault(tuple(coordinate), i)
                if first != i:
                    pga[i], pgv[i] = pga[first], pgv[first]
                    coincident_sites += 1
        records = [dict(id=ident, longitude=float(coords[i, 0]), latitude=float(coords[i, 1]),
                        pga_g=float(pga[i]), pgv_cm_s=float(pgv[i]), vs30_m_s=config['vs30']) for i, ident in enumerate(ids)]
        extra = {}
        if case['system'] == 'road':
            out = io.BytesIO()
            pd.DataFrame({'组件编号': [int(v) for v in ids], 'PGA(g)': pga}).to_excel(out, index=False)
            new_key, metadata = self.clone_road(source, out.getvalue())
            extra = {'id': new_key, 'dataset_id': new_key, 'metadata': metadata}
        elif case['system'] == 'buildings':
            buildings = load_buildings(source)['buildings']
            for record, building in zip(records, buildings):
                record['name'] = building['name']
            out = io.BytesIO()
            pd.DataFrame({'建筑编号': [building['id'] for building in buildings],
                          '场点经度': coords[:, 0], '场点纬度': coords[:, 1],
                          'PGA (g)': pga, 'PGV (cm/s)': pgv}).to_excel(out, index=False)
            new_key, metadata = self.clone_buildings(source, out.getvalue())
            extra = {'id': new_key, 'dataset_id': new_key, 'metadata': metadata}
        provenance = {**SOURCE['attenuation'], 'vs30_source': '用户显式输入统一 Vs30，未读取或推断场地栅格',
                      'depth_source': '用户输入震源深度；按原程序 Ztor=max(0,深度−0.6W sinδ) 更新断层顶深与距离' if 'depth_km' in config else '沿用原程序按震级估计震源深度',
                      'random_field': '沿用源程序 exp(-3d/30)，PGA/PGV 独立抽样、事件间项逐点抽样；未改为统一事件项或联合 PGA–PGV 模型。',
                      'rng': 'NumPy default_rng; 局部种子，不污染并行任务随机状态',
                      'medical_boundary': '生成的是场地强度，不是楼层 PFA/PFV/PFD/IDR；医疗既有 EDP 不变。',
                      'road_boundary': '仅将 PGA 写入组件场景表；未把 PGV 换成 RGD，缺失 RGD 仍须确认现有代理口径。',
                      'buildings_boundary': '按建筑位置保存场点 PGA 供既有特征模型调幅；PGV 仅记录，不生成结构时程分析或楼层 EDP。'}
        if case['system'] == 'buildings':
            provenance['coincident_building_sites'] = {'shared_count': coincident_sites,
                'rule': '相同坐标的建筑共用该坐标首次生成的 PGA/PGV，保证场记录与建筑模型最近邻输入一致。'}
        return self.save_field(case, key, records, 'provided_attenuation', config, provenance, **extra)

    def selection_package(self, payload):
        case, key, source = self.context(payload, 'medical')
        params = payload.get('parameters', {})
        if not isinstance(params, dict):
            raise ValueError('选波参数须为对象')
        allowed = set(capabilities()['selection']['parameters'])
        if set(params) - allowed:
            raise ValueError('未知选波参数：' + ', '.join(sorted(set(params) - allowed)))
        config = {
            'record_count': integer(params.get('record_count', 7), '记录数', 1, 100),
            'conditioning_period_s': number(params.get('conditioning_period_s', .5), '条件周期', .01, 10),
            'max_scale': number(params.get('max_scale', 4), '最大调幅系数', 1, 20),
            'seed': integer(params.get('seed', 1), '随机种子', 1, 2147483647),
            'magnitude': number(params.get('magnitude', 6), '震级', .1, 10),
            'distance_km': number(params.get('distance_km', 10), '距离(km)', .001, 1000),
            'vs30': number(params.get('vs30', 360), 'Vs30(m/s)', 50, 3000),
            'epsilon': number(params.get('epsilon', 1), 'epsilon', -5, 5),
            'damping_ratio': number(params.get('damping_ratio', .05), '阻尼比', .05, .05),
            'notes': str(params.get('notes', ''))[:2000],
        }
        if params.get('target_pga_g') is not None:
            config['target_pga_g'] = number(params['target_pga_g'], '目标 PGA(g)', .000001, 10)
        if params.get('target_spectrum'):
            raise ValueError('当前原始条件谱程序使用 CB2008 目标谱；任意目标谱适配尚未完成，请保留配置说明或使用原程序接口')
        scenario_id = payload.get('scenario_id')
        scenario = None
        if scenario_id:
            scenario = self.get(scenario_id)
            if scenario['case_id'] != case['id'] or scenario['base_dataset_id'] != key:
                raise CaseError('选波准备包必须引用当前案例与基础数据的场景', 409)
        ident = uuid.uuid4().hex
        folder = self.root / ident
        folder.mkdir(parents=True)
        original = (MODELS / 'conditional_selection' / 'Select_Ground_Motions.m').read_text(encoding='utf-8', errors='replace')
        replacements = {'nGM': config['record_count'], 'T1': config['conditioning_period_s'],
                        'maxScale': config['max_scale'], 'seedValue': config['seed'], 'M_bar': config['magnitude'],
                        'R_bar': config['distance_km'], 'Vs30': config['vs30'], 'eps_bar': config['epsilon'],
                        'showPlots': 0, 'checkCorr': 0}
        for name, value in replacements.items():
            original, count = re.subn(r'(?m)^' + name + r'\s*=\s*[^;]+;', f'{name} = {value};', original, count=1)
            if count != 1:
                raise ValueError('选波源程序参数接口发生变化：' + name)
        readme = ('# 医疗系统条件谱选波准备包\n\n'
                  '状态：仅准备输入，平台未运行 MATLAB，未生成或修改加速度时程。\n\n'
                  '1. 在具有所需统计函数的 MATLAB 环境中运行 Select_Ground_Motions.m。\n'
                  '2. 原程序按 CB2008 和条件谱均值/协方差筛选记录并给出调幅系数，使用 5% 阻尼谱元数据。\n'
                  '3. 按输出文件名另行取得原始加速度记录；本包仅含谱元数据，没有原始波形。\n'
                  '4. target_pga_g 和场点场记录仅作为后续任务目标保存，尚未参与原程序的 Sa(T1) 调幅。\n'
                  '5. 若要求严格 PGA 调幅后波形谱匹配，需接入对应算法并同时复核 PGA 和目标谱误差；不能将条件谱选波当作波形匹配。\n'
                  '6. 建筑群结构时程分析产生楼层 PFA/PFV/PFD/IDR 后，才能更新医疗 EDP。\n\n'
                  '保留用户提供源程序作者注释。压缩包未提供额外许可证文本。\n')
        with zipfile.ZipFile(folder / 'selection.zip', 'w', zipfile.ZIP_DEFLATED) as z:
            for path in (MODELS / 'conditional_selection').iterdir():
                if path.name != 'Select_Ground_Motions.m':
                    z.write(path, path.name)
            z.writestr('Select_Ground_Motions.m', original)
            z.writestr('README.md', readme)
            z.writestr('request.json', json.dumps({'case_id': case['id'], 'dataset_id': key, 'parameters': config,
                         'source': SOURCE['selection']}, ensure_ascii=False, indent=2))
            if scenario:
                z.writestr('site_field.json', json.dumps(scenario, ensure_ascii=False, indent=2))
        result = {'scenario_id': ident, 'case_id': case['id'], 'system': 'medical', 'base_dataset_id': key,
                  'created_at': now(), 'method': 'conditional_selection_preparation', 'status': 'prepared',
                  'parameters': config, 'waveforms_generated': False, 'provenance': SOURCE['selection'],
                  'message': '已导出原程序与参数准备包；本次导出不执行计算。可在平台点击“运行选波与谱匹配”获取实际选波结果。',
                  'downloads': {'selection.zip': f'/api/earthquake/scenarios/{ident}/selection.zip',
                                'result.json': f'/api/earthquake/scenarios/{ident}/result.json'}}
        atomic_json(folder / 'result.json', result)
        return result

    def get(self, ident):
        valid_id(ident)
        file = self.root / ident / 'result.json'
        if not file.is_file():
            raise CaseError('地震场景记录不存在', 404)
        result = json.loads(file.read_text(encoding='utf-8'))
        self.cases.get(result['case_id'])
        return result

    def artifact(self, ident, name):
        self.get(ident)
        if name not in {'result.json', 'field.csv', 'field.geojson', 'selection.zip'}:
            raise CaseError('场景文件不存在', 404)
        file = self.root / ident / name
        if not file.is_file():
            raise CaseError('场景文件不存在', 404)
        return file
