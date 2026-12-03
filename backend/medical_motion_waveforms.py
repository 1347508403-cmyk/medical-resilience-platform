"""Read and scale real recordings selected by the existing conditional-spectrum method.

No acceleration samples are synthesized and no waveform spectrum-matching algorithm
is applied. Response spectra are independently recomputed from uploaded time histories.
"""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import zipfile

import numpy as np


VERSION = 'medical-record-scaling-v1'
GRAVITY_M_S2 = 9.80665
MAX_RECORD_BYTES = 32 * 1024 * 1024
MAX_POINTS = 500_000
MAX_INTEGRATION_STEPS = 2_000_000
_FLOAT = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?'


def _basename(name):
    name = str(name).replace('\\', '/').rsplit('/', 1)[-1]
    if not name or name in {'.', '..'} or '\x00' in name:
        raise ValueError('地震动记录必须有明确文件名')
    return name


def _positive(value, label):
    if isinstance(value, bool):
        raise ValueError(label + '必须是有限正数')
    try:
        value = float(value)
    except (ValueError, TypeError):
        raise ValueError(label + '必须是有限正数') from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(label + '必须是有限正数')
    return value


def _vector(values, label, minimum=1):
    try:
        result = np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        raise ValueError(label + '必须是数值序列') from None
    if result.ndim != 1 or len(result) < minimum or not np.all(np.isfinite(result)):
        raise ValueError(label + '必须是一维有限数值序列')
    return result


def parse_record(name, raw: bytes):
    """Parse explicit PEER AT2 (g) or regular time_s,acc_g/acc_m_s2 CSV.

    No unit, sampling interval, time column, detrending or baseline correction
    is inferred. CSV time origins are preserved in the normalized outputs.
    """
    basename = _basename(name)
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_RECORD_BYTES:
        raise ValueError('单条地震动文件须为非空文本，且不超过32 MiB')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('地震动文本请使用 UTF-8 或 ASCII 编码') from None
    suffix = Path(basename).suffix.lower()
    start = 0.0
    if suffix == '.at2':
        lines = text.splitlines()
        point_line = next((i for i, line in enumerate(lines) if re.search(r'\bNPTS\s*=', line, re.I)), None)
        if point_line is None:
            raise ValueError('AT2缺少明确的NPTS/DT头信息')
        header = '\n'.join(lines[:point_line + 1])
        if not re.search(r'ACCELERATION[^\n]*\bUNITS[ \t]+OF[ \t]+G[ \t]*$', header, re.I | re.M):
            raise ValueError('AT2须明确声明 ACCELERATION ... UNITS OF G；不能猜测单位')
        n_match = re.search(r'\bNPTS\s*=\s*(\d+)\b', header, re.I)
        dt_match = re.search(r'\bDT\s*=\s*(' + _FLOAT + r')', header, re.I)
        if not n_match or not dt_match:
            raise ValueError('AT2缺少明确的NPTS或DT')
        npts = int(n_match.group(1))
        if not 2 <= npts <= MAX_POINTS:
            raise ValueError(f'AT2点数须在2～{MAX_POINTS}之间')
        dt = _positive(dt_match.group(1).replace('D', 'E').replace('d', 'e'), 'AT2 DT')
        data = '\n'.join(lines[point_line + 1:]).split()
        if len(data) != npts or any(re.fullmatch(_FLOAT, token) is None for token in data):
            raise ValueError('AT2实际点数与NPTS不符，或包含非有限/非数值样本')
        acceleration = np.array([float(token.replace('D', 'E').replace('d', 'e')) for token in data])
        units, fmt = 'g', 'peer_at2'
    elif suffix == '.csv':
        reader = csv.DictReader(io.StringIO(text))
        names = reader.fieldnames or []
        if len(names) != len(set(names)) or 'time_s' not in names:
            raise ValueError('CSV须含唯一的 time_s 时间列')
        accelerations = [key for key in ('acc_g', 'acc_m_s2') if key in names]
        if len(accelerations) != 1:
            raise ValueError('CSV须明确包含且仅包含一种加速度单位列：acc_g 或 acc_m_s2')
        time, values = [], []
        try:
            for row in reader:
                if None in row:
                    raise ValueError('CSV行列数不一致')
                time.append(float(row['time_s']))
                values.append(float(row[accelerations[0]]))
                if len(time) > MAX_POINTS:
                    raise ValueError(f'CSV不超过{MAX_POINTS}个样本')
        except (TypeError, ValueError):
            raise ValueError('CSV包含空值、非数值、列数异常或超过最大样本数') from None
        time = _vector(time, 'CSV时间', 2)
        acceleration = _vector(values, 'CSV加速度', 2)
        intervals = np.diff(time)
        dt = _positive(intervals[0], 'CSV采样间隔')
        if not np.allclose(intervals, dt, rtol=1e-6, atol=max(1e-10, dt * 1e-8)):
            raise ValueError('CSV时间须严格递增且等间隔；请明确重采样后再上传')
        start = float(time[0])
        units = 'g' if accelerations[0] == 'acc_g' else 'm/s²'
        if units != 'g':
            acceleration = acceleration / GRAVITY_M_S2
        fmt = 'time_acceleration_csv'
    else:
        raise ValueError('只支持明确单位及采样间隔的 .AT2 或 .CSV 记录')
    if not np.all(np.isfinite(acceleration)):
        raise ValueError('地震动包含非有限加速度')
    return {'filename': basename, 'format': fmt, 'dt_s': float(dt),
            'acceleration_g': acceleration, 'input_units': units, 'npts': len(acceleration),
            'start_time_s': start, 'duration_s': float((len(acceleration) - 1) * dt),
            'sha256': hashlib.sha256(raw).hexdigest(), 'baseline_correction': 'none'}


