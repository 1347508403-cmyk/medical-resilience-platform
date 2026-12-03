(() => {
  const GRADE_NAMES = ["一级", "二级", "三级", "四级", "五级", "六级"];
  const DEFAULT_MATRIX = [[1, 1, 2, 2], [2, 2, 2, 3], [2, 3, 3, 4], [3, 3, 4, 4]];
  const REFERENCE = { count: 4, lossTarget: 0.45, recoveryTarget: 18, targetGrade: 2,
    rl: [0.8, 1, 1.2], rt: [0.9, 1.1, 1.3], matrix: DEFAULT_MATRIX, custom: false };
  const DEMO = { loss: 0.43, recoveryDays: 18.6, recovery90Days: 15.2, remainingFunction: 0.57 };
  const STORE_KEY = "resilience-assessment-targets-v2";
  const copy = value => JSON.parse(JSON.stringify(value));
  const escape = value => String(value).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  let committed = copy(REFERENCE);
  let draft = copy(REFERENCE);
  let templateName = "";
  let assessmentMode = 'deterministic';
  try {
    const stored = JSON.parse(localStorage.getItem(STORE_KEY) || "null");
    if (stored && !validate(stored)) committed = stored;
  } catch (_) { /* A browser can disable local storage; the reference remains usable. */ }

  function scenarioLabel() {
    return typeof window.getCurrentScenarioLabel === "function" ? window.getCurrentScenarioLabel() : "尚未设置地震动输入";
  }
  function numberLabel(value) { return Number(value).toFixed(8).replace(/0+$/, "").replace(/\.$/, ""); }
  function gradeName(grade) { return GRADE_NAMES[grade - 1] || `${grade}级`; }
  function interval(axis, boundaries, index) {
    if (index === 0) return `${axis} ≤ ${numberLabel(boundaries[0])}`;
    if (index === boundaries.length) return `${axis} > ${numberLabel(boundaries[index - 1])}`;
    return `${numberLabel(boundaries[index - 1])} < ${axis} ≤ ${numberLabel(boundaries[index])}`;
  }
  function bin(value, boundaries) {
    // Include mathematical equality despite division roundoff, without widening user intervals.
    const index = boundaries.findIndex(boundary => value <= boundary + Number.EPSILON * 8 * Math.max(1, Math.abs(value), Math.abs(boundary)));
    return index < 0 ? boundaries.length : index;
  }
  function evaluate(config, sample = DEMO) {
    const rl = sample.loss / config.lossTarget;
    const rt = sample.recoveryDays / config.recoveryTarget;
    const row = bin(rl, config.rl), col = bin(rt, config.rt);
    const grade = config.matrix[row][col];
    return { rl, rt, row, col, grade, meetsTarget: grade <= config.targetGrade };
  }
  function probabilityResult(config) {
    const samples = window.getAnalysisAssessmentSamples();
    const results = samples.map(sample => evaluate(config, sample));
    const counts = Array(config.count).fill(0);
    results.forEach(result => counts[result.grade - 1]++);
    const probabilities = counts.map(count => count / results.length);
    const mostLikelyGrade = counts.indexOf(Math.max(...counts)) + 1;
    return { mode: 'uncertain', sampleCount: samples.length, counts, probabilities, mostLikelyGrade,
      meetProbability: results.filter(result => result.meetsTarget).length / samples.length,
      meanRL: results.reduce((sum,r) => sum+r.rl,0)/samples.length,
      meanRT: results.reduce((sum,r) => sum+r.rt,0)/samples.length };
  }
  function modeSelector() {
    return `<div class="assessment-mode-selector"><strong>评估依据</strong><div role="group" aria-label="评估依据">${[['deterministic','基于确定性结果'],['uncertain','基于不确定性结果']].map(([mode,label])=>`<button type="button" data-assessment-mode="${mode}" aria-pressed="${assessmentMode === mode}" class="${assessmentMode === mode ? 'active' : ''}">${label}</button>`).join('')}</div></div>`;
  }
  function probabilityChart(result) {
    return `<div class="assessment-probability-chart" data-assessment-probabilities>${result.probabilities.map((p,i)=>`<div class="assessment-probability-row"><strong>${gradeName(i+1)}</strong><div class="assessment-probability-track"><i style="width:${p*100}%"></i></div><b>${(p*100).toFixed(1)}%</b><small>${result.counts[i]} 次</small></div>`).join('')}</div>`;
  }
  function validate(config) {
    if (!Number.isInteger(config.count) || config.count < 2 || config.count > 6) return "等级数量须为 2–6 之间的整数。";
    if (!(Number.isFinite(config.lossTarget) && config.lossTarget > 0 && config.lossTarget <= 1)) return "功能损失目标须大于 0 且不超过 100%。";
    if (!(Number.isFinite(config.recoveryTarget) && config.recoveryTarget > 0)) return "恢复时间目标须为大于 0 的天数。";
    if (!(Number.isInteger(config.targetGrade) && config.targetGrade >= 1 && config.targetGrade <= config.count)) return "请选择有效的目标韧性等级。";
    for (const axis of ["rl", "rt"]) {
      const boundaries = config[axis];
      if (!Array.isArray(boundaries) || boundaries.length !== config.count - 1 || boundaries.some((v, i) => !Number.isFinite(v) || v <= 0 || (i > 0 && v <= boundaries[i - 1]))) {
        return `${axis.toUpperCase()} 分界系数须为正数，并从左到右严格递增。`;
      }
    }
    if (!Array.isArray(config.matrix) || config.matrix.length !== config.count || config.matrix.some(row => !Array.isArray(row) || row.length !== config.count || row.some(v => !Number.isInteger(v) || v < 1 || v > config.count))) return "每个矩阵单元格须选择当前等级范围内的等级。";
    return "";
  }
  function sameReferenceMatrix(config) {
    return config.count === REFERENCE.count && JSON.stringify(config.rl) === JSON.stringify(REFERENCE.rl) && JSON.stringify(config.rt) === JSON.stringify(REFERENCE.rt) && JSON.stringify(config.matrix) === JSON.stringify(REFERENCE.matrix);
  }
  function gradeOptions(count, selected) {
    return Array.from({ length: count }, (_, i) => `<option value="${i + 1}"${selected === i + 1 ? " selected" : ""}>${gradeName(i + 1)}</option>`).join("");
  }
  function renderConfig() {
    const matchedDraft = assessmentMode === 'deterministic' && !validate(draft) ? evaluate(draft) : null;
    return `
      <div class="assessment-count-first"><span class="assessment-step">01</span><div><strong>先确定等级划分数量</strong><small>拟划分为几个等级？确定后设置目标与判定矩阵。</small></div><label>等级数量<select data-assessment-grade-count aria-label="等级数量">${[2,3,4,5,6].map(n=>`<option value="${n}"${draft.count===n?' selected':''}>${n} 级</option>`).join('')}</select></label></div>
      <div class="assessment-target-heading"><span class="assessment-step">02</span><strong>韧性目标设置</strong><span>内置参考值 · 可自行修改</span></div>
      <div class="assessment-target-grid">
        <label>目标韧性等级<select data-assessment-target-grade aria-label="目标韧性等级">${gradeOptions(draft.count, draft.targetGrade)}</select></label>
        <label>功能损失目标 L<sub>目标</sub><div class="assessment-unit-input"><input data-assessment-loss-target aria-label="功能损失目标百分比" type="number" min="0.01" max="100" step="0.1" value="${numberLabel(draft.lossTarget * 100)}"><span>%</span></div></label>
        <label>恢复时间目标 t<sub>目标</sub><div class="assessment-unit-input"><input data-assessment-recovery-target aria-label="恢复时间目标天数" type="number" min="0.01" step="0.1" value="${numberLabel(draft.recoveryTarget)}"><span>天</span></div></label>
      </div>
      <p class="assessment-hint">45% 与 18 天为可修改的演示参考目标。本界面 L 为震后瞬时功能损失，演示按 RL = L / L<sub>目标</sub>、RT = t / t<sub>目标</sub> 计算。</p>
      <div class="assessment-matrix-heading"><div><span class="assessment-step">03</span><strong>二维韧性等级判定矩阵</strong></div><label>${draft.count} × ${draft.count} 可编辑矩阵</label></div>
      <div class="assessment-boundaries">${["rl", "rt"].map(axis => `<div class="assessment-boundary-row"><strong>${axis.toUpperCase()} 分界系数</strong><div>${draft[axis].map((value, i) => `<label><span>β${i + 1}</span><input type="number" min="0.00000001" step="any" value="${numberLabel(value)}" data-assessment-boundary="${axis}" data-boundary-index="${i}" aria-label="${axis.toUpperCase()} 第 ${i + 1} 个分界系数"></label>`).join("")}</div></div>`).join("")}</div>
      <div class="assessment-matrix-scroll"><table class="assessment-matrix" data-assessment-matrix><caption>列：恢复时间指标 RT　｜　行：功能损失指标 RL</caption><thead><tr><th>RL ＼ RT</th>${Array.from({ length: draft.count }, (_, col) => `<th>${escape(interval("RT", draft.rt, col))}</th>`).join("")}</tr></thead><tbody>${draft.matrix.map((row, ri) => `<tr><th>${escape(interval("RL", draft.rl, ri))}</th>${row.map((grade, ci) => `<td class="assessment-cell grade-${grade}${matchedDraft && matchedDraft.row === ri && matchedDraft.col === ci ? " is-hit" : ""}" data-hit="${matchedDraft && matchedDraft.row === ri && matchedDraft.col === ci ? "true" : "false"}"><select aria-label="RL 第 ${ri + 1} 区间 RT 第 ${ci + 1} 区间等级" data-assessment-cell data-row="${ri}" data-col="${ci}">${gradeOptions(draft.count, grade)}</select></td>`).join("")}</tr>`).join("")}</tbody></table></div>
      <div class="assessment-rule-note"><span class="assessment-rule-source">${sameReferenceMatrix(draft) ? "参考表 3.0.5 · 默认四级" : "用户自定义矩阵"}</span><span>${assessmentMode === 'deterministic' ? '各单元格可编辑；蓝框为当前配置命中区间。' : '逐样本查表后统计等级频率，不对均值直接分级。'}</span></div>
      <div class="assessment-edit-status" data-assessment-error role="status" aria-live="polite">目标值决定指标比值，矩阵决定最终等级；修改后应用到右侧结果。</div>
      <div class="assessment-config-actions"><button class="btn primary" type="button" data-assessment-apply>${icon("refresh-cw")}应用配置并评估</button><button class="btn" type="button" data-assessment-save>${icon("save")}保存配置</button><button class="assessment-reset" type="button" data-assessment-reset>恢复参考值</button></div>`;
  }
  function curve() {
    const points = [[0, .57], [3, .63], [7, .71], [10, .78], [14, .87], [15.2, .9], [18.6, 1], [21, 1]];
    const x = day => 52 + day / 21 * 792;
    const y = value => 157 - value * 126;
    const path = points.map(([day, value], i) => `${i ? "L" : "M"}${x(day).toFixed(1)},${y(value).toFixed(1)}`).join(" ");
    return `<svg class="assessment-recovery-chart" viewBox="0 0 880 200" role="img" aria-label="演示恢复曲线：震后剩余功能 0.57，15.2 天恢复至 90%，18.6 天完全恢复">
      <g stroke="#e1e9f3" stroke-width="1">${[0, .5, 1].map(v => `<path d="M52 ${y(v)}H844"/>`).join("")}${[0, 7, 14, 21].map(day => `<path d="M${x(day)} 31V157"/>`).join("")}</g>
      <path d="M52 31H${x(18.6)} ${points.slice(0, -1).reverse().map(([day, value]) => `L${x(day)},${y(value)}`).join(" ")}Z" fill="#fff0dd"/>
      <path d="M52 31V${y(.57)}" stroke="#dc485e" stroke-width="3"/>
      <path d="${path}" fill="none" stroke="#1267db" stroke-width="3" stroke-linejoin="round"/>
      <path d="M${x(15.2)} ${y(.9)}V157" stroke="#ed9c29" stroke-dasharray="5 4"/>
      <path d="M${x(18.6)} 31V157" stroke="#159b6a" stroke-dasharray="5 4"/>
      <g fill="#637c9b" font-size="11" font-family="Microsoft YaHei UI, sans-serif">${[0, .5, 1].map(v => `<text x="23" y="${y(v) + 4}">${v.toFixed(1)}</text>`).join("")}${[0, 7, 14, 21].map(day => `<text x="${x(day)}" y="178" text-anchor="middle">${day}</text>`).join("")}<text x="850" y="178">天</text><text x="20" y="15">功能 Q(t)</text></g>
      <circle cx="52" cy="${y(.57)}" r="4.5" fill="#dc485e" stroke="#fff" stroke-width="2"/><circle cx="${x(15.2)}" cy="${y(.9)}" r="4.5" fill="#ed9c29" stroke="#fff" stroke-width="2"/><circle cx="${x(18.6)}" cy="31" r="4.5" fill="#159b6a" stroke="#fff" stroke-width="2"/>
      <g font-size="11" font-family="Microsoft YaHei UI, sans-serif"><text x="66" y="104" fill="#ce4057">震后功能 0.570</text><text x="${x(15.2) - 9}" y="75" text-anchor="end" fill="#b87413">90% 恢复 · 15.2 天</text><text x="${x(18.6) - 9}" y="104" text-anchor="end" fill="#16885f">完全恢复 · 18.6 天</text></g>
    </svg>`;
  }
  function renderResult() {
    if (assessmentMode === 'uncertain') return renderProbabilityResult();
    const result = evaluate(committed);
    return `
      ${modeSelector()}
      <div class="assessment-result-summary"><div class="assessment-result-grade ${result.meetsTarget ? "pass" : "fail"}"><span>当前情景韧性等级</span><strong data-assessment-result-grade data-grade="${result.grade}">${gradeName(result.grade)}</strong><small>${result.meetsTarget ? "达到" : "未达到"}${gradeName(committed.targetGrade)}目标 · 矩阵查表</small></div><div><span>功能损失指标 RL</span><strong data-assessment-result-rl>${result.rl.toFixed(3)}</strong><small>0.43 ÷ ${numberLabel(committed.lossTarget)}</small></div><div><span>恢复时间指标 RT</span><strong data-assessment-result-rt>${result.rt.toFixed(3)}</strong><small>18.6 ÷ ${numberLabel(committed.recoveryTarget)} 天</small></div><div><span>完全恢复时间</span><strong>18.6<em> 天</em></strong><small>90% 恢复：15.2 天</small></div></div>
      <div class="assessment-scenario-note">${icon("info")}<span>${escape(scenarioLabel())} · 演示瞬时损失 L = 1 − Q(0⁺) = 0.43；恢复时间 18.6 天。待接入模型结果。</span></div>
      <div class="assessment-curve"><div class="assessment-mini-heading"><strong>系统功能—时间恢复曲线</strong><span><i></i>累计缺失区域　<i></i>恢复过程</span></div>${curve()}</div>
      <div class="assessment-evidence"><div><span>命中 RL 区间</span><strong>${escape(interval("RL", committed.rl, result.row))}</strong></div><div><span>命中 RT 区间</span><strong>${escape(interval("RT", committed.rt, result.col))}</strong></div><div><span>矩阵判定</span><strong>第 ${result.row + 1} 行 × 第 ${result.col + 1} 列 → ${gradeName(result.grade)}</strong></div></div>
      <div class="assessment-report"><div class="assessment-mini-heading"><strong>${icon("file-output")}报告中心</strong><span>保留目标、矩阵与情景口径</span></div><div class="assessment-report-row"><div class="assessment-template"><strong data-assessment-template-name>${escape(templateName || "工程试算 / 学术报告 Word 模板")}</strong><small>模板可选择；内容映射尚未接入，当前导出 HTML 示例报告。</small></div><input type="file" accept=".docx" data-assessment-template-input hidden><button class="btn" type="button" data-assessment-template>${icon("upload")}选择模板</button><button class="btn primary" type="button" data-assessment-report>${icon("file-down")}下载评估报告</button></div></div>`;
  }
  function renderProbabilityResult() {
    const r = probabilityResult(committed);
    return `${modeSelector()}<div class="assessment-result-summary"><div><span>最可能等级（样本众数）</span><strong>${gradeName(r.mostLikelyGrade)}</strong><small>样本频率 ${(r.probabilities[r.mostLikelyGrade-1]*100).toFixed(1)}%</small></div><div><span>达到${gradeName(committed.targetGrade)}目标的比例</span><strong>${(r.meetProbability*100).toFixed(1)}<em>%</em></strong><small>等级不高于目标等级</small></div><div><span>功能损失指标 E[RL]</span><strong>${r.meanRL.toFixed(3)}</strong><small>样本指标均值</small></div><div><span>恢复时间指标 E[RT]</span><strong>${r.meanRT.toFixed(3)}</strong><small>完全恢复时间 / 目标时间</small></div></div>
      <div class="assessment-scenario-note">${icon('info')}<span>${escape(scenarioLabel())} · 模块二 ${r.sampleCount.toLocaleString()} 组 MCS 演示样本；使用当前修复资源与策略。非正式工程概率结论。</span></div>
      <div class="assessment-probability-content"><div class="assessment-mini-heading"><strong>韧性等级概率分布 · 样本频率估计</strong><span>每个样本分别查表</span></div>${probabilityChart(r)}<p class="assessment-hint">按各样本的瞬时功能损失与完全恢复时间计算 RL、RT，再代入左侧矩阵。等级频率合计 100%，显示值可能存在舍入误差。</p></div>
      <div class="assessment-evidence"><div><span>输入依据</span><strong>${r.sampleCount.toLocaleString()} 组配对 RL / RT 样本</strong></div><div><span>分级规则</span><strong>${committed.count} × ${committed.count} 二维判定矩阵</strong></div><div><span>输出口径</span><strong>各等级频率 + 目标达标比例</strong></div></div>
      <div class="assessment-report"><div class="assessment-mini-heading"><strong>${icon('file-output')}报告中心</strong><span>导出当前不确定性评估</span></div><div class="assessment-report-row"><div class="assessment-template"><strong data-assessment-template-name>${escape(templateName || '工程试算 / 学术报告 Word 模板')}</strong><small>Word 内容映射待接入；导出 HTML 概率评估示例报告。</small></div><input type="file" accept=".docx" data-assessment-template-input hidden><button class="btn" type="button" data-assessment-template>${icon('upload')}选择模板</button><button class="btn primary" type="button" data-assessment-report>${icon('file-down')}下载评估报告</button></div></div>`;
  }
  function collect() {
    const root = document.querySelector("[data-assessment-config]");
    if (!root) return copy(draft);
    return {
      count: Number(root.querySelector("[data-assessment-grade-count]").value),
      lossTarget: Number(root.querySelector("[data-assessment-loss-target]").value) / 100,
      recoveryTarget: Number(root.querySelector("[data-assessment-recovery-target]").value),
      targetGrade: Number(root.querySelector("[data-assessment-target-grade]").value),
      rl: [...root.querySelectorAll('[data-assessment-boundary="rl"]')].map(input => Number(input.value)),
      rt: [...root.querySelectorAll('[data-assessment-boundary="rt"]')].map(input => Number(input.value)),
      matrix: draft.matrix.map((row, ri) => row.map((_, ci) => Number(root.querySelector(`[data-assessment-cell][data-row="${ri}"][data-col="${ci}"]`).value))),
      custom: true
    };
  }
  function status(message, isError = false) {
    const target = document.querySelector("[data-assessment-error]");
    if (target) { target.textContent = message; target.classList.toggle("is-error", isError); }
  }
  function icons() { if (window.lucide) window.lucide.createIcons({ attrs: { "stroke-width": 1.9 } }); }
  function refreshConfig() {
    const target = document.querySelector("[data-assessment-config]");
    if (target) { target.innerHTML = renderConfig(); bindConfig(); icons(); }
  }
  function refreshResult() {
    const target = document.querySelector("[data-assessment-results]");
    if (target) { target.innerHTML = renderResult(); bindReports(); icons(); }
  }
  function apply(save = false) {
    const proposed = collect();
    const error = validate(proposed);
    if (error) { status(error, true); return false; }
    proposed.custom = !sameReferenceMatrix(proposed);
    committed = copy(proposed); draft = copy(proposed);
    refreshConfig(); refreshResult();
    if (save) {
      try { localStorage.setItem(STORE_KEY, JSON.stringify(committed)); status("已保存到当前浏览器，并按当前矩阵重新评估。结果仍为界面演示。"); }
      catch (_) { status("当前配置已应用；浏览器禁止本地保存，请下载配置结果包。", true); }
    } else status("已应用当前目标与矩阵，右侧等级及命中区间已更新。结果仍为界面演示。");
    return true;
  }
  function resize(count) {
    const proposed = collect();
    proposed.count = draft.count;
    const error = validate(proposed);
    if (error) {
      document.querySelector("[data-assessment-grade-count]").value = draft.count;
      status(`请先修正配置，再调整等级数量：${error}`, true); return;
    }
    const oldCount = proposed.count;
    proposed.count = count;
    for (const axis of ["rl", "rt"]) {
      proposed[axis] = proposed[axis].slice(0, count - 1);
      while (proposed[axis].length < count - 1) {
        const arr = proposed[axis], last = arr[arr.length - 1];
        const step = arr.length > 1 ? last - arr[arr.length - 2] : .2;
        arr.push(Number((last + step).toFixed(8)));
      }
    }
    proposed.matrix = Array.from({ length: count }, (_, ri) => Array.from({ length: count }, (_, ci) => ri < oldCount && ci < oldCount ? Math.min(proposed.matrix[ri][ci], count) : Math.min(Math.max(ri, ci) + 1, count)));
    proposed.targetGrade = Math.min(proposed.targetGrade, count);
    proposed.custom = true;
    draft = proposed; refreshConfig();
    status(`已切换为 ${count} 级自定义矩阵；保留已有单元格，新增区间与等级请核对后应用。`);
  }
  function bindConfig() {
    const root = document.querySelector("[data-assessment-config]");
    if (!root) return;
    root.querySelector("[data-assessment-apply]").addEventListener("click", () => apply());
    root.querySelector("[data-assessment-save]").addEventListener("click", () => apply(true));
    root.querySelector("[data-assessment-reset]").addEventListener("click", () => { draft = copy(REFERENCE); refreshConfig(); status("已恢复参考目标和表 3.0.5 矩阵，点击“应用配置并评估”更新结果。"); });
    root.querySelector("[data-assessment-grade-count]").addEventListener("change", event => resize(Number(event.target.value)));
    root.querySelectorAll("input, select:not([data-assessment-grade-count])").forEach(control => control.addEventListener("change", () => {
      draft = collect();
      const error = validate(draft);
      if (error) { status(error, true); return; }
      const focusKey = control.hasAttribute("data-assessment-cell") ? [control.dataset.row, control.dataset.col] : null;
      refreshConfig();
      if (focusKey) document.querySelector(`[data-assessment-cell][data-row="${focusKey[0]}"][data-col="${focusKey[1]}"]`)?.focus();
      status("配置已修改，点击“应用配置并评估”更新右侧结果。");
    }));
  }
  function payload() {
    if (assessmentMode === 'uncertain') return { title: '工程系统韧性不确定性评估示例', status: '界面演示，非正式工程计算结论', mode: assessmentMode, scenario: scenarioLabel(), generatedAt: new Date().toISOString(), source: '模块二 MCS 演示样本，逐样本查表后统计频率', analysisParameters: copy(window.ANALYSIS_STATE), configuration: copy(committed), result: probabilityResult(committed), templateFileName: templateName || null, templateMapped: false };
    return { title: "工程系统韧性评估示例", status: "界面演示，非正式工程计算结论", caseName: "上海市杨浦区道路交通系统", scenario: scenarioLabel(), generatedAt: new Date().toISOString(), source: { topology: "上传 Excel 经纬度与端点关系", map: "© OpenStreetMap contributors / ODbL", crs: "WGS84 / EPSG:4326", grading: sameReferenceMatrix(committed) ? "参考表 3.0.5" : "用户自定义矩阵", targets: "项目可编辑参考值" }, demoMethod: { lossDefinition: "震后瞬时功能损失 L = 1 - Q(0+)，不等于恢复曲线累计缺失面积", formulas: "演示按 RL=L/L目标、RT=t/t目标计算；正式计算口径需与所用模型结果核对" }, inputs: copy(DEMO), configuration: copy(committed), result: evaluate(committed), templateFileName: templateName || null, templateMapped: false };
  }
  function download(text, name, type) {
    const url = URL.createObjectURL(new Blob([text], { type }));
    const link = document.createElement("a"); link.href = url; link.download = name; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  window.exportAssessmentResults = () => download(JSON.stringify(payload(), null, 2), "韧性评估-配置与演示结果.json", "application/json;charset=utf-8");
  window.exportAssessmentReport = () => {
    const report = payload(), result = report.result;
    if (assessmentMode === 'uncertain') {
      const html = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>韧性不确定性评估示例报告</title><style>body{font:16px/1.7 system-ui;max-width:1000px;margin:40px auto;color:#173652}table{border-collapse:collapse;width:100%;margin:20px 0}th,td{border:1px solid #ccd7e7;padding:9px;text-align:center}</style><h1>韧性不确定性评估示例报告</h1><p>界面演示，非正式工程概率结论。Word 模板未映射。</p><p>上海市杨浦区道路交通系统 · ${escape(report.scenario)}<br>来源：${escape(report.source)}<br>修复队伍 ${report.analysisParameters.teams} 组；策略：${report.analysisParameters.recovery === 'optimization' ? '基于优化（求解器待接入）' : '重要度优先（演示）'}<br>样本数：${result.sampleCount}；目标：${gradeName(committed.targetGrade)}；达标比例：${(result.meetProbability*100).toFixed(1)}%</p><p>功能损失目标 ${numberLabel(committed.lossTarget*100)}%；恢复时间目标 ${numberLabel(committed.recoveryTarget)} 天。RL = 瞬时功能损失 / 损失目标；RT = 完全恢复时间 / 恢复目标。逐样本查表后汇总频率。</p><table><tr><th>等级</th><th>样本数</th><th>频率</th></tr>${result.counts.map((count,i)=>`<tr><td>${gradeName(i+1)}</td><td>${count}</td><td>${(result.probabilities[i]*100).toFixed(1)}%</td></tr>`).join('')}</table><h2>本次判定矩阵</h2><table><tr><th>RL ＼ RT</th>${committed.rt.concat(Infinity).map((_,i)=>`<th>${escape(interval('RT',committed.rt,i))}</th>`).join('')}</tr>${committed.matrix.map((row,i)=>`<tr><th>${escape(interval('RL',committed.rl,i))}</th>${row.map(g=>`<td>${gradeName(g)}</td>`).join('')}</tr>`).join('')}</table><p>模板：${escape(templateName || '未选择')}；导出时间：${escape(report.generatedAt)}</p></html>`;
      download(html, '工程系统韧性评估-不确定性示例报告.html', 'text/html;charset=utf-8');
      return;
    }
    const html = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>工程系统韧性评估示例报告</title><style>body{font:16px/1.75 system-ui,sans-serif;color:#173652;max-width:1000px;margin:48px auto;padding:0 24px}h1{color:#075bc5}table{border-collapse:collapse;width:100%;margin:16px 0}td,th{border:1px solid #ccd7e7;padding:10px;text-align:center}th{background:#f1f6fd}.note{padding:16px;background:#fff4df;border-left:4px solid #e9a928}svg{width:100%;height:auto}</style><h1>工程系统韧性评估示例报告</h1><p class="note">界面演示，非正式工程计算结论。损失与恢复数据为示例，待导入计算结果。所选 Word 模板未进行内容映射。</p><p>对象：${escape(report.caseName)}<br>地震情景：${escape(report.scenario)}<br>坐标系：WGS84 / EPSG:4326<br>地图：© OpenStreetMap contributors / ODbL<br>拓扑：上传 Excel 经纬度与端点关系</p><h2>目标与评估结果</h2><p>功能损失目标：${numberLabel(committed.lossTarget * 100)}%；恢复时间目标：${numberLabel(committed.recoveryTarget)} 天；目标韧性等级：${gradeName(committed.targetGrade)}。目标为可修改的项目参考值。</p><p>RL = 0.43 / ${numberLabel(committed.lossTarget)} = ${result.rl.toFixed(3)}；RT = 18.6 / ${numberLabel(committed.recoveryTarget)} = ${result.rt.toFixed(3)}。命中第 ${result.row + 1} 行、第 ${result.col + 1} 列，评估为${gradeName(result.grade)}，${result.meetsTarget ? "达到" : "未达到"}目标。</p><h2>判定矩阵 · ${escape(report.source.grading)}</h2><table><thead><tr><th>RL ＼ RT</th>${Array.from({ length: committed.count }, (_, i) => `<th>${escape(interval("RT", committed.rt, i))}</th>`).join("")}</tr></thead><tbody>${committed.matrix.map((row, i) => `<tr><th>${escape(interval("RL", committed.rl, i))}</th>${row.map((grade, j) => `<td${i === result.row && j === result.col ? ' style="background:#e2f0ff;font-weight:bold"' : ""}>${gradeName(grade)}</td>`).join("")}</tr>`).join("")}</tbody></table><h2>系统功能恢复曲线 · 演示</h2>${curve()}<p>震后剩余功能 0.570；90% 恢复时间 15.2 天；完全恢复时间 18.6 天。</p><p>模板文件：${escape(templateName || "未选择")}<br>导出时间：${escape(report.generatedAt)}</p></html>`;
    const withMethod = html.replace("<h2>目标与评估结果</h2>", "<h2>目标与评估结果</h2><p>当前演示采用震后瞬时功能损失 L = 1 − Q(0⁺) = 0.43，不等于恢复曲线的累计缺失面积。RL = L / L目标、RT = t / t目标为当前界面演示口径，正式评估须核对所接入模型的指标定义。</p>");
    download(withMethod, "工程系统韧性评估-示例报告.html", "text/html;charset=utf-8");
  };
  function bindReports() {
    const root = document.querySelector("[data-assessment-results]");
    if (!root) return;
    root.querySelectorAll('[data-assessment-mode]').forEach(button => button.addEventListener('click', () => {
      draft = collect(); assessmentMode = button.dataset.assessmentMode;
      refreshConfig(); refreshResult();
    }));
    root.querySelector("[data-assessment-report]").addEventListener("click", window.exportAssessmentReport);
    root.querySelector("[data-assessment-template]").addEventListener("click", () => root.querySelector("[data-assessment-template-input]").click());
    root.querySelector("[data-assessment-template-input]").addEventListener("change", event => {
      const file = event.target.files[0];
      if (!file) return;
      if (!/\.docx$/i.test(file.name)) { status("报告模板请选择 .docx 文件。", true); return; }
      templateName = file.name;
      root.querySelector("[data-assessment-template-name]").textContent = `${templateName} · 已选择`;
    });
  }
  window.revisedAssessmentScreen = () => {
    draft = copy(committed);
    return `<section class="panel assessment-v2 assessment-config-panel"><div class="panel-head">${icon("sliders-horizontal")}<strong>韧性目标与等级规则</strong><small>目标、阈值与矩阵均可编辑</small></div><div class="panel-body" data-assessment-config>${renderConfig()}</div></section><section class="panel assessment-v2 assessment-results-panel"><div class="panel-head">${icon("chart-no-axes-combined")}<strong>韧性评估结果</strong><span class="assessment-demo-tag">界面演示</span><small>${escape(scenarioLabel())}</small></div><div class="panel-body" data-assessment-results>${renderResult()}</div></section>`;
  };
  window.bindAssessmentUI = () => { bindConfig(); bindReports(); };
  window.getAssessmentConfiguration = () => copy(committed);
  window.getAssessmentResult = () => copy(assessmentMode === 'uncertain' ? probabilityResult(committed) : evaluate(committed));
})();
