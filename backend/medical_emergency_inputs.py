"""Independent casualty sampling and routing on an explicitly selected road dataset."""
import hashlib
import heapq
import numpy as np


def sample_demands(parameters, population, count, seed):
    p = np.asarray(parameters, dtype=float)
    pop = np.asarray(population, dtype=float)
    if p.shape != (len(pop), 6) or not np.isfinite(p).all():
        raise ValueError('伤员比例参数应为每个需求点的三组均值、标准差')
    means, std = p[:, ::2], p[:, 1::2]
    if (means < 0).any() or (means > 1).any() or (std < 0).any() or (std > 1).any() or (means.sum(axis=1) > 1).any():
        raise ValueError('比例均值和标准差须在0–1内，三类均值之和不得超过1；1%填写0.01')
    if not np.isfinite(pop).all() or (pop < 0).any():
        raise ValueError('需求点人口无效')
    # Separate stream from the hospital model and the reduction/optimizer RNG.
    rng = np.random.default_rng(np.random.SeedSequence([int(seed), 0x454D53]))
    ratios = np.empty((count, len(pop), 3))
    pending = np.ones((count, len(pop)), dtype=bool)
    draws = 0
    for _ in range(10000):
        s, d = np.nonzero(pending)
        if not len(s):
            break
        values = rng.normal(means[d], std[d]); draws += len(s)
        valid = ((values >= 0) & (values <= 1)).all(axis=1) & (values.sum(axis=1) <= 1)
        ratios[s[valid], d[valid]] = values[valid]
        pending[s[valid], d[valid]] = False
    if pending.any():
        raise ValueError('部分比例参数的有效抽样概率过低，请调整均值/标准差（不能产生负比例或总比例超过1）')
    exact = ratios * np.floor(pop)[None, :, None]
    # Largest remainder allocation preserves rounded total and population cap.
    counts = np.floor(exact).astype(np.int64)
    remaining = np.rint(exact.sum(axis=2)).astype(np.int64) - counts.sum(axis=2)
    order = np.argsort(-(exact - counts), axis=2, kind='stable')
    for rank in range(3):
        s, d = np.nonzero(remaining > rank)
        counts[s, d, order[s, d, rank]] += 1
    if counts.sum() <= 0:
        raise ValueError('生成的伤员需求全为零，请检查人口及伤员比例')
    return counts, dict(method='三类独立正态提议，拒绝负比例及合计大于1的联合样本；最大余数取整',
        seed=int(seed), sample_count=int(count), proposed_vectors=draws,
        parameters_basis='截断前正态分布均值和标准差',
        pairing='独立随机流生成需求，第s组需求与第s组医院能力配对，不施加供需相关性',
        sha256=hashlib.sha256(counts.astype('<i8').tobytes()).hexdigest(),
        realized_mean_ratios=ratios.mean(axis=0).tolist())


def distances_m(points, road_points):
    a, b = np.radians(points), np.radians(road_points)
    dl = a[:, None, :] - b[None, :, :]
    value = np.sin(dl[:, :, 1]/2)**2 + np.cos(a[:, None, 1])*np.cos(b[None, :, 1])*np.sin(dl[:, :, 0]/2)**2
    return 6371000 * 2 * np.arcsin(np.sqrt(np.clip(value, 0, 1)))


def route_candidates(road, nodes, candidates, max_snap_m=500):
    points = np.array([[x['lon'], x['lat']] for x in nodes], dtype=float)
    road_points = np.column_stack((road['lon'], road['lat']))
    if not np.isfinite(points).all() or not np.isfinite(road_points).all():
        raise ValueError('路网/需求点坐标无效')
    distances = distances_m(points, road_points)
    snaps = distances.argmin(axis=1); offsets = distances[np.arange(len(nodes)), snaps]
    if (offsets > max_snap_m).any():
        bad = [str(nodes[i]['id']) for i in np.flatnonzero(offsets > max_snap_m)[:8]]
        raise ValueError(f'所选道路路网未覆盖需求点，或接入距离超过{max_snap_m:g}米：'+ '、'.join(bad)+'。请导入同地区路网或核对坐标；不会使用异地路网/直线时间替代。')
    lookup = {str(x['id']): i for i, x in enumerate(nodes)}
    targets = [snaps[lookup[str(x['id'])]] for x in candidates]
    weights, capacity = road['base_free_time'], road['base_capacity']
    adjacency = [[] for _ in road['node_ids']]
    for u, v in zip(*np.nonzero(capacity > 0)):
        t = float(weights[u, v])
        if not np.isfinite(t) or t <= 0:
            raise ValueError('路网存在无效的道路长度、速度或通行时间')
        adjacency[u].append((v, t))
    cache = {}
    for origin in set(snaps.tolist()):
        dist = np.full(len(adjacency), np.inf); dist[origin] = 0; queue = [(0., origin)]
        while queue:
            cost, u = heapq.heappop(queue)
            if cost > dist[u]:
                continue
            for v, time in adjacency[u]:
                if cost + time < dist[v]:
                    dist[v] = cost + time; heapq.heappush(queue, (dist[v], v))
        cache[origin] = dist[targets]
    travel = np.asarray([cache[u] for u in snaps])
    return [[float(x) if np.isfinite(x) else None for x in row] for row in travel], dict(
        method='既有道路案例双向路网最短时间，边权=长度(km)/速度(km/h)×60；容量≤0的边不通行',
        traffic_state='静态自由流基准；未叠加震后损伤或拥堵抽样',
        access_assumption='需求点投影至最近道路节点，不计节点外接入时间；同一道路节点间为0分钟',
        max_snap_m=float(max_snap_m), unreachable_pairs=int((~np.isfinite(travel)).sum()),
        node_mapping=[dict(demand_node=str(node['id']),road_node=str(road['node_ids'][snaps[i]]),distance_m=float(offsets[i])) for i,node in enumerate(nodes)])