def response_spectrum(acceleration_g, dt_s, periods_s, damping_ratio=.05, *, samples_per_period=50):
    """Elastic PSA (g) via average-acceleration Newmark, gamma=.5, beta=.25.

    Integrates relative displacement from rest. Input is linearly interpolated
    only for integration when dt > Tmin/50; output recordings are unchanged.
    Two maximum periods of zero-input free response are appended to capture
    peaks after the recording. T=0 is PGA and is deliberately not a PSA period.
    """
    acceleration = _vector(acceleration_g, '加速度', 2)
    periods = _vector(periods_s, '反应谱周期')
    dt = _positive(dt_s, '采样间隔')
    if np.any(periods <= 0) or len(periods) > 500:
        raise ValueError('PSA周期须全部为正，且不超过500个；PGA应单独计算')
    damping = float(damping_ratio)
    if not math.isfinite(damping) or not 0 <= damping < 1:
        raise ValueError('阻尼比须在[0,1)内')
    refinement = _positive(samples_per_period, '每周期积分步数')
    subdivisions = max(1, math.ceil(dt * refinement / float(np.min(periods))))
    step = dt / subdivisions
    tail_steps = math.ceil(2 * float(np.max(periods)) / step)
    count = (len(acceleration) - 1) * subdivisions + tail_steps
    if count > MAX_INTEGRATION_STEPS:
        raise ValueError('时程/周期范围需要过多积分步；请缩小周期范围或提供合理采样记录')
    if not np.any(acceleration):
        return np.zeros(len(periods))
    omega = 2 * np.pi / periods
    stiffness = omega ** 2
    damping_c = 2 * damping * omega
    u = np.zeros(len(periods))
    v = np.zeros(len(periods))
    relative_acc = np.full(len(periods), -acceleration[0])
    peak = np.zeros(len(periods))
    h2 = step * step / 4
    denominator = 1 + damping_c * step / 2 + stiffness * h2

    def advance(ground_acc):
        nonlocal u, v, relative_acc, peak
        predicted_u = u + step * v + h2 * relative_acc
        predicted_v = v + step / 2 * relative_acc
        next_acc = (-ground_acc - damping_c * predicted_v - stiffness * predicted_u) / denominator
        u = predicted_u + h2 * next_acc
        v = predicted_v + step / 2 * next_acc
        relative_acc = next_acc
        peak = np.maximum(peak, np.abs(u))

    for i in range(1, len(acceleration)):
        left, delta = acceleration[i - 1], acceleration[i] - acceleration[i - 1]
        for sub in range(1, subdivisions + 1):
            advance(left + delta * (sub / subdivisions))
    # Keep acceleration continuous for one integration step before free decay.
    for _ in range(tail_steps):
        advance(0.0)
    sa = stiffness * peak
    if not np.all(np.isfinite(sa)):
        raise ValueError('响应谱积分产生非有限结果')
    return sa


def _csv_bytes(record, acceleration):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['time_s', 'acc_g'])
    start, dt = record['start_time_s'], record['dt_s']
    writer.writerows((f'{start + i * dt:.15g}', f'{value:.15g}') for i, value in enumerate(acceleration))
    return stream.getvalue().encode('utf-8')


