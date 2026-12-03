"""Serialization and rule validation, independent of either medical model."""
import json
import math
import numpy as np
import os
import threading
import time


# JSON status/result files are updated by the HTTP thread and the background
# calculation thread at the same time.  A shared lock plus a unique temporary
# filename prevents Windows from rejecting concurrent ``.tmp`` replacements.
_WRITE_LOCK = threading.RLock()

def read_json(path):
    """Allow brief Windows sharing locks while a status file is replaced."""
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.02 * (attempt + 1))

def clean(value):
    if isinstance(value,np.ndarray): return clean(value.tolist())
    if isinstance(value,np.generic): return clean(value.item())
    if isinstance(value,float) and not math.isfinite(value): return None
    if isinstance(value,dict): return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [clean(v) for v in value]
    return value

def write_json(path,value):
    path = path.resolve()
    payload = json.dumps(clean(value), ensure_ascii=False, indent=2, allow_nan=False)
    with _WRITE_LOCK:
        temporary = path.with_name(
            f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp'
        )
        try:
            temporary.write_text(payload, encoding='utf-8')
            # A browser poll can briefly hold status.json open on Windows.
            # Retry the atomic replacement instead of turning a completed
            # calculation into a failed task.
            for attempt in range(12):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == 11:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

def stats(values):
    a=np.asarray(values,dtype=float)
    if not np.isfinite(a).all():
        return dict(mean=None,p05=None,p95=None,unresolved=int(np.sum(~np.isfinite(a))))
    return dict(mean=float(a.mean()),p05=float(np.quantile(a,.05)),p95=float(np.quantile(a,.95)),unresolved=0)

def validate_criteria(c):
    n=c.get('count')
    if type(n) is not int or not 2<=n<=6: raise ValueError('等级数量须为2–6')
    for key in ('lossTarget','recoveryTarget'):
        v=c.get(key)
        if type(v) not in (int,float) or not math.isfinite(v) or v<=0:
            raise ValueError('指标目标须为有限正数')
    if c['lossTarget']>1: raise ValueError('功能损失目标须不大于1')
    if type(c.get('targetGrade')) is not int or not 1<=c['targetGrade']<=n:
        raise ValueError('目标等级超出范围')
    for key in ('rl','rt'):
        a=c.get(key)
        if not isinstance(a,list) or len(a)!=n-1 or any(type(x) not in (int,float) or not math.isfinite(x) or x<=0 for x in a) or any(x>=y for x,y in zip(a,a[1:])):
            raise ValueError('分界系数须为递增正数，且比等级数量少1')
    m=c.get('matrix')
    if not isinstance(m,list) or len(m)!=n or any(not isinstance(row,list) or len(row)!=n or any(type(v) is not int or not 1<=v<=n for v in row) for row in m):
        raise ValueError('等级矩阵尺寸或单元值无效')


def mean_grade(samples, criteria, loss_key='loss'):
    """Classify the pair of raw indicator means, rather than the sample grades."""
    result=dict(available=False,basis='sample_means',sample_count=len(samples),grade=None)
    if not samples:
        return result
    try:
        values=np.array([[s[loss_key],s['recovery_days']] for s in samples],dtype=float)
    except (KeyError,TypeError,ValueError):
        return result
    if not np.isfinite(values).all():
        return result
    loss,recovery=values.mean(axis=0)
    rl=float(loss/criteria['lossTarget']);rt=float(recovery/criteria['recoveryTarget'])
    row=int(np.searchsorted(criteria['rl'],rl,side='right'))
    col=int(np.searchsorted(criteria['rt'],rt,side='right'))
    grade=criteria['matrix'][row][col]
    return dict(available=True,basis='sample_means',sample_count=len(samples),
                mean_loss=float(loss),mean_recovery_days=float(recovery),rl=rl,rt=rt,
                row=row,col=col,grade=grade,meets_target=grade<=criteria['targetGrade'])
