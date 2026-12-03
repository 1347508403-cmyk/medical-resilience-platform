"""SVG figures derived only from persisted medical calculation results."""

from .report_template import e, number


STATE_COLORS = ["#2f8a73", "#b1a644", "#de8b3c", "#cf5b4d", "#762d44"]
STATE_NAMES = ["完好", "轻微", "中等", "严重", "完全破坏"]


def _svg(body, label, height=340):
    return f"<figure><svg viewBox='0 0 860 {height}' role='img' aria-label='{e(label)}'>{body}</svg><figcaption>{e(label)}</figcaption></figure>"


def service_map(metadata, hospitals=None):
    """Actual input coordinates with each population point's nearest hospital."""
    sites = metadata["hospitals"]
    nodes = metadata["nodes"]
    all_points = sites + nodes
    west = min(float(p["lon"]) for p in all_points)
    east = max(float(p["lon"]) for p in all_points)
    south = min(float(p["lat"]) for p in all_points)
    north = max(float(p["lat"]) for p in all_points)
    x = lambda lon: 45 + 770 * (float(lon) - west) / max(east - west, 1e-9)
    y = lambda lat: 292 - 255 * (float(lat) - south) / max(north - south, 1e-9)
    status = {h["id"]: h for h in hospitals or []}
    parts = ["<rect x='40' y='33' width='780' height='265' fill='#f8fbfd' stroke='#cad7e0'/>" ]
    travel = metadata.get("travel_times", [])
    minutes = lambda value: float(value[0] if isinstance(value, list) else value)
    for i, node in enumerate(nodes):
        if i >= len(travel) or not travel[i]:
            continue
        nearest = min(range(min(len(sites), len(travel[i]))), key=lambda j: minutes(travel[i][j]))
        if minutes(travel[i][nearest]) <= 25:
            hospital = sites[nearest]
            parts.append(f"<path d='M{x(node['lon']):.1f},{y(node['lat']):.1f} L{x(hospital['lon']):.1f},{y(hospital['lat']):.1f}' stroke='#cedae3' stroke-width='1' fill='none'/>")
    for node in nodes:
        parts.append(f"<circle cx='{x(node['lon']):.1f}' cy='{y(node['lat']):.1f}' r='2.9' fill='#6b91ae'/>")
    seen_labels = []
    for site in sites:
        state = status.get(site["id"], {}).get("state")
        color = STATE_COLORS[state] if isinstance(state, int) and 0 <= state < len(STATE_COLORS) else "#174c78"
        px, py = x(site["lon"]), y(site["lat"])
        nearby = sum(abs(px - old_x) < 20 and abs(py - old_y) < 20 for old_x, old_y in seen_labels)
        label_y = py - 8 + nearby * 27
        seen_labels.append((px, py))
        parts.append(f"<circle cx='{px:.1f}' cy='{py:.1f}' r='8' fill='{color}' stroke='white' stroke-width='2'/><text x='{px+10:.1f}' y='{label_y:.1f}' font-size='13' font-weight='bold' fill='#21354d'>{e(site['id'])}</text>")
    parts.append("<text x='42' y='326' font-size='12' fill='#506478'>● 人口点　● 医院　线段：25 分钟内最近医院服务关系；位置按输入经纬度绘制</text>")
    label = "代表样本医院损伤状态空间分布" if hospitals else "区域医疗系统输入拓扑"
    if hospitals:
        legend = "　".join(f"{STATE_NAMES[i]}" for i in range(5))
        parts.append(f"<text x='42' y='344' font-size='12' fill='#506478'>医院颜色由绿到红：{e(legend)}</text>")
    return _svg("".join(parts), label + "；服务连线并非道路路径", 360 if hospitals else 340)


def histogram(values, title, unit, bins=16):
    data = [float(value) for value in values if value is not None]
    if not data:
        return "<p>没有可用样本，无法绘制直方图。</p>"
    low, high = min(data), max(data)
    if high == low:
        low = max(0.0, low - max(abs(low) * .1, .01))
        high += max(abs(high) * .1, .01)
    counts = [0] * bins
    for value in data:
        idx = min(bins - 1, int((value - low) / (high - low) * bins))
        counts[idx] += 1
    ymax = max(counts) or 1
    parts = ["<path d='M55 30V238H820' stroke='#718598' fill='none' stroke-width='1.5'/>"]
    for i, count in enumerate(counts):
        bar_height = 185 * count / ymax
        parts.append(f"<rect x='{60+i*46:.1f}' y='{238-bar_height:.1f}' width='39' height='{bar_height:.1f}' fill='#4889b9'/>")
    parts.extend([
        f"<text x='55' y='260' font-size='12'>{number(low,2)}</text>",
        f"<text x='765' y='260' font-size='12'>{number(high,2)} {e(unit)}</text>",
        f"<text x='15' y='35' font-size='12'>n={len(data)}</text>",
    ])
    return _svg("".join(parts), f"{title}直方图；每柱表示该区间的样本数", 275)


