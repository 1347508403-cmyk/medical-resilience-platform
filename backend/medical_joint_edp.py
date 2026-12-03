"""Vectorized original fault tree, conditional on each sampled floor EDP.

Only the fragility median is scaled. Beta, fault-tree topology, and external
infrastructure availability retain their original definitions.
"""
import numpy as np
from . import medical_original as original

# Same stdlib CDF as the scalar oracle; no new platform runtime dependency.
_CDF = np.frompyfunc(original.norm.cdf, 1, 1)


def compile_fragility(frame, groups):
    return [(('PFA', 'PFV', 'PFD', 'IDR').index(frame.iloc[i+2, 2]),
             np.array([original.parse_value_from_raw(frame.iloc[i+2, 7-j]) for j in range(1, int(count)+1)]),
             np.array([original.parse_value_from_raw(frame.iloc[i+2, 10-j]) for j in range(1, int(count)+1)]))
            for i, count in enumerate(groups)]


def batch_failure(parameters, edp, external, scales=None):
    demand = np.asarray(edp)
    component = []
    for i, (kind, theta, beta) in enumerate(parameters):
        if np.isnan(theta).all():  # Original unused cold-water/sewage rows.
            component.append(np.full(demand.shape[:-1], np.nan))
            continue
        scale = 1 if scales is None else scales[i]
        z=np.nanmin(np.log(demand[..., kind, None] / (theta*scale)) / beta, axis=-1)
        component.append(np.asarray(_CDF(z),dtype=float))
    p = component
    a = [1-x for x in p]
    ps = original.PS(external, external, a[26], a[23], a[24], a[25])
    power = 1-(1-external)*p[26]
    hvac = original.HVAC(*a[15:23], 1-ps)
    gas = original.MGP(a[45], a[45], a[16], a[10], 1-ps)
    dr = original.DR(a[2], a[0], 1-hvac, power, a[28], a[39], a[29], a[42], a[44], a[25])
    ct = original.CT(a[2], a[0], 1-hvac, power, a[28], a[39], a[43], a[42], a[23])
    op = original.OR(a[2], a[0], 1-hvac, a[41], a[38], a[36], a[44], a[37], a[33], a[35], 1-ps, a[39], 1-gas)
    return np.stack([dr, ct, op, p[42]], axis=-1)
