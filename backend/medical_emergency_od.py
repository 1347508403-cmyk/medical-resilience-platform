"""Verified, directed demand OD inputs; never route, infer a city, or replace hospitals.

Unavailable values stay JSON null with a separate reason. Only the allocating
model may convert them to infinity. Registry aliases are valid only after exact
case, dataset, four-file and ordered spatial fingerprint checks.
"""
import copy
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import zipfile
from xml.etree.ElementTree import ParseError, iterparse

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
INPUT_FILES = ('1 医疗系统基础信息.xlsx', '2 震后医院修复时间.xlsx',
               '3 其他输入数据.xlsx', '构件地震易损性数据.xlsx')
STATUSES = ('reachable', 'unreachable', 'unsnapped_origin', 'unsnapped_destination',
            'unsnapped_both', 'missing', 'unconfirmed')
MAX_POINTS = 1000
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
TIME_BASIS = '静态自由流基准行车时间（分钟）；未叠加实际震后损伤或交通拥堵；保留来源接入和同节点零值定义'
CUSTOM_TIME_BASIS = '用户输入通行时间（分钟），交通工况未独立核验；平台未叠加实际震后损伤或拥堵，保留用户零值和缺失定义'


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _id(value):
    if isinstance(value, bool) or value is None:
        raise ValueError('需求点编号不能为空或布尔值')
    if isinstance(value, (int, float)):
        if not math.isfinite(value): raise ValueError('需求点编号无效')
        value = str(int(value)) if int(value) == value else str(value)
    if not isinstance(value, str): raise ValueError('需求点编号须为文本或数值')
    value = value.strip()
    if not value or len(value) > 128 or any(ord(c) < 32 for c in value):
        raise ValueError('需求点编号为空、过长或含控制字符')
    return value


def _ids(values):
    ids = [_id(v) for v in values]
    if not 1 <= len(ids) <= MAX_POINTS or len(set(ids)) != len(ids):
        raise ValueError('需求点轴为空、重复或超过安全数量上限')
    return ids


def _files(metadata):
    records = metadata.get('files', [])
    result = {}
    for row in records:
        name, digest = row.get('name'), row.get('sha256')
        if name in result or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('原医院输入文件哈希无效或重复')
        result[name] = digest
    if set(result) != set(INPUT_FILES):
        raise ValueError('缺少原医院四个输入文件的完整哈希，无法冻结医院时间来源')
    return result


def point_fingerprint(metadata):
    crs = str(metadata.get('coordinate_system', 'EPSG:4326')).upper().replace(' ', '')
    if crs not in ('EPSG:4326', 'WGS84', 'WGS84/EPSG:4326', 'EPSG:4326/WGS84'):
        raise ValueError('OD 点位必须明确使用 WGS84 / EPSG:4326，不能把其它坐标系直接当作经纬度')
    points = []
    for kind, key in [('hospital', 'hospitals'), ('demand', 'nodes')]:
        group = metadata.get(key, [])
        _ids([p.get('id') for p in group])
        for p in group:
            try: lon, lat = float(p['lon']), float(p['lat'])
            except (KeyError, TypeError, ValueError): raise ValueError('点位坐标无效')
            if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
                raise ValueError('点位坐标超出有效范围')
            points.append(dict(type=kind, id=_id(p['id']), lon=lon, lat=lat))
    return _hash(dict(crs='EPSG:4326', ordered_points=points))


def _verify_source_points(source):
    points = source.get('points', {})
    meta = dict(coordinate_system=source.get('crs'),
                nodes=[dict(id=p.get('original_id'), lon=p.get('lon'), lat=p.get('lat')) for p in points.get('demand', [])],
                hospitals=[dict(id=p.get('original_id'), lon=p.get('lon'), lat=p.get('lat')) for p in points.get('hospital', [])])
    if point_fingerprint(meta) != source.get('point_fingerprint'):
        raise ValueError('注册点位内容与其空间指纹不一致')
    demand = points['demand'];source_ids = _ids([p.get('id') for p in demand])
    original_ids = _ids([p.get('original_id') for p in demand])
    maps = source.get('id_mappings', {})
    if (maps.get('demand_original_to_source') != dict(zip(original_ids, source_ids)) or
            maps.get('demand_source_to_original') != dict(zip(source_ids, original_ids))):
        raise ValueError('注册源编号映射与完整原始点位不一致')


