/* Scene preparation is shared; only medical/buildings have a structural-response branch. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const needsEDP = system => ['medical','buildings'].includes(system);
  const defaults = {
    uniform:{pga_g:.2},
    attenuation:{depth_km:10,magnitude:7,longitude:118.2,latitude:39.6,fault_type:1,strike:30,vs30:360,field_mode:'median',seed:0},
    selection:{record_count:7,conditioning_period_s:.5,max_scale:4,seed:1,magnitude:6,distance_km:10,vs30:360,epsilon:1,damping_ratio:.05}
  };
  function numberField(group,key,label,p,options={}) {
    return `<label>${label}<input data-eq-group="${group}" data-eq-key="${key}" type="number" step="${options.step || 'any'}" ${options.min!==undefined?`min="${options.min}"`:''} ${options.max!==undefined?`max="${options.max}"`:''} value="${esc(p[key])}" ${options.optional?'':'required'}></label>`;
  }
  function selectField(group,key,label,p,values) {
    return `<label>${label}<select data-eq-group="${group}" data-eq-key="${key}">${values.map(([value,text])=>`<option value="${value}" ${String(p[key])===String(value)?'selected':''}>${text}</option>`).join('')}</select></label>`;
  }
  function screen({system,dataReady=false,readOnly=false,config={},pgaValue}) {
    const source=config.source==='attenuation'?'attenuation':'uniform';
    const u={...defaults.uniform,...config.uniform,pga_g:config.uniform?.pga_g??pgaValue??.2},a={...defaults.attenuation,...config.attenuation};
    const disabled=readOnly||!dataReady?'disabled':'';
    const typeChoice='<div class="eq-source-grid eq-input-kind" role="group" aria-label="地震动输入类型"><button type="button" aria-pressed="true" disabled><span>PGA / PGV 强度输入</span><small>当前启用</small></button><button type="button" aria-pressed="false" disabled><span>地震动时程输入</span><small>暂未启用 · 后续接入</small></button></div>';
    return `<div class="eq-workspace" id="earthquake-workspace" data-readonly="${readOnly}" data-ready="${dataReady}" data-record-workflow="false">
      <section class="eq-hero"><div><span class="eq-eyebrow">EARTHQUAKE SCENARIO</span><h1>地震场景</h1><p>先选择一致或非一致场景，再设置地震动输入。当前使用强度指标，时程流程暂未启用。</p></div><span class="eq-route-badge">场景设置 → 强度生成 → 功能分析</span></section>
      <div class="eq-source-grid eq-two-branches" role="group" aria-label="场景输入方式">${[['uniform','一致场景输入','全部地点使用相同 PGA'],['attenuation','非一致场景输入','根据震源和经验衰减生成各地点强度']].map(([key,title,detail])=>`<button type="button" data-eq-source="${key}" aria-pressed="${key===source}" ${readOnly?'disabled':''}><span>${title}</span><small>${detail}</small></button>`).join('')}</div>
      <section data-eq-panel="uniform" class="eq-card" ${source==='uniform'?'':'hidden'}><div class="eq-card-heading"><h2>一致场景输入</h2><span>直接输入 · 全区域统一</span></div>${typeChoice}<fieldset ${disabled}><div class="eq-fields">${numberField('uniform','pga_g','统一 PGA（g）',u,{min:.001,max:3})}</div><p class="eq-help">直接使用所填 PGA，不进行设防参数插值或场地放大。</p><details class="eq-detail"><summary>可选：记录统一 PGV</summary><div class="eq-fields">${numberField('uniform','pgv_cm_s','统一 PGV（cm/s，可选）',u,{optional:true,min:.001,max:1000})}</div><p class="eq-help">PGV 可随场景保存；当前建筑群与道路计算仍使用 PGA，不将 PGV 自动换算为道路 RGD。</p></details><div class="eq-actions"><button type="button" class="med-primary" data-eq-action="uniform">确认并应用统一强度</button></div></fieldset></section>
      <section data-eq-panel="attenuation" class="eq-card" ${source==='attenuation'?'':'hidden'}><div class="eq-card-heading"><h2>非一致场景输入</h2><span>震源参数 → 各地点 PGA / PGV</span></div>${typeChoice}<fieldset ${disabled}><div class="eq-fields">
      ${numberField('attenuation','longitude','震源经度（°）',a,{min:-180,max:180})}${numberField('attenuation','latitude','震源纬度（°）',a,{min:-85,max:85})}${numberField('attenuation','depth_km','震源深度（km）',a,{min:.1,max:60})}${numberField('attenuation','magnitude','震级 M',a,{min:.1,max:10})}</div>
      <p class="eq-help">使用当前案例的真实场点坐标和已接入的经验衰减程序，计算各地点 PGA（g）和 PGV（cm/s）。初始值为示例，请按实际震源修改。</p>
      <details class="eq-detail"><summary>高级设置：衰减模型与场地参数</summary><div class="eq-fields">${selectField('attenuation','fault_type','断层类型',a,[[1,'走滑'],[2,'正断层'],[3,'逆断层']])}${numberField('attenuation','strike','断层走向（°）',a,{min:0,max:360})}${numberField('attenuation','vs30','统一 Vs30（m/s）',a,{min:50,max:3000})}${selectField('attenuation','field_mode','场取值',a,[['median','中位值场'],['sample','单次随机场']])}${numberField('attenuation','seed','随机种子',a,{min:0,max:2147483647,step:1})}</div><p class="eq-help">深度按原模型几何关系影响断层顶深和断层距离。当前沿用原断层尺度经验关系；场点最多500个。随机场沿用原空间相关模型，PGA、PGV独立抽样。参数范围检查不代替模型适用性判断。</p></details>
      <div class="eq-actions"><button type="button" class="med-primary" data-eq-action="attenuation">生成并应用非一致强度场</button></div></fieldset></section>
      ${!dataReady?'<p class="eq-notice">请先在数据接入模块加载并校验当前案例的数据。</p>':''}
      <p id="eq-status" class="eq-status" role="status" aria-live="polite"></p><section id="eq-result" class="eq-card" hidden></section>
      <p class="eq-help">${system==='medical'?'医疗场地强度作为场景保存；功能计算仍读取已有楼层 EDP，本页不执行结构时程分析。':system==='buildings'?'建筑群使用已接入的地震动特征模型，采用场地 PGA；本页不执行结构时程分析。':'道路组件使用场地 PGA；PGV 不替代 RGD，缺少 RGD 时仍须核对已有代理口径。'}</p>
      <div class="eq-actions"><button type="button" class="med-secondary" data-eq-view="input">返回数据接入</button><button type="button" class="med-primary" data-eq-view="analysis" ${!dataReady?'disabled':''}>进入功能分析</button></div></div>`;
  }
  async function api(path, body) {
    const response=await fetch('/api/earthquake/'+path, body===undefined?{signal:AbortSignal.timeout(30000)}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(120000)});
    const result=await response.json();
    if(!response.ok)throw new Error(result.error || `请求失败（${response.status}）`);
    return result;
  }
  const fmt = n => Number.isFinite(Number(n))?Number(n).toPrecision(4):'—';
  function downloadLinks(downloads={}) {
    return Object.entries(downloads).filter(([_,url])=>typeof url==='string'&&/^\/api\/earthquake\/scenarios\/[a-f0-9]{32}\/(result\.json|field\.csv|field\.geojson|selection\.zip)$/.test(url)).map(([name,url])=>`<a href="${url}" download>${esc(name)}</a>`).join('');
  }
  function plot(records) {
    const points=records.filter(r=>[r.longitude,r.latitude,r.pga_g].every(Number.isFinite));
    if(!points.length)return '';
    const xs=points.map(r=>r.longitude),ys=points.map(r=>r.latitude),ps=points.map(r=>r.pga_g),xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=Math.min(...ys),ymax=Math.max(...ys),lo=Math.min(...ps),hi=Math.max(...ps);
    return `<figure class="eq-plot"><svg viewBox="0 0 680 260" role="img" aria-label="真实场点 PGA 分布，经纬度示意"><path d="M50 15V220H650" fill="none" stroke="#c4d5e9"/>${points.map(r=>`<circle cx="${50+((r.longitude-xmin)/(xmax-xmin||1))*580}" cy="${215-((r.latitude-ymin)/(ymax-ymin||1))*185}" r="5" fill="hsl(${215-((r.pga_g-lo)/(hi-lo||1))*190} 78% 48%)" stroke="white"><title>${esc(r.id)} · PGA ${fmt(r.pga_g)} g</title></circle>`).join('')}<text x="50" y="244">${xmin.toFixed(3)}° E</text><text x="575" y="244">${xmax.toFixed(3)}° E</text><text x="6" y="12">${ymax.toFixed(3)}° N</text></svg><figcaption>场点 PGA 分布（经纬度示意，非等值面）· 蓝 → 红：${fmt(lo)} ～ ${fmt(hi)} g</figcaption></figure>`;
  }
  function renderResult(root,result) {
    const box=root.querySelector('#eq-result');if(!box)return;
    box.hidden=false;
    if(result.kind==='uniform'&&result.input_mode==='direct') {
      box.innerHTML=`<div class="eq-card-heading"><h2>已应用 · 一致场景</h2><span>用户直接输入</span></div><div class="eq-metrics"><div><small>统一 PGA</small><b>${fmt(result.pga_g)} <em>g</em></b></div>${result.pgv_cm_s==null?'':`<div><small>统一 PGV</small><b>${fmt(result.pgv_cm_s)} <em>cm/s</em></b></div>`}</div><p class="eq-help">全部地点使用相同强度。修改输入后须重新确认应用。</p>`;
    } else if(result.kind==='uniform') {
      box.innerHTML=`<div class="eq-card-heading"><h2>上次应用 · 统一 PGA</h2><span>修改配置后需重新计算并应用</span></div><div class="eq-metrics"><div><small>场地 PGA</small><b>${fmt(result.pga_g)} <em>g</em></b></div><div><small>目标水准Ⅱ类 PGA</small><b>${fmt(result.target_pga_ii_g)} <em>g</em></b></div><div><small>场地系数 Fa</small><b>${fmt(result.fa)}</b></div></div><p class="eq-help">目标水准Ⅱ类 PGA × 场地系数 Fa = 场地 PGA。Fa 按所提供表格分段线性插值，区间外采用端点值。</p>`;
    } else {
      const rows=result.records||[],pgas=rows.map(r=>r.pga_g),pgvs=rows.map(r=>r.pgv_cm_s).filter(Number.isFinite);
      box.innerHTML=`<div class="eq-card-heading"><h2>上次应用 · 非一致强度场</h2><span>结果已保存 · 修改配置后需重新生成</span></div><div class="eq-metrics"><div><small>场点数</small><b>${rows.length}</b></div><div><small>PGA 范围（g）</small><b>${fmt(Math.min(...pgas))} – ${fmt(Math.max(...pgas))}</b></div><div><small>PGV 范围（cm/s）</small><b>${pgvs.length?`${fmt(Math.min(...pgvs))} – ${fmt(Math.max(...pgvs))}`:'未提供'}</b></div></div>${plot(rows)}<div class="eq-downloads">${downloadLinks(result.downloads)}</div><details class="eq-detail"><summary>场点数值预览（前 20 条）</summary><div class="eq-table-scroll"><table><thead><tr><th>编号</th><th>经度</th><th>纬度</th><th>PGA（g）</th><th>PGV（cm/s）</th></tr></thead><tbody>${rows.slice(0,20).map(r=>`<tr><td>${esc(r.id)}</td><td>${esc(r.longitude)}</td><td>${esc(r.latitude)}</td><td>${fmt(r.pga_g)}</td><td>${r.pgv_cm_s==null?'—':fmt(r.pgv_cm_s)}</td></tr>`).join('')}</tbody></table></div></details>`;
      if((result.dataset_id||result.base_dataset_id)!==window.CaseManager?.current?.dataset_id)box.insertAdjacentHTML('afterbegin','<p class="eq-notice">这是先前数据集的场景存档。当前案例数据已变更，请重新生成场，不能将此场视作新数据的计算输入。</p>');
    }
  }
  function renderPackage(root,result) {
    const target=root.querySelector('#eq-selection-result');if(target)target.innerHTML=`<p class="eq-help">原程序与参数准备包已生成；本次导出不执行计算。实际选波状态请查看下方任务结果。</p><div class="eq-downloads">${downloadLinks(result.downloads)}</div>`;
  }
  async function bind({system,getConfig,saveConfig,onApplied}) {
    const root=document.getElementById('earthquake-workspace');if(!root)return;
    const edp=false;
    const readonly=root.dataset.readonly==='true',status=root.querySelector('#eq-status'),caseId=window.CaseManager?.current?.id;
    const current=()=>root.isConnected&&window.CaseManager?.current?.id===caseId;
    const notify=(text,error=false)=>{if(current()){status.textContent=text;status.classList.toggle('is-error',error);}};
    const save=(key,value)=>saveConfig({...getConfig(),[key]:value});
    function values(group,validate=false) {
      const result={...defaults[group]};
      root.querySelectorAll(`[data-eq-group="${group}"]`).forEach(input=>{
        if(validate&&!input.reportValidity())throw new Error('请检查必填参数与数值范围。');
        if(input.type==='number'){if(input.value===''){if(input.required)result[input.dataset.eqKey]=null;else delete result[input.dataset.eqKey];}else result[input.dataset.eqKey]=Number(input.value);}
        else result[input.dataset.eqKey]=input.dataset.eqKey==='fault_type'?Number(input.value):input.value;
      });
      return result;
    }
    if(system==='medical'&&edp)window.MedicalMotionUI?.bind({root,getConfig,saveConfig,getSelectionParameters:()=>{const parameters=values('selection',true);save('selection',parameters);return parameters;}});
    root.querySelectorAll('[data-eq-source]').forEach(button=>button.addEventListener('click',()=>{
      if(readonly||W.busy)return;
      save('source',button.dataset.eqSource);
      root.querySelectorAll('[data-eq-source]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
      root.querySelectorAll('[data-eq-panel]').forEach(p=>p.hidden=p.dataset.eqPanel!==button.dataset.eqSource);
    }));
    root.querySelectorAll('[data-eq-group]').forEach(input=>input.addEventListener('input',()=>{
      if(readonly||W.busy)return;
      if(input.dataset.eqKey==='hazard_level')root.querySelector('[data-eq-key="hazard_factor"]').value=({frequent:1/3,basic:1,rare:2})[input.value];
      save(input.dataset.eqGroup,values(input.dataset.eqGroup));
    }));
    root.querySelectorAll('[data-eq-view]').forEach(button=>button.addEventListener('click',()=>window.setView(button.dataset.eqView)));
    root.querySelectorAll('[data-eq-action]').forEach(button=>button.addEventListener('click',async()=>{
      if(readonly||W.busy||!current())return;
      const action=button.dataset.eqAction;
      if(action==='selection'&&!edp)return;
      let locked=[];
      try {
        const parameters=values(action,true);save(action,parameters);
        W.busy=true;root.setAttribute('aria-busy','true');
        locked=Array.from(root.querySelectorAll('input,select,button,textarea')).filter(el=>!el.closest('[data-motion-ui]')).map(el=>[el,el.disabled]);
        locked.forEach(([el])=>el.disabled=true);
        notify(action==='selection'?'正在生成选波准备包…':'正在计算并校验场景，请稍候…');
        // Persist first so the backend binds the same dataset the user currently sees.
        await window.CaseManager.flushDraft();
        if(!current())throw new Error('案例已切换，请在原案例查看结果。');
        const context={case_id:caseId,dataset_id:window.CaseManager.current.dataset_id};
        const savedScene=getConfig();
        const sceneId=savedScene.source==='attenuation'&&savedScene.last_result?.dataset_id===context.dataset_id?savedScene.last_result.scenario_id:null;
        const result=await api(action==='selection'?'selection-package':action,action==='uniform'?{...parameters,input_mode:'direct'}:{...context,parameters,...(action==='selection'&&sceneId?{scenario_id:sceneId}:{})});
        if(!current())return;
        if(action==='selection') {
          save('selection_result',{scenario_id:result.scenario_id,downloads:result.downloads});
          renderPackage(root,result);notify('选波准备包已生成，可下载后执行。');
        } else {
          result.kind=action;
          if(action==='uniform'&&!(Number(result.pga_g)>0))throw new Error('未得到有效 PGA，请核查设防参数。');
          const summary=action==='uniform'?{kind:action,input_mode:result.input_mode,pga_g:result.pga_g,pgv_cm_s:result.pgv_cm_s??null,target_pga_ii_g:result.target_pga_ii_g??null,fa:result.fa??null}:{kind:action,scenario_id:result.scenario_id,dataset_id:result.dataset_id||result.base_dataset_id};
          const previous=getConfig();save('last_result',summary);
          try {await onApplied?.(result);}catch(error){saveConfig({...getConfig(),last_result:previous.last_result});throw error;}
          renderResult(root,result);notify(system==='medical'?'场景已记录；功能分析仍使用已有楼层 EDP。':'场景已应用，可继续功能分析。');
        }
        await window.CaseManager.flushDraft();
        if(action!=='selection'){W.busy=false;await window.setView('scenario');}
      } catch(error){notify(error.message,true);}
      finally{W.busy=false;if(root.isConnected){root.removeAttribute('aria-busy');locked.forEach(([el,disabled])=>el.disabled=disabled);}}
    }));
    const saved=getConfig();
    if(saved.last_result?.kind==='uniform')renderResult(root,saved.last_result);
    else if(/^[a-f0-9]{32}$/.test(saved.last_result?.scenario_id||'')) {
      try {const result=await api(`scenarios/${saved.last_result.scenario_id}/result.json`);if(current())renderResult(root,result);}
      catch(error){notify('上次地震场读取失败：'+error.message,true);}
    }
    if(saved.selection_result)renderPackage(root,saved.selection_result);
  }
  const W=window.EarthquakeWorkspace={screen,bind,needsEDP,busy:false};
})();
