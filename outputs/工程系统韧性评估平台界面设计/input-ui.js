// UI configuration is kept separate from the currently bound earthquake input.
window.INPUT_STATE = {
  scenario: 'uniform', measure: 'PGA', uniformPga: null, uniformPgv: null,
  boundMeasure: 'PGA', boundValue: null, boundSource: '尚未输入地震动参数',
  sourceParameters: {}, selectedAsset: '', selectedField: '', message: ''
};
window.getCurrentScenarioLabel = () => {
  const s = window.INPUT_STATE;
  if (!Number.isFinite(Number(s.boundValue)) || Number(s.boundValue) <= 0) return '尚未设置地震动输入';
  return `统一 ${s.boundMeasure} ${s.boundValue} ${s.boundMeasure === 'PGA' ? 'g' : 'cm/s'}`;
};

window.scenarioEditor = function () {
  const s = window.INPUT_STATE;
  if (s.scenario === 'uniform') return `
    <p class="input-help">全域各位置采用相同的 PGA 或 PGV，不进行空间插值。</p>
    <div class="input-form-pair">
      <label>地震动指标<select id="quakeMeasure"><option${s.measure === 'PGA' ? ' selected' : ''}>PGA</option><option${s.measure === 'PGV' ? ' selected' : ''}>PGV</option></select></label>
      <label>统一输入值（${s.measure === 'PGA' ? 'g' : 'cm/s'}）<input id="quakeValue" type="number" min="0.000001" step="any" value="${s.measure === 'PGA' ? s.uniformPga : s.uniformPgv}" required></label>
    </div>
    <button type="button" class="btn primary input-wide" id="applyUniform">应用地震水准</button>`;
  if (s.scenario === 'source') return `
    <p class="input-help">指定震源、震级、断层走向等参数，由后台地震动模型生成空间场。</p>
    <div class="input-form-pair source-fields">
      ${[['longitude','震源经度（°E）','121.50'],['latitude','震源纬度（°N）','31.30'],['magnitude','震级 Mw','6.5'],['depth','震源深度（km）','10'],['strike','断层走向（°）','0'],['dip','断层倾角（°）','45']].map(([key,label,placeholder]) => `<label>${label}<input type="number" data-source-param="${key}" step="any" placeholder="${placeholder}" value="${escapeMarkup(s.sourceParameters[key] || '')}"></label>`).join('')}
    </div>
    <button class="btn primary input-wide" type="button" id="saveSource">保存震源参数</button>
    <p class="input-help">地震动模型待接入；配置保存后，须生成并校验空间场才可绑定。</p>`;
  return `
    <p class="input-help">上传各位置的地震动值；表格应含经度、纬度及 PGA（g）或 PGV（cm/s）。</p>
    <label class="input-drop small-drop">${icon('file-spreadsheet')}<strong>${s.selectedField ? escapeMarkup(s.selectedField) : '选择地震动空间场表格'}</strong><span>XLSX / CSV · 经纬度 / 单位 / 覆盖范围校验</span><input id="quakeFieldFile" type="file" accept=".xlsx,.xls,.csv"></label>
    <div class="input-inline-actions"><button class="btn" type="button" id="fieldTemplate">下载字段模板</button><span>${s.selectedField ? '已选择 · 待解析与空间校验' : '尚未上传空间场'}</span></div>`;
};

