/* Healthcare adapter UI: all medical results come from the local calculation API. */
(() => {
  'use strict';
  const e = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = (v, d=3) => v == null ? '未完全恢复' : Number(v).toFixed(d);
  const pct = v => v == null ? '—' : `${(v*100).toFixed(1)}%`;
  const DEFAULT = {count:3, lossTarget:.3, recoveryTarget:100, targetGrade:2, rl:[.8,1.1], rt:[.9,1.2], matrix:[[1,2,3],[2,2,3],[3,3,3]]};
  const DEFAULT_STATE = {dataset:'example', meta:null, loading:false, error:'', busy:false, job:null, jobDataset:null, topologyShown:false, groundMotionApplied:false, earthquake:{}, results:{}, scenario:0, ground_pga:0.22, ground_motion_mode:'uniform',
    mode:'uncertain', teams:3, control_days:500, samples:1000, seed:0, workers:0, strategy:'importance',
    idr_unit:'ratio', method_confirmed:false, accept_legacy_mapping:false,
    criteria:structuredClone(DEFAULT), assessment:null, report:null};
  const S = structuredClone(DEFAULT_STATE);
  window.isMedicalDataLoading = () => S.loading;
  window.getMedicalEnhancementContext = () => ({case_id:caseId,baseline_run_id:S.job,read_only:readOnly()});
  const MEDICAL_STATE_KEY = 'medical-faulttree-recovery-v7-joint-edp';
  const SETTING_KEYS = ['topologyShown','groundMotionApplied','earthquake','scenario','ground_pga','ground_motion_mode','mode','teams','control_days','samples','seed','workers','strategy','idr_unit','method_confirmed','accept_legacy_mapping','criteria'];
  const RETIRED_NOTICE = '资源重组方法已移除；此历史运行仅保留原始文件下载，不能继续评估。';
  const isRetiredResult = value => value?.hospital_function_method==='resource_reorganization' || value?.config?.hospital_function_method==='resource_reorganization';
  const datasetLabel = () => S.dataset==='example'?'本地工程示例':S.dataset==='resource-example'?'已移除的历史试算数据':'上传工程数据';
  let stateKey = MEDICAL_STATE_KEY, initialized = false, caseId = null, selectedRun = null, runRequest = null, runMeta = null, lastDraft = '', retiredRun = false;
  let criteriaRevision=0;
  const readOnly = () => Boolean(window.CaseManager?.readOnly || retiredRun || S.dataset==='resource-example');
  const draftSettings = () => Object.fromEntries(SETTING_KEYS.map(key => [key, structuredClone(S[key])]));
  window.getMedicalAgentContext = () => ({
    case_id:caseId, dataset_id:S.dataset, run_id:S.job, read_only:readOnly(), assessment_id:S.assessment?.id || null,
    config:Object.fromEntries(['mode','teams','control_days','samples','seed','workers','strategy','idr_unit','method_confirmed','accept_legacy_mapping'].map(key => [key,structuredClone(S[key])])),
    criteria:structuredClone(S.criteria)
  });
  window.initMedicalCase = () => {
    if (initialized) return;
    initialized = true;
    const manager = window.CaseManager, current = manager?.current;
    Object.assign(S, structuredClone(DEFAULT_STATE));
    caseId = current?.system === 'medical' ? current.id : null;
    stateKey = caseId ? `${MEDICAL_STATE_KEY}:case:${caseId}` : MEDICAL_STATE_KEY;
    if (caseId) {
      for (const key of SETTING_KEYS) if (current.settings?.[key] !== undefined) S[key] = structuredClone(current.settings[key]);
      S.dataset = current.dataset_id || 'example';
      selectedRun = manager.initialRun || null;
      S.job = selectedRun?.id || null;
      runRequest = selectedRun?.request || null;
      S.jobDataset = runRequest?.dataset || current.dataset_id || null;
      runMeta = selectedRun?.dataset_metadata || null;
    } else if (!manager) {
      try { Object.assign(S, JSON.parse(localStorage.getItem(stateKey) || '{}')); } catch (_) {}
    }
    retiredRun = isRetiredResult(selectedRun?.summary);
    S.criteria = { ...structuredClone(DEFAULT), ...(S.criteria || {}) };
    S.criteria.targetGrade = Number.isInteger(Number(S.criteria.targetGrade)) ? Number(S.criteria.targetGrade) : DEFAULT.targetGrade;
    S.mode = 'uncertain'; S.meta = null; S.results = {}; S.loading = false; S.busy = false; S.error = ''; S.assessment = null; S.report = null;
    loadedKey = ''; loadPromise = null; clearTimeout(pollTimer); mapCache.clear();
    lastDraft = JSON.stringify({settings:draftSettings(), dataset:caseId ? current.dataset_id : S.dataset});
  };
  let loadedKey = '', loadPromise, pollTimer;
  const mapCache = new Map();
  const connectionLog=[];
  function recordConnection(path,channel,message){
    connectionLog.push({time:new Date().toISOString(),page:location.href,url:new URL(path,location.href).href,channel,message});
    if(connectionLog.length>30)connectionLog.shift();
  }
  function readViaXHR(path){
    return new Promise((resolve,reject)=>{
      const request=new XMLHttpRequest();
      request.open('GET',new URL(path,location.href).href);request.timeout=15000;
      request.onload=()=>resolve({ok:request.status>=200&&request.status<300,status:request.status,json:async()=>JSON.parse(request.responseText)});
      request.onerror=()=>reject(new Error('XHR网络连接失败'));
      request.ontimeout=()=>reject(new Error('XHR等待15秒超时'));
      request.send();
    });
  }
  const persist = () => {
    if (readOnly()) return;
    const settings = draftSettings();
    try { localStorage.setItem(stateKey, JSON.stringify(caseId ? {settings,dataset:S.dataset} : {...settings,dataset:S.dataset,job:S.job,jobDataset:S.jobDataset})); } catch (_) {}
    const fingerprint = JSON.stringify({settings,dataset:S.dataset});
    if (caseId && fingerprint !== lastDraft) {
      lastDraft = fingerprint;
      window.CaseManager.saveDraft(settings,S.dataset).catch(err => {lastDraft='';S.error=err.message;refresh();});
    }
  };
  async function api(path, body, headers={}) {
    if (body !== undefined && readOnly()) throw new Error('当前案例或历史运行只读，不能修改或提交计算。');
    let response;
    for(let attempt=0;attempt<(body===undefined?3:1);attempt++){
      try{
        response = await fetch(path, body === undefined ? {signal:AbortSignal.timeout(15000)} : {method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(body),signal:AbortSignal.timeout(60000)});
        recordConnection(path,'fetch','HTTP '+response.status);
        break;
      }catch(err){
        recordConnection(path,'fetch',err.name+': '+err.message);
        if(body!==undefined)throw new Error('提交时连接中断，请先检查任务状态，避免重复提交。');
        if(attempt===2){
          try{response=await readViaXHR(path);recordConnection(path,'XHR','HTTP '+response.status);break;}
          catch(fallbackError){recordConnection(path,'XHR',fallbackError.message);throw new Error('浏览器未能读取 '+new URL(path,location.href).href+'（主请求及备用请求均失败）。请点击“检测连接”，查看具体结果。');}
        }
        await new Promise(resolve=>setTimeout(resolve,500*(attempt+1)));
      }
    }
    let data;
    try {data = await response.json();} catch (_) {throw new Error('当前是静态预览服务。请使用项目根目录“启动医疗平台.ps1”启动计算服务。');}
    if (!response.ok) throw new Error(data.error || '请求失败');
    return data;
  }
  function refresh() { if (window.__ACTIVE_VIEW__ !== 'cases' && window.isMedicalActive?.()) window.setView(window.__ACTIVE_VIEW__ || 'input', false); }
  function invalidate() {clearTimeout(pollTimer);S.results={}; S.job=null; S.jobDataset=null; selectedRun=null; runRequest=null; runMeta=null; S.assessment=null; S.report=null; persist();}
  function currentResult() {return S.results[S.mode];}
  function currentScenario() {return currentResult()?.scenarios[S.scenario];}
  function currentStrategy() {const r=currentScenario(); return r?.strategies[S.strategy === 'both' ? 'importance' : S.strategy];}
  const DAMAGE_LABELS = ['完好','轻微破坏','中等破坏','严重破坏','完全破坏'];
  const DAMAGE_COLORS = ['#21966b','#c7a327','#ee893b','#e55e42','#be3655'];
  function mostLikelyDamage(hospital) {
    const counts = hospital?.damage_state_counts;
    if (!Array.isArray(counts) || counts.length !== 5 || !counts.every(n => Number.isSafeInteger(n) && n >= 0)) return null;
    const total = counts.reduce((sum,n) => sum+n,0);
    if (!Number.isSafeInteger(total) || total === 0) return null;
    const count = Math.max(...counts);
    const tied = counts.flatMap((n,i) => n === count ? [i] : []);
    const state = tied[tied.length-1];
    return {state,label:DAMAGE_LABELS[state],count,total,share:count/total,counts,tied};
  }
  function damageSummary(damage) {
    if (!damage) return '无法判定（缺少有效样本分布）';
    return `${damage.label} · ${damage.count} / ${damage.total}（${pct(damage.share)}）${damage.tied.length>1?'；并列最高：'+damage.tied.map(i=>DAMAGE_LABELS[i]).join('、')+'，按较重等级着色':''}`;
  }
  const box = (title, body, extra='') => `<section class="med-card ${extra}"><h2>${title}</h2>${body}</section>`;
  const numberInput = (name,label,min,max,step=1) => `<label>${label}<input data-med-field="${name}" type="number" min="${min}" max="${max}" step="${step}" value="${e(S[name])}" ${S.busy?'disabled':''}></label>`;
  function controls() {
    return `<div class="med-controls"><div class="med-static">分析方法<br><strong>不确定性分析</strong></div>
    <label>地震响应情景<select id="med-scenario">${(S.meta?.scenario_labels || ['原始地震情景']).map((v,i)=>`<option value="${i}" ${S.scenario===i?'selected':''}>${e(v)}</option>`).join('')}</select></label>
    ${numberInput('teams','修复工程队数',1,50)}${numberInput('control_days','曲线控制期（天）',2,1000)}
    ${numberInput('samples','不确定性样本数',1,2000)+numberInput('seed','随机种子',0,2147483647)}
    ${numberInput('workers','MCS并行计算进程数（0=自动）',0,32)}
    <label>修复策略<select data-med-field="strategy" ${S.busy?'disabled':''}><option value="importance" ${S.strategy==='importance'?'selected':''}>重要度优先</option></select></label>
    <button class="med-primary" id="med-run" ${S.busy||!S.meta||readOnly()?'disabled':''}>${S.busy?'正在计算…':'运行医疗模型'}</button><p class="med-note">MCS按独立样本并行计算；样本数不是并行进程数。0 表示平台自动选择，实际进程数不超过样本数。</p></div>`;
  }
  function warnings() {
    return `<div class="med-warning">${S.meta?.requires_legacy_mapping?'当前示例为跨案例参数兼容性测试，不能直接作为工程结论。':'请核验输入来源、单位与模型假设。'} 无计算结果时不显示演示数值。</div>`;
  }
  function methodology() {
    return `<p class="med-note"><b>医疗模型输入与计算口径</b><br>当前医院计算读取上传工作簿中的工程需求参数（EDP）。场地地震动在独立的“地震场景”模块配置；场地 PGA/PGV 需经过结构响应分析，才能形成医院楼层 PFA、PFV 和层间位移角 IDR。</p>
      <p class="med-note"><b>计算链</b> 46类构件易损性 → 供电/暖通/医疗气体 → DR/CT/手术室/病床 → 人员与医院能力 → 可达性与恢复曲线。</p>
      <p class="med-note">不确定性：EDP协方差扩样、科室逐个伯努利试验、结构损伤和修复系数传播。独立样本的恢复计算支持多进程并行，随机抽样顺序不变。</p>
      <p class="med-note">结构损伤与科室故障树均读取同一次模拟的EDP；全部同情景记录用于扩样。IDR为无量纲比值。未提供可靠场地PGA时，不将楼层PFA当作场地PGA。不评价应急期。</p>
      <label class="med-check"><input id="med-confirm" type="checkbox" ${S.method_confirmed?'checked':''}>已核对原始记录、故障树输入口径及模型适用范围</label>`;
  }
  function mapSvg(type='network') {
    const meta=type==='analysis'&&S.job ? (currentResult()?.metadata || runMeta) : S.meta;
    if (!meta) return `<div class="med-empty">${S.error?'数据未加载，暂时无法显示医疗网络。请重新连接并加载。':'正在读取输入文件中的真实经纬度…'}</div>`;
    if (type !== 'pga' && window.PlatformMap && window.GeoMapData) {
      const resultScenario=type==='analysis' ? currentScenario() : null;
      const damageById=new Map((resultScenario?.hospitals || []).map(h=>{
        const damage=mostLikelyDamage(h);
        return [String(h.id),damage ? {color:DAMAGE_COLORS[damage.state],summary:damageSummary(damage)} : null];
      }));
      return window.PlatformMap.markup(window.GeoMapData.medical({metadata:meta,
        dataset:type==='analysis'&&S.job ? S.jobDataset : S.dataset,
        scope:`${caseId || 'local'}:${type==='analysis'?S.job || 'draft':'input'}`,
        scenario:S.scenario,analysis:Boolean(resultScenario),damageById}));
    }
    const points=[...meta.nodes,...meta.hospitals];
    const merc=(lon,lat)=>[lon*Math.PI/180,Math.log(Math.tan(Math.PI/4+lat*Math.PI/360))];
    const xy=points.map(p=>merc(p.lon,p.lat));
    const xs=xy.map(p=>p[0]),ys=xy.map(p=>p[1]);
    const xmin=Math.min(...xs), xmax=Math.max(...xs), ymin=Math.min(...ys), ymax=Math.max(...ys);
    const scale=Math.min(790/Math.max(xmax-xmin,.00001),440/Math.max(ymax-ymin,.00001));
    const left=55+(790-(xmax-xmin)*scale)/2, top=25+(440-(ymax-ymin)*scale)/2;
    const project=(lon,lat)=>{const [x,y]=merc(lon,lat);return [left+(x-xmin)*scale,top+(ymax-y)*scale];};
    const mapDataset=type==='analysis'&&S.job ? S.jobDataset : S.dataset;
    const key=mapDataset;
    let base=mapCache.get(key);
    if(!base){
      const b=mapDataset==='example'?window.REAL_GEO_DATA?.basemap:null;
      const path=(features,close)=> (features||[]).filter(f=>f.coords?.some(([lon,lat])=>{const [x,y]=project(lon,lat);return x>=0&&x<=900&&y>=0&&y<=510;})).map(f=>f.coords.map(([lon,lat],i)=>{const [x,y]=project(lon,lat);return `${i?'L':'M'}${x.toFixed(1)},${y.toFixed(1)}`;}).join('')+(close?'Z':'')).join('');
      base=`<path d="${path(b?.buildings,true)}" fill="#e3e9ed" stroke="#cbd5df" stroke-width=".4"/><path d="${path(b?.roads,false)}" fill="none" stroke="#c1cdda" stroke-width="1.1"/>`;
      mapCache.set(key,base);
    }
    const s=type==='analysis'?currentScenario():null;
    const damageById=new Map((s?.hospitals||[]).map(h=>[String(h.id),mostLikelyDamage(h)]));
    const lines=type==='pga'?'':meta.nodes.map((node,i)=>meta.hospitals.map((h,j)=>{if(meta.travel_times[i][j][S.scenario]>25)return '';const a=project(node.lon,node.lat),b=project(h.lon,h.lat);return `<path d="M${a.join(',')}L${b.join(',')}" stroke="#258ac4" opacity=".12" stroke-width=".8"/>`;}).join('')).join('');
    const nodes=meta.nodes.map(n=>{const [x,y]=project(n.lon,n.lat);return `<circle cx="${x}" cy="${y}" r="3.2" fill="#2384bd"><title>需求点${e(n.id)} · ${n.population}人 · ${n.lon}, ${n.lat}</title></circle>`;}).join('');
    const hospitals=meta.hospitals.map((h,i)=>{
      const [x,y]=project(h.lon,h.lat),damage=damageById.get(String(h.id));
      const c=type==='pga'?'#e5932b':s?(damage?DAMAGE_COLORS[damage.state]:'#8a9aab'):'#1267d9';
      return `<g data-hospital-id="${e(h.id)}"${s?` data-damage-state="${damage?.state??''}"`:''}><circle cx="${x}" cy="${y}" r="8" fill="${c}" stroke="white" stroke-width="2"><title>${e(h.name)} · ${h.lon}, ${h.lat}${s?' · 最可能破坏状态：'+e(damageSummary(damage)):''}</title></circle><text x="${x+10}" y="${y+(i%2?14:-9)}" font-size="12" fill="#193d67" paint-order="stroke" stroke="white" stroke-width="3">${e(h.id)}</text></g>`;
    }).join('');
    return `<svg viewBox="0 0 900 530" class="med-map" role="img" aria-label="来自输入工作簿经纬度的医疗服务网络"><defs><clipPath id="med-clip-${type}"><rect x="0" y="0" width="900" height="500"/></clipPath></defs><rect width="900" height="530" fill="#f4f8fb"/><g clip-path="url(#med-clip-${type})">${base}${lines}${nodes}${hospitals}</g><text x="25" y="518" font-size="12" fill="#617b93">${Math.min(...points.map(p=>p.lon)).toFixed(4)}°E — ${Math.max(...points.map(p=>p.lon)).toFixed(4)}°E · WGS84</text></svg>
      <p class="med-note">${type==='pga'?'橙色标记为所选 '+(S.meta?.scenario_labels || ['原始地震情景'])[S.scenario]+' 响应组的医院位置；不代表已计算空间PGA场。':'蓝色小点为人口需求点，大点为医院；服务连线来自通行时间≤25分钟的关系，不是道路中心线路由。'} 底图：© OpenStreetMap contributors / ODbL，本地杨浦快照 2026-09-21，范围外不补造底图。</p>`;
  }
  function inputScreen() {
    const m=S.meta;
    const totalPopulation = Math.round((m?.nodes || []).reduce((sum,node)=>sum+(Number(node.population)||0),0));
    const overview = `<div class="med-count-grid"><div><b>${m?.hospital_count ?? 0}</b><span>医院</span></div><div><b>${m?.node_count ?? 0}</b><span>人口需求点</span></div><div><b>${totalPopulation.toLocaleString()}</b><span>总人口</span></div><div><b>${m?.scenario_labels?.length ?? 0}</b><span>已有 EDP 响应组</span></div></div><p class="med-note">当前数据集：${e(datasetLabel())}</p>`;
    const topologyAction = `<button type="button" class="med-primary" id="med-show-topology">${S.topologyShown?'已展示当前医疗网络拓扑':'展示医疗网络拓扑'}</button>`;
    const topology = S.topologyShown ? box('真实坐标医疗服务网络',mapSvg('network')) : box('真实坐标医疗服务网络','<div class="med-empty">上传并校验数据后，点击“展示医疗网络拓扑”显示当前数据集的真实医院、人口点和服务关系。</div>');
    return `<div class="med-columns input"><div>${box('医疗数据集与上传',`<div class="med-upload"><div class="med-buttons"><button type="button" class="med-primary" id="med-upload-button" ${S.loading||S.busy?'disabled':''}>${S.loading?'正在上传并校验…':'上传医疗输入'}</button><button id="med-example" type="button">恢复本地示例</button>${topologyAction}</div><input type="file" id="med-files" multiple accept=".xlsx" aria-label="上传四个医疗工作簿" hidden><p class="med-note">一次选择同一工程的 4 个 Excel 工作簿。</p><ul class="med-file-list">${['医疗系统基础信息.xlsx','震后医院修复时间.xlsx','其他输入数据.xlsx','构件地震易损性数据.xlsx'].map(v=>`<li>${v}</li>`).join('')}</ul><p role="status">${S.loading?'请等待数据校验完成。':S.dataset==='example'?'当前使用内置医疗示例。':S.dataset==='resource-example'?RETIRED_NOTICE:'✓ 上传数据已通过校验。'}</p><div class="med-buttons"><a class="med-primary" id="med-template-download" href="templates/medical-input-template.zip" download="医疗系统单情景输入模板.zip">↓ 下载输入数据模板</a></div></div>`)}${box('数据底座概览',overview)}${box('来源与计算口径核验',`${methodology()}<details><summary>查看参数行映射与输入提醒</summary>${(m?.warnings||[]).map(w=>`<p class="med-note">${e(w)}</p>`).join('')}<div class="med-table-wrap"><table><tr><th>计算医院</th><th>修复参数来源行</th></tr>${(m?.parameter_mapping||[]).map(r=>`<tr><td>${e(r.hospital)}</td><td>${e(r.repair_source)}</td></tr>`).join('')}</table></div></details>`)}</div><div>${topology}${box('下一步：地震场景','<p class="med-note">工程数据就绪后，进入地震场景配置场地地震动、目标反应谱与时程处理。已有 EDP 数据可继续用于原医疗计算。</p><button type="button" class="med-primary" id="med-go-scenario">进入地震场景 →</button>')}</div></div>`;
  }
  function scenarioScreen() {
    const uniform=S.ground_motion_mode==='uniform',generated=S.ground_motion_mode==='nonuniform';
    const form=`<p class="med-note">记录当前案例的场地地震动，或预览已生成的空间 PGA 场。</p><div class="med-scene-compact"><label>已有场景输入<select id="med-ground-motion-mode"><option value="uniform" ${uniform?'selected':''}>一致输入：统一 PGA</option><option value="spatial" ${!uniform&&!generated?'selected':''}>非一致输入：GeoJSON 场预览</option>${generated?'<option value="nonuniform" selected>非一致输入：衰减计算结果</option>':''}</select></label>${uniform?`<label class="med-pga-entry">全区域统一 PGA <input id="med-uniform-pga" type="number" min="0" step="0.01" value="${e(S.ground_pga)}" aria-label="一致输入PGA"> <span>g</span></label><button type="button" class="med-primary" id="med-apply-ground-motion">${S.groundMotionApplied?'已记录场地 PGA':'确认场地 PGA'}</button>`:''}</div><p class="med-note">${uniform?'统一 PGA 作为案例场景参数保存。':generated?'地震动衰减结果已保存，可在本模块结果区查看强度记录与下载。':'GeoJSON 导入会校验范围、坐标与 PGA，供当前页面预览。'} 医院损伤与功能分析仍使用工作簿中的 EDP；场地 PGA/PGV 不直接替代楼层响应。</p>`;
    const preview=uniform?`<div class="med-empty">${S.groundMotionApplied?`场地统一 PGA：<strong>${e(S.ground_pga)} g</strong><br>已保存至当前案例；医院 EDP 与原计算结果保持各自的输入来源。`:'填写并确认统一 PGA 后，在此查看已记录的场地参数。'}</div>`:generated?'<div class="med-empty">衰减场参数与结果记录已保存。<br>场景结果区提供各医院场地强度及文件下载；医院楼层 EDP 仍来自工作簿。</div>':(window.medicalPgaPanel?.(S.dataset)||'<div class="med-empty">空间场预览组件尚未加载。</div>');
    const knownMarkup=`<div class="med-columns input"><div>${box('已知场地地震动',form)}${box('医疗计算衔接','<p class="med-note">场地地震动 → 结构响应分析 → 医院楼层 EDP → 构件与科室功能 → 医疗韧性。</p><p class="med-note">当前医疗工作簿已包含 EDP 时，可继续原有功能分析。新生成的场地场需要匹配结构响应后再更新 EDP 工作簿。</p><div class="med-buttons"><button type="button" id="med-go-input">返回数据接入</button><button type="button" class="med-primary" id="med-go-analysis">进入功能分析 →</button></div>')}</div>${box(uniform?'场地参数记录':'空间 PGA 场预览',preview)}</div>`;
    return window.EarthquakeWorkspace?.screen({system:'medical',knownMarkup,dataReady:Boolean(S.meta),readOnly:readOnly(),config:S.earthquake||{},pgaValue:S.ground_pga})||knownMarkup;
  }
  function curve() {
    const r=currentStrategy(); if(!r)return '<div class="med-empty">运行医疗模型后展示真实恢复曲线及不确定性区间。</div>';
    const controlDays=currentResult()?.config?.control_days || runRequest?.control_days || S.control_days;
    const x=t=>55+t/controlDays*780,y=q=>260-q*215;
    const line=(values)=>r.days.map((d,i)=>`${i?'L':'M'}${x(d).toFixed(2)},${y(values[i]).toFixed(2)}`).join('');
    const band=r.days.map((d,i)=>`${i?'L':'M'}${x(d)},${y(r.curve_p95[i])}`).join('')+[...r.days.keys()].reverse().map(i=>`L${x(r.days[i])},${y(r.curve_p05[i])}`).join('')+'Z';
    return `<svg class="med-curve" viewBox="0 0 900 310"><path d="M55,35V260H850" fill="none" stroke="#96adbf"/>${[0,.5,1].map(q=>`<text x="15" y="${y(q)+4}" font-size="12">${q.toFixed(1)}</text><path d="M55,${y(q)}H850" stroke="#e6edf3"/>`).join('')}<path d="${band}" fill="#cce3ff"/><path d="${line(r.curve_mean)}" fill="none" stroke="#176bc9" stroke-width="2.5"/><text x="55" y="287" font-size="12">0天</text><text x="785" y="287" font-size="12">${controlDays}天</text><text x="55" y="20" font-size="12">归一化系统功能 F(t) · 蓝线均值 / 浅色P05–P95</text></svg>`;
  }
  function kpis() {
    const r=currentStrategy();
    return `<div class="med-kpis">${[['震后初始功能损失均值',r?pct(r.loss.mean):'—'],['功能恢复时间均值 TRT',r?fmt(r.t100_days.mean,1)+' 天':'—'],['全部结构修复完成时间均值',r?fmt(r.all_repairs_days?.mean,1)+' 天':'—'],['恢复面积指标均值',r?fmt(r.resilience_area.mean):'—'],['计算样本数',currentResult()?.sample_count??'—']].map(([a,b])=>`<div><span>${a}</span><strong>${b}</strong></div>`).join('')}</div>`;
  }
  function analysisScreen() {
    const s=currentScenario();
    const damageContext=s?`<div class="med-warning" id="med-damage-context"><b>各医院最可能破坏状态 · ${currentResult().sample_count} 个蒙特卡洛样本</b><br>每家医院分别统计五级破坏状态的样本数，按出现次数最多的状态着色；悬停可查看次数及占比。此图为各医院统计结果的组合，不对应某一次随机样本。<br>次数并列最高时按较重等级着色，并在表格中标注。功能指标、功能保有率、修复时间及恢复曲线仍按全部样本统计。</div>`:'';
    const damageLegend=s?`<p class="med-note">损伤图例：${DAMAGE_LABELS.map((name,i)=>`<span style="display:inline-block;margin-right:10px"><span style="color:${DAMAGE_COLORS[i]}">●</span> ${name}</span>`).join('')}${s.hospitals.some(h=>!mostLikelyDamage(h))?'<span style="color:#8a9aab">●</span> 无法判定':''}</p>`:'';
    const table=s?`<div class="med-table-wrap"><table><thead><tr><th>医院</th><th>最可能结构破坏状态 / 样本分布</th><th>功能保有率均值</th><th>结构修复工期均值</th></tr></thead><tbody>${s.hospitals.map(h=>{const damage=mostLikelyDamage(h);return `<tr><td title="${e(h.name)}">${e(h.id)}</td><td>${e(damageSummary(damage))}${damage?`<br><small>完好→完全破坏：${damage.counts.join(' / ')}</small>`:''}</td><td>${pct(h.function_ratio)}</td><td>${fmt(h.repair_days.mean,1)} 天</td></tr>`;}).join('')}</tbody></table></div>`:'<div class="med-empty">尚无当前参数下的计算结果。</div>';
    const accessibility=window.MedicalAccessibility?.markup(currentResult(),{scope:`${caseId||'local'}:${S.job||'draft'}`,dataset:S.jobDataset,scenario:S.scenario,region:window.CaseManager?.current?.region||''})||'';
    return `${kpis()}<p class="med-note"><b>当前恢复口径：仅结构修复工期；非结构损伤影响初始功能，但不增加恢复延迟。</b></p><p class="med-note">本次实际 MCS 并行进程：${e(currentResult()?.config?.workers ?? '—')} 个（样本级）。</p>${accessibility}<div class="med-columns">${box('医疗服务网络与医院损伤（最可能破坏状态）',damageContext+mapSvg('analysis')+damageLegend+table+faultTreePanel())}${box('系统功能恢复推演',analysisRepairSchedule()+curve()+`<p class="med-note">仅评价恢复期。TRT为系统功能首次恢复到震前水平的时间，全部结构修复完成时间另行统计。医院工期仅按结构损伤计算，非结构修复时间不计入。结构完好医院在0+恢复震前功能、不占队伍；结构受损医院在结构修复完成时恢复功能。初始损失保留震后即时值；曲线包含即时0点和恢复后的0+点，零时刻跳升不计时间面积。上方指标为全部样本的算术均值；蓝线为每个时刻的平均恢复功能，浅色带为P05–P95。平均功能恢复时间不等于平均曲线达到100%的时间。</p>${S.job&&currentResult()?`<a class="med-link" href="/api/jobs/${e(S.job)}/download/samples.csv">下载逐样本计算结果 CSV</a>`:''}`)}</div>`;
  }

  function analysisRepairSchedule() {
    const r=currentResult(),a=r?.audit;
    if(!a?.order?.length||!a?.repair?.length)return '<p class="med-note">完成计算后显示代表样本恢复排程。</p>';
    const sample=Number(a.representative??0),teams=Math.max(1,Number(r.config.teams)),loads=Array(teams).fill(0),jobs=[];
    for(const row of a.order){const i=Number(row[sample]),duration=Number(a.repair[i][sample]);if(!(duration>0))continue;const team=loads.indexOf(Math.min(...loads)),start=loads[team];loads[team]+=duration;jobs.push({i,team,start,end:loads[team],duration});}
    const max=Math.max(1,...loads),height=teams*40+55;
    const bars=jobs.map(j=>{const id=r.metadata.hospitals[j.i].id,x=70+j.start/max*550,w=j.duration/max*550,y=15+j.team*40;return `<g><title>${e(id)} · 队伍${j.team+1} · 开工${j.start}天 · 完工${j.end}天 · 工期${j.duration}天</title><rect x="${x}" y="${y}" width="${w}" height="27" rx="3" fill="#287edb" stroke="white"/><text x="${x+w/2}" y="${y+18}" text-anchor="middle" fill="white" font-size="${w<25?9:12}">${e(id)}</text></g>`;}).join('');
    return `<h3>代表样本医院恢复排程</h3><p class="med-note">原始样本 ${sample+1} / ${r.sample_count}；采用该样本的重要度次序，依次分配给最早空闲的修复队伍。零工期医院不占队伍。悬停色块可查看开工和完工时间。</p><svg viewBox="0 0 650 ${height}" style="width:100%" role="img" aria-label="代表样本医院恢复排程">${loads.map((_,i)=>`<text x="8" y="${34+i*40}" fill="#477295" font-size="12">队伍${i+1}</text>`).join('')}${bars}<text x="70" y="${height-10}" fill="#477295" font-size="12">0</text><text x="620" y="${height-10}" text-anchor="end" fill="#477295" font-size="12">${max} 天</text></svg><h3>全部原始样本平均恢复曲线</h3><p class="med-note">下图汇总全部样本各自的恢复曲线；上图仅展示一个代表样本的排程。</p>`;
  }
  function faultTreePanel() {
    const r=currentResult(); if(!r)return '';
    const rows=r.fault_tree || [];
    return `<h3>故障树计算过程 · DR / CT / OR / 病床</h3>
      <p class="med-note">不确定性分析调用原始故障树。表内概率为各楼层失效概率，非医院结构损伤概率；可用数量为逐个科室伯努利抽样后的均值。</p>
      <details><summary>查看 ${rows.length} 个楼层的概率与可用数量</summary><div class="med-table-wrap" style="max-height:340px"><table><tr><th>医院/层</th><th>逐场景失效概率均值</th><th>抽样可用数量均值</th></tr>${rows.map(t=>`<tr><td>${e(t.hospital)}/${t.floor}</td><td>${t.failure_probability.map(x=>pct(x)).join(' / ')}</td><td>${t.post_mean.map(x=>fmt(x,2)).join(' / ')}</td></tr>`).join('')}</table></div></details>
      <details><summary>查看第1个扩充样本的首层构件与子系统结果</summary><p class="med-note">${e(JSON.stringify(rows[0]?.subsystem_failure))}</p><div class="med-table-wrap" style="max-height:240px"><table><tr><th>构件</th><th>需求类型</th><th>失效概率</th></tr>${(rows[0]?.components||[]).map(c=>`<tr><td>${e(c[0])}</td><td>${e(c[1])}</td><td>${c[3]==null?'原参数缺项（未接入树）':pct(c[3])}</td></tr>`).join('')}</table></div></details>`;
  }
  function criteriaForm() {
    const c=S.criteria;
    const mean=S.assessment?.rows?.[S.scenario]?.deterministic;
    const interval=(axis,i)=>e(window.ResilienceAssessment.interval(axis.toUpperCase(),c[axis],i));
    return `<div class="assessment-reference"><div><strong>医疗算例内置参考</strong><span>来源于当前医疗算例参数，不是通用规范限值；本页参数可按工程口径修改。</span></div><button type="button" id="med-reset-criteria">恢复内置参数</button></div><div class="med-fields"><label>等级数量<select id="med-grade-count">${[2,3,4,5,6].map(n=>`<option value="${n}" ${c.count===n?'selected':''}>${n}</option>`).join('')}</select></label><label>目标等级（用户设定）<select data-med-criteria="targetGrade">${Array.from({length:c.count},(_,i)=>`<option value="${i+1}" ${c.targetGrade===i+1?'selected':''}>${i+1}级以内</option>`).join('')}</select></label><label>功能损失目标（0–1）<input type="number" step=".01" data-med-criteria="lossTarget" value="${c.lossTarget}"></label><label>功能恢复时间目标（天）<input type="number" step=".1" data-med-criteria="recoveryTarget" value="${c.recoveryTarget}"></label></div><p class="med-note">“达标概率”按所选目标等级统计：分级结果≤目标等级的随机样本数 ÷ 全部样本总数（未完全恢复样本不计为达标）。内置0.3、100天和三级矩阵来自原算例，可按工程调整；不是通用规范限值。</p><p class="med-note">RL=震后初始功能损失/目标；RT=功能恢复时间/目标。分界值恰好相等时进入后一档。</p>
    <div class="med-fields">${['rl','rt'].map(axis=>`<label>${axis.toUpperCase()} 分界系数<div class="building-thresholds">${c[axis].map((value,index)=>`<input type="number" step="0.01" min="0.0001" data-med-axis="${axis}" data-med-axis-index="${index}" aria-label="${axis.toUpperCase()} 分界 ${index+1}" value="${value}">`).join('')}</div></label>`).join('')}</div>
    <div class="med-table-wrap"><table class="med-matrix"><caption>行：功能损失指标 RL；列：恢复时间指标 RT。蓝框为均值落点，分界相等时进入后一档。</caption><thead><tr><th>韧性等级 / RL、RT</th>${Array.from({length:c.count},(_,j)=>`<th>${interval('rt',j)}</th>`).join('')}</tr></thead><tbody>${c.matrix.map((row,i)=>`<tr><th>${interval('rl',i)}</th>${row.map((v,j)=>`<td class="${mean?.available&&mean.row===i&&mean.col===j?'assessment-mean-hit':''}"><input aria-label="等级矩阵${i+1}行${j+1}列" type="number" min="1" max="${c.count}" data-med-cell="${i},${j}" value="${v}"></td>`).join('')}</tr>`).join('')}</tbody></table></div><div class="med-buttons"><button class="med-primary" id="med-assess" ${currentResult()?'':'disabled'}>应用规则并评估</button></div>`;
  }
  function cGradeLabel(value) { return `${Number(value)}级以内`; }
  function assessmentScreen() {
    const row=S.assessment?.rows.find(r=>r.scenario===((currentResult()?.metadata || runMeta || S.meta)?.scenario_labels || ['原始地震情景'])[S.scenario]&&r.strategy===(S.strategy==='both'?'importance':S.strategy));
    const c=S.assessment?.criteria || S.criteria;
    const samples=row?.samples||[];
    const sampleCount=S.assessment?.sample_count || currentResult()?.sample_count || S.samples;
    const mean=window.ResilienceAssessment.meanContent(row?.deterministic,c,sampleCount,'功能恢复时间');
    const unresolved=Number(row?.unresolved||0);
    const reportLinks=row?`<div class="med-buttons assessment-downloads">${S.assessment.report_url?`<a class="med-primary" href="${e(S.assessment.report_url)}">下载完整评估报告</a>`:''}${S.assessment.json_url?`<a class="med-link" href="${e(S.assessment.json_url)}">下载评估结果 JSON</a>`:''}${S.job?`<a class="med-link" href="/api/jobs/${e(S.job)}/download/result.json">下载原始计算结果</a>`:''}</div>`:'';
    const random=row?`<div class="assessment-card-meta">${e(row.scenario)} · ${samples.length} 个场景逐一查表分级</div><div class="med-grade-summary"><span>达到用户目标（${cGradeLabel(c.targetGrade)}）的场景比例</span><strong>${pct(row.meets_target_probability)}</strong></div><div class="med-bars">${row.probabilities.map((p,i)=>`<div><b>${i+1}级</b><span><i style="width:${p*100}%"></i></span><em>${pct(p)} · ${row.counts[i]} 个场景</em></div>`).join('')}</div><p class="med-note">共 ${samples.length} 个场景，${unresolved?`${unresolved} 个场景暂不能分级`:'全部完成分级'}。各等级比例按逐样本结果统计。</p>`:'<div class="med-empty assessment-random-empty">应用左侧规则后，显示每个等级的场景数量、比例及目标达标概率。</div>';
    return window.ResilienceAssessment.layout({system:'医疗系统',basis:'功能损失与功能恢复时间 · 等级矩阵分级',form:criteriaForm(),deterministic:mean,stochastic:random,reports:reportLinks+`<div class="med-buttons"><button type="button" class="med-link" id="med-academic-report" ${S.job&&currentResult()&&window.MedicalAgent?'':'disabled'}>生成学术报告</button></div>`});
  }
  function runContext() {
    if (!S.job) return '';
    const result=currentResult(), config=result?.config || runRequest || {};
    return `<p class="med-note">当前输入为案例草稿；下方结果来自所选运行 <b>${e(S.job)}</b> · ${e(selectedRun?.created_at || '')}<br>原始数据集：${e(S.jobDataset || '未记录')} · 工程队 ${e(config.teams ?? '—')} · 样本 ${e(config.samples ?? result?.sample_count ?? '—')} · 控制期 ${e(config.control_days ?? '—')} 天。历史结果和报告保持原始输入快照。</p>`;
  }
  async function loadAssessment(jobId) {
    const assessment=selectedRun?.assessments?.[0];
    if (!assessment?.json_url) return;
    const criteriaKey=JSON.stringify(S.criteria), revision=criteriaRevision;
    try { const value=await api(assessment.json_url); if(S.job===jobId && !S.assessment && criteriaRevision===revision && JSON.stringify(S.criteria)===criteriaKey && (readOnly() || JSON.stringify(value.criteria)===criteriaKey)) { S.assessment={...assessment,...value}; if(readOnly())S.criteria=structuredClone(value.criteria); } } catch (_) { /* History retains report links even if its JSON cannot be read. */ }
  }
  async function loadResult(jobId) {
    const result=await api('/api/jobs/'+jobId+'/result');
    if(S.job!==jobId)return;
    if(isRetiredResult(result)){retiredRun=true;S.results={};S.assessment=null;S.busy=false;S.error='';return;}
    if(result.mode!==S.mode || result.model_version!=='medical-faulttree-recovery-v7-joint-edp')throw new Error('该运行属于历史模型版本，可在案例历史中查看原始文件。');
    S.results[S.mode]=result;runMeta=result.metadata || runMeta;S.busy=false;S.error='';
    await loadAssessment(jobId);
  }
  async function load() {
    if (loadedKey===S.dataset && S.meta) return;
    if(loadPromise)return loadPromise;
    S.loading=true;
    const dataset=S.dataset;
    loadPromise=(async()=>{
      try {const meta=dataset==='resource-example'?null:await api('/api/datasets/'+encodeURIComponent(dataset));if(S.dataset===dataset){S.meta=meta;loadedKey=dataset;S.error='';}}catch(err){S.error=err.message;}
      try {
        const jobId=S.job;
        if(jobId&&!retiredRun){const job=await api('/api/jobs/'+jobId);if(S.job!==jobId)return;if(job.status==='completed'){await loadResult(jobId);}else if(['running','queued'].includes(job.status)){S.busy=true;poll();}else S.error=job.message || '该任务未完成，请在案例历史中查看状态。';}
      }catch(err){S.error=err.message;}finally{S.loading=false;loadPromise=null;refresh();}
    })();
    return loadPromise;
  }
  async function poll() {
    clearTimeout(pollTimer);
    const jobId=S.job;
    if(!jobId)return;
    try {
      const j=await api('/api/jobs/'+jobId);
      if(S.job!==jobId)return;
      const status=document.getElementById('med-status'); if(status)status.textContent=j.message;
      if(j.status==='completed'){await loadResult(jobId);refresh();return;}
      if(!['queued','running'].includes(j.status))throw new Error(j.message || '任务未完成，请重新运行。');
      pollTimer=setTimeout(poll,1200);
    }catch(err){if(S.job!==jobId)return;S.error=err.message;S.busy=false;refresh();}
  }
  window.medicalScreen = view => {
    if(retiredRun || S.dataset==='resource-example'){
      const artifacts=(selectedRun?.artifacts||[]).filter(a=>typeof a.url==='string' && /^\/api\/jobs\/[a-f0-9]{32}\/download\/[a-z0-9.-]+$/.test(a.url));
      const downloads=artifacts.length?artifacts.map(a=>`<a class="med-link" href="${e(a.url)}" download>${e(a.name)}</a>`).join(''):S.job?`<a class="med-link" href="/api/jobs/${e(S.job)}/download/result.json">下载历史原始结果 JSON</a>`:'';
      return `<div class="med-shell"><p class="med-warning">${RETIRED_NOTICE}</p><div class="med-buttons">${downloads}</div></div>`;
    }
    const analysisControls = view==='analysis' ? `${warnings()}${controls()}<div id="med-status" role="status" class="${S.error?'med-error':'med-status'}">${e(S.error || (S.busy?'任务执行中；可切换模块查看进度。':currentResult()?'医疗模型计算完成 · '+currentResult().mode+' · 任务 '+S.job:'准备输入参数，运行真实医疗计算'))}</div>` : (S.error ? `<div role="alert" class="med-error">${e(S.error)}</div>` : '');
    const reconnect=S.error?'<div class="med-buttons"><button id="med-reconnect" class="med-primary">重新连接并加载</button><button id="med-diagnose">检测连接</button><button id="med-download-diagnostic">下载连接诊断</button><a class="med-link" href="/api/health" target="_blank" rel="noopener">打开服务状态页</a></div><p id="med-connection-detail" role="status" class="med-note"></p>':'';
    return `<div class="med-shell">${readOnly()?'<p class="med-warning">当前案例或历史运行只读，可查看结果及历史报告。</p>':''}${analysisControls}${['input','scenario'].includes(view)?'':runContext()}${reconnect}${view==='input'?inputScreen():view==='scenario'?scenarioScreen():view==='analysis'?analysisScreen():assessmentScreen()}</div>`;
  };
  window.bindMedicalUI = () => {
    if(window.__ACTIVE_VIEW__==='cases')return;
    window.bindMedicalPga(refresh);
    window.MedicalAccessibility?.bindAll();
    if(!S.meta&&!S.loading&&!S.error&&!retiredRun&&S.dataset!=='resource-example') load();
    const on=(selector,event,fn)=>{if(readOnly()&&!['#med-reconnect','#med-diagnose','#med-download-diagnostic','#med-show-topology','#med-scenario','#med-go-scenario','#med-go-input','#med-go-analysis'].includes(selector))return;document.querySelectorAll(selector).forEach(el=>el.addEventListener(event,fn));};
    on('#med-go-scenario','click',()=>window.setView('scenario'));
    on('#med-go-input','click',()=>window.setView('input'));
    on('#med-go-analysis','click',()=>window.setView('analysis'));
    if(window.__ACTIVE_VIEW__==='scenario')window.EarthquakeWorkspace?.bind({system:'medical',getConfig:()=>S.earthquake||{},saveConfig:value=>{if(readOnly())return;S.earthquake=structuredClone(value);persist();},onApplied:async result=>{
      if(readOnly())return;
      if(result.kind==='uniform'&&Number.isFinite(Number(result.pga_g))&&Number(result.pga_g)>0){S.ground_pga=Number(result.pga_g);S.ground_motion_mode='uniform';S.groundMotionApplied=true;}
      else if(result.kind==='attenuation'){S.ground_motion_mode='nonuniform';S.groundMotionApplied=true;}
      S.error='';persist();
    }});
    on('#med-reconnect','click',()=>{S.error='';loadedKey='';S.loading=true;refresh();load();});
    on('#med-diagnose','click',async()=>{
      const detail=document.getElementById('med-connection-detail');detail.textContent='正在检查同源计算服务…';
      try{const response=await readViaXHR('/api/health');const data=await response.json();recordConnection('/api/health','diagnostic','HTTP '+response.status+' '+JSON.stringify(data));detail.textContent=response.ok&&data.service==='medical-faulttree-recovery-v7-joint-edp'?'计算服务连接正常。请重新连接并加载；若仍失败，下载诊断可核对具体数据接口。':'当前地址未返回正确医疗服务：HTTP '+response.status;}
      catch(err){recordConnection('/api/health','diagnostic',err.message);detail.textContent='当前浏览器无法读取服务状态：'+err.message+'。请打开服务状态页核对；不要修改文件内容或关闭浏览器安全设置。';}
    });
    on('#med-download-diagnostic','click',()=>{
      const blob=new Blob([JSON.stringify({page:location.href,userAgent:navigator.userAgent,online:navigator.onLine,requests:connectionLog},null,2)],{type:'application/json'});
      const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download='medical-connection-diagnostic.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    });
    on('[data-med-field]','change',ev=>{const key=ev.target.dataset.medField;S[key]=['mode','strategy','idr_unit'].includes(key)?ev.target.value:Number(ev.target.value);S.error='';invalidate();refresh();});
    on('#med-scenario','change',ev=>{S.scenario=Number(ev.target.value);persist();refresh();});
    on('#med-ground-motion-mode','change',ev=>{S.ground_motion_mode=ev.target.value;S.groundMotionApplied=false;persist();refresh();});
    on('#med-confirm','change',ev=>{S.method_confirmed=ev.target.checked;invalidate();});
    on('#med-uniform-pga','input',ev=>{const value=Number(ev.target.value);if(Number.isFinite(value)&&value>=0){S.ground_pga=value;S.groundMotionApplied=false;persist();}});
    on('#med-apply-ground-motion','click',()=>{if(S.ground_motion_mode!=='uniform')return;const value=Number(document.getElementById('med-uniform-pga')?.value);if(!Number.isFinite(value)||value<=0){S.error='请输入大于 0 的统一 PGA（g）。';refresh();return;}S.ground_pga=value;S.groundMotionApplied=true;S.error='';persist();refresh();});
    on('#med-show-topology','click',()=>{if(!S.meta){S.error='请先上传并校验医疗工作簿。';refresh();return;}S.topologyShown=true;S.error='';persist();refresh();});
    on('#med-legacy','change',ev=>{S.accept_legacy_mapping=ev.target.checked;invalidate();});
    on('#med-run','click',async()=>{
      if(S.busy||S.loading||readOnly())return;
      try{S.error='';if(!S.idr_unit||!S.method_confirmed)throw new Error('请到“数据接入”确认医疗模型输入与恢复期计算口径。');
        if(S.meta?.requires_legacy_mapping&&!S.accept_legacy_mapping)throw new Error('示例参数医院名称不一致，请先在“数据接入”确认兼容性测试映射。');
        const payload=Object.fromEntries(['dataset','mode','teams','control_days','samples','seed','workers','strategy','idr_unit','method_confirmed','accept_legacy_mapping'].map(k=>[k,S[k]]));
        S.busy=true;persist();refresh();
        if(caseId){await window.CaseManager.saveDraft(draftSettings(),S.dataset);await window.CaseManager.flushDraft();}
        const submission=caseId?window.CaseManager.runPayload(payload):{payload,token:null};
        const job=await api('/api/jobs',submission.payload,submission.token?{'Idempotency-Key':submission.token}:{});
        S.results={};S.assessment=null;S.job=job.id;S.jobDataset=S.dataset;runRequest=structuredClone(payload);runMeta=S.meta;selectedRun=null;
        if(caseId)window.CaseManager.jobCreated(job.id);persist();refresh();poll();
      }catch(err){S.error=err.message;S.busy=false;refresh();}
    });
    const allowExampleSwitch = () => S.dataset==='example' || window.confirm('加载示例会将当前案例草稿切换为演示医院数据；原上传文件和历史计算记录仍保留。是否继续？');
    on('#med-example','click',()=>{if(S.busy||S.loading||!allowExampleSwitch())return;S.dataset='example';S.meta=null;S.error='';S.method_confirmed=false;S.accept_legacy_mapping=false;S.topologyShown=false;S.groundMotionApplied=false;loadedKey='';invalidate();refresh();});
    on('#med-upload-button','click',()=>document.getElementById('med-files').click());
    on('#med-files','change',async ev=>{
      const selectedFiles=[...ev.target.files];
      if(!selectedFiles.length)return;
      const names=selectedFiles.map(f=>f.name.trim());
      if(names.includes('1 医院基本信息.xlsx')||names.includes('3 其他.xlsx')){
        S.error='检测到旧版医疗输入格式（0 地震动水准、1 医院基本信息、2 震后建筑修复时间、3 其他）。当前故障树接口尚未适配该格式；其中0.1g–0.4g是四个独立情景，不能混合作为随机扩样记录。此次未上传，原数据保持不变。可先使用“恢复本地示例”测试当前模型。';refresh();return;
      }
      // Windows may append “(1)” or hide the .xlsx suffix after a user rename.
      // Identify each workbook by its role, then send the original names to the
      // server which normalizes them to the model's canonical names.
      const roleOf=name=>{const n=name.replace(/\.xlsx$/i,'').replace(/\s*\(\d+\)\s*$/,'').replace(/^\d+\s*[._、-]?\s*/,'');
        if(/医疗系统基础信息|医疗系统基本信息|医院基本信息/.test(n)) return '基础信息';
        if(/震后医院修复时间|震后建筑修复时间/.test(n)) return '修复时间';
        if(/构件地震易损性/.test(n)) return '易损性';
        if(/其他输入数据|^其他$/.test(n)) return '其他';
        return '';
      };
      const workbooks=names.filter(name=>/\.xlsx$/i.test(name));
      const roles=workbooks.map(roleOf);
      if(workbooks.length!==4||roles.some(r=>!r)||new Set(roles).size!==4||names.length!==4){S.error='请同时选择4个工作簿：医疗系统基础信息、震后医院修复时间、其他输入数据、构件地震易损性数据。仅支持这4个工作簿，请勿附加JSON或重复选择同一类文件。此次未上传，原数据保持不变。';refresh();return;}
      if(selectedFiles.some(f=>f.size>6*1024*1024)){S.error='单个输入文件不得超过6MB。此次未上传。';refresh();return;}
      try{S.loading=true;S.error='';refresh();const files=await Promise.all(selectedFiles.map(f=>new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve({name:f.name,content:String(reader.result).split(',')[1]});reader.onerror=reject;reader.readAsDataURL(f);})));const data=await api('/api/datasets',{files});S.dataset=data.id;S.meta=data;loadedKey=data.id;S.error='';S.method_confirmed=false;S.accept_legacy_mapping=false;S.topologyShown=false;S.groundMotionApplied=false;invalidate();}
      catch(err){S.error=err.message;}finally{S.loading=false;refresh();}
    });
    const dirty=()=>{const reports=document.querySelector('.assessment-reports .assessment-section-body');if(reports)reports.innerHTML='<div class="med-empty">规则已修改，重新评估后可下载新报告。历史报告仍保存在运行历史中。</div>';criteriaRevision++;S.assessment=null;persist();const b=document.getElementById('med-assess');if(b)b.textContent='应用新规则并重新评估';document.querySelectorAll('.assessment-mean-hit').forEach(cell=>cell.classList.remove('assessment-mean-hit'));const right=document.querySelector('.assessment-result-stack');if(right)right.innerHTML='<section class="med-card assessment-deterministic"><h2>确定性韧性评估</h2><div class="med-empty assessment-mean-empty">规则已修改，请重新评估均值等级。</div></section><section class="med-card assessment-stochastic"><h2>随机性韧性评估</h2><div class="med-empty assessment-random-empty">规则已修改，请重新评估各等级的场景数量和比例。</div></section>';};
    on('[data-med-criteria]','change',ev=>{S.criteria[ev.target.dataset.medCriteria]=Number(ev.target.value);dirty();});
    on('[data-med-axis]','change',ev=>{S.criteria[ev.target.dataset.medAxis][Number(ev.target.dataset.medAxisIndex)]=ev.target.value===''?NaN:Number(ev.target.value);dirty();});
    on('[data-med-cell]','change',ev=>{const [i,j]=ev.target.dataset.medCell.split(',').map(Number);S.criteria.matrix[i][j]=Number(ev.target.value);dirty();});
    on('#med-grade-count','change',ev=>{const n=Number(ev.target.value);S.criteria.count=n;S.criteria.targetGrade=Math.min(n,S.criteria.targetGrade);S.criteria.rl=Array.from({length:n-1},(_,i)=>(i+1)/n*2);S.criteria.rt=[...S.criteria.rl];S.criteria.matrix=Array.from({length:n},()=>Array(n).fill(1));S.error='等级数量已改变：新矩阵暂填1，请逐格设置并核对分界系数后应用。';dirty();refresh();});
    on('#med-reset-criteria','click',()=>{criteriaRevision++;S.criteria=structuredClone(DEFAULT);S.assessment=null;S.error='';persist();refresh();});
    on('#med-assess','click',async()=>{if(readOnly()||!S.job||!currentResult())return;try{const jobId=S.job;const criteria=structuredClone(S.criteria);const criteriaKey=JSON.stringify(criteria),revision=criteriaRevision;const value=await api('/api/jobs/'+jobId+'/assessment',criteria);if(S.job!==jobId||criteriaRevision!==revision||JSON.stringify(S.criteria)!==criteriaKey)return;S.assessment=value;S.error='';persist();refresh();}catch(err){S.error=err.message;refresh();}});
    on('#med-academic-report','click',()=>{if(!readOnly()&&S.job&&currentResult())window.MedicalAgent?.generateReport();});
    document.querySelector('.project-context strong').textContent='医疗系统 · '+datasetLabel();
    document.querySelector('.project-context span').textContent='真实坐标 · 医疗模型已连接';
    document.getElementById('runStatus').textContent=S.busy?'医疗模型计算中':currentResult()?'医疗模型计算完成':'医疗计算服务';
    document.querySelector('.context-meta').innerHTML='<span>本机计算 · 其他系统暂缓接入</span>';
    if(S.busy) document.querySelectorAll('[data-med-field],#med-confirm,#med-legacy,#med-files,#med-example,#med-upload-button').forEach(el=>el.disabled=true);
    if(readOnly())document.querySelectorAll('.med-shell input,.med-shell select,.med-shell button').forEach(el=>{if(!el.closest('.geo-map,.med-accessibility')&&!['med-reconnect','med-diagnose','med-download-diagnostic','med-show-topology','med-scenario','med-go-scenario','med-go-input','med-go-analysis'].includes(el.id))el.disabled=true;});
  };
})();
