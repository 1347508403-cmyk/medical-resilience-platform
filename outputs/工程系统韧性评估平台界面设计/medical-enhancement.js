/* Case-scoped medical stochastic decisions. No synthetic result data. */
(() => {
  'use strict';
  const API='/api/medical/enhancement', labels={retrofit:'灾前加固',emergency:'灾中应急',recovery:'灾后恢复'};
  const algorithmNames={gurobi:'Gurobi 商业求解器',ga:'GA 遗传算法',ts:'TS 禁忌搜索',sa:'SA 模拟退火',alns:'ALNS 自适应大邻域搜索'};
  const algorithmOptions={retrofit:['gurobi','ga','ts'],emergency:['gurobi','ga','alns'],recovery:['gurobi','ga','sa','ts']};
  const resourceNames=['床位','医生','护士','检查设备','手术设备','保障设备'];
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt=(v,d=2)=>v==null?'—':Number(v).toFixed(d), pct=v=>v==null?'—':`${(v*100).toFixed(1)}%`;
  const states={};let key='',context=null,error='',loading=false,selectedHospital='',history=[],saveQueue=Promise.resolve(),timer=null,generation=0,emergencyRevision=0,historyRequest=0;
  let stage=new URLSearchParams(location.search).get('enhancement_stage')||'retrofit';if(!labels[stage])stage='retrofit';
  const origin=()=>window.getMedicalEnhancementContext?.()||{};
  const disabled=()=>Boolean(context?.read_only||origin().read_only);
  const busy=()=>['queued','running'].includes(states[stage]?.job?.status)||Boolean(states[stage]?.uploading);
  const render=()=>{if(window.__ACTIVE_VIEW__==='enhancement')window.setView('enhancement',false);};
  const originKey=()=>{const o=origin();return `${o.case_id}:${o.baseline_run_id}`;};
  const captureContext=()=>({key,generation});
  const isCurrent=c=>c.key===key&&c.generation===generation&&originKey()===c.key;
  const invalidateEmergency=()=>{emergencyRevision++;const st=states.emergency;if(st){st.result=null;st.result_id=null;st.job=null;}};
  const od=window.MedicalEmergencyOD?.create({request:api,onChange:render,onInvalidate:invalidateEmergency});
  const independentOD=()=>Boolean(context?.emergency_od_supported&&od);
  function resultMatches(result,s){
    if(s!=='emergency'||!independentOD())return true;
    const selected=od.state.selected,routing=result?.routing;
    return result?.input_validity?.current!==false&&Boolean(selected&&routing&&routing.od_id===selected.id&&routing.od_version===selected.version&&(result.data_id||routing.data_id)===states.emergency.data_id);
  }
  function emergencyJobMatches(job){
    const selected=od?.state.selected,st=states.emergency;
    return Boolean(st?.data_id&&selected&&job.stage==='emergency'&&job.data_id===st.data_id&&job.od_id===selected.id&&job.od_version===selected.version&&(!job.case_id||job.case_id===context.case_id)&&(!job.baseline_run_id||job.baseline_run_id===context.baseline_run_id));
  }
  async function restoreEmergencyHistory(capture){
    if(!isCurrent(capture)||!independentOD()||!od.state.loaded||!od.state.selected)return;
    const st=states.emergency,revision=emergencyRevision,requestId=historyRequest,selectedHistoryId=st.selectedHistoryId,matching=history.filter(emergencyJobMatches);
    const active=matching.find(j=>['queued','running'].includes(j.status));
    st.job=active||null;if(active)return;
    const recent=matching.find(j=>j.status==='completed'&&!j.reduction_only)||matching.find(j=>j.status==='completed');
    if(recent){const value=await api(`/jobs/${recent.id}/result`);if(!isCurrent(capture)||revision!==emergencyRevision||requestId!==historyRequest||st.selectedHistoryId!==selectedHistoryId)return;if(resultMatches(value,'emergency')){st.result=value;st.result_id=recent.id;}}
  }
  async function loadEmergencyOnDemand(){
    const capture=captureContext();
    try{await od.load();if(!isCurrent(capture))return;await restoreEmergencyHistory(capture);if(!isCurrent(capture))return;render();poll();}
    catch(err){if(isCurrent(capture)){error='应急任务状态未能恢复：'+err.message;render();}}
  }
  const card=(title,body)=>`<section class="med-card"><h2>${title}</h2>${body}</section>`;
  const empty=text=>`<div class="enh-empty">${text}</div>`;
  async function api(path,body){
    const response=await fetch(API+path,{...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),signal:AbortSignal.timeout(body===undefined?20000:60000)});
    if(response.status===404)throw new Error('当前后端尚未加载韧性提升模块，请运行项目根目录“重启医疗平台.cmd”后刷新页面。');
    let value;try{value=await response.json();}catch(_){throw new Error('未读取到计算接口，请运行项目根目录“重启医疗平台.cmd”后刷新页面。');}
    if(!response.ok)throw new Error(value.error||'医疗提升服务请求失败');return value;
  }
  function defaults(){const c=context.baseline_config||{};return {reduced_count:Math.min(20,context.sample_count),reduction_seed:0,teams:c.teams||3,control_days:c.control_days||500,solve_seconds:3600,algorithm:context.solver_available?'gurobi':'ga',mip_gap:.005,ga_population:64,ga_generations:200,ga_seed:0,ga_crossover:.9,ga_mutation:.15,ga_stall:40,search_seed:0,search_iterations:1000,search_stall:200,ts_tenure:10,ts_candidates:80,sa_temperature:0,sa_cooling:.995,alns_remove_fraction:.35,alns_reaction:.2,alns_segment:20,alns_candidates:8,criteria:context.criteria||undefined};}
  function initialize(){for(const s of Object.keys(labels)){const d=context.drafts?.[s]||{};states[s]={config:{...defaults(),...(s==='retrofit'?{budget:null,retrofit_parameters:context.metadata.hospitals.map(h=>({hospital:String(h.id),structural_cost:null,edp_factor:1,nonstructural_cost:null,median_factor:1,component_factors:{}}))}:s==='emergency'?{hours:72,max_sites:3,demand_seed:context.seed,road_case_id:'',road_snap_m:500,demand_cv:.1,resources:[null,null,null,null,null,null]}:{}),...d.config,...(s==='retrofit'&&d.config?.retrofit_parameters?{retrofit_parameters:d.config.retrofit_parameters.map(r=>({hospital:r.hospital,structural_cost:r.structural_cost,edp_factor:r.edp_factor,nonstructural_cost:r.nonstructural_cost,median_factor:r.median_factor,component_factors:r.component_factors||{}}))}:{})},data_id:d.data_id,data_name:d.data_name,result:null,result_id:null,job:null};}}
  async function load(){
    const o=origin();if(!o.case_id||!o.baseline_run_id)return;
    const next=`${o.case_id}:${o.baseline_run_id}`;if(key===next&&(loading||context))return;
    key=next;generation++;const capture=captureContext();context=null;loading=true;error='';clearTimeout(timer);od?.setContext({...o,supported:false});
    try{const data=await api('/context?'+new URLSearchParams(o));if(!isCurrent(capture))return;if(data.algorithm_version!=='multi-search-v5')throw new Error('算法已扩展为 Gurobi / GA / TS / SA / ALNS，当前服务版本不匹配，请由维护者安全启用新版服务后刷新。');context=data;history=data.history||[];initialize();
      od?.setContext({case_id:o.case_id,baseline_run_id:o.baseline_run_id,case_name:data.case_name,supported:Boolean(data.emergency_od_supported)});
      if(independentOD()&&stage==='emergency'){await od.load();if(!isCurrent(capture))return;}
      for(const s of Object.keys(labels)){
        if(s==='emergency'&&independentOD()){await restoreEmergencyHistory(capture);if(!isCurrent(capture))return;continue;}
        const active=history.find(j=>j.stage===s&&['queued','running'].includes(j.status));if(active)states[s].job=active;
        const recent=history.find(j=>j.stage===s&&j.status==='completed'&&!j.reduction_only)||history.find(j=>j.stage===s&&j.status==='completed');
        if(recent&&!active){const result=await api(`/jobs/${recent.id}/result`);if(!isCurrent(capture))return;if(resultMatches(result,s)){states[s].result=result;states[s].result_id=recent.id;}}
      }
    }catch(err){if(isCurrent(capture))error=err.message;}finally{if(isCurrent(capture)){loading=false;render();poll();}}
  }
  function save(s){
    const st=states[s],o=origin(),payload={case_id:o.case_id,baseline_run_id:o.baseline_run_id,stage:s,config:structuredClone(st.config)},capture=captureContext();
    saveQueue=saveQueue.catch(()=>{}).then(()=>api('/draft',payload)).catch(err=>{if(isCurrent(capture)){error='参数保存失败：'+err.message;render();}throw err;});saveQueue.catch(()=>{});return saveQueue;
  }
  function input(name,label,extra=''){
    const value=states[stage].config[name];return `<label>${label}<input data-enh-field="${name}" type="number" value="${value==null?'':esc(value)}" ${extra} ${busy()||disabled()?'disabled':''}></label>`;
  }
  function generationActions(){
    const st=states[stage],emergency=stage==='emergency'&&independentOD();
    const ready=stage!=='emergency'||Boolean(st.data_id&&(!emergency||od.state.selected));
    const locked=busy()||disabled()||Boolean(emergency&&od.state.loading);
    return `<div class="enh-action-footer"><div class="enh-buttons"><button id="enh-reduce" ${!ready||locked?'disabled':''}>仅缩减场景</button><button id="enh-run" class="med-primary" ${!ready||locked?'disabled':''}>${st.uploading?'正在导入…':busy()?'正在计算…':'生成方案'}</button></div>${emergency?`<p class="enh-note">${ready?'生成前自动校验当前伤员、候选点与通行时间。':'请先导入伤员候选数据和通行时间。'}</p>`:''}</div>`;
  }
  function algorithmCard(){
    const c=states[stage].config,locked=busy()||disabled(),a=c.algorithm,heuristic=a!=='gurobi';
    let settings='';
    if(a==='gurobi')settings=input('mip_gap','目标最优性差距（0.005＝0.5%）','min="0" max="0.2" step="0.001"');
    else if(a==='ga')settings=`${input('ga_population','种群规模','min="8" max="500" step="1"')}${input('ga_generations','最大迭代代数','min="1" max="10000" step="1"')}${input('ga_crossover','交叉概率','min="0" max="1" step="0.05"')}${input('ga_mutation','变异概率','min="0" max="1" step="0.01"')}${input('ga_stall','连续无改进停止代数（0为关闭）','min="0" max="10000" step="1"')}`;
    else {
      settings=`${input('search_iterations','最大搜索次数','min="1" max="100000" step="1"')}${input('search_stall','连续无改进停止次数（0为关闭）','min="0" max="100000" step="1"')}`;
      if(a==='ts')settings+=`${input('ts_tenure','禁忌长度','min="1" max="1000" step="1"')}${input('ts_candidates','每次候选方案数','min="4" max="500" step="1"')}`;
      if(a==='sa'||a==='alns')settings+=`${input('sa_temperature','初始温度（0为自动）','min="0" max="10" step="any"')}${input('sa_cooling','降温系数','min="0.8" max="0.99999" step="0.001"')}`;
      if(a==='alns')settings+=`${input('alns_remove_fraction','每次移除比例','min="0.05" max="1" step="0.05"')}${input('alns_reaction','权重更新系数','min="0.01" max="1" step="0.05"')}${input('alns_segment','权重更新间隔（次数）','min="1" max="1000" step="1"')}${input('alns_candidates','补回候选点数量','min="2" max="50" step="1"')}`;
    }
    const summary={gurobi:'Gurobi 参数',ga:'遗传算法参数',ts:'禁忌搜索参数',sa:'模拟退火参数',alns:'自适应大邻域搜索参数'};
    return card('求解算法设置',`<div class="med-fields"><label>求解算法<select data-enh-field="algorithm" ${locked?'disabled':''}>${algorithmOptions[stage].map(v=>`<option value="${v}" ${a===v?'selected':''}>${algorithmNames[v]}</option>`).join('')}</select></label>${input('solve_seconds','搜索时间上限（秒）','min="5" max="86400" step="1"')}</div><p class="enh-note">5–86400 秒；达到终止条件可提前结束。${heuristic?'启发式算法输出近似解。':context.solver_available?'Gurobi 运行需有效许可。':'本机未检测到 Gurobi，请选择其他算法。'}</p><details id="enh-algorithm-advanced" ${states[stage].advancedOpen?'open':''}><summary>高级参数 · ${summary[a]||esc(a)}</summary><div class="med-fields">${heuristic?input(a==='ga'?'ga_seed':'search_seed','搜索随机种子','min="0" max="2147483647" step="1"'):''}${settings}</div><p class="enh-note">搜索时间不含样本计算、场景缩减及最终重评。算法对比请固定基准运行、K、种子、资源和时间上限。</p></details>${generationActions()}`);
  }
  function solverDetails(s){
    const status={heuristic:'近似解，不宣称全局最优',feasible_incumbent:'已获得可行解，未达到设定精度',optimal_with_tolerance:'已达到设定求解精度'};
    const reason={time_limit:'达到时间上限',process_timeout:'求解进程超时',optimality_tolerance:'满足最优性精度',generation_limit:'达到最大代数',iteration_limit:'达到最大搜索次数',stall_limit:'连续无改进',no_feasible_moves:'没有可继续调整的可行方案',solver_stopped:'求解器停止'};
    return `${esc(s.name)} · ${status[s.status]||esc(s.status)}${s.termination_reason?`<br>终止原因：${reason[s.termination_reason]||esc(s.termination_reason)}`:''}${s.elapsed_seconds!=null?`<br>优化搜索耗时：${fmt(s.elapsed_seconds,3)} 秒`:''}${s.total_calculation_seconds!=null?`；计算总耗时：${fmt(s.total_calculation_seconds,3)} 秒`:''}${s.algorithm==='gurobi'?`<br>最终最优性差距：${s.mip_gap==null?'未获得':pct(s.mip_gap)}`:s.seed!=null?`<br>${s.algorithm==='ga'?`已迭代 ${s.generations} 代`:`已搜索 ${s.iterations} 次`} · 评价 ${s.evaluated} 个方案 · 随机种子 ${s.seed}`:''}`;
  }
  function convergence(s){
    const trace=s?.convergence||[];if(!trace.length)return '';
    const xs=trace.map((t,i)=>t.iteration??t.generation??i),ys=trace.map(t=>Number(t.objective));
    const low=Math.min(...ys),high=Math.max(...ys),pad=Math.max((high-low)*.1,1e-5),span=high-low+2*pad,maxX=Math.max(1,...xs);
    const points=ys.map((y,i)=>`${65+xs[i]/maxX*530},${185-(y-low+pad)/span*150}`).join(' ');
    let body=`<details class="enh-method"><summary>查看收敛过程与搜索记录</summary><p>曲线为代表场景上的历史最佳目标，越大越好；原始样本重评结果见上方。</p><div class="enh-chart"><svg viewBox="0 0 640 230" aria-label="搜索收敛曲线" role="img"><path d="M65 25V185H595" fill="none" stroke="#9baec1"/><polyline points="${points}" fill="none" stroke="#1467d8" stroke-width="2.5"/><text x="5" y="38">${fmt(high+pad,5)}</text><text x="5" y="185">${fmt(low-pad,5)}</text><text x="65" y="207">0</text><text x="560" y="207">${xs.at(-1)}</text><text x="260" y="225">${s.algorithm==='ga'?'迭代代数':'搜索次数'}</text></svg></div>`;
    if(s.operators)body+=`<table><thead><tr><th>ALNS 操作</th><th>使用次数</th><th>最终权重</th></tr></thead><tbody>${[...(s.operators.destroy||[]),...(s.operators.repair||[])].map(o=>`<tr><td>${esc(o.name)}</td><td>${o.uses}</td><td>${fmt(o.weight,3)}</td></tr>`).join('')}</tbody></table>`;
    return body+'</details>';
  }
  function reductionCard(){
    const r=states[stage].result?.reduction;
    return card('蒙特卡洛场景缩减',`<div class="med-fields enh-three"><label>原始场景数 N<input readonly value="${context.sample_count}" aria-label="原始场景数 N"></label>${input('reduced_count','代表场景数 K',`min="1" max="${context.sample_count}" step="1"`)}${input('reduction_seed','缩减随机种子','min="0" step="1"')}</div><p class="enh-note">各阶段独立设置 K；先缩减求解，再用全部原始场景重评。</p><details class="enh-reduction-details"><summary>${r?`${r.original_count} → ${r.reduced_count} 个场景 · 查看权重`:'缩减方法与权重说明'}</summary><p class="enh-note">归一化 L1 K-medoids；场景权重＝簇内样本数 ÷ N。</p>${r?`<div class="enh-reduction-visual" aria-label="代表场景权重">${r.weights.map((w,i)=>`<span style="height:${Math.max(3,w/Math.max(...r.weights)*100)}%" title="场景${i+1}，权重${pct(w)}"></span>`).join('')}</div><p class="enh-note">权重合计 ${r.weights.reduce((a,b)=>a+b,0).toFixed(6)}；平均归一化距离 ${fmt(r.mean_distance,5)}</p><div class="enh-table-scroll"><table><thead><tr><th>场景</th><th>原始样本</th><th>簇样本数</th><th>权重</th></tr></thead><tbody>${r.weights.map((w,i)=>`<tr><td>${i+1}</td><td>${r.representative_indices[i]+1}</td><td>${r.cluster_sizes[i]}</td><td>${pct(w)}</td></tr>`).join('')}</tbody></table></div>`:''}</details>`);
  }
  function retrofitEditor(){
    const rows=states.retrofit.config.retrofit_parameters||[],locked=busy()||disabled();
    const field=(r,i,k,label,extra='')=>`<input aria-label="${esc(r.hospital+' '+label)}" data-retrofit-row="${i}" data-retrofit-field="${k}" type="number" value="${r[k]??''}" ${extra} ${locked?'disabled':''}>`;
    return `<p class="enh-note">每家医院填写两项费用及对应系数，是否进行结构或非结构加固由优化器决定。结构加固将全部楼层的 PFA、PFV、PFD、IDR 乘以 α（0＜α≤1）；非结构加固将构件易损性中位值乘以 γ（γ≥1），离散性不变。</p><div class="enh-table-scroll"><table class="enh-retrofit-table"><thead><tr><th>医院编号</th><th>结构加固费用（万元）</th><th>EDP折减系数 α</th><th>非结构加固费用（万元）</th><th>中位值放大系数 γ</th></tr></thead><tbody>${rows.map((r,i)=>`<tr><td>${esc(r.hospital)}</td><td>${field(r,i,'structural_cost','结构费用','min="0" step="any"')}</td><td>${field(r,i,'edp_factor','EDP折减系数','min="0.000001" max="1" step="any"')}</td><td>${field(r,i,'nonstructural_cost','非结构费用','min="0" step="any"')}</td><td>${field(r,i,'median_factor','中位值放大系数','min="1" step="any"')}</td></tr>`).join('')}</tbody></table></div>
    <details><summary>按构件设置系数（可选）</summary><p class="enh-note">空白沿用该医院默认 γ；填 1 表示该构件不放大中位值。仅已接入原故障树的构件影响科室可用性；不改变外部基础设施。</p>${rows.map((r,i)=>`<details><summary>${esc(r.hospital)}</summary><div class="enh-resource-grid">${(context.retrofit_components||[]).map(c=>`<label>${esc(c.id+' '+c.name+' / '+c.demand_type)}<input type="number" min="1" step="any" placeholder="沿用默认" aria-label="${esc(r.hospital+' '+c.name+' 系数')}" data-retrofit-component="${esc(c.id)}" data-retrofit-row="${i}" value="${r.component_factors?.[c.id]??''}" ${locked||!c.has_parameters?'disabled':''}></label>`).join('')}</div></details>`).join('')}</details>`;
  }
  function controls(){
    const st=states[stage],hasData=stage!=='emergency'||st.data_id;
    const objectives={retrofit:'最小化期望初始功能损失',emergency:'最大化期望伤员导向可达性',recovery:'最大化期望恢复期韧性'};
    let fields=stage==='retrofit'?input('budget','新增加固预算（万元）','min="0" step="0.1"'):stage==='emergency'?`${input('hours','应急分析时长（小时）','min="1" max="168"')}${input('max_sites','临时医疗点数量上限','min="1" max="30"')}${input('demand_seed','伤员需求随机种子','min="0" max="2147483647" step="1"')}${input('road_snap_m','最大路网接入距离（米）','min="1" max="5000"')}<label>临时点通行时间来源<select data-enh-field="road_case_id" ${busy()||disabled()?'disabled':''}><option value="">请选择同地区道路案例</option>${(context.road_sources||[]).map(r=>`<option value="${esc(r.id)}" ${st.config.road_case_id===r.id?'selected':''}>${esc(r.name)} · ${esc(r.region)}</option>`).join('')}</select></label>`:`${input('teams','修复工程队数','min="1" max="50"')}${input('control_days','恢复控制期（天）','min="2" max="1000"')}`;
    const resources=stage==='emergency'?`<div class="enh-resource-grid">${resourceNames.map((r,i)=>`<label>${r}总量上限<input type="number" min="0" step="1" data-enh-resource="${i}" value="${st.config.resources[i]??''}" ${busy()||disabled()?'disabled':''}></label>`).join('')}</div>`:'';
    const upload=stage!=='recovery'?`<div class="enh-input-status">${st.data_id?'已导入：'+esc(st.data_name):stage==='retrofit'?'直接填写费用与系数；也可导入参数表。能力和工期由平台计算。':'导入各需求点轻、中、重伤比例的均值/标准差，以及候选需求点的真实可用面积。人口与坐标由当前案例读取，转运时间由所选道路路网计算。'}<div class="enh-buttons"><a class="med-link" href="templates/medical-enhancement-${stage}.xlsx?v=proportions-road-20261120" download>下载 Excel 模板</a><button id="enh-upload" ${busy()||disabled()?'disabled':''}>导入决策数据</button><input id="enh-file" type="file" accept=".xlsx" hidden></div></div>`:'<p class="enh-note">医院能力和结构工期直接读取当前基准运行的逐样本结果。优化医院共同修复次序，保留0+恢复口径。</p>';
    return card(`${labels[stage]}目标与资源`,`<div class="enh-detail">随机优化（SO）：${objectives[stage]}</div><div class="med-fields">${fields}</div>${resources}${stage==='retrofit'?`<details class="enh-retrofit-editor"><summary>医院加固费用与效果参数（${context.metadata.hospitals.length} 家）</summary>${retrofitEditor()}</details>`:''}${upload}${stage==='retrofit'?'<p class="enh-note">是否选择结构和非结构加固由平台求解；可以分别选择或同时选择。两项均选择时费用相加；费用与效果系数均需工程依据。</p>':stage==='emergency'?'<p class="enh-note">新版表格：比例填小数（1%=0.01），生成与医院能力等量的 N 组需求，按样本序号配对，暂不施加供需相关性。拒绝负比例或三类合计超过1的抽样，人数取整且不超过人口。所填均值/标准差为截断前参数。临时点仅在需求点中选择并排除现有医院。路网采用静态自由流最短时间、最近节点接入，不计节点外接入时间；既有医院时间矩阵保持原值。更换路网或接入距离后须重新导入。历史人数表仍按原方法处理（默认变异系数0.1）。</p>':''}`);
  }
  function emergencyWorkflow(){
    const st=states.emergency,locked=busy()||disabled()||od.state.loading;
    const query=new URLSearchParams({case_id:context.case_id,baseline_run_id:context.baseline_run_id});
    const inputCard=`<section class="med-card enh-input-card" id="enh-step-inputs"><h2>伤员、候选点与通行时间</h2><p class="enh-note">上传一份合并 Excel，或一次选择原有伤员表和 OD 表。</p><div class="enh-buttons enh-upload-actions"><a class="med-link" href="${API}/emergency-template?${esc(query)}" download>下载合并模板</a><button id="enh-upload-bundle" ${locked?'disabled':''}>上传输入文件</button><input id="enh-bundle-file" type="file" accept=".xlsx" multiple hidden></div><div class="enh-input-summary">伤员与候选点：${st.uploading?'正在导入…':st.data_id?esc(st.data_name):'待上传'}</div>${od.markup({dataId:st.data_id,locked,compact:true})}</section>`;
    const resources=`<section class="med-card" id="enh-step-resources"><h2>灾中应急目标与资源</h2><p class="enh-objective">最大化期望伤员导向可达性</p><div class="med-fields">${input('hours','应急时长（小时）','min="1" max="168"')}${input('max_sites','临时医疗点数量上限','min="1" max="30"')}</div><div class="enh-resource-grid">${resourceNames.map((r,i)=>`<label>${r}总量上限<input type="number" min="0" step="1" data-enh-resource="${i}" value="${st.config.resources[i]??''}" ${locked?'disabled':''}></label>`).join('')}</div><details><summary>需求抽样与服务阈值</summary><div class="med-fields">${input('demand_seed','伤员需求随机种子','min="0" max="2147483647" step="1"')}</div><p class="enh-note">轻、中、重伤服务阈值分别为 30、15、10 分钟。比例使用小数（1%=0.01）；人口读取当前案例。仅符合条件的需求点参与临时选址，排除既有医院。</p></details></section>`;
    return {body:reductionCard()+inputCard+resources+algorithmCard()};
  }
  const emergencyBoundaries=new Map();
  function emergencyHeatSpec(spec,result){
    const st=states.emergency;
    const preview=[st.demand_preview,context.emergency_demand_preview].find(p=>p?.data_id===st.data_id);
    spec.title='伤员需求分布与道路参考图';
    spec.edges=[];spec.showEdgesControl=false;spec.facilitiesLabel='医疗点';
    spec.referenceRoads=od?.state.selected?.road_geometry||null;
    spec.legend=[{color:'#1267d9',label:'既有医院'},{color:'#7661c6',label:'选中临时医疗点'},{color:'#8e9caa',label:'道路参考线'}];
    spec.facilities.push(...(result?.plan||[]).map(p=>({id:'temporary:'+p.id,lon:p.lon,lat:p.lat,label:'临时点 '+p.id,color:'#7661c6',radius:10,popup:'临时医疗点 '+p.id+'\n'+resourceNames.map((n,i)=>n+'：'+p.resources[i]).join('\n')})));
    if(!preview?.points?.length){
      spec.note='上传伤员与候选点数据后，显示各需求点的伤员样本均值热力图。道路底图仅作空间参考。';
      return spec;
    }
    const colors=['#fff4b8','#f8c96a','#f18a44','#c9343f'];
    const points=preview.points.filter(p=>Number.isFinite(p.lon)&&Number.isFinite(p.lat)&&Number.isFinite(p.total));
    const max=Math.max(1,...points.map(p=>p.total)),candidate=new Map((preview.candidates||[]).map(p=>[String(p.id),p]));
    const tone=value=>colors[Math.min(colors.length-1,Math.floor(value/max*(colors.length-1)))];
    spec.nodes=points.map(p=>({id:'demand:'+p.id,lon:p.lon,lat:p.lat,label:String(p.id),radius:5,color:tone(p.total),
      popup:`需求点 ${p.id}\n伤员均值：${fmt(p.total,1)} 人\n轻伤 ${fmt(p.light,1)} · 中伤 ${fmt(p.moderate,1)} · 重伤 ${fmt(p.severe,1)}\n人口：${p.population} 人${candidate.has(String(p.id))?'\n候选场地：'+candidate.get(String(p.id)).area+' 平方米':''}`}));
    const boundaryKey=`${context.case_id}:${context.region||''}`;
    if(!emergencyBoundaries.has(boundaryKey)){
      const value={status:'loading',boundary:null};emergencyBoundaries.set(boundaryKey,value);
      const capture=captureContext();
      Promise.resolve(window.AdminBoundary?.resolve(context.region,points)).then(r=>{
        value.status=r?.available?'ready':'failed';value.boundary=r?.available?r.boundary:null;
        value.reason=r?.reason||'未取得行政区边界';if(isCurrent(capture)&&stage==='emergency')render();
      }).catch(e=>{value.status='failed';value.reason=e.message;if(isCurrent(capture)&&stage==='emergency')render();});
      while(emergencyBoundaries.size>32)emergencyBoundaries.delete(emergencyBoundaries.keys().next().value);
    }
    const boundary=emergencyBoundaries.get(boundaryKey);
    spec.heat={points:points.map(p=>({lon:p.lon,lat:p.lat,value:p.total})),min:0,max,colors,opacity:.52,
      label:'伤员需求 · 原始样本均值（人）',minLabel:'0 人',maxLabel:fmt(max,1)+' 人',
      boundary:boundary.boundary,requireBoundary:true,boundaryStatus:boundary.status==='loading'?'正在加载行政区边界…':boundary.reason,
      note:'浅黄至深红表示伤员需求由少到多；连续色面仅表示空间趋势，各点人数以弹窗为准。'};
    const seedChanged=Number(st.config.demand_seed)!==Number(preview.seed);
    spec.note=`${preview.sample_count} 个原始伤员场景的逐点均值，需求种子 ${preview.seed}。${seedChanged?'需求种子已调整，此图暂保留已加载样本均值。':''}道路为参考几何，不代表本次 OD 的计算路径。`;
    return spec;
  }
  function map(){
    if(!window.PlatformMap||!window.GeoMapData)return empty('地理底图组件尚未加载，请刷新页面。');
    const result=states[stage].result;
    const spec=window.GeoMapData.medical({metadata:context.metadata,scope:`${context.case_id}:${context.baseline_run_id}:enhancement:${stage}`,scenario:0});
    spec.title=labels[stage]+'空间分布';
    const decisions=new Map((result?.plan||[]).map(p=>[String(p.hospital),p]));
    const colors={'结构加固':'#e18a15','非结构加固':'#8b5bc1','综合加固':'#d84646','不加固':'#1267d9'};
    spec.facilities=spec.facilities.map(p=>{
      const d=decisions.get(p.id.slice('hospital:'.length));
      if(!d)return p;
      if(stage==='retrofit')return {...p,color:colors[d.measure]||p.color,radius:d.measure==='不加固'?8:10,popup:p.popup+'\n措施：'+d.measure+'\n新增费用：'+d.cost+' 万元'};
      if(stage==='recovery')return {...p,label:p.label+' · '+d.priority,popup:p.popup+'\n修复优先级：'+d.priority};
      return p;
    });
    if(stage==='retrofit')spec.legend.push(...Object.entries(colors).filter(([k])=>k!=='不加固').map(([label,color])=>({label,color})));
    if(stage==='emergency')emergencyHeatSpec(spec,result);
    if(stage==='recovery')spec.note+=' 医院标签中的数字为共同修复优先级，具体时间见下方排程。';
    return window.PlatformMap.markup(spec);
  }
  function curve(result){
    if(!result?.optimized?.curve)return empty('生成恢复方案后显示基准与优化的功能恢复曲线');
    const b=result.baseline,o=result.optimized,max=Math.max(...o.days)||1;
    const path=r=>r.days.map((t,i)=>`${i?'L':'M'}${55+t/max*630},${245-r.curve[i]*210}`).join(' ');
    return `<div class="enh-legend"><span>基准方案</span><span>优化方案</span></div><div class="enh-chart"><svg viewBox="0 0 720 295" aria-label="全部原始场景平均功能恢复曲线" role="img">${[0,.25,.5,.75,1].map(v=>`<path d="M55 ${245-v*210}H685" stroke="#e1e8f1"/><text x="15" y="${250-v*210}">${v.toFixed(2)}</text>`).join('')}<path d="M55 25V245H685" fill="none" stroke="#9baec1"/><path d="${path(b)}" fill="none" stroke="#98a6b6" stroke-width="2.7"/><path d="${path(o)}" fill="none" stroke="#1467d8" stroke-width="2.7"/>${[0,.25,.5,.75,1].map(v=>`<text x="${50+v*630}" y="267">${Math.round(v*max)}</text>`).join('')}<text x="310" y="290">恢复时间（天）</text></svg></div><p class="enh-note">全部 N 个样本的时刻均值；面积指标按事件精确积分，图线采用显示网格。即时0和0+功能分别保留。</p>`;
  }
  function outcome(){
    const r=states[stage].result,has=r?.optimized;
    const validation=r?.full_sample_validation;
    const validationMessage=validation?`<p class="enh-note">原样本目标变化（正值为改善）：${Number(validation.objective_change).toPrecision(5)}</p>${validation.status==='decreased'?'<div class="enh-status enh-stale">原始样本重评未优于基准。建议增大 K 并重新计算比较；本次方案不能认定为有效提升。</div>':''}`:'';
    const specs=stage==='emergency'?[['accessibility','伤员导向可达性',pct],['accessibility_gap','可达性加权需求缺口',v=>fmt(v,1)],['demand','伤员需求（样本均值）',v=>fmt(v,1)]]:[['loss','初始功能损失',pct],['recovery_days','功能恢复时间（天）',v=>fmt(v,1)],['resilience_area','恢复期韧性',v=>fmt(v,4)],['meets_target','目标达标概率',pct]];
    return card(stage==='emergency'?'应急医疗方案效果':'基准与优化方案对比',`${stage==='recovery'?'<h3>全部原始样本平均恢复曲线</h3>'+curve(r)+'<p class="enh-note">指标采用全部原始场景统计；恢复时间为各场景恢复时间的均值，不是平均曲线达到100%的时刻。</p>':''}<div class="enh-kpis">${specs.map(([k,name,f])=>`<div class="enh-kpi"><span>${name}</span><strong>${has?f(r.optimized[k]):'—'}</strong><small>${has?'基准 '+f(r.baseline[k]):'待计算'}</small></div>`).join('')}</div>${stage==='retrofit'?'<p class="enh-note"><strong>恢复时间计算说明：</strong>加固前后分别按“平均可恢复系统功能贡献 ÷ 平均修复工期”重新计算重要度，形成各自的一套共同恢复优先次序，并非固定沿用加固前排序；重新排序后也可能相同。每套次序用于全部原始蒙特卡洛场景，按各场景工期及修复队数量生成排程，再对各场景功能恢复时间取均值。恢复指标为加固方案的重评结果，本模块不另行优化恢复排程。</p>':''}${validationMessage}${stage==='emergency'&&has&&r.routing?`<details class="enh-method"><summary>通行时间来源与计算版本</summary><div class="enh-detail">案例：${esc(r.routing.case_id||context.case_id)}<br>既有医院：原工作簿时间保持默认值<br>医院来源版本：${esc(JSON.stringify(r.routing.hospital_source?.files||{}))}<br>临时点 OD：${esc(r.routing.temporary_source?.source_label||r.routing.temporary_source?.kind||'独立 OD')}<br>OD 版本：<code>${esc(r.routing.od_version)}</code><br>校验：<code>${esc(r.routing.validation_id)}</code><br>基准工况；未计实际震损及拥堵。</div></details>`:''}${has?`<p class="enh-note">基准：${esc(r.baseline_label)}；指标采用${esc(r.evaluation_basis)}。</p>${stage!=='emergency'?`<p class="enh-note">全部结构修复完成时间：${fmt(r.baseline.all_repairs_days,1)} → ${fmt(r.optimized.all_repairs_days,1)} 天</p>`:''}<div class="enh-detail">优化目标：${esc(r.objective)}<br>求解器：${solverDetails(r.solver)}</div>${convergence(r.solver)}<details class="enh-method"><summary>模型口径与适用范围</summary>${r.notes.map(n=>`<p>${esc(n)}</p>`).join('')}</details>`:empty(stage==='emergency'?'按源码计算临时医疗点选址、资源配置与期望可达性。':'结果由随机优化和原始样本重评生成。')}`);
  }
  function plan(){
    const r=states[stage].result,p=r?.plan||[];
    if(!r?.optimized)return card('方案清单',empty('完成场景缩减与优化后显示可导出的决策方案'));
    let headers,rows;
    if(stage==='retrofit'){headers=['医院','措施','新增费用（万元）','EDP α','构件 γ'];rows=p.map(x=>{const g=x.median_factors||[1],lo=Math.min(...g),hi=Math.max(...g);return [x.hospital,x.measure,fmt(x.cost),fmt(x.edp_factor??1,3),lo===hi?fmt(lo,3):`${fmt(lo,3)}–${fmt(hi,3)}`];});}
    else if(stage==='emergency'){headers=['医疗点',...resourceNames];rows=p.map(x=>[x.id,...x.resources]);}
    else {headers=['优先级','医院'];rows=p.map(x=>[x.priority,x.hospital]);}
    let body=`<div class="enh-table-scroll"><table><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map((row,i)=>`<tr class="enh-select-row" data-plan-hospital="${esc(p[i].hospital||'')}">${row.map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
    if(!p.length)body+=empty('当前资源条件下未选择新增临时医疗点。');
    if(stage==='retrofit')body+=`<p class="enh-note">新增投资合计：${fmt(r.cost)} 万元</p>`;
    if(stage==='recovery'){
      const schedule=r.optimized.schedule,max=Math.max(1,...schedule.map(x=>x.end)),teams=[...new Set(schedule.map(x=>x.team))].sort((a,b)=>a-b);
      body+=`<h3 style="font-size:14px;color:#315c88">代表场景修复排程</h3><p class="enh-note">原始样本 ${r.representative_index+1}，来自最大权重簇。零工期医院不占队伍。</p><div class="enh-chart"><svg viewBox="0 0 620 ${50+teams.length*42}">${teams.map((team,k)=>`<text x="5" y="${35+k*42}">队伍${team}</text>${schedule.filter(s=>s.team===team).map(s=>`<g><rect x="${70+s.start/max*520}" y="${17+k*42}" width="${Math.max(2,(s.end-s.start)/max*520)}" height="25" rx="3" fill="#277ddd"/><text x="${70+(s.start+s.end)/2/max*520}" y="${30+k*42}" text-anchor="middle" dominant-baseline="middle" style="fill:#fff;font-size:${Math.min(12,Math.max(6,((s.end-s.start)/max*520-4)/Math.max(1,String(s.hospital).length)*1.5))}px;font-weight:600;pointer-events:none">${esc(s.hospital)}</text><title>${esc(s.hospital)}：${fmt(s.start,1)}–${fmt(s.end,1)}天</title></g>`).join('')}`).join('')}<text x="70" y="${44+teams.length*42}">0</text><text x="530" y="${44+teams.length*42}">${fmt(max,1)}天</text></svg></div>`;
    }
    return card(stage==='emergency'?'临时医疗点与资源配置':stage==='retrofit'?'医院加固方案':'医院修复次序与排程',body);
  }
  function stale(){const r=states[stage].result,c=states[stage].config;if(!r)return false;return Object.keys(c).some(k=>c[k]!==undefined&&JSON.stringify(c[k])!==JSON.stringify(r.config[k]))||Boolean(r.data_id&&r.data_id!==states[stage].data_id);}
  function downloads(){const st=states[stage];return st.result_id?`<div class="enh-buttons"><a class="med-link" href="${API}/jobs/${st.result_id}/download/reduction.csv">场景权重 CSV</a>${st.result?.optimized?`<a class="med-link" href="${API}/jobs/${st.result_id}/download/plan.csv">决策清单 CSV</a><a class="med-link" href="${API}/jobs/${st.result_id}/download/report.html">方案报告</a>`:''}${stage==='retrofit'?`<a class="med-link" href="${API}/jobs/${st.result_id}/download/generated-responses.json">自动计算的加固响应</a>`:''}<a class="med-link" href="${API}/jobs/${st.result_id}/download/result.json">完整结果 JSON</a></div>`:'';}
  function screen(){
    const o=origin();
    if(!o.case_id||!o.baseline_run_id)return `<div class="med-shell enh-shell">${card('医疗系统韧性提升',empty('请先在当前医疗案例中完成蒙特卡洛功能分析，或从运行历史选择有效结果。')+'<div class="enh-buttons"><button id="enh-to-analysis" class="med-primary">前往功能分析</button></div>')}</div>`;
    if(key!==`${o.case_id}:${o.baseline_run_id}`||!context)return `<div class="med-shell enh-shell">${card('医疗系统韧性提升',error?`<p class="enh-status enh-error">${esc(error)}</p><button id="enh-retry">重新加载</button>`:empty('正在读取基准样本、各阶段参数与历史方案…'))}</div>`;
    const st=states[stage],jobs=history.filter(j=>j.stage===stage&&j.status==='completed'),workflow=stage==='emergency'&&independentOD()?emergencyWorkflow():null;
    return `<div class="med-shell enh-shell"><div class="enh-stagebar"><div class="enh-tabs" role="tablist" aria-label="韧性提升阶段">${Object.entries(labels).map(([s,l])=>`<button role="tab" aria-selected="${s===stage}" class="${s===stage?'active':''}" data-enh-stage="${s}">${l}</button>`).join('')}</div></div><div class="enh-context" id="enh-step-case"><span>基准案例：<b>${esc(context.case_name)}</b> · 原始样本 ${context.sample_count} 组</span><span>运行 ${esc(context.baseline_run_id.slice(0,10))} · 每个阶段独立设置 K</span></div>${error?`<div role="alert" class="enh-status enh-error">${esc(error)}</div>`:''}${st.job?`<div role="status" class="enh-status ${st.job.status==='failed'?'enh-error':''}">${esc(st.job.message)}</div>`:''}${stale()?'<div class="enh-status enh-stale">参数或输入已修改。下方仍显示上一次结果，重新计算后更新。</div>':''}${disabled()?'<div class="enh-status enh-stale">当前案例只读，可查看和导出已有方案。</div>':''}<div class="enh-history"><label for="enh-history">历史方案</label><select id="enh-history" ${busy()?'disabled':''}><option value="">选择本阶段历史计算</option>${jobs.map(j=>`<option value="${j.id}" ${j.id===st.result_id?'selected':''}>${esc(new Date(j.created_at).toLocaleString('zh-CN'))} · K=${j.reduced_count} · ${esc(algorithmNames[j.algorithm]||'历史算法')} · ${j.reduction_only?'仅缩减':'优化方案'}</option>`).join('')}</select>${downloads()}</div><div class="enh-columns"><div>${workflow?workflow.body:reductionCard()+(stage==='emergency'?(od?.markup()||''):'')+controls()+algorithmCard()}</div><div id="enh-step-results">${card(stage==='recovery'?'医院修复空间分布与功能恢复对比':stage==='retrofit'?'医院加固空间分布':'伤员分布与道路参考图',stage==='recovery'?(window.RecoveryPlayback?.markup(st.result_id)||map()):map())}${outcome()}${plan()}</div></div></div>`;
  }
  async function uploadFiles(files){
    if(!files.length||busy()||disabled())return;
    const s=stage,st=states[s],capture=captureContext(),scope={...origin()},independent=s==='emergency'&&independentOD();
    if(independent&&od.state.loading)return;
    const confirmed=independent&&document.getElementById('enh-od-confirm')?.checked;
    if(independent&&!confirmed){error='请先确认输入文件属于当前案例。';render();return;}
    if(files.length>(independent?2:1)||files.some(f=>!/\.xlsx$/i.test(f.name)||f.size>12*1024*1024)){error='请选择一份合并 Excel，或两份分别包含伤员和 OD 的 Excel；每份不超过 12MB。';render();return;}
    error='';st.uploading=true;render();
    const read=file=>new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=()=>reject(new Error('文件读取失败'));reader.readAsDataURL(file);});
    try{
      const entries=[];
      for(const file of files){
        const content=await read(file);if(!isCurrent(capture))return;
        const kind=independent?await api('/emergency-workbook-inspect',{...scope,name:file.name,content}):{has_decision:true,has_od:false};
        if(!isCurrent(capture))return;
        if(!kind.has_decision&&!kind.has_od)throw new Error('未识别伤员候选表或需求点间时间表：'+file.name);
        entries.push({file,content,...kind});
      }
      if(entries.filter(e=>e.has_decision).length>1||entries.filter(e=>e.has_od).length>1)throw new Error('同一次上传只能包含一份伤员候选表和一份 OD，避免重复覆盖。');
      const decision=entries.find(e=>e.has_decision),route=entries.find(e=>e.has_od);
      if(decision){
        if(independent)od.invalidateInput();
        const imported=await api('/inputs',{...scope,stage:s,name:decision.file.name,content:decision.content,config:structuredClone(st.config),...(independent?{use_independent_od:true,expected_data_id:st.data_id||null}:{})});
        if(!isCurrent(capture))return;
        st.data_id=imported.id;st.data_name=imported.name;
        if(s==='emergency')st.demand_preview=imported.demand_preview;
        if(s==='retrofit'){st.config.retrofit_parameters=imported.parameters;await save(s);}
      }
      if(!isCurrent(capture))return;
      if(route){await od.upload(route.file,scope.case_id);if(!isCurrent(capture))return;if(od.state.error)throw new Error(od.state.error);}
      if(independent&&st.data_id&&od.state.selected){await od.validate(st.data_id);if(!isCurrent(capture))return;if(od.state.error)throw new Error(od.state.error);}
    }catch(err){if(isCurrent(capture))error=err.message;}
    finally{if(isCurrent(capture)){st.uploading=false;render();}}
  }
  async function submit(reductionOnly){
    const s=stage,st=states[s];if(busy()||disabled())return;error='';
    const k=Number(st.config.reduced_count);if(!Number.isInteger(k)||k<1||k>context.sample_count){error=`缩减后场景数 K 须为1–${context.sample_count}的整数`;render();return;}
    let routeFields={};if(s==='emergency'&&independentOD()){
      const checkCapture=captureContext();
      try{routeFields=od.jobFields(st.data_id);}catch(_){
        await od.validate(st.data_id);if(!isCurrent(checkCapture))return;
        try{routeFields=od.jobFields(st.data_id);}catch(err){error=od.state.error||err.message;render();return;}
      }
    }
    const capture=captureContext(),revision=emergencyRevision,payload={...origin(),stage:s,config:structuredClone(st.config),data_id:st.data_id,...routeFields,reduction_only:reductionOnly,submission_token:crypto.randomUUID()};delete payload.read_only;
    st.job={status:'queued',message:'正在提交计算…'};render();
    try{await save(s);if(!isCurrent(capture)||(s==='emergency'&&revision!==emergencyRevision))return;const job=await api('/jobs',payload);if(!isCurrent(capture)||(s==='emergency'&&revision!==emergencyRevision))return;st.job=job;history=[job,...history.filter(x=>x.id!==job.id)];poll();}
    catch(err){if(!isCurrent(capture)||(s==='emergency'&&revision!==emergencyRevision))return;st.job={status:'failed',message:err.message};error=err.message;}finally{if(isCurrent(capture))render();}
  }
  async function poll(){
    clearTimeout(timer);const capture=captureContext(),revision=emergencyRevision,requestId=historyRequest;
    for(const s of Object.keys(labels)){
      const st=states[s];if(!st?.job?.id||!['queued','running'].includes(st.job.status))continue;
      try{const job=await api(`/jobs/${st.job.id}`);if(!isCurrent(capture))return;if(s==='emergency'&&revision!==emergencyRevision)continue;st.job=job;history=history.map(j=>j.id===job.id?job:j);
        if(job.status==='completed'){const result=await api(`/jobs/${job.id}/result`);if(!isCurrent(capture))return;if(requestId!==historyRequest||(s==='emergency'&&revision!==emergencyRevision))continue;if(!resultMatches(result,s)){st.result=null;error='该应急结果的数据版本已失效，请对当前输入重新校验并计算。';continue;}st.result=result;st.result_id=job.id;}
      }catch(err){if(isCurrent(capture)&&(s!=='emergency'||revision===emergencyRevision))error='任务状态暂时未能读取：'+err.message;}
    }
    if(!isCurrent(capture))return;render();
    if(Object.values(states).some(st=>['queued','running'].includes(st.job?.status)))timer=setTimeout(poll,1500);
  }
  function bind(){
    window.PlatformMap?.bindAll();
    window.RecoveryPlayback?.bind();
    document.getElementById('enh-to-analysis')?.addEventListener('click',()=>window.setView('analysis'));
    document.getElementById('enh-retry')?.addEventListener('click',()=>{error='';context=null;load();});
    const o=origin(),next=`${o.case_id}:${o.baseline_run_id}`;if(o.case_id&&o.baseline_run_id&&(key!==next||(!context&&!loading&&!error))){load();return;}
    if(!context)return;
    if(stage==='emergency'&&independentOD()){if(!od.state.loaded&&!od.state.loading){loadEmergencyOnDemand();return;}od.bind({dataId:states.emergency.data_id,locked:busy()||disabled()});}
    const advanced=document.getElementById('enh-algorithm-advanced');if(advanced)advanced.ontoggle=()=>{states[stage].advancedOpen=advanced.open;};
    document.querySelectorAll('[data-enh-stage]').forEach(el=>el.onclick=()=>{historyRequest++;stage=el.dataset.enhStage;selectedHospital='';error='';const url=new URL(location.href);url.searchParams.set('enhancement_stage',stage);historyReplace(url);render();});
    document.querySelectorAll('[data-enh-field]').forEach(el=>el.onchange=()=>{states[stage].config[el.dataset.enhField]=['algorithm','road_case_id'].includes(el.dataset.enhField)?el.value:el.value===''?null:Number(el.value);if(stage==='emergency'&&independentOD())invalidateEmergency();error='';save(stage);render();});
    document.querySelectorAll('[data-enh-resource]').forEach(el=>el.onchange=()=>{states[stage].config.resources[+el.dataset.enhResource]=el.value===''?null:Number(el.value);if(stage==='emergency'&&independentOD())invalidateEmergency();save(stage);render();});
    document.querySelectorAll('[data-retrofit-field]').forEach(el=>el.onchange=()=>{const r=states.retrofit.config.retrofit_parameters[+el.dataset.retrofitRow];r[el.dataset.retrofitField]=el.value===''?null:Number(el.value);error='';save('retrofit');render();});
    document.querySelectorAll('[data-retrofit-component]').forEach(el=>el.onchange=()=>{const r=states.retrofit.config.retrofit_parameters[+el.dataset.retrofitRow];r.component_factors||={};if(el.value==='')delete r.component_factors[el.dataset.retrofitComponent];else r.component_factors[el.dataset.retrofitComponent]=Number(el.value);error='';save('retrofit');});
    document.getElementById('enh-reduce')?.addEventListener('click',()=>submit(true));document.getElementById('enh-run')?.addEventListener('click',()=>submit(false));
    document.getElementById('enh-upload')?.addEventListener('click',()=>document.getElementById('enh-file').click());
    document.getElementById('enh-file')?.addEventListener('change',ev=>uploadFiles(Array.from(ev.target.files||[])));
    document.getElementById('enh-upload-bundle')?.addEventListener('click',()=>document.getElementById('enh-bundle-file')?.click());
    document.getElementById('enh-bundle-file')?.addEventListener('change',ev=>uploadFiles(Array.from(ev.target.files||[])));
    document.querySelectorAll('[data-hospital],[data-plan-hospital]').forEach(el=>{const select=()=>{selectedHospital=el.dataset.hospital||el.dataset.planHospital;render();};el.onclick=select;el.onkeydown=ev=>{if(ev.key==='Enter')select();};});
    document.getElementById('enh-history')?.addEventListener('change',async ev=>{if(!ev.target.value||busy())return;const s=stage,id=ev.target.value,capture=captureContext(),revision=emergencyRevision,requestId=++historyRequest;states[s].selectedHistoryId=id;try{const value=await api(`/jobs/${id}/result`);if(!isCurrent(capture)||stage!==s||requestId!==historyRequest||states[s].selectedHistoryId!==id||(s==='emergency'&&revision!==emergencyRevision))return;if(!resultMatches(value,s)){states[s].result=null;states[s].result_id=id;error=value.input_validity?.reason||'此历史方案与当前输入或 OD 版本不同，仅保留历史文件下载，请重新校验计算。';render();return;}states[s].result=value;states[s].result_id=id;states[s].job=null;render();}catch(err){if(isCurrent(capture)&&stage===s&&requestId===historyRequest){error=err.message;render();}}});
    const prompt=document.getElementById('assistantPrompt');if(prompt)prompt.placeholder='询问场景缩减数、概率权重、随机优化目标或方案指标口径';
    const feedback=document.getElementById('assistantFeedback');if(feedback)feedback.textContent='三个阶段分别保存 K；仅展示真实计算结果，支持完整输入与输出追溯。';
    document.querySelector('.send-button')?.addEventListener('click',()=>{if(feedback)feedback.textContent='K 是保留的代表场景数（1≤K≤N）。权重等于簇样本数/N，随机优化采用加权期望；最终方案在全部 N 个原始样本上重评。应急指标为伤员可达性；加固可选 TS，应急可选 ALNS，恢复可选 SA/TS，各阶段同时保留 Gurobi/GA。启发式结果是近似解，Gurobi 精度以实际求解状态和差距为准。';});
  }
  function historyReplace(url){window.history.replaceState({},'',url);}
  window.MedicalEnhancement={screen,bind};
})();