def _root(project_root):
    return Path(os.path.abspath(project_root if project_root is not None else ROOT))


def _registry(root, required=False):
    path = root/'backend'/'emergency_osm_registry.json'
    if not path.exists():
        if required: raise ValueError('未配置已验证的内置 OD 注册表')
        return dict(sources={}, cases={})
    try: value = json.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError, OSError) as exc: raise ValueError('内置 OD 注册表不可读') from exc
    if value.get('schema_version') != 1 or value.get('kind') != 'verified_emergency_osm_registry':
        raise ValueError('内置 OD 注册表版本无效')
    return value


def _verified_file(root, record):
    relative = record.get('path', '')
    path = Path(relative)
    if not relative or path.is_absolute() or '..' in path.parts or ':' in relative or '\\' in relative:
        raise ValueError('OD 注册文件路径必须位于本项目内')
    target = (root/path).resolve()
    # The explicit absolute root avoids Path(".").resolve() ambiguity on Windows.
    try: target.relative_to(root)
    except ValueError: raise ValueError('OD 注册文件路径越出本项目')
    expected = record.get('sha256', '')
    if not re.fullmatch('[a-f0-9]{64}', expected): raise ValueError('OD 注册文件哈希无效')
    try:
        digest = hashlib.sha256()
        with target.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''): digest.update(block)
        if digest.hexdigest() != expected or ('bytes' in record and target.stat().st_size != record['bytes']):
            raise ValueError('OD 来源文件哈希不匹配：'+relative)
    except OSError as exc: raise ValueError('OD 来源文件不可读：'+relative) from exc
    return target


def _bound_source(case, metadata, root, registry):
    binding = registry.get('cases', {}).get(case.get('id'))
    if binding is None: raise ValueError('当前案例没有已验证的内置 OD 绑定；不能按名称或点数推断地区')
    if case.get('system', 'medical') != 'medical' or binding.get('case_id') != case.get('id') or binding.get('dataset_id') != case.get('dataset_id'):
        raise ValueError('内置 OD 的案例或数据集绑定不匹配')
    source = registry.get('sources', {}).get(binding.get('source_slug'))
    if not source: raise ValueError('内置 OD 来源不存在')
    _verify_source_points(source)
    spatial = point_fingerprint(metadata)
    if spatial != binding.get('point_fingerprint') or spatial != source.get('point_fingerprint'):
        raise ValueError('当前医院及需求点的完整空间指纹与内置 OD 不匹配')
    files = binding.get('dataset_files', {})
    if _files(metadata) != {name: entry.get('sha256') for name, entry in files.items()}:
        raise ValueError('当前基准运行的四个输入文件哈希与内置 OD 绑定不匹配')
    for entry in files.values(): _verified_file(root, entry)
    return source


