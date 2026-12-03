"""Replay saved recovery decisions without reoptimizing or changing results."""
import numpy as np
from .medical_enhancement_models import base_arrays, expected_order, completion_times
from .medical_common import clean

def build(result, baseline):
    if result.get('stage') != 'recovery' or 'optimized' not in result:
        raise ValueError('仅完整恢复方案支持动态回放')
    b=base_arrays(baseline); c=result['config']
    order=[b['ids'].index(str(p['hospital'])) for p in sorted(result['plan'],key=lambda p:p['priority'])]
    ds=np.asarray(b['audit']['ds'],dtype=int).T
    if ds.shape!=(b['n'],b['h']) or ((ds<1)|(ds>5)).any():raise ValueError('原始结构损伤状态无效')
    covered=b['tt']<=25
    pop=np.array([p['population'] for p in b['meta']['nodes']])
    denom=covered.T@pop
    f=np.where(covered,np.exp(-.5*(b['tt']/25)**2)/(1-np.exp(-.5)),0)
    access=np.divide(f,denom[None,:],out=np.zeros_like(f),where=denom[None,:]>0)
    schedules={}
    for key,seq in [('baseline',expected_order(b)),('optimized',order)]:
        end,start,crew=completion_times(seq,b['repair'],c['teams'])
        schedules[key]=dict(end=end,start=start,crew=crew+1)
    return clean(dict(metadata=b['meta'],pre=b['pre'],post=b['post'],damage=ds-1,
        access=access,coef=b['coef'],schedules=schedules,count=b['n'],
        default_index=result['representative_index'],representatives=result['reduction']['representative_indices'],
        horizon=c['control_days']))
