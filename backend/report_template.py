"""Shared, print-friendly structure for system-specific calculation reports."""

from html import escape
import math


def e(value):
    return escape(str(value), quote=True)


def number(value, digits=2):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(value):
        return "—"
    return f"{value:.3e}" if abs(value) >= 10_000_000 else f"{value:.{digits}f}"


def mean_assessment_block(mean, criteria):
    title='<h3>确定性韧性评估（基于样本均值）</h3>'
    if not mean.get('available'):
        return title+'<p>样本指标不完整，无法给出均值分级。</p>'
    metrics=table(['指标','样本均值','目标值','归一化指标'],[
        ('功能损失',f"{number(mean['mean_loss']*100,2)}%",f"{number(criteria['lossTarget']*100,2)}%",f"RL = {number(mean['rl'],4)}"),
        ('恢复时间',f"{number(mean['mean_recovery_days'],2)} 天",f"{number(criteria['recoveryTarget'],2)} 天",f"RT = {number(mean['rt'],4)}")
    ],'均值指标与确定性分级')
    outcome='达到' if mean['meets_target'] else '未达到'
    return (title+f"<p>将 {mean['sample_count']} 个蒙特卡洛样本的功能损失、恢复时间分别求均值，再按同一分级矩阵判定："
            f"<strong>{mean['grade']}级</strong>，{outcome}用户目标（{criteria['targetGrade']}级以内）。</p>"+metrics+
            '<p>该等级由两项指标的均值查表得到，不是样本等级的平均值、众数或代表样本等级。</p>')


def table(headers, rows, caption=None):
    heading = "".join(f"<th scope='col'>{e(item)}</th>" for item in headers)
    body = "".join("<tr>" + "".join(f"<td>{e(item)}</td>" for item in row) + "</tr>" for row in rows)
    title = f"<caption>{e(caption)}</caption>" if caption else ""
    return f"<table>{title}<thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table>"


def recovery_chart(days, mean, p05=None, p95=None):
    """Plot the sample mean and, when available, its P05–P95 envelope."""
    points = [(float(day), float(value)) for day, value in zip(days, mean)]
    if not points:
        return "<p>没有可绘制的恢复曲线。</p>"
    last_day = max(points[-1][0], 1.0)
    x = lambda day: 52 + 764 * day / last_day
    y = lambda value: 238 - 188 * max(0.0, min(1.0, value))
    line = " ".join(f"{x(day):.1f},{y(value):.1f}" for day, value in points)
    band = ""
    if p05 is not None and p95 is not None and len(p05) == len(points) == len(p95):
        lower = [(day, float(value)) for (day, _), value in zip(points, p05)]
        upper = [(day, float(value)) for (day, _), value in zip(points, p95)]
        coords = upper + list(reversed(lower))
        polygon = " ".join(f"{x(day):.1f},{y(value):.1f}" for day, value in coords)
        band = f"<polygon points='{polygon}' fill='#d8e8f5'/>"
    return ("<figure><svg viewBox='0 0 860 280' role='img' aria-label='恢复功能样本均值曲线与百分位区间'>"
            "<path d='M52 50V238H816' fill='none' stroke='#7a8794' stroke-width='1.5'/>"
            f"{band}<polyline points='{line}' fill='none' stroke='#123f70' stroke-width='4'/>"
            f"<text x='14' y='54'>1.0</text><text x='14' y='242'>0</text>"
            f"<text x='52' y='264'>0 天</text><text x='760' y='264'>{number(last_day, 0)} 天</text>"
            "</svg><figcaption>蓝线为样本均值，浅蓝色为 P05–P95 区间。</figcaption></figure>")


def document(title, subtitle, sections):
    content = "".join(f"<section><h2>{e(heading)}</h2>{body}</section>" for heading, body in sections)
    return f"""<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width, initial-scale=1'><title>{e(title)}</title>
<style>
@page{{size:A4;margin:19mm 18mm}}*{{box-sizing:border-box}}
body{{font:14px/1.72 'Microsoft YaHei','Noto Sans CJK SC',sans-serif;color:#202b36;max-width:900px;margin:0 auto;padding:28px 24px}}
h1{{font-size:27px;line-height:1.35;margin:0 0 8px;color:#102b44}}h2{{font-size:19px;margin:30px 0 12px;padding-bottom:5px;border-bottom:1px solid #bac9d6;color:#173d5e}}
h3{{font-size:15px;margin:19px 0 7px;color:#234967}}p{{margin:8px 0}}.subtitle{{color:#526779;margin-bottom:25px}}
table{{width:100%;border-collapse:collapse;margin:12px 0 16px;font-size:12.5px;table-layout:fixed}}caption{{text-align:left;font-weight:600;margin-bottom:6px}}
th,td{{border:1px solid #cbd3da;padding:6px 8px;vertical-align:middle;overflow-wrap:anywhere}}th{{background:#eaf1f6;text-align:left}}
tr{{break-inside:avoid}}figure{{margin:16px 0}}svg{{width:100%;height:auto}}figcaption{{font-size:12px;color:#61707d;text-align:center}}
.meta{{color:#526779;font-size:12px}}.lead{{font-size:15px}}ul{{padding-left:22px}}li{{margin:4px 0}}
section{{break-inside:auto}}@media print{{body{{padding:0}}h2,h3,figcaption{{break-after:avoid}}figure{{break-inside:avoid}}}}
</style></head><body><h1>{e(title)}</h1><p class='subtitle'>{e(subtitle)}</p>{content}</body></html>"""