def _matrices(times, statuses, n):
    if not isinstance(times, list) or len(times) != n or any(not isinstance(row, list) or len(row) != n for row in times):
        raise ValueError('需求点 OD 必须是完整方阵')
    if statuses is not None and (not isinstance(statuses, list) or len(statuses) != n or any(not isinstance(row, list) or len(row) != n for row in statuses)):
        raise ValueError('OD 状态必须与时间矩阵同轴同尺寸')
    values, states = [], []
    for i, row in enumerate(times):
        vr, sr = [], []
        for j, value in enumerate(row):
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                    raise ValueError(f'OD 第{i+1}行第{j+1}列须为非负有限分钟数或空白')
                value = float(value)
            state = ('missing' if value is None else 'reachable') if statuses is None else statuses[i][j]
            if state not in STATUSES: raise ValueError(f'OD 状态无效：{state}')
            if value == 1000000 and state == 'reachable':
                raise ValueError('1000000 分钟是不可达标记，必须同时提供“需求点间状态”表')
            # Excel cannot store infinity. A dedicated status sheet may pair a
            # numeric sentinel with an unavailable route; never use it as time.
            if state != 'reachable' and value == 1000000 and statuses is not None:
                value = None
            if (state == 'reachable') != (value is not None):
                raise ValueError('OD 状态与数值矛盾；可达须有数值，不可用状态须空白')
            vr.append(value);sr.append(state)
        values.append(vr);states.append(sr)
    return values, states


def _counts(times, statuses):
    n = len(times); result = {state: 0 for state in STATUSES}
    for row in statuses:
        for state in row: result[state] += 1
    result.update(points=n, pairs=n*n, unavailable=n*n-result['reachable'],
                  off_diagonal_zero=sum(i != j and value == 0 for i, row in enumerate(times) for j, value in enumerate(row)),
                  nonzero_diagonal=sum(row[i] is not None and row[i] > 0 for i, row in enumerate(times)))
    return result


def _version(payload):
    keys = ('kind', 'case_id', 'dataset_id', 'binding_basis', 'source_sha256', 'source_slug',
            'source_snapshot', 'point_fingerprint', 'ids', 'source_ids', 'times', 'statuses',
            'time_unit', 'time_basis', 'hospital_source', 'nodes', 'access_rows', 'distance_definition', 'limitations')
    return _hash({key: payload.get(key) for key in keys})


def _finish(payload):
    payload['counts'] = _counts(payload['times'], payload['statuses'])
    c = payload['counts']
    payload['validation_rows'] = [
        dict(check='complete_axes', status='pass', message=f"完整保留{c['points']}个起点和终点、{c['pairs']}个有向对"),
        dict(check='direction_and_units', status='pass', message='保留有向分钟原值；不对称化、不补零、不生成直线时间'),
        dict(check='unavailable', status='warning' if c['unavailable'] else 'pass', message=f"不可用{c['unavailable']}对；原因逐格保留，空白不宣称道路断连"),
        dict(check='off_diagonal_zero', status='warning' if c['off_diagonal_zero'] else 'pass', message=f"保留{c['off_diagonal_zero']}个非对角真实零值；不补造节点外接入时间"),
        dict(check='nonzero_diagonal', status='warning' if c['nonzero_diagonal'] else 'pass', message=f"保留{c['nonzero_diagonal']}个非零对角输入；请核对其来源口径，平台不自动改零"),
        dict(check='binding', status='warning' if payload.get('kind') == 'custom' else 'pass', message=payload.get('binding_basis', 'source audit only'))]
    if payload.get('builtin_binding_mismatch'):
        payload['validation_rows'].append(dict(check='builtin_binding_mismatch',status='warning',message=payload['builtin_binding_mismatch']))
    for row in payload.get('access_rows', []):
        if row['quality_flag'] != 'ok':
            meaning = '保留原可用 OD，仅标记接入复核' if row['qualified'] else '原数据未吸附；相关 OD 保持未吸附状态'
            payload['validation_rows'].append(dict(check='access_'+row['source_id'], status='warning',
                message=f"需求点 {row['source_id']}（原ID {row['original_id']}）接入偏距 {row['snap_distance_m']:.6f} 米，标记 {row['quality_flag']}；{meaning}。节点外接入距离与时间未计入 OD。"))
    if payload.get('kind') == 'builtin' and payload.get('limitations'):
        payload['validation_rows'].append(dict(check='source_routing_limits',status='warning',
            message='沿用原 OSM 路由局限：未实施转向限制、节点障碍和车辆尺寸约束，未加入信号灯、拥堵及节点外接入时间；本次仅导入既有矩阵，未新增路由算法。'))
    payload['version'] = _version(payload)
    return payload