def process_waveforms(selection_result, files, parameters, output_dir, progress_callback=None):
    """Scale matching real uploads and write scaled-records.zip plus manifest.json.

    Missing/invalid records are explicitly returned; incomplete sets never
    claim the full selection's target statistics. Exact basenames take priority;
    a converted CSV may use the identical, case-sensitive stem only when that
    stem uniquely identifies one selection record and one uploaded CSV.
    The caller owns result.json.
    """
    parameters = parameters or {}
    mode = parameters.get('mode', 'conditional')
    if mode not in {'conditional', 'pga'}:
        raise ValueError('调幅模式须为 conditional 或 pga')
    target_pga = _positive(parameters.get('target_pga_g'), '目标PGA') if mode == 'pga' else None
    records = selection_result.get('records')
    if not isinstance(records, list) or not records:
        raise ValueError('需要实际条件谱匹配选波结果的records清单')
    if len(records) > 100 or not isinstance(files, list) or len(files) > 100:
        raise ValueError('一次最多处理100条记录文件')
    periods = _vector(selection_result.get('periods_s'), '目标周期')
    target_median = _vector(selection_result.get('target_median_sa_g'), '目标谱中位数')
    target_std = _vector(selection_result.get('target_ln_std'), '目标lnSa标准差')
    if not (len(periods) == len(target_median) == len(target_std)) or np.any(periods <= 0) or np.any(target_median <= 0) or np.any(target_std < 0):
        raise ValueError('目标周期、谱中位数和lnSa标准差必须对应且有效')
    damping = selection_result.get('damping_ratio', .05)
    upload_map = {}
    total_bytes = 0
    for upload in files:
        name = _basename(upload.get('name', ''))
        if name in upload_map:
            raise ValueError('上传文件basename重复，无法唯一配对：' + name)
        content = upload.get('content', '')
        if not isinstance(content, str) or len(content) > MAX_RECORD_BYTES * 4 / 3 + 8:
            raise ValueError('文件内容须为大小受限的base64字符串')
        try:
            raw = base64.b64decode(content, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError('文件base64内容无效：' + name) from None
        total_bytes += len(raw)
        if total_bytes > 128 * 1024 * 1024:
            raise ValueError('一次上传的记录合计不超过128 MiB')
        upload_map[name] = raw
    selection_names = [_basename(selected.get('filename', '')) for selected in records]
    selection_stems = {}
    csv_stems = {}
    for name in selection_names:
        selection_stems.setdefault(Path(name).stem, []).append(name)
    for name in upload_map:
        if Path(name).suffix.lower() == '.csv':
            csv_stems.setdefault(Path(name).stem, []).append(name)
    matches = []
    for name in selection_names:
        if name in upload_map:
            matches.append({'method': 'exact_basename', 'selected_filename': name, 'uploaded_filename': name})
            continue
        stem = Path(name).stem
        candidates = csv_stems.get(stem, [])
        if not candidates:
            matches.append(None)
            continue
        if len(selection_stems[stem]) != 1:
            raise ValueError('同名主体CSV无法唯一对应多条选波记录：' + ', '.join(selection_stems[stem])
                             + '；请上传各自完整同名的原始文件')
        if len(candidates) != 1:
            raise ValueError('选波记录 ' + name + ' 对应多个CSV：' + ', '.join(candidates)
                             + '；请只保留一个明确对应文件')
        matches.append({'method': 'unique_same_stem_csv', 'selected_filename': name,
                        'uploaded_filename': candidates[0], 'stem': stem, 'case_sensitive': True})
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    processed, missing, invalid, spectra, used = [], [], [], [], set()
    warnings = []
    if mode == 'pga':
        warnings.append('本次按PGA重新调幅，改变原Sa(T1)条件谱匹配尺度；以下匹配误差由最终时程重新计算，不沿用原选波误差。')
    with zipfile.ZipFile(directory / 'scaled-records.zip', 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for position, selected in enumerate(records, 1):
            name = selection_names[position - 1]
            match = matches[position - 1]
            identity = {'record_index': selected.get('record_index'), 'filename': name}
            if match is None:
                missing.append({**identity, 'reason': '未上传完整同名原始记录或唯一同名主体的转换CSV'})
                continue
            uploaded_name = match['uploaded_filename']
            used.add(uploaded_name)
            try:
                record = parse_record(uploaded_name, upload_map[uploaded_name])
                source_scale = _positive(selected.get('scale_factor'), '条件谱调幅系数')
                original = record['acceleration_g']
                original_pga = float(np.max(np.abs(original)))
                if original_pga <= 0:
                    raise ValueError('零加速度记录不能用于调幅或对数谱比较')
                scale = target_pga / original_pga if mode == 'pga' else source_scale
                adjusted = original * scale
                if not np.all(np.isfinite(adjusted)):
                    raise ValueError('调幅后存在非有限加速度')
                # PSA is linear under scalar amplitude changes. Compute once from
                # the final real samples, and recover original PSA by exact scale.
                adjusted_sa = response_spectrum(adjusted, record['dt_s'], periods, damping)
                if np.any(adjusted_sa <= 0):
                    raise ValueError('响应谱为零，无法计算对数谱匹配误差')
                original_sa = adjusted_sa / scale
            except (ValueError, TypeError) as exc:
                invalid.append({**identity, 'uploaded_filename': uploaded_name, 'file_match': match, 'reason': str(exc)})
                continue
            key = f'record-{position:04d}'
            original_csv = _csv_bytes(record, original)
            scaled_csv = _csv_bytes(record, adjusted)
            archive.writestr(f'source/{key}{Path(uploaded_name).suffix.lower()}', upload_map[uploaded_name])
            archive.writestr(f'original/{key}.csv', original_csv)
            archive.writestr(f'scaled/{key}.csv', scaled_csv)
            info = {key: value for key, value in record.items() if key != 'acceleration_g'}
            info.update(identity)
            info.update({'uploaded_filename': uploaded_name, 'file_match': match,
                         'selection_scale_factor': source_scale, 'scale_factor': float(scale),
                         'original_pga_g': original_pga, 'scaled_pga_g': float(np.max(np.abs(adjusted))),
                         'original_sa_g': original_sa.tolist(), 'scaled_sa_g': adjusted_sa.tolist(),
                         'scaled_csv_sha256': hashlib.sha256(scaled_csv).hexdigest(),
                         'original_csv': f'original/{key}.csv', 'scaled_csv': f'scaled/{key}.csv'})
            processed.append(info)
            spectra.append(adjusted_sa)
            if progress_callback:
                progress_callback(f'已处理 {len(processed)}/{len(records)} 条记录：{name}', position / len(records))
        complete = len(processed) == len(records)
        comparison = {'complete_record_set': complete, 'record_count': len(processed),
                      'periods_s': periods.tolist(), 'target_median_sa_g': target_median.tolist(),
                      'target_ln_std': target_std.tolist(), 'computed_from': 'uploaded_acceleration_time_histories',
                      'sample_median_sa_g': None, 'sample_ln_std': None,
                      'mean_ln_sa_rmse': None, 'max_median_relative_error': None, 'ln_std_rmse': None}
        if spectra:
            log_sa = np.log(np.array(spectra))
            mean_ln = np.mean(log_sa, axis=0)
            median = np.exp(mean_ln)
            comparison.update({'sample_median_sa_g': median.tolist(),
                               'mean_ln_sa_rmse': float(np.sqrt(np.mean((mean_ln - np.log(target_median)) ** 2))),
                               'max_median_relative_error': float(np.max(np.abs(median / target_median - 1)))})
            if len(spectra) >= 2:
                sample_std = np.std(log_sa, axis=0, ddof=1)
                comparison.update({'sample_ln_std': sample_std.tolist(),
                                   'ln_std_rmse': float(np.sqrt(np.mean((sample_std - target_std) ** 2)))})
        if not complete:
            warnings.append('记录集不完整；当前谱统计仅对应已处理记录，不能作为完整选波组的最终验收。')
        if len(processed) == 1:
            warnings.append('只有一条有效记录，样本lnSa标准差及其误差不定义。')
        status = 'completed' if complete else ('partial' if processed else 'needs_records')
        result = {'version': VERSION, 'status': status, 'mode': mode, 'target_pga_g': target_pga,
                  'artifact_name': 'scaled-records.zip', 'waveforms_generated': bool(processed),
                  'waveform_modified_for_spectral_matching': False, 'edp_generated': False,
                  'periods_s': periods.tolist(), 'target_median_sa_g': target_median.tolist(),
                  'target_ln_std': target_std.tolist(),
                  'matched_median_sa_g': comparison['sample_median_sa_g'],
                  'matched_ln_std': comparison['sample_ln_std'],
                  'complete_record_set': complete,
                  'processed_records': processed, 'missing_records': missing, 'invalid_records': invalid,
                  'unused_uploads': sorted(set(upload_map) - used), 'warnings': warnings,
                  'spectral_comparison': comparison,
                  'spectrum_method': {'name': 'Newmark average acceleration PSA', 'gamma': .5, 'beta': .25,
                                      'damping_ratio': float(damping), 'max_step_over_min_period': 1 / 50,
                                      'input_interpolation': 'linear during integration only',
                                      'free_response_tail_max_periods': 2,
                                      'output_acceleration_units': 'g', 'gravity_m_s2': GRAVITY_M_S2,
                                      'baseline_correction': 'none'}}
        manifest = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        archive.writestr('manifest.json', manifest)
    (directory / 'waveform-manifest.json').write_text(manifest, encoding='utf-8')
    return result
