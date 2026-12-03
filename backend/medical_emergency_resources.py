"""Shared physical resource constraints for every emergency optimizer."""
import numpy as np

MINIMA = np.array([30, 4, 6, 1, 1, 1], dtype=int)


def resource_rates(hours):
    return np.array([[0,3/72,1/72], [4,2,1/6], [4,1,1/9],
                     [0,4,4], [0,0,.4], [0,0,.4]]) * hours


def validate_allocation(allocation, opened, candidates, config):
    a = np.asarray(allocation, dtype=float); opened = np.asarray(opened, dtype=bool)
    m = len(candidates); rates = resource_rates(config['hours'])
    if a.shape != (m,6,3) or opened.shape != (m,) or not np.isfinite(a).all():
        raise ValueError('应急资源方案维度或数值无效')
    if (a < -1e-6).any() or np.max(np.abs(a-np.round(a)), initial=0) > 1e-5:
        raise ValueError('应急资源数量须为非负整数')
    a = np.round(a).astype(int); totals = a.sum(axis=2)
    if opened.sum() > config['max_sites'] or (totals.sum(axis=0) > config['resources']).any():
        raise ValueError('应急方案超过临时医疗点或资源上限')
    if a[~opened].any() or a[:, rates <= 0].any():
        raise ValueError('关闭点或不适用的伤情分配了资源')
    for j in np.flatnonzero(opened):
        if (totals[j] < MINIMA).any() or totals[j,1:3].sum() < 35 or totals[j,3:].sum() < 5:
            raise ValueError('应急方案未满足临时点最低资源配置')
        if 1000+20*totals[j,0] > candidates[j]['area'] + 1e-6:
            raise ValueError('应急方案超过候选点场地面积')
    return a


def treatment_capacity(allocation, hours):
    rates = resource_rates(hours); a = np.asarray(allocation)
    return np.stack([np.min(a[:,rates[:,k]>0,k]*rates[rates[:,k]>0,k], axis=1)
                     for k in range(3)], axis=1)