def validate_payload(payload):
    """Revalidate saved JSON and its immutable semantic version; return a copy."""
    if not isinstance(payload, dict): raise ValueError('OD 数据格式无效')
    p = copy.deepcopy(payload)
    ids = _ids(p.get('ids', []));source_ids = _ids(p.get('source_ids', []))
    if len(ids) != len(source_ids) or p.get('time_unit') != 'min' or p.get('kind') not in ('builtin', 'custom'):
        raise ValueError('OD 来源轴、类型或分钟单位无效')
    if not re.fullmatch('[a-f0-9]{64}', p.get('source_sha256', '')): raise ValueError('OD 来源哈希无效')
    if not isinstance(p.get('nodes'), list) or [_id(x.get('id')) for x in p['nodes']] != ids:
        raise ValueError('OD 点位与行列轴不一致')
    times, statuses = _matrices(p.get('times'), p.get('statuses'), len(ids))
    p.update(ids=ids, source_ids=source_ids, times=times, statuses=statuses)
    if p.get('counts') != _counts(times, statuses): raise ValueError('OD 状态计数不一致')
    if p.get('version') != _version(p): raise ValueError('OD 版本校验失败；矩阵、状态或来源已变更')
    return p


def _csv_matrix(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.reader(stream))
    if not rows or rows[0][0] != 'origin_id': raise ValueError('OD 源矩阵 A1 必须是 origin_id')
    cols = _ids(rows[0][1:]); origins = _ids([r[0] for r in rows[1:] if r])
    if len(origins) != len(cols) or len(rows) != len(cols)+1 or any(len(row) != len(cols)+1 for row in rows):
        raise ValueError('OD 来源矩阵尺寸不完整')
    return origins, cols, [row[1:] for row in rows[1:]]


def _access_rows(path, points):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        records = [row for row in csv.DictReader(stream) if row.get('type') == 'demand']
    lookup={row.get('id'):row for row in records}
    if len(lookup) != len(records) or set(lookup) != {point['id'] for point in points}:
        raise ValueError('原始接入表必须完整且不重复地包含全部需求点')
    result=[]
    for point in points:
        row=lookup[point['id']]
        if row.get('original_id') != point['original_id'] or row.get('qualified') not in ('True','False'):
            raise ValueError('原始接入表的编号映射或资格标记无效')
        try: distance=float(row['snap_distance_m'])
        except (KeyError,TypeError,ValueError) as exc: raise ValueError('原始接入偏距无效') from exc
        if not math.isfinite(distance) or distance < 0: raise ValueError('原始接入偏距无效')
        result.append(dict(id=point['original_id'],source_id=point['id'],original_id=point['original_id'],
            uid=row.get('uid'),type='demand',crs=row.get('crs'),snap_status=row.get('snap_status'),
            quality_flag=row.get('quality_flag'),qualified=row['qualified']=='True',snap_distance_m=distance,
            snap_node_id=row.get('snap_node_id') or None,distance_definition=row.get('distance_definition'),
            snap_lon=row.get('snap_lon'),snap_lat=row.get('snap_lat'),osm_way_id=row.get('osm_way_id')))
    return result