def representative_schedule(result):
    """Reproduce RECOVERY's exact greedy team assignment from saved audit arrays."""
    audit = result.get("audit", {})
    representative = audit.get("representative")
    if representative is None or not audit.get("order") or not audit.get("repair"):
        return []
    order = [int(row[representative]) for row in audit["order"]]
    repairs = [float(row[representative]) for row in audit["repair"]]
    order = [hospital for hospital in order if repairs[hospital] != 0]
    teams = int(result["config"]["teams"])
    if teams < 1:
        return []
    from .medical_recovery import repair_schedule
    assigned = [[] for _ in range(teams)]
    # Retain the full permutation: the shared scheduler excludes zero work.
    full_order = [int(row[representative]) for row in audit["order"]]
    for item in repair_schedule(full_order, teams, repairs):
        assigned[item['team']].append(item)

    return assigned


def gantt_chart(result):
    assigned = representative_schedule(result)
    if not any(assigned):
        return "<p>该代表样本没有需要修复的医院。</p>"
    names = [site["id"] for site in result["metadata"]["hospitals"]]
    last = max(item["end"] for team in assigned for item in team)
    height = 80 + len(assigned) * 48
    parts = [f"<path d='M95 28V{height-35}H815' stroke='#718598' fill='none'/>"]
    for team_index, team in enumerate(assigned):
        yy = 52 + team_index * 48
        parts.append(f"<text x='13' y='{yy+13}' font-size='13'>队伍 {team_index+1}</text>")
        for item in team:
            xx = 97 + 710 * item["start"] / max(last, 1)
            width = max(3, 710 * item["duration"] / max(last, 1))
            parts.append(f"<rect x='{xx:.1f}' y='{yy}' width='{width:.1f}' height='23' rx='3' fill='#3977a8'/><text x='{xx+4:.1f}' y='{yy+16}' font-size='11' fill='white'>{e(names[item['hospital']])}</text>")
    parts.append(f"<text x='95' y='{height-12}' font-size='12'>0 天</text><text x='758' y='{height-12}' font-size='12'>{number(last,0)} 天</text>")
    return _svg("".join(parts), "代表样本医院修复甘特图；条形位置与长度分别对应开工及持续时间", height)


def grading_chart(criteria, row):
    n = criteria["count"]
    colors = ["#d9eee8", "#e8f2d1", "#fce7bf", "#f6c8ae", "#eab1b3", "#d99bc0"]
    parts = ["<text x='88' y='20' font-size='13'>RL 行 × RT 列 → 韧性等级</text>"]
    for j in range(n):
        parts.append(f"<text x='{105+j*75}' y='39' font-size='11' fill='#486075'>RT{j+1}</text>")
    for i in range(n):
        parts.append(f"<text x='48' y='{69+i*42}' font-size='11' fill='#486075'>RL{i+1}</text>")
        for j in range(n):
            grade = criteria["matrix"][i][j]
            xx, yy = 90 + j * 75, 45 + i * 42
            parts.append(f"<rect x='{xx}' y='{yy}' width='70' height='37' fill='{colors[grade-1]}' stroke='#9aaebb'/><text x='{xx+27}' y='{yy+24}' font-size='14'>{grade}级</text>")
    base = 90 + n * 75 + 40
    peak = max(row["probabilities"]) or 1
    parts.append(f"<text x='{base}' y='28' font-size='13'>各等级样本频率</text>")
    for i, prob in enumerate(row["probabilities"]):
        yy = 50 + i * 42
        parts.append(f"<text x='{base}' y='{yy+16}' font-size='12'>{i+1}级</text><rect x='{base+36}' y='{yy}' width='{145*prob/peak:.1f}' height='22' fill='#3977a8'/><text x='{base+190}' y='{yy+16}' font-size='12'>{prob*100:.1f}%</text>")
    height = max(90 + 42 * n, 310)
    return _svg("".join(parts), "韧性分级规则矩阵与逐样本等级概率；目标值及分界系数见正文", height)
