"""Generate retrofit responses from costs and physical modification factors."""
import numpy as np
from .medical_enhancement_models import number, base_arrays
from .medical_faulttree_service import load_data, calculate_response, GROUPS
from .medical_joint_edp import compile_fragility


def validate_parameters(rows, ids):
    if not isinstance(rows, list) or len(rows) > len(ids):
        raise ValueError('加固参数须为当前医院的参数表')
    result = []; seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('医院加固参数格式无效')
        hospital = str(row.get('hospital', ''))
        if hospital not in ids or hospital in seen:
            raise ValueError('加固参数存在其他案例医院或重复医院')
        seen.add(hospital)
        # Inputs describe both engineering alternatives; selection is a solver
        # decision, never a user-provided enable/disable field.
        item = dict(hospital=hospital,
                    structural_cost=number(row.get('structural_cost'), f'{hospital}结构加固费用（万元）'),
                    edp_factor=number(row.get('edp_factor'), f'{hospital}全部EDP折减系数', 0, 1),
                    nonstructural_cost=number(row.get('nonstructural_cost'), f'{hospital}非结构加固费用（万元）'),
                    median_factor=number(row.get('median_factor'), f'{hospital}易损性中位值放大系数', 1),
                    component_factors={})
        if item['edp_factor'] <= 0:
            raise ValueError('EDP折减系数须大于0')
        overrides = row.get('component_factors', {})
        if not isinstance(overrides, dict) or len(overrides) > 46:
            raise ValueError('构件系数须按1–46编号填写')
        for key, value in overrides.items():
            if str(key) not in [str(i) for i in range(1, 47)]:
                raise ValueError('构件编号须为1–46')
            item['component_factors'][str(key)] = number(value, '构件中位值放大系数', 1)
        result.append(item)
    if not result:
        raise ValueError('请至少填写一家医院的结构费用、EDP折减系数、非结构费用和中位值放大系数')
    return result


def component_catalog(data):
    parameters = compile_fragility(data['fragility'], GROUPS)
    return [dict(id=str(i+1), name=str(data['fragility'].iloc[i+2, 1]),
                 demand_type=('PFA', 'PFV', 'PFD', 'IDR')[p[0]], has_parameters=bool(np.isfinite(p[1]).any()))
            for i, p in enumerate(parameters)]


def generate_responses(result, data_dir, rows, progress=lambda message: None):
    base = base_arrays(result); d = load_data(data_dir)
    if d['ids'] != base['ids']:
        raise ValueError('基准输入快照的医院顺序不一致，请重新计算功能分析')
    rows = validate_parameters(rows, base['ids'])
    c = dict(result['config'], samples=base['n'], seed=base['seed'], mode='uncertain')
    progress('正在复核基准抽样，并计算加固后的逐场景医院响应')
    baseline = calculate_response(d, c)
    if not (np.allclose(baseline['weighted_post'].T, base['post'], rtol=1e-12, atol=1e-12)
            and np.array_equal(baseline['repair'].T, base['repair'])):
        raise ValueError('基准样本与输入快照不能复现，请重新运行当前版本功能分析')
    lookup = {r['hospital']: r for r in rows}; actions = []
    for label, structural, nonstructural in [('结构加固', True, False), ('非结构加固', False, True), ('综合加固', True, True)]:
        selected = {i:lookup[h] for i,h in enumerate(base['ids']) if h in lookup}
        if not selected:
            continue
        alpha = np.ones(base['h']); gamma = np.ones((base['h'],46))
        for i, r in selected.items():
            if structural: alpha[i] = r['edp_factor']
            if nonstructural:
                gamma[i,:] = r['median_factor']
                for key, value in r['component_factors'].items(): gamma[i,int(key)-1] = value
        progress(f'正在计算{label}：统一EDP样本、故障树、科室状态及结构工期')
        response = calculate_response(d, c, alpha, gamma)
        for i, r in selected.items():
            cost = (r['structural_cost'] if structural else 0) + (r['nonstructural_cost'] if nonstructural else 0)
            actions.append(dict(hospital=r['hospital'], label=label, cost=cost,
                edp_factor=float(alpha[i]), median_factors=gamma[i].tolist(),
                capacity=response['weighted_post'][i].tolist(), repair_days=response['repair'][i].tolist(),
                damage_states=response['ds'][i].tolist(), departments=response['departments'][i].tolist()))
    return dict(actions=actions, parameters=rows, generation='joint-edp-v1',
                baseline_edp_sha256=baseline['sampled_edp_sha256'], sample_count=base['n'], seed=base['seed'])