def load_source(source, project_root=None):
    """Read-only package audit, including unbound packages; not a case selection."""
    root = _root(project_root)
    _verify_source_points(source)
    paths = {key: _verified_file(root, record) for key, record in source.get('files', {}).items()}
    if not {'dd_time', 'dd_status'} <= set(paths): raise ValueError('OD 来源缺少时间或状态矩阵')
    points = source.get('points', {}).get('demand', [])
    source_ids = _ids([p.get('id') for p in points]); ids = _ids([p.get('original_id') for p in points])
    ro, co, raw = _csv_matrix(paths['dd_time']); rs, cs, states = _csv_matrix(paths['dd_status'])
    if ro != source_ids or co != source_ids or rs != ro or cs != co:
        raise ValueError('OD 原始矩阵与注册的完整点位轴不一致')
    try: values = [[None if x == '' else float(x) for x in row] for row in raw]
    except ValueError as exc: raise ValueError('OD 原始时间矩阵含非数值') from exc
    times, states = _matrices(values, states, len(ids))
    payload = dict(schema_version=1, ids=ids, source_ids=source_ids, times=times, statuses=states,
        kind='builtin', source_slug=source['slug'], source_label=source.get('case_name', source['slug']),
        source_snapshot=source.get('source_snapshot'), source_sha256=_hash(source['files']),
        point_fingerprint=source.get('point_fingerprint'), binding_basis='source audit only; not case-bound',
        time_unit='min', time_basis=TIME_BASIS,
        nodes=[dict(id=_id(p['original_id']), source_id=_id(p['id']), lon=p['lon'], lat=p['lat']) for p in points],
        hospital_source=dict(kind='original_hospital_table', time_unit='min', files={}, unchanged=True))
    if 'reference_map' in paths:
        geometry = json.loads(paths['reference_map'].read_text(encoding='utf-8-sig'))
        if geometry.get('type') != 'FeatureCollection': raise ValueError('参考路网须为已验证的 GeoJSON FeatureCollection')
        payload['road_geometry'] = geometry
    if 'access' in paths:
        payload['access_rows']=_access_rows(paths['access'],points)
        definitions={row['distance_definition'] for row in payload['access_rows']}
        payload['distance_definition']=next(iter(definitions)) if len(definitions)==1 else sorted(definitions)
    if 'summary' in paths:
        summary=json.loads(paths['summary'].read_text(encoding='utf-8-sig'))
        payload['limitations']=summary.get('limitations',[])
    return _finish(payload)


def load_builtin(case, metadata, project_root=None):
    root = _root(project_root); registry = _registry(root, required=True)
    source = _bound_source(case, metadata, root, registry)
    p = load_source(source, root)
    ids = _ids([x.get('id') for x in metadata.get('nodes', [])])
    if ids != p['ids']: raise ValueError('内置 OD 原始编号顺序与当前模型不一致')
    p.update(case_id=case['id'], dataset_id=case['dataset_id'], binding_basis='verified registry case, dataset, four input hashes and spatial fingerprint',
             nodes=[{**node, 'id': ids[i], 'source_id': p['source_ids'][i]} for i, node in enumerate(metadata['nodes'])],
             hospital_source=dict(kind='original_hospital_table', time_unit='min', files=_files(metadata), unchanged=True))
    return validate_payload(_finish(p))


