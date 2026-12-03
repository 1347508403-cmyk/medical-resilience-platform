/* Case-bound, directed demand OD. This view never invents road paths or missing times. */
(() => {
  'use strict';
  const API='/api/medical/enhancement';
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const names={reachable:'可达',unreachable:'无路',unsnapped_origin:'起点未吸附',unsnapped_destination:'终点未吸附',unsnapped_both:'两端未吸附',missing:'未填',unconfirmed:'未确认'};
  const numeric=v=>typeof v==='number'&&Number.isFinite(v)&&v>=0;
  function cellText(value,status){return status==='reachable'?(numeric(value)?value.toFixed(6):'数值缺失'):(names[status]||'状态未知');}
  const sourceFiles=s=>Object.entries(s?.files||{}).map(([name,hash])=>`<div>${esc(name)}：<code>${esc(typeof hash==='object'?hash.sha256||JSON.stringify(hash):hash)}</code></div>`).join('');
  const shortSource=s=>s?.source_label||s?.label||(s?.kind==='original_hospital_table'?'原医院工作簿（保持原值）':s?.kind)||'未提供';
  function roadLines(value){
    if(!value)return [];
    if(value.type==='FeatureCollection')return (value.features||[]).flatMap(roadLines);
    if(value.type==='Feature')return roadLines(value.geometry);
    if(value.type==='LineString')return [value.coordinates];
    if(value.type==='MultiLineString')return value.coordinates||[];
    if(value.type==='GeometryCollection')return (value.geometries||[]).flatMap(roadLines);
    return [];
  }
  function mapMarkup(od,origin){
    const nodes=(od?.nodes||[]).filter(p=>Number.isFinite(Number(p.lon))&&Number.isFinite(Number(p.lat))),ids=od?.ids||[];
    if(!nodes.length)return '<p class="enh-note">当前 OD 没有可核对的需求点坐标，矩阵仍可查看。</p>';
    const xs=nodes.map(p=>Number(p.lon)),ys=nodes.map(p=>Number(p.lat)),minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
    const latitude=(minY+maxY)/2,cos=Math.max(.1,Math.cos(latitude*Math.PI/180));
    const dx=Math.max((maxX-minX)*cos,.001),dy=Math.max(maxY-minY,.001),scale=Math.min(700/dx,370/dy),cx=(minX+maxX)/2,cy=(minY+maxY)/2;
    const xy=(lon,lat)=>[400+(Number(lon)-cx)*cos*scale,220-(Number(lat)-cy)*scale];
    const lines=roadLines(od.road_geometry).filter(l=>Array.isArray(l)&&l.length>1);
    const road=lines.map(line=>`<polyline points="${line.filter(p=>Array.isArray(p)&&Number.isFinite(p[0])&&Number.isFinite(p[1])).map(p=>xy(p[0],p[1]).map(n=>n.toFixed(2)).join(',')).join(' ')}"/>`).join('');
    const row=ids.indexOf(String(origin));
    const points=nodes.map(p=>{
      const id=String(p.id),j=ids.indexOf(id),status=row>=0&&j>=0?od.statuses?.[row]?.[j]:null,time=row>=0&&j>=0?od.times?.[row]?.[j]:null,[x,y]=xy(p.lon,p.lat);
      const tone=id===String(origin)?'origin':status==='reachable'&&numeric(time)?'reachable':status==='unreachable'?'unreachable':status?.startsWith('unsnapped')?'unsnapped':'unknown';
      return `<g class="od-map-point od-${tone}" data-od-origin="${esc(id)}" role="button" tabindex="0" aria-label="选择起点 ${esc(id)}"><circle cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" r="${tone==='origin'?8:5}"><title>${esc(origin?`${origin} → ${id}：${cellText(time,status)}${status==='reachable'?' 分钟':''}`:`需求点 ${id}`)}</title></circle><text x="${(x+8).toFixed(2)}" y="${(y-7).toFixed(2)}">${esc(id)}</text></g>`;
    }).join('');
    return `<div class="od-map-wrap"><svg class="od-reference-map" viewBox="0 0 800 440" role="img" aria-label="有向需求点 OD 与参考路网"><rect width="800" height="440" fill="#f4f7fa"/><svg x="0" y="0" width="800" height="440" overflow="hidden"><g class="od-reference-roads">${road}</g>${points}</svg><text x="18" y="24" class="od-map-heading">主要道路参考图 · 点选需求点作为起点</text></svg></div><p class="enh-note">主要道路参考图，省略次要道路，不参与求解；展示坐标保留5位小数。${od.kind==='custom'?'自定义文件仅提供 OD；地图道路仅作参考，不表示该文件的计算路径。':'道路几何来自所标注版本的 OSM；本图不绘制未经保存核验的最短路径。'}${lines.length?'':' 当前未提供参考道路几何，仅显示已核对点位。'}颜色表示从选定起点到各目的点的 OD 状态；点击点位改变起点。</p><div class="od-map-legend"><span class="od-origin">起点</span><span class="od-reachable">可达</span><span class="od-unreachable">无路</span><span class="od-unsnapped">未吸附</span><span class="od-unknown">未填 / 未确认</span></div>`;
  }
  function create({request,onChange=()=>{},onInvalidate=()=>{}}){
    const state={context:null,selected:null,validation:null,validationDataId:null,hospital_source:null,builtin_available:false,loaded:false,loading:false,error:'',origin:null};
    let generation=0;
    const signature=()=>state.context?`${state.context.case_id}:${state.context.baseline_run_id}`:'';
    const capture=()=>({signature:signature(),generation});
    const current=c=>c.signature===signature()&&c.generation===generation;
    const changed=()=>onChange();
    function clearValidation(){state.validation=null;state.validationDataId=null;onInvalidate();}
    function setContext(value){
      const next=value?`${value.case_id}:${value.baseline_run_id}`:'';
      if(signature()===next&&state.context?.supported===value?.supported)return;
      generation++;Object.assign(state,{context:value?{...value}:null,selected:null,validation:null,validationDataId:null,hospital_source:null,builtin_available:false,loaded:false,loading:false,error:'',origin:null});onInvalidate();
    }
    function accept(value,refresh=false){
      if(refresh&&(state.selected?.id!==value.selected?.id||state.selected?.version!==value.selected?.version))clearValidation();
      state.selected=value.selected||null;state.builtin_available=Boolean(value.builtin_available);state.hospital_source=value.hospital_source||state.hospital_source;
      state.error=value.error||'';state.origin=state.selected?.ids?.includes(state.origin)?state.origin:state.selected?.ids?.[0]||null;
    }
    async function load(){
      if(!state.context?.supported)return;
      generation++;const c=capture(),payload={case_id:state.context.case_id,baseline_run_id:state.context.baseline_run_id};state.loading=true;state.error='';changed();
      try{const value=await request('/emergency-od?'+new URLSearchParams(payload));if(current(c))accept(value,true);}
      catch(e){if(current(c))state.error=e.message;}
      finally{if(current(c)){state.loaded=true;state.loading=false;changed();}}
    }
    async function mutate(mode,file,confirmedCaseId){
      if(!state.context?.supported)return;
      if(mode==='custom'&&confirmedCaseId!==state.context.case_id){state.error='请先确认该 Excel 属于当前案例。文件尺寸和编号不能证明案例归属。';changed();return;}
      if(file&&(!/\.xlsx$/i.test(file.name)||file.size>12*1024*1024)){state.error='请选择不超过 12MB 的 .xlsx 文件。';changed();return;}
      const payload={case_id:state.context.case_id,baseline_run_id:state.context.baseline_run_id,mode,expected_od_id:state.selected?.id||null};
      generation++;clearValidation();const c=capture();state.loading=true;state.error='';changed();
      try{
        if(file){
          const buffer=await file.arrayBuffer();if(!current(c))return;
          const bytes=new Uint8Array(buffer);let binary='';for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));
          Object.assign(payload,{name:file.name,content:btoa(binary),confirmed_case_id:confirmedCaseId});
        }
        const value=await request('/emergency-od',payload);if(current(c))accept(value);
      }catch(e){if(current(c))state.error=e.message;}
      finally{if(current(c)){state.loading=false;changed();}}
    }
    function invalidateInput(){generation++;state.loading=false;clearValidation();changed();}
    async function validate(dataId){
      if(!dataId||!state.selected){state.error='请先导入伤员与候选点，并选择通行时间数据。';changed();return;}
      generation++;clearValidation();
      const c=capture(),od=state.selected,payload={case_id:state.context.case_id,baseline_run_id:state.context.baseline_run_id,data_id:dataId,od_id:od.id,od_version:od.version};
      state.loading=true;state.error='';state.validation=null;changed();
      try{
        const value=await request('/emergency-validation',payload);if(!current(c))return;
        if(value.od_id!==od.id||value.od_version!==od.version)throw new Error('校验返回的数据版本与当前 OD 不符，请重新校验。');
        state.validation=value;state.validationDataId=dataId;
      }catch(e){if(current(c))state.error=e.message;}
      finally{if(current(c)){state.loading=false;changed();}}
    }
    function jobFields(dataId){
      if(state.loading||!state.selected||!state.validation||state.validationDataId!==dataId||state.validation.od_id!==state.selected.id||state.validation.od_version!==state.selected.version)throw new Error('请先对当前案例、伤员候选表和 OD 版本完成校验。');
      return {od_id:state.selected.id,od_version:state.selected.version,validation_id:state.validation.validation_id};
    }
    function selectOrigin(id){if(state.selected?.ids?.includes(String(id))){state.origin=String(id);changed();}}
    function checklist(rows){return rows?.length?`<ul class="od-checklist">${rows.map(r=>`<li class="od-check-${esc(r.status)}"><b>${esc(r.check||r.name||r.status)}</b> ${esc(r.message||r.detail||'')}</li>`).join('')}</ul>`:'<p class="enh-note">尚未完成本次候选点校验。</p>';}
    function markup({dataId,locked=false,compact=false}={}){
      if(!state.context?.supported)return '<section class="med-card od-module"><h2>3 路网与通行时间</h2><div class="enh-status enh-stale">当前运行服务尚未启用新版独立 OD 接口。原有功能继续可用；需由维护者安全启用新版服务后刷新。</div></section>';
      const od=state.selected,blocked=locked||state.loading,ids=od?.ids||[],row=ids.indexOf(state.origin),counts=od?.counts||{};
      const q=new URLSearchParams({case_id:state.context.case_id,baseline_run_id:state.context.baseline_run_id,...(od?{od_id:od.id}:{})});
      const table=od?`<details class="od-matrix"><summary>完整有向时间矩阵 · ${ids.length} × ${ids.length} · 行 → 列 · 分钟</summary><div class="enh-table-scroll" tabindex="0" role="region" aria-label="完整有向通行时间矩阵"><table><thead><tr><th>起点 / 目的点</th>${ids.map(id=>`<th>${esc(id)}</th>`).join('')}</tr></thead><tbody>${ids.map((id,i)=>`<tr><th><button data-od-origin="${esc(id)}" class="od-row-button">${esc(id)}</button></th>${ids.map((dest,j)=>`<td class="od-cell-${esc(od.statuses?.[i]?.[j])}" title="${esc(id+' → '+dest)}">${esc(cellText(od.times?.[i]?.[j],od.statuses?.[i]?.[j]))}</td>`).join('')}</tr>`).join('')}</tbody></table></div></details>`:'';
      const routes=od?`<label class="od-origin-select">查看起点<select id="enh-od-origin">${ids.map(id=>`<option value="${esc(id)}" ${id===state.origin?'selected':''}>${esc(id)}</option>`).join('')}</select></label><div class="od-destinations" role="region" aria-label="选定起点到各目的点"><table><thead><tr><th>方向</th><th>分钟 / 状态</th></tr></thead><tbody>${ids.map((id,j)=>`<tr><td>${esc(state.origin)} → ${esc(id)}</td><td>${esc(cellText(od.times?.[row]?.[j],od.statuses?.[row]?.[j]))}</td></tr>`).join('')}</tbody></table></div>`:'';
      if(compact)return `<div class="od-module od-compact" id="enh-od-module"><div class="enh-input-summary">通行时间：${od?`${ids.length} 个需求点 · ${state.validationDataId===dataId&&state.validation?'已校验':'待校验'}`:'待上传或选择内置数据'}</div><label class="od-confirm"><input id="enh-od-confirm" type="checkbox" ${state.confirmedCaseId===state.context.case_id?'checked':''} ${blocked?'disabled':''}>输入文件属于当前案例「${esc(state.context.case_name||state.context.case_id)}」</label>${state.error?`<div class="enh-status enh-error" role="alert">${esc(state.error)}</div>`:''}${state.loading?'<p class="enh-note" role="status">正在读取或校验输入…</p>':''}<details class="od-input-details"><summary>通行时间来源与校验详情</summary><p class="enh-note">医院通行时间沿用基准医院表；临时点通行时间读取需求点 OD。未知或无路记录不可分配。</p><div class="enh-buttons"><button id="enh-od-refresh" ${blocked?'disabled':''}>重新读取</button><button id="enh-od-builtin" ${blocked||!state.builtin_available?'disabled':''}>使用内置 OSM OD</button><button id="enh-od-upload" ${blocked?'disabled':''}>单独更新 OD</button><input id="enh-od-file" type="file" accept=".xlsx" hidden><button id="enh-od-validate" ${blocked||!dataId||!od?'disabled':''}>校验当前输入</button></div>${od?`<p class="enh-note">${esc(od.source_label||od.kind)} · 可达 ${counts.reachable??'—'} 对；版本 <code>${esc(od.version)}</code></p>${table}`:''}<details><summary>医院来源与编号检查</summary>${sourceFiles(state.hospital_source)}${checklist(od?.validation_rows)}</details>${state.validation?checklist(state.validation.checklist):''}${od?`<div class="enh-buttons"><a class="med-link" href="${API}/emergency-od-validation?${esc(q)}" download>校验 CSV</a><button id="enh-od-json">校验 JSON</button></div>`:''}</details></div>`;
      return `<section class="med-card od-module" id="enh-od-module"><h2>3 路网与通行时间</h2><p class="enh-note">当前案例：<b>${esc(state.context.case_name||state.context.case_id)}</b>。既有医院使用原表；临时点从完整有向需求点 OD 按候选编号取列，所有需求起点均保留。</p>${state.error?`<div class="enh-status enh-error" role="alert">${esc(state.error)}</div>`:''}${state.loading?'<div class="enh-status" role="status">正在读取或校验通行时间…</div>':''}<div class="od-source-grid"><div><b>需求 → 既有医院</b><p>${esc(shortSource(state.hospital_source))}</p><small>分钟 · 原表默认值不变</small><details><summary>原表来源版本</summary>${sourceFiles(state.hospital_source)||'<p>服务未提供原表文件校验值。</p>'}</details></div><div><b>需求 → 临时点</b><p>${od?esc(od.source_label||od.kind):'尚未选择可用 OD'}</p><small>${od?esc(od.source_snapshot||od.version):'仅精确匹配的案例自动加载内置数据'}</small></div></div><div class="enh-buttons"><button id="enh-od-refresh" ${blocked?'disabled':''}>重新读取当前版本</button><button id="enh-od-builtin" ${blocked||!state.builtin_available?'disabled':''}>使用对应内置 OSM OD</button><button id="enh-od-upload" ${blocked?'disabled':''}>上传自定义 OD Excel</button><input id="enh-od-file" type="file" accept=".xlsx" hidden></div><label class="od-confirm"><input id="enh-od-confirm" type="checkbox" ${blocked?'disabled':''}>我确认上传的 OD 属于当前案例「${esc(state.context.case_name||state.context.case_id)}」；不按矩阵大小或 D1 编号推断城市。</label><p class="enh-note">支持「需求点间时间_min」及可选明确状态表。空白不转为 0；无路、未吸附、未填与未确认分开记录，未知路线保守不可分配。未计实际震损及拥堵，不代表震后路径。</p>${od?`<div class="enh-detail">版本：<code>${esc(od.version)}</code><br>基准工况：${esc(od.time_basis||'源数据基准工况，未计实际震损及拥堵')}<br>完整需求点 ${ids.length} 个；可达 ${counts.reachable??'—'} 对，无路 ${counts.unreachable??'—'} 对，未吸附 ${['unsnapped_origin','unsnapped_destination','unsnapped_both'].reduce((n,k)=>n+(counts[k]||0),0)} 对，未填 ${counts.missing||0} 对，未确认 ${counts.unconfirmed||0} 对。</div>${mapMarkup(od,state.origin)}${routes}${table}<details><summary>数据检查与编号对应</summary>${checklist(od.validation_rows)}<p class="enh-note">模型编号 → 源编号：${ids.map((id,i)=>`${esc(id)} → ${esc(od.source_ids?.[i]??id)}`).join('；')}</p></details>`:''}<div class="enh-buttons"><button id="enh-od-validate" class="med-primary" ${blocked||!dataId||!od?'disabled':''}>校验当前伤员、候选点与 OD</button>${od?`<a class="med-link" href="${API}/emergency-od-validation?${esc(q)}" download>完整 OD 校验 CSV</a><button id="enh-od-json">下载校验 JSON</button>`:''}</div>${state.validation?`<div class="enh-status">已校验当前输入及 OD 版本：<code>${esc(state.validation.validation_id)}</code></div>${checklist(state.validation.checklist)}<a class="med-link" href="${API}/emergency-od-validation?${esc(q)}&amp;validation_id=${esc(state.validation.validation_id)}" download>本次候选校验清单 CSV</a>`:''}</section>`;
    }
    function bind({dataId,locked=false}={}){
      if(typeof document==='undefined'||!state.context?.supported)return;
      const el=id=>document.getElementById(id);
      el('enh-od-confirm')?.addEventListener('change',event=>{state.confirmedCaseId=event.target.checked?state.context.case_id:null;});
      el('enh-od-refresh')?.addEventListener('click',()=>{if(!locked&&!state.loading)load();});
      el('enh-od-builtin')?.addEventListener('click',()=>{if(!locked&&!state.loading)mutate('builtin');});
      el('enh-od-upload')?.addEventListener('click',()=>{if(locked||state.loading)return;if(!el('enh-od-confirm')?.checked){state.error='请先勾选确认该文件属于当前案例。';changed();return;}el('enh-od-file')?.click();});
      el('enh-od-file')?.addEventListener('change',event=>{const file=event.target.files?.[0],confirmed=el('enh-od-confirm')?.checked?state.context.case_id:null;if(file&&!locked)mutate('custom',file,confirmed);});
      el('enh-od-validate')?.addEventListener('click',()=>{if(!locked&&!state.loading)validate(dataId);});
      el('enh-od-origin')?.addEventListener('change',event=>selectOrigin(event.target.value));
      document.querySelectorAll('[data-od-origin]').forEach(node=>{const activate=()=>selectOrigin(node.dataset.odOrigin);node.addEventListener('click',activate);node.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();activate();}});});
      el('enh-od-json')?.addEventListener('click',()=>{const blob=new Blob([JSON.stringify({case_id:state.context.case_id,baseline_run_id:state.context.baseline_run_id,hospital_source:state.hospital_source,temporary_source:state.selected,validation:state.validation},null,2)],{type:'application/json;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='emergency-od-validation.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),0);});
    }
    return {state,setContext,load,upload:(file,id)=>mutate('custom',file,id),chooseBuiltin:()=>mutate('builtin'),invalidateInput,validate,jobFields,selectOrigin,markup,bind};
  }
  window.MedicalEmergencyOD=Object.freeze({create,cellText,mapMarkup});
})();
