/* Shared presentation for a grade obtained from raw Monte Carlo indicator means. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const number = (value, digits=3) => Number(value).toFixed(digits);
  function interval(axis, bounds, index) {
    const value = n => number(n).replace(/\.000$/, '');
    if(index===0) return `${axis} < ${value(bounds[0])}`;
    if(index===bounds.length) return `${axis} ≥ ${value(bounds[index-1])}`;
    return `${value(bounds[index-1])} ≤ ${axis} < ${value(bounds[index])}`;
  }
  function meanContent(mean, criteria, sampleCount, recoveryLabel) {
    if(!mean) return '<div class="med-empty assessment-mean-empty">运行模型并应用左侧规则后，显示两项指标的样本均值和确定等级。</div>';
    if(!mean.available) return '<div class="med-empty assessment-mean-empty">样本指标不完整，暂无法给出均值分级。</div>';
    return `<p class="assessment-basis">基于 ${Number(mean.sample_count || sampleCount)} 次蒙特卡洛模拟的指标均值</p>
      <div class="assessment-mean-overview"><div class="assessment-final-grade ${mean.meets_target?'is-pass':'is-fail'}"><span>确定性韧性等级</span><strong>${Number(mean.grade)}<small>级</small></strong><b>${mean.meets_target?'达到目标':'未达到目标'}</b><em>用户目标：${Number(criteria.targetGrade)}级以内</em></div>
      <dl class="assessment-mean-metrics"><div><dt>平均功能损失</dt><dd>${number(mean.mean_loss*100,2)}<small>%</small></dd></div><div><dt>${esc(recoveryLabel)}均值</dt><dd>${number(mean.mean_recovery_days,1)}<small>天</small></dd></div><div><dt>功能损失指标 RL</dt><dd>${number(mean.rl)}</dd></div><div><dt>恢复时间指标 RT</dt><dd>${number(mean.rt)}</dd></div></dl></div>
      <div class="assessment-mean-position"><span>均值落点</span><b>${esc(interval('RL',criteria.rl,mean.row))}</b><b>${esc(interval('RT',criteria.rt,mean.col))}</b><span>→ ${Number(mean.grade)}级</span></div>
      <p class="med-note assessment-mean-note">分别对功能损失与恢复时间求均值，再查左侧矩阵；不对样本等级求平均，也不取样本众数等级。</p>`;
  }
  function layout({system,basis,form,deterministic,stochastic,reports}) {
    const card=(title,content,kind)=>`<section class="assessment-section med-card assessment-${kind}" data-assessment="${kind}"><h2>${title}</h2><div class="assessment-section-body">${content}</div></section>`;
    return `<div class="assessment-unified"><header class="assessment-page-heading"><div><span>RESILIENCE ASSESSMENT</span><h1>韧性评估</h1><p>${esc(system)} · ${esc(basis)}</p></div><span class="assessment-system-label">${esc(system)}</span></header><div class="assessment-unified-grid"><div class="assessment-rule-column">${card('评价规则配置',form,'rules')}</div><div class="assessment-result-stack">${card('确定性韧性评估',deterministic,'deterministic')}${card('随机性韧性评估',stochastic,'stochastic')}${card('报告与结果下载',reports||'<div class="med-empty">完成评估后，可下载报告和评价结果。</div>','reports')}</div></div></div>`;
  }
  window.ResilienceAssessment={interval,meanContent,layout};
})();
