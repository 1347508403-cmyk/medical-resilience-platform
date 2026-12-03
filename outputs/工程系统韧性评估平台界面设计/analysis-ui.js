(function () {
  "use strict";

  const state = window.ANALYSIS_STATE = Object.assign({
    method: "mc", sample: 1, sampleCount: 1000, controlDays: 21,
    teams: 6, fragility: "baseline", recovery: "importance"
  }, window.ANALYSIS_STATE || {});
  const statusNames = ["normal", "minor", "moderate", "severe"];
  const damageNames = ["基本完好", "轻微破坏", "中等破坏", "严重破坏"];
  const colors = ["#1a9d65", "#dba02b", "#ef7c34", "#dd4059"];
  const cache = new Map();
  const fmt = (value, digits = 3) => Number(value).toFixed(digits);
  const safe = value => String(value).replace(/[&<>\"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const mean = values => values.reduce((sum, value) => sum + value, 0) / values.length;
  const distributionBins = values => {
    const lo = Math.min(...values), hi = Math.max(...values);
    const candidates = [0.01, 0.02, 0.025, 0.04, 0.05, 0.1];
    const step = candidates.reduce((best, next) => Math.abs((hi - lo) / next - 7) < Math.abs((hi - lo) / best - 7) ? next : best, candidates[0]);
    const lower = Math.max(0, Math.floor(lo / step) * step);
    const upper = Math.min(1, Math.ceil(hi / step) * step);
    const count = Math.max(1, Math.round((upper - lower) / step));
    return Array.from({ length: count + 1 }, (_, index) => Number((lower + index * step).toFixed(5)) + (index === count ? 0.000001 : 0));
  };
  const quantile = (values, p) => {
    const sorted = [...values].sort((a, b) => a - b);
    return sorted[Math.round((sorted.length - 1) * p)];
  };

  function random(seed) {
    let x = seed | 0;
    x = Math.imul(x ^ (x >>> 16), 0x21f0aaad);
    x = Math.imul(x ^ (x >>> 15), 0x735a2d97);
    return ((x ^ (x >>> 15)) >>> 0) / 4294967296;
  }

  function componentState(id, sample, bridge = false) {
    const seed = Number(id) * 7919 + sample * 104729 + (bridge ? 3701 : 0);
    const macro = sample ? (random(sample * 53) - 0.5) * 0.38 : 0;
    const vulnerability = state.fragility === "sensitive" ? 0.11 : 0;
    const u = random(seed + 71) + macro + vulnerability + (bridge ? 0.06 : 0);
    const rank = u < 0.63 ? 0 : u < 0.79 ? 1 : u < 0.93 ? 2 : 3;
    const initial = [1, 0.76, 0.43, 0.10][rank];
    const teamFactor = 6 / Number(state.teams);
    // UI-only strategy sensitivity; an optimization solver is not integrated.
    const priorityFactor = state.recovery === "optimization" ? 0.85 : (bridge ? 0.8 : 1);
    const recovery = rank === 0 ? 0 : ([0, 3, 10, 21][rank] + random(seed + 23) * [0, 4, 9, 12][rank]) * teamFactor * priorityFactor;
    return { id, rank, initial, recovery, bridge };
  }

  function currentSample() { return state.method === "mc" ? Number(state.sample) : 0; }
  window.analysisStatusForEdge = edge => statusNames[componentState(edge.id, currentSample()).rank];
  window.analysisStatusForBridge = bridge => statusNames[componentState(bridge.id, currentSample(), true).rank];

  function qAt(components, day) {
    return mean(components.map(c => c.recovery === 0 ? 1 : c.initial + (1 - c.initial) * Math.min(1, day / c.recovery)));
  }

  function makeRun(sample) {
    const geo = window.REAL_GEO_DATA;
    const components = [...geo.topology.edges.map(edge => componentState(edge.id, sample)),
      ...geo.topology.bridges.map(bridge => componentState(bridge.id, sample, true))];
    const control = Number(state.controlDays);
    const q0 = qAt(components, 0);
    const r = mean(components.map(c => {
      if (!c.recovery) return 1;
      return control < c.recovery
        ? c.initial + (1 - c.initial) * control / (2 * c.recovery)
        : 1 - (1 - c.initial) * c.recovery / (2 * control);
    }));
    let low = 0, high = Math.max(...components.map(c => c.recovery));
    if (q0 >= 0.9) high = 0;
    else for (let step = 0; step < 24; step++) {
      const mid = (low + high) / 2;
      if (qAt(components, mid) >= 0.9) high = mid; else low = mid;
    }
    return { components, q0, t90: high, r };
  }

  function results() {
    const key = [state.method, state.sampleCount, state.controlDays, state.teams, state.fragility, state.recovery].join("|");
    if (!cache.has(key)) {
      const runs = Array.from({ length: state.method === "mc" ? Number(state.sampleCount) : 1 }, (_, i) => makeRun(state.method === "mc" ? i + 1 : 0));
      cache.clear();
      cache.set(key, runs);
    }
    const runs = cache.get(key);
    const selected = runs[state.method === "mc" ? Number(state.sample) - 1 : 0] || runs[0];
    const counts = statusNames.map((_, rank) => selected.components.filter(c => c.rank === rank).length);
    window.ANALYSIS_DEMO_SUMMARY = {
      method: state.method, sample: state.sample, sampleCount: runs.length, controlDays: state.controlDays,
      q0: mean(runs.map(run => run.q0)), t90: mean(runs.map(run => run.t90)), r: mean(runs.map(run => run.r)),
      damageCounts: counts, selectedQ0: selected.q0
    };
    return { runs, selected, counts, summary: window.ANALYSIS_DEMO_SUMMARY };
  }

  let assessmentCacheKey = '', assessmentSamples = [];
  window.getAnalysisAssessmentSamples = function () {
    const key = [state.sampleCount, state.teams, state.fragility, state.recovery].join('|');
    if (key !== assessmentCacheKey) {
      assessmentSamples = Array.from({length: Number(state.sampleCount)}, (_, i) => {
        const run = makeRun(i + 1);
        return { loss: 1 - run.q0, recoveryDays: Math.max(...run.components.map(c => c.recovery)) };
      });
      assessmentCacheKey = key;
    }
    return assessmentSamples.map(sample => ({...sample}));
  };

  function histogram(values, bins, options) {
    const { key, axis, percent = true, color = "#2680ed" } = options;
    const counts = bins.slice(1).map(() => 0);
    values.forEach(value => {
      let bin = bins.findIndex((upper, index) => index > 0 && value < upper) - 1;
      if (bin < 0) bin = value < bins[0] ? 0 : counts.length - 1;
      counts[bin]++;
    });
    const heights = counts.map(count => percent ? 100 * count / values.length : count);
    const highest = Math.max(...heights, 1);
    const maxY = percent ? Math.max(10, Math.ceil(highest / 10) * 10) : Math.max(5, Math.ceil(highest / 5) * 5);
    const x0 = 35, y0 = 16, width = 258, height = 105;
    const binW = width / counts.length;
    const ticks = [0, maxY / 2, maxY];
    const label = n => Number(n.toFixed(bins[1] - bins[0] < 0.03 ? 3 : 2));
    return `<svg class="analysis-v2-histogram" data-analysis-chart="${key}" data-method="${state.method}" data-total="${values.length}" viewBox="0 0 310 163" role="img" aria-label="${safe(axis)}直方图，${percent ? "样本频率" : "组件数量"}">
      ${ticks.map(tick => `<path d="M${x0} ${y0 + height - height * tick / maxY}H${x0 + width}" class="analysis-v2-gridline"/><text x="${x0 - 6}" y="${y0 + height - height * tick / maxY + 3}" text-anchor="end">${label(tick)}</text>`).join("")}
      <text x="${x0}" y="10">${percent ? "频率 / %" : "组件数 / 个"}</text>
      ${heights.map((value, index) => {
        const h = value / maxY * height;
        return `<rect x="${x0 + index * binW + 2}" y="${y0 + height - h}" width="${binW - 4}" height="${h}" rx="2" fill="${color}" opacity="${Math.min(1, 0.65 + index * 0.05)}"><title>${label(bins[index])}–${label(bins[index + 1])}：${counts[index]} ${percent ? "次" : "个"}</title></rect>`;
      }).join("")}
      <path d="M${x0} ${y0}V${y0 + height}H${x0 + width}" class="analysis-v2-axis"/>
      ${bins.map((value, index) => `<text x="${x0 + index * binW}" y="${y0 + height + 14}" text-anchor="middle">${label(value)}</text>`).join("")}
      <text x="${x0 + width / 2}" y="157" text-anchor="middle">${safe(axis)}</text>
    </svg>`;
  }

  function recoveryChart(runs, selected) {
    const mc = state.method === "mc";
    const control = Number(state.controlDays);
    const horizon = Math.max(30, Math.ceil(control / 10) * 10);
    const x0 = 35, y0 = 15, width = 258, height = 105;
    const coord = (day, q) => `${(x0 + day / horizon * width).toFixed(2)},${(y0 + (1 - q) * height).toFixed(2)}`;
    const chartRuns = mc ? Array.from({ length: Math.min(24, runs.length) }, (_, i) => runs[Math.floor(i * runs.length / Math.min(24, runs.length))]) : [selected];
    const days = Array.from({ length: 61 }, (_, i) => i * horizon / 60);
    const path = run => days.map((day, index) => `${index ? "L" : "M"}${coord(day, qAt(run.components, day))}`).join("");
    const average = mc ? days.map((day, index) => `${index ? "L" : "M"}${coord(day, mean(runs.map(run => qAt(run.components, day))))}`).join("") : path(selected);
    const endX = x0 + control / horizon * width;
    return `<svg class="analysis-v2-histogram" data-analysis-chart="curves" data-method="${state.method}" data-control-days="${control}" viewBox="0 0 310 163" role="img" aria-label="${mc ? "恢复曲线簇与均值" : "系统功能恢复曲线"}">
      ${[0, 0.5, 1].map(q => `<path d="M${x0} ${y0 + (1 - q) * height}H${x0 + width}" class="analysis-v2-gridline"/><text x="${x0 - 6}" y="${y0 + (1 - q) * height + 3}" text-anchor="end">${q.toFixed(1)}</text>`).join("")}
      <rect x="${x0}" y="${y0}" width="${endX - x0}" height="${height}" fill="#eaf3ff" opacity="0.55"/>
      <text x="${x0}" y="10">功能 Q(t) / 1</text>
      ${chartRuns.map(run => `<path d="${path(run)}" fill="none" stroke="${mc ? "#8bb9eb" : "#1475ec"}" stroke-width="${mc ? "1" : "2.2"}" opacity="${mc ? "0.6" : "1"}"/>`).join("")}
      <path d="${average}" fill="none" stroke="#1169d7" stroke-width="2.2"/>
      <path d="M${endX} ${y0}V${y0 + height}" stroke="#e29324" stroke-width="1.3" stroke-dasharray="4 3"/>
      <text x="${Math.min(endX + 4, x0 + width - 47)}" y="${y0 + height - 7}" fill="#b77719">Tc = ${control} d</text>
      <path d="M${x0} ${y0}V${y0 + height}H${x0 + width}" class="analysis-v2-axis"/>
      ${[0, horizon / 3, horizon * 2 / 3, horizon].map(t => `<text x="${x0 + t / horizon * width}" y="${y0 + height + 15}" text-anchor="middle">${Math.round(t)}</text>`).join("")}
      <text x="${x0 + width / 2}" y="157" text-anchor="middle">震后时间 t / d</text>
    </svg>`;
  }

  function plotCard(title, detail, chart, footer, extra = "") {
    return `<section class="analysis-v2-chart-card ${extra}"><div class="analysis-v2-chart-title"><strong>${title}</strong><span>${detail}</span></div>${chart}<div class="analysis-v2-chart-note">${footer}</div></section>`;
  }

  function settingsHtml() {
    const mc = state.method === "mc";
    return `<div class="analysis-v2-method" role="group" aria-label="分析方法"><button type="button" data-analysis-method="deterministic" class="${mc ? "" : "active"}" aria-pressed="${!mc}">确定性分析</button><button type="button" data-analysis-method="mc" class="${mc ? "active" : ""}" aria-pressed="${mc}">不确定性分析</button></div>
      <p class="analysis-v2-setting-hint">${mc ? "逐次抽样组件损伤，统计系统功能与恢复分布。" : "使用一组固定组件状态，查看单一情景结果。"}</p>
      <label class="analysis-v2-setting"><span>易损性参数</span><select data-analysis-setting="fragility" aria-label="易损性参数"><option value="baseline" ${state.fragility === "baseline" ? "selected" : ""}>基准参数 · 演示</option><option value="sensitive" ${state.fragility === "sensitive" ? "selected" : ""}>敏感参数 · 演示</option></select></label>
      <label class="analysis-v2-setting"><span>模拟次数 N</span><select data-analysis-setting="sampleCount" aria-label="模拟次数" ${mc ? "" : "disabled"}>${[100, 1000, 5000].map(n => `<option value="${n}" ${Number(state.sampleCount) === n ? "selected" : ""}>${n.toLocaleString()} 次</option>`).join("")}</select></label>
      <label class="analysis-v2-setting"><span>控制时间 Tc</span><span class="analysis-v2-number-unit"><input type="number" data-analysis-setting="controlDays" aria-label="控制时间" min="7" max="90" step="1" value="${state.controlDays}"><span>天</span></span></label>
      <label class="analysis-v2-setting"><span>修复资源</span><span class="analysis-v2-number-unit"><input type="number" data-analysis-setting="teams" aria-label="修复队伍数量" min="1" step="1" value="${state.teams}" required><span>组</span></span></label>
      <label class="analysis-v2-setting"><span>恢复策略</span><select data-analysis-setting="recovery" aria-label="恢复策略"><option value="importance" ${state.recovery === "importance" ? "selected" : ""}>重要度优先</option><option value="optimization" ${state.recovery === "optimization" ? "selected" : ""}>基于优化</option></select></label>
      <div class="analysis-v2-model-note">${state.recovery === 'optimization' ? '优化目标：控制时间内功能积分最大<br>约束：修复队伍数量；优化求解器待接入' : '按组件重要度安排修复优先级<br>重要度参数与正式调度模型待接入'}<br>当前仅演示策略参数对恢复曲线的影响。</div>
      <button type="button" class="btn primary analysis-v2-run" data-analysis-refresh>${icon("refresh-cw")}更新演示结果</button>`;
  }

  window.revisedAnalysisScreen = function () {
    const { runs, selected, counts, summary } = results();
    const mc = state.method === "mc";
    const sampleLabel = mc ? `第 ${Number(state.sample).toLocaleString()} 个不确定性样本` : "确定性情景";
    const scenario = typeof window.getCurrentScenarioLabel === "function" ? window.getCurrentScenarioLabel() : "尚未设置地震动输入";
    const process = `<ol class="analysis-v2-flow">${[
      ["情景与基础数据", `${safe(scenario)} · 93 个组件`],
      ["组件损伤状态", "道路 / 桥梁易损性与功能折减"],
      ["系统功能分析", "组件功能 → 网络功能求解"],
      ["恢复与统计分析", mc ? "不确定性样本 · 分布 / 曲线簇" : "单一情景 · 恢复曲线 / 积分"]
    ].map(([title, text], i) => `<li><b>${i + 1}</b><div><strong>${title}</strong><small>${text}</small></div>${icon(i === 3 ? "chart-no-axes-combined" : "check")}</li>`).join("")}</ol>`;

    const map = `<section class="panel analysis-v2-map-panel">
      <div class="panel-head">${icon("waypoints")}<strong>基本组件损伤分布</strong><span class="analysis-v2-demo-badge">界面演示</span></div>
      <div class="analysis-v2-map-control"><div><strong>${sampleLabel}</strong><small>${mc ? "切换样本查看组件状态空间差异" : "根据当前参数显示固定组件损伤状态"}</small></div>${mc ? `<div class="analysis-v2-sample"><button type="button" data-analysis-step="-1" aria-label="上一个不确定性样本" ${Number(state.sample) === 1 ? "disabled" : ""}>${icon("chevron-left")}</button><label><input type="number" min="1" max="${state.sampleCount}" value="${state.sample}" data-analysis-setting="sample" aria-label="不确定性样本序号"><span>/ ${Number(state.sampleCount).toLocaleString()}</span></label><button type="button" data-analysis-step="1" aria-label="下一个不确定性样本" ${Number(state.sample) === Number(state.sampleCount) ? "disabled" : ""}>${icon("chevron-right")}</button></div>` : `<span class="analysis-v2-single-tag">单一情景</span>`}</div>
      <div class="analysis-v2-map" data-method="${state.method}" data-sample="${state.sample}">${analysisMapSvg()}<div class="analysis-v2-map-label">上海市杨浦区<span>上传经纬度 · 同一工程拓扑</span></div><div class="analysis-v2-north">N<i></i></div></div>
      <div class="analysis-v2-map-legend">${damageNames.map((name, i) => `<span><i style="background:${colors[i]}"></i>${name}<b>${counts[i]}</b></span>`).join("")}</div>
      <div class="analysis-v2-map-caption"><strong>91 道路组件 · 2 桥梁</strong><span>隧道：未上传数据</span><small>几何来自上传文件；颜色为演示损伤状态。</small></div>
      <div class="analysis-v2-provenance">${mapProvenance()}</div>
    </section>`;

    const functionValues = mc ? runs.map(run => run.q0) : selected.components.map(c => c.initial);
    const recoveryValues = mc ? runs.map(run => run.t90) : selected.components.map(c => c.recovery);
    const recoveryMax = Math.max(30, Math.ceil(Math.max(...recoveryValues) / 6) * 6);
    const recoveryBins = Array.from({ length: 7 }, (_, i) => i * recoveryMax / 6);
    const functionChart = plotCard(mc ? "系统初始功能分布" : "组件初始功能直方图", mc ? `${runs.length.toLocaleString()} 个不确定性样本` : "93 个组件", histogram(functionValues, mc ? distributionBins(functionValues) : [0, 0.2, 0.4, 0.6, 0.8, 1.001], { key: "function", axis: mc ? "初始系统功能 Q(0) / 1" : "初始组件功能 qi(0) / 1", percent: mc }), mc ? `均值 ${fmt(summary.q0)} · P05–P95：${fmt(quantile(functionValues, 0.05))}–${fmt(quantile(functionValues, 0.95))}` : `固定情景下组件功能分布 · 系统 Q(0) = ${fmt(summary.q0)}`);
    const recoveryPlot = plotCard(mc ? "系统恢复时间分布" : "组件恢复时间直方图", mc ? "达到 90% 功能" : "恢复至完好", histogram(recoveryValues, recoveryBins, { key: "recovery", axis: mc ? "系统 T90 / d" : "组件恢复时间 / d", percent: mc, color: "#21a289" }), mc ? `系统 T90 均值 ${fmt(summary.t90, 1)} d · 震后起算` : "包含完好组件（恢复时间为 0 d）");
    const resiliencePlot = mc ? plotCard("控制时间内韧性分布", `Tc = ${state.controlDays} d`, histogram(runs.map(run => run.r), distributionBins(runs.map(run => run.r)), { key: "resilience", axis: "归一化功能积分 R / 1", color: "#7668d9" }), `R = (1 / Tc) ∫₀ᵀᶜ Q(t)dt · 均值 ${fmt(summary.r)}`) : plotCard("控制时间内韧性", `Tc = ${state.controlDays} d`, `<div class="analysis-v2-integral" data-analysis-chart="resilience" data-method="deterministic"><span>归一化功能积分 R</span><strong>${fmt(summary.r)}</strong><div>R = <span>1 / Tc</span> · ∫₀ᵀᶜ Q(t)dt</div><small>功能面积 ${fmt(summary.r * Number(state.controlDays), 2)} d / ${state.controlDays} d</small></div>`, "R ∈ [0, 1] · 基于当前情景恢复曲线");
    const curves = plotCard(mc ? "系统功能恢复曲线簇" : "系统功能恢复曲线", mc ? "浅线：24 次抽样" : "单一情景", recoveryChart(runs, selected), mc ? "深蓝：全部模拟均值 · 橙线：控制时间 Tc" : "震前功能归一化为 1.0 · 橙线：控制时间 Tc");

    const statistics = `<section class="panel analysis-v2-results"><div class="panel-head">${icon("chart-column")}<strong>${mc ? "系统功能概率统计" : "确定性功能分析结果"}</strong><span class="analysis-v2-demo-badge">界面演示</span></div>
      <div class="analysis-v2-summary"><div><span>${mc ? "平均初始功能" : "系统初始功能"}</span><strong>${fmt(summary.q0)}</strong><small>Q(0) / 1</small></div><div><span>${mc ? "平均恢复时间" : "系统恢复时间"}</span><strong>${fmt(summary.t90, 1)}<em> 天</em></strong><small>达到 90% 功能</small></div><div><span>${mc ? "平均韧性积分" : "韧性积分"}</span><strong>${fmt(summary.r)}</strong><small>Tc = ${state.controlDays} 天</small></div></div>
      <div class="analysis-v2-plots">${functionChart}${recoveryPlot}${resiliencePlot}${curves}</div>
      <div class="analysis-v2-results-note">演示数据用于界面与交互验证；正式数值由模型结果替换。</div>
    </section>`;
    return `<div class="column analysis-v2-controls">${panel("功能分析流程", "list-tree", process, { classes: "analysis-v2-flow-panel" })}${panel("模型参数与方法设置", "sliders-horizontal", settingsHtml(), { classes: "analysis-v2-settings-panel" })}</div><div class="column analysis-v2-map-column">${map}</div><div class="column analysis-v2-results-column">${statistics}</div>`;
  };

  function refresh() {
    const workspace = document.getElementById("workspace");
    if (!workspace || workspace.dataset.view !== "analysis") return;
    workspace.innerHTML = window.revisedAnalysisScreen();
    window.bindAnalysisUI();
    if (window.lucide) window.lucide.createIcons({ attrs: { "stroke-width": 1.9 } });
    window.dispatchEvent(new CustomEvent("analysis-state-change", { detail: window.ANALYSIS_DEMO_SUMMARY }));
  }

  window.bindAnalysisUI = function () {
    document.querySelectorAll("[data-analysis-method]").forEach(button => button.addEventListener("click", () => {
      state.method = button.dataset.analysisMethod;
      refresh();
    }));
    document.querySelectorAll("[data-analysis-setting]").forEach(input => input.addEventListener("change", () => {
      const key = input.dataset.analysisSetting;
      if (["sample", "sampleCount", "controlDays", "teams"].includes(key)) {
        const parsed = Number(input.value);
        if (!Number.isFinite(parsed) || !input.value.trim()) { input.value = state[key]; return; }
        if (key === "teams" && (!Number.isSafeInteger(parsed) || parsed < 1)) { input.setCustomValidity('请输入大于等于 1 的整数'); input.reportValidity(); input.value = state[key]; return; }
        input.setCustomValidity('');
        if (key === "sample") state[key] = Math.max(1, Math.min(Number(state.sampleCount), Math.round(parsed)));
        else if (key === "controlDays") state[key] = Math.max(7, Math.min(90, Math.round(parsed)));
        else state[key] = parsed;
      } else state[key] = input.value;
      state.sample = Math.min(state.sample, state.sampleCount);
      refresh();
    }));
    document.querySelectorAll("[data-analysis-step]").forEach(button => button.addEventListener("click", () => {
      state.sample = Math.max(1, Math.min(Number(state.sampleCount), Number(state.sample) + Number(button.dataset.analysisStep)));
      refresh();
    }));
    document.querySelector("[data-analysis-refresh]")?.addEventListener("click", refresh);
  };
})();