window.revisedInputScreen = function () {
  const s = window.INPUT_STATE;
  const upload = `
    <div class="input-form-pair upload-context"><label>评估对象<select aria-label="评估对象"><option>道路交通系统</option></select></label><label>案例范围<input value="上海市杨浦区" aria-label="案例范围" readonly></label></div>
    <label class="input-drop">${icon('upload-cloud')}<strong>上传工程系统基础数据</strong><span>节点经纬度 · 线路端点关系 · 组件属性</span><input type="file" id="assetFile" accept=".xlsx,.xls,.csv,.json" multiple></label>
    <div class="loaded-file">${icon('file-spreadsheet')}<div><strong>${s.selectedAsset ? escapeMarkup(s.selectedAsset) : escapeMarkup(GEO_DATA.metadata.topologySource)}</strong><span>${s.selectedAsset ? '已选择新文件 · 待解析校验，当前仍显示原案例' : '已载入案例 · 节点信息 / 线路信息 / 组件信息'}</span></div></div>
    <div class="input-inline-actions"><button class="btn" type="button" id="assetTemplate">${icon('download')}字段模板</button><span>坐标口径：WGS84 / EPSG:4326</span></div>`;
  const choices = [
    ['uniform','统一地震水准','一致场景：每个位置的 PGA 或 PGV 相同'],
    ['source','震源参数生成','输入震源、震级、断层参数，模型生成'],
    ['table','地震动表格上传','上传各位置的 PGA / PGV 空间场']
  ];
  const scenario = `<div class="scenario-options" role="group" aria-label="地震情景输入方式">${choices.map(([id,title,desc],i) => `<button type="button" data-scenario-mode="${id}" aria-pressed="${s.scenario === id}" class="scenario-choice${s.scenario === id ? ' selected' : ''}"><em>${i+1}</em><span><strong>${title}</strong><small>${desc}</small></span>${icon(s.scenario === id ? 'circle-check' : 'circle')}</button>`).join('')}</div>
    <section data-scenario-panel="${s.scenario}" id="scenarioEditor">${window.scenarioEditor()}</section>
    <p class="scenario-feedback" id="scenarioFeedback" role="status">${escapeMarkup(s.message || `当前绑定：${window.getCurrentScenarioLabel()}`)}<br>来源：${escapeMarkup(s.boundSource)}</p>`;
  const overview = `<div class="input-count-grid"><div><b>55</b><span>上传坐标节点</span></div><div><b>91</b><span>上传拓扑边</span></div><div><b>93</b><span>道路 / 桥梁组件</span></div><div><b>5</b><span>应急节点</span></div></div>
    <dl class="input-details"><div><dt>医院 / 变电站</dt><dd>7 / 108</dd></div><div><dt>OSM 道路中心线</dt><dd>5,360 条</dd></div><div><dt>OSM 建筑轮廓</dt><dd>5,703 个</dd></div><div><dt>OSM 获取时间</dt><dd>2026-09-21</dd></div></dl>`;
  const quality = `<div class="input-check-title">${icon('shield-check')}<div><strong>案例空间结构已校验</strong><span>工程拓扑与底图采用同一坐标口径</span></div></div>
    <ul class="input-checks"><li>${icon('check')}55 / 55 节点经纬度有效</li><li>${icon('check')}91 / 91 起终点关系可匹配</li><li>${icon('check')}模块一、二复用同一几何</li><li>${icon('check')}OSM 道路与建筑离线加载</li><li class="pending">${icon('clock')}模型结果与修复资源待接入</li></ul>
    <div class="source-explainer"><strong>来源与空间口径</strong><p>工程网络按上传节点坐标及端点关系连接。OSM 道路中心线和建筑轮廓作为地理参照。</p><p>拓扑边表示端点连接关系；真实道路走向由 OSM 图层展示。</p></div>`;
  const map = `<section class="panel input-map-v2"><div class="panel-head">${icon('map-pinned')}<strong>上传数据的空间拓扑</strong><small>上海市杨浦区 · 真实坐标</small></div>
    <div class="input-map-canvas">${inputMapSvg()}
      <div class="input-map-tag">${icon('layers')}工程网络 × 真实地理底图</div>
      <div class="input-map-legend"><strong>图层图例</strong><span><i class="swatch-building"></i>OSM 建筑轮廓</span><span><i class="swatch-road"></i>OSM 道路中心线</span><span><i class="swatch-network"></i>上传拓扑边</span><span><i class="swatch-node"></i>坐标节点</span><span><i class="swatch-bridge"></i>桥梁组件</span><span><i class="swatch-hospital"></i>医院</span><span><i class="swatch-power"></i>变电站</span></div>
      <div class="input-map-north">N ↑</div>
    </div>${mapProvenance()}</section>`;
  const field = `<section class="panel input-map-v2 input-field-panel"><div class="panel-head">${icon('waves')}<strong>${s.boundMeasure} 分布示意图</strong></div><div class="input-map-canvas">${groundMotionMapSvg()}<div class="input-map-north">N ↑</div></div><div class="input-field-caption"><strong data-field-value>${escapeMarkup(window.getCurrentScenarioLabel())}</strong><span>最小值 = 最大值 = ${s.boundValue} ${s.boundMeasure === 'PGA' ? 'g' : 'cm/s'} · 全域同值</span><span>同色表示统一地震水准，不表示空间梯度。</span><span>来源：${escapeMarkup(s.boundSource)}</span>${s.scenario !== 'uniform' ? '<span>当前仍展示已绑定场景；新空间场待生成／解析。</span>' : ''}</div>${mapProvenance()}</section>`;
  return `<div class="column input-left-v2">${panel('工程数据上传','folder-input',upload,{classes:'input-upload-v2'})}${panel('地震情景配置','waves',scenario,{classes:'input-scenario-v2'})}</div><div class="input-map-pair">${map}${field}</div><div class="column input-right-v2">${panel('输入数据概览','chart-pie',overview,{classes:'input-overview-v2'})}${panel('数据校验与来源','shield-check',quality,{classes:'input-quality-v2'})}</div>`;
};

