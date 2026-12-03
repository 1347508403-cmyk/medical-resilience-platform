"""Weighted, normalized L1 k-medoids on complete Monte Carlo scenario rows.

Medoids are original samples (never independently resampled hospital columns).
Cluster mass, not 1/K, is used in the stochastic program. Ties pin medoids to
their own clusters so requested K is preserved even for duplicate scenarios.
"""
import numpy as np


def reduce_scenarios(features, count, seed=0, max_iter=30, names=None):
    x = np.asarray(features, dtype=float)
    if x.ndim != 2 or not len(x) or not x.shape[1] or not np.isfinite(x).all():
        raise ValueError('场景特征必须是非空、有限的二维矩阵')
    n = len(x)
    if type(count) is not int or not 1 <= count <= n:
        raise ValueError(f'缩减后场景数 K 必须是 1–{n} 的整数')
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('缩减随机种子必须为非负整数')
    scale = np.ptp(x, axis=0)
    active = scale > 1e-12
    z = (x[:, active] - x[:, active].min(axis=0)) / scale[active]
    # Bound memory at O(N²), without constructing N×N×features arrays.
    distances = np.zeros((n, n), dtype=float)
    for col in z.T:
        distances += np.abs(col[:, None] - col[None, :])
    distances /= max(1, z.shape[1])
    rng = np.random.RandomState(seed)
    medoids = [int(rng.randint(n))]
    nearest = distances[:, medoids[0]].copy()
    while len(medoids) < count:
        scores = nearest.copy()
        scores[medoids] = -1
        nxt = int(np.argmax(scores))
        medoids.append(nxt)
        nearest = np.minimum(nearest, distances[:, nxt])
    medoids = np.asarray(medoids, dtype=int)
    iterations = 0
    for iteration in range(max_iter):
        labels = np.argmin(distances[:, medoids], axis=1)
        labels[medoids] = np.arange(count)
        updated = medoids.copy()
        for k in range(count):
            members = np.flatnonzero(labels == k)
            costs = distances[np.ix_(members, members)].sum(axis=1)
            # Retain current medoid on equal cost, avoiding oscillating ties.
            best = members[np.argmin(costs)]
            current = np.flatnonzero(members == medoids[k])[0]
            if costs.min() < costs[current] - 1e-12:
                updated[k] = best
        iterations = iteration + 1
        if np.array_equal(updated, medoids):
            break
        medoids = updated
    labels = np.argmin(distances[:, medoids], axis=1)
    labels[medoids] = np.arange(count)
    sizes = np.bincount(labels, minlength=count)
    weights = sizes / n
    errors = distances[np.arange(n), medoids[labels]]
    return dict(method='normalized_l1_k_medoids', original_count=n,
                reduced_count=count, seed=seed, iterations=iterations,
                representative_indices=medoids.tolist(), weights=weights.tolist(),
                cluster_sizes=sizes.tolist(), assignments=labels.tolist(),
                mean_distance=float(errors.mean()), max_distance=float(errors.max()),
                feature_names=names or [f'feature_{i}' for i in range(x.shape[1])],
                feature_ranges=scale.tolist(), normalization='各特征极差归一化，常量列不参与距离',
                weight_rule='簇内原始样本数 / 原始样本总数')