def _scan_actual_cells(archive, wb, n):
    """Bound actual XML cells, never expand a dimension/formatting declaration.

    Artifact exports legitimately omit <dimension>. ReadOnlyWorksheet exposes
    its archive member path; values/styles still use openpyxl after this scan.
    Fully parsing each member also detects damaged XML beyond the matrix rows.
    """
    ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    count=0;row_count=0
    for ws in wb:
        bound=n+1 if ws.title in ('需求点间时间_min','需求点间状态') else MAX_POINTS+1
        # A combined emergency workbook may include the established long-form
        # decision tables. Their layout remains tightly bounded and the global
        # XML/formula/cell limits below still apply to the entire workbook.
        long_table_columns={'场景伤员':5,'转运时间':3}
        row_bound=650000 if ws.title in long_table_columns else bound
        column_bound=long_table_columns.get(ws.title,bound)
        member=getattr(ws,'_worksheet_path',None)
        if not member or member not in archive.namelist():raise ValueError('OD 工作表 XML 路径无效')
        row_index=0;column_index=0;cell_position=None;root_element=None
        with archive.open(member) as stream:
            for event,elem in iterparse(stream,events=('start','end')):
                if root_element is None:root_element=elem
                if event=='start' and elem.tag==ns+'f':raise ValueError('OD 工作簿禁止公式；请导入已确认的数值')
                if event=='start' and elem.tag==ns+'row':
                    row_count+=1
                    if row_count>2*(MAX_POINTS+1)**2:raise ValueError('OD 实际行记录数量超过安全上限')
                    value=elem.get('r',str(row_index+1))
                    if not re.fullmatch('[1-9][0-9]{0,6}',value) or int(value)>1048576:raise ValueError('OD XML 行坐标无效')
                    row_index=int(value);column_index=0
                if event=='start' and elem.tag==ns+'c':
                    count+=1
                    if count>2*(MAX_POINTS+1)**2:raise ValueError('OD 实际单元格数量超过安全上限')
                    address=elem.get('r')
                    if address is None:column_index+=1;cell_position=(row_index,column_index)
                    else:
                        match=re.fullmatch('([A-Za-z]{1,3})([1-9][0-9]{0,6})',address)
                        if not match:raise ValueError('OD XML 单元格坐标无效')
                        column_index=0
                        for letter in match[1].upper():column_index=column_index*26+ord(letter)-64
                        cell_position=(int(match[2]),column_index)
                    if cell_position[0]!=row_index or not 1<=column_index<=16384:raise ValueError('OD XML 单元格与行坐标不一致')
                if event=='end' and elem.tag==ns+'c':
                    has_value=any(child.tag in (ns+'v',ns+'t') and child.text is not None for child in elem.iter())
                    if has_value and (cell_position[0]>row_bound or cell_position[1]>column_bound):
                        raise ValueError('OD 工作表包含完整需求点方阵之外的实际 ID 或数值')
                    elem.clear()
                if event=='end' and elem.tag==ns+'row':
                    elem.clear();root_element.clear()


def _worksheet(ws, n):
    rows = []
    # Explicit bounds work for missing, understated or style-expanded dimensions.
    for row in ws.iter_rows(min_row=1,max_row=n+1,min_col=1,max_col=n+1):
        values=[]
        for cell in row:
            if cell.data_type == 'f': raise ValueError('OD 工作簿禁止公式；请导入已确认的数值')
            values.append(cell.value)
        rows.append(values)
    if rows[0][0] != 'origin_id': raise ValueError('OD 工作表 A1 必须是 origin_id')
    origins = _ids([row[0] for row in rows[1:]]);cols = _ids(rows[0][1:])
    return origins, cols, [row[1:] for row in rows[1:]]