function downloadInputTemplate(name, content, mime = 'text/csv;charset=utf-8') {
  const url = URL.createObjectURL(new Blob(['\ufeff',content],{type:mime}));
  const a = document.createElement('a'); a.href = url; a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(url),1000);
}

window.bindInputUI = function () {
  const state = window.INPUT_STATE;
  const redraw = () => setView('input',false);
  document.querySelectorAll('[data-scenario-mode]').forEach(button => button.addEventListener('click', () => {state.scenario = button.dataset.scenarioMode; state.message = ''; redraw();}));
  document.getElementById('assetFile')?.addEventListener('change',event => { state.selectedAsset = Array.from(event.target.files).map(file=>file.name).join('、'); redraw(); });
  document.getElementById('quakeFieldFile')?.addEventListener('change',event => { state.selectedField = event.target.files[0]?.name || ''; state.message = '已选择空间场文件；解析校验完成后方可绑定。'; redraw(); });
  document.getElementById('quakeMeasure')?.addEventListener('change',event => { state.measure = event.target.value; redraw(); });
  document.getElementById('quakeValue')?.addEventListener('input',event => {state[state.measure === 'PGA' ? 'uniformPga' : 'uniformPgv'] = event.target.value; });
  document.getElementById('applyUniform')?.addEventListener('click',() => {
    const field = document.getElementById('quakeValue');
    if (!field.reportValidity()) return;
    state.boundMeasure = state.measure; state.boundValue = Number(field.value); state.boundSource = '用户统一输入';
    state.message = `已应用：${window.getCurrentScenarioLabel()} · 全域同值`; redraw();
  });
  document.querySelectorAll('[data-source-param]').forEach(input=>input.addEventListener('input',()=>{state.sourceParameters[input.dataset.sourceParam] = input.value;}));
  document.getElementById('saveSource')?.addEventListener('click',()=>{
    const p = state.sourceParameters;
    const valid = Object.values(p).length === 6 && Object.values(p).every(v=>String(v).trim()!=='' && Number.isFinite(Number(v))) && Math.abs(Number(p.longitude))<=180 && Math.abs(Number(p.latitude))<=90 && Number(p.magnitude)>0 && Number(p.magnitude)<=10 && Number(p.depth)>=0 && Number(p.strike)>=0 && Number(p.strike)<360 && Number(p.dip)>0 && Number(p.dip)<=90;
    state.message = valid ? '震源参数已保存；待地震动模型生成空间场，当前绑定场景保持有效。' : '请完整填写有效参数：经纬度、Mw（0–10）、深度≥0、走向0–360°、倾角0–90°。';
    document.getElementById('scenarioFeedback').textContent = state.message;
  });
  document.getElementById('assetTemplate')?.addEventListener('click',()=>downloadInputTemplate('工程系统数据字段说明.txt','节点：节点编号,经度(WGS84),纬度(WGS84),节点类型,需求量\n线路：线路编号,起点编号,终点编号,长度,容量\n组件：组件编号,组件类型,关联线路编号,经度(WGS84),纬度(WGS84)\n各系统另附易损性参数、修复时间和资源信息。','text/plain;charset=utf-8'));
  document.getElementById('fieldTemplate')?.addEventListener('click',()=>downloadInputTemplate('地震动空间场模板.csv','经度(WGS84),纬度(WGS84),PGA(g),PGV(cm/s)\n'));
};