def parse_od_workbook(raw, case, metadata, confirmed_case_id, project_root=None):
    if not case.get('id') or confirmed_case_id != case['id'] or case.get('system', 'medical') != 'medical':
        raise ValueError('必须显式确认 OD 文件属于当前医疗案例')
    ids = _ids([x.get('id') for x in metadata.get('nodes', [])]); n=len(ids)
    hospital_files = _files(metadata);spatial = point_fingerprint(metadata)
    root = _root(project_root);registry = _registry(root);source=None;binding_mismatch=None
    if case['id'] in registry.get('cases', {}):
        try: source = _bound_source(case, metadata, root, registry)
        except ValueError as exc:
            binding_mismatch='内置绑定失效，仅按用户确认的当前原模型编号导入；禁止使用旧源编号别名。原因：'+str(exc)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_UPLOAD_BYTES:
        raise ValueError('OD 工作簿须为不超过12MB的 XLSX')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = archive.infolist()
            if len(files) > 3000 or sum(f.file_size for f in files) > 150*1024*1024 or any(f.flag_bits & 1 for f in files):
                raise ValueError('OD 工作簿展开体积、文件数或加密方式不安全')
        wb=load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except (zipfile.BadZipFile, KeyError, OSError, ParseError) as exc: raise ValueError('OD 文件不是可读的 XLSX 工作簿') from exc
    try:
        if '需求点间时间_min' not in wb.sheetnames: raise ValueError('缺少工作表：需求点间时间_min')
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:_scan_actual_cells(archive,wb,n)
        origins, cols, values = _worksheet(wb['需求点间时间_min'], n)
        states=None
        if '需求点间状态' in wb.sheetnames:
            ro, co, states = _worksheet(wb['需求点间状态'], n)
            if ro != origins or co != cols: raise ValueError('状态工作表必须与时间工作表具有完全相同的有序行列轴')
    except (zipfile.BadZipFile, KeyError, OSError, ParseError) as exc:
        raise ValueError('OD 工作簿 XML 或工作表结构损坏') from exc
    finally: wb.close()
    alias={ident:ident for ident in ids};source_ids=ids[:]
    if source:
        source_ids=[_id(p['id']) for p in source['points']['demand']]
        original_ids=[_id(p['original_id']) for p in source['points']['demand']]
        if original_ids != ids: raise ValueError('已验证映射与当前模型顺序不一致')
        source_map=dict(zip(source_ids,ids))
        # Each complete axis must choose one explicit namespace, never mixed aliases.
        if set(origins) == set(source_ids) and set(cols) == set(source_ids): alias=source_map
        elif set(origins) != set(ids) or set(cols) != set(ids): raise ValueError('OD 轴与当前案例完整编号或已验证源编号不一致')
    elif set(origins) != set(ids) or set(cols) != set(ids):
        raise ValueError('未绑定案例仅接受准确的原模型编号；不能按 D 前缀、尺寸或城市名推断')
    rows=[alias[x] for x in origins];columns=[alias[x] for x in cols]
    values, states = _matrices(values, states, n)
    ri={x:i for i,x in enumerate(rows)};ci={x:i for i,x in enumerate(columns)}
    times=[[values[ri[a]][ci[b]] for b in ids] for a in ids]
    statuses=[[states[ri[a]][ci[b]] for b in ids] for a in ids]
    p=dict(schema_version=1,case_id=case['id'],dataset_id=case.get('dataset_id'),kind='custom',
        ids=ids,source_ids=source_ids,times=times,statuses=statuses,
        source_label='用户上传的需求点有向 OD（已显式确认当前案例）', source_snapshot='user-supplied; snapshot not independently verified',
        source_sha256=hashlib.sha256(raw).hexdigest(),point_fingerprint=spatial,
        binding_basis='verified registry IDs plus explicit current-case assertion' if source else 'manual case assertion',
        time_unit='min',time_basis=CUSTOM_TIME_BASIS,
        nodes=[{**node,'id':ids[i],'source_id':source_ids[i]} for i,node in enumerate(metadata['nodes'])],
        hospital_source=dict(kind='original_hospital_table',time_unit='min',files=hospital_files,unchanged=True),
        input_axes=dict(origins=origins,destinations=cols))
    if binding_mismatch:p['builtin_binding_mismatch']=binding_mismatch
    if source:
        p['source_slug']=source['slug']
        if 'reference_map' in source['files']:
            path=_verified_file(root,source['files']['reference_map'])
            p['road_geometry']=json.loads(path.read_text(encoding='utf-8-sig'))
            p['reference_map_basis']='Registered reference geometry only; uploaded OD routes are not independently verified'
    return validate_payload(_finish(p))


def candidate_routes(od, candidates):
    """Select destination columns by exact model IDs while retaining every origin."""
    p=validate_payload(od);lookup={ident:i for i,ident in enumerate(p['ids'])}
    ids=[_id(site.get('id')) for site in candidates]
    if len(set(ids)) != len(ids) or any(ident not in lookup for ident in ids):
        raise ValueError('候选点编号重复或不属于当前 OD 完整需求点轴')
    columns=[lookup[ident] for ident in ids]
    return ([[row[j] for j in columns] for row in p['times']],
            [[row[j] for j in columns] for row in p['statuses']])
