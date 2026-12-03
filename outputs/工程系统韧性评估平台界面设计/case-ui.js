/* Case library and server-backed drafts. A page owns exactly one case. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const SYSTEM_LABELS = {medical:'医疗系统'};
  const systemName = value => SYSTEM_LABELS[value] || value;
  const validSystem = value => Object.prototype.hasOwnProperty.call(SYSTEM_LABELS,value);
  const supportsCases = system => system==='medical';
  const systemIcon = system => ({medical:'hospital',road:'route',buildings:'building-2'}[system]||'boxes');
  const statusName = value => ({draft:'草稿',ready:'已配置',queued:'排队中',running:'计算中',completed:'已完成',failed:'计算失败',archived:'已归档'}[value] || '未计算');
  const time = value => value ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '—';
  const ico = name => `<i data-lucide="${name}" aria-hidden="true"></i>`;
  const badge = value => `<span class="case-badge ${esc(value)}">${esc(statusName(value))}</span>`;
  const P = new URLSearchParams(location.search);
  let saving=Promise.resolve(), saveError='', pending=null, saveTimer=null, token='', tokenPayload='';
  let draftRevision=0, writesInFlight=0;
  let libraryToken=0, filter={q:'',system:validSystem(P.get('system'))?P.get('system'):'medical',status:'',offset:0}, tab='cases', detail=null;
  let layout='cards', libraryItems=[], neighbors={}, ordering=false, draggingId='';
  try {if(localStorage.getItem('case-library-layout')==='list')layout='list';}catch(_){}
  function readViaXHR(path) {
    return new Promise((resolve,reject)=>{
      const request=new XMLHttpRequest();
      request.open('GET',path); request.timeout=10000;
      request.setRequestHeader('Accept','application/json');
      request.onload=()=>resolve({ok:request.status>=200&&request.status<300,status:request.status,json:async()=>JSON.parse(request.responseText)});
      request.onerror=request.ontimeout=request.onabort=()=>reject(new Error('案例服务连接失败'));
      request.send();
    });
  }
  async function api(path, method='GET', body) {
    const reading=method==='GET'; let response;
    // Retry reads only: a disconnected write may already have reached the server.
    for(let attempt=0;attempt<(reading?2:1);attempt++) {
      const controller=typeof AbortController==='function'?new AbortController():null;
      const timer=controller?setTimeout(()=>controller.abort(),reading?10000:60000):null;
      try {
        response=await fetch(path,{method,headers:{Accept:'application/json',...(body===undefined?{}:{'Content-Type':'application/json'})},...(controller?{signal:controller.signal}:{}),...(body===undefined?{}:{body:JSON.stringify(body)})});
      } catch (_) {
        if(!reading) throw new Error('提交时连接中断，保存状态尚未确认。请先查看案例的最新状态，再重试。');
      } finally {if(timer!==null)clearTimeout(timer);}
      if(response)break;
      if(attempt===0)await new Promise(resolve=>setTimeout(resolve,400));
    }
    if(!response) {
      try {response=await readViaXHR(path);}
      catch (_) {throw new Error('暂时无法连接本机案例服务，已自动重试。请确认平台服务正在运行，然后点击“重试”。');}
    }
    let data; try {data=await response.json();} catch (_) {throw new Error('案例服务未返回有效数据，请通过项目启动入口打开平台后重试。');}
    if(!response.ok) {const error=new Error(data?.error || `请求失败（${response.status}）`);error.status=response.status;throw error;}
    return data;
  }
  function saveLabel(text,failed=false) {
    const el=document.getElementById('case-save-status');
    if(el){el.textContent=text;el.classList.toggle('case-error-text',failed);}
  }
  function enqueueDraft() {
    clearTimeout(saveTimer); saveTimer=null;
    if(!pending) return saving;
    const body=pending, revision=draftRevision; pending=null;
    writesInFlight++;
    saving=saving.catch(()=>{}).then(async()=>{
      try {
        const updated=await api(`/api/cases/${M.current.id}`,'PATCH',body);
        M.current=updated; saveError='';saveLabel(revision===draftRevision?'已保存到本机':'正在保存…');
      } catch(error) {
        // A later revision may already be queued. Never replay an older failure over it.
        if(revision===draftRevision){saveError=error.message;saveLabel('保存失败 · 点击重试',true);pending=pending||body;}
        throw error;
      } finally { writesInFlight--; }
    });
    saving.catch(()=>{});
    return saving;
  }
  function inputLoading() {
    if(window.EarthquakeWorkspace?.busy)return true;
    return M.current?.system==='road' ? Boolean(window.ROAD_STATE?.loading)
      : M.current?.system==='buildings' ? Boolean(window.BUILDING_STATE?.loading)
      : M.current?.system==='medical' ? Boolean(window.isMedicalDataLoading?.()) : false;
  }
  async function prepareNavigation() {
    if(inputLoading())throw new Error('数据正在上传或读取，请等待完成后再切换。');
    await M.flushDraft();
    if(inputLoading())throw new Error('数据正在上传或读取，请等待完成后再切换。');
  }
  const M=window.CaseManager={current:null,initialRun:null,readOnly:false,error:'',scopeSystem:filter.system,
    async init(){
      M.error='';
      const id=P.get('case_id'); if(!id) return;
      try{
        if(!/^[a-f0-9]{32}$/.test(id)) throw new Error('案例编号无效，请从案例中心重新选择。');
        M.current=await api(`/api/cases/${id}`);
        M.scopeSystem=M.current.system;filter.system=M.scopeSystem;
        const runId=P.get('run_id')||M.current.active_run_id||M.current.latest_run_id;
        if(runId) M.initialRun=await api(`/api/cases/${id}/runs/${runId}`);
        M.readOnly=M.current.status==='archived'||M.current.dataset_id==='resource-example'||Boolean(M.initialRun && !['current','needs_rerun'].includes(M.initialRun.availability));
      }catch(error){M.error=error.message;M.current=null;M.initialRun=null;}
    },
    saveDraft(settings,datasetId){
      if(!M.current||M.readOnly) return Promise.resolve();
      draftRevision++;
      pending={settings:structuredClone(settings),...(datasetId===undefined?{}:{dataset_id:datasetId})};
      saveLabel('正在保存…');
      clearTimeout(saveTimer);
      // Input handlers can schedule many edits; the last complete snapshot wins.
      saveTimer=setTimeout(()=>enqueueDraft().catch(()=>{}),400);
      return Promise.resolve();
    },
    async flushDraft(){if(pending) await enqueueDraft();else await saving;if(saveError) throw new Error(saveError);},
    runPayload(payload){
      if(!M.current) throw new Error('请先新建或选择计算案例。');
      if(M.readOnly) throw new Error('当前案例只读，请复制案例后计算。');
      const body={...payload,case_id:M.current.id};
      const signature=JSON.stringify(body);
      if(signature!==tokenPayload){token=crypto.randomUUID();tokenPayload=signature;}
      return {payload:body,token};
    },
    jobCreated(id){
      token='';tokenPayload='';
      const url=new URL(location.href);url.searchParams.set('run_id',id);
      window.history?.replaceState({},'',url);
      if(M.current) M.current.active_run_id=id;
    },
    async selectSystem(system){
      if(!validSystem(system))return;
      try {await prepareNavigation();}catch(error){alert(`尚未保存：${error.message}。请完成保存后再切换。`);return;}
      const url=new URL(location.href);url.search='';url.searchParams.set('view','cases');url.searchParams.set('system',system);
      location.assign(url.href);
    },
    async navigate(id,runId,view='input',system=M.scopeSystem){
      try {await prepareNavigation();}catch(error){alert(`尚未保存：${error.message}。请完成保存后再切换。`);return;}
      const url=new URL(location.href);url.search='';url.searchParams.set('view',view);
      url.searchParams.set('system',validSystem(system)?system:M.scopeSystem);
      if(id)url.searchParams.set('case_id',id);if(runId)url.searchParams.set('run_id',runId);
      location.assign(url.href);
    },
    decorateWorkspace(){
      if(!M.current) return;
      const title=document.querySelector('.project-context strong'), subtitle=document.querySelector('.project-context span');
      if(title) title.textContent=M.current.name;
      if(subtitle) subtitle.textContent=`${systemName(M.current.system)}${M.current.region?' · '+M.current.region:''}`;
      const meta=document.querySelector('.context-meta');
      if(meta){
        meta.innerHTML=`<button type="button" id="case-save-status" class="case-save-status">${M.readOnly?'只读浏览':saveError?'保存失败 · 点击重试':pending||writesInFlight?'正在保存…':'已保存到本机'}</button><button type="button" class="case-mini" id="case-open-history">${ico('history')}运行历史</button>`;
        document.getElementById('case-save-status').onclick=()=>M.flushDraft().catch(error=>alert(error.message));
        document.getElementById('case-open-history').onclick=()=>{detail=M.current.id;window.setView('cases');};
      }
      if(M.readOnly){
        // Each model adapter owns its mutation controls; viewing tools remain usable.
        const box=document.createElement('div');box.className='case-readonly';box.textContent='当前为只读案例。已有结果和报告可下载；可在案例中心复制为新案例继续计算。';
        document.getElementById('workspace').prepend(box);
      }
    },
    screen(){
      const name=systemName(M.scopeSystem),supported=supportsCases(M.scopeSystem);
      const unavailable=M.scopeSystem==='combined'?'跨系统综合用于整合各系统的评估结果，当前尚未接通综合计算。请先从上方选择医疗、道路交通或建筑群系统，分别建立案例。':`${name}尚未接入计算与案例管理。请从上方选择已接入的医疗、道路交通或建筑群系统。`;
      return `<div class="case-center"><div class="case-heading"><div><p class="case-eyebrow">工程系统韧性评估平台 / ${esc(name)}</p><h1>${esc(name)}案例中心</h1><p>${supported?'当前系统的工程数据、计算记录与报告分别保存。新建案例将归属当前系统。':esc(unavailable)}</p></div>${supported?`<button class="case-primary" id="case-new">${ico('plus')}新建案例</button>`:''}</div>${M.error?`<div class="case-error" role="alert">${esc(M.error)}</div>`:''}${supported?'<div id="case-content"><div class="case-empty">正在读取案例…</div></div>':`<div class="case-empty">${ico('circle-dashed')}<h2>${M.scopeSystem==='combined'?'跨系统综合待接入':'本系统待接入'}</h2><p>已接入系统：医疗系统、道路交通系统、建筑群系统。</p></div>`}</div>`;
    },
    bind(){
      if(!supportsCases(M.scopeSystem))return;
      document.getElementById('case-new').onclick=()=>editCase();
      if(detail)loadDetail(detail);else loadLibrary();
    }
  };
  function paintIcons(){window.lucide?.createIcons({attrs:{'stroke-width':1.8}});}
  function errorBox(error){return `<div class="case-error" role="alert">${esc(error.message)} <button class="case-mini" id="case-retry">重试</button></div>`;}
  function libraryHeader(){return `<div class="case-toolbar"><div class="case-library-tabs"><button data-case-tab="cases" class="${tab==='cases'?'selected':''}">我的案例</button><button data-case-tab="history" class="${tab==='history'?'selected':''}">未归档历史</button></div><div class="case-toolbar-controls"><form id="case-filter" class="case-filters"><input id="case-search" aria-label="搜索案例名称" placeholder="搜索案例名称 / 区域" value="${esc(filter.q)}"><select id="case-status-filter" aria-label="按状态筛选"><option value="">全部状态</option>${['draft','ready','running','completed','failed','archived'].map(s=>`<option value="${s}" ${filter.status===s?'selected':''}>${statusName(s)}</option>`).join('')}</select><button class="case-mini" type="submit">搜索</button></form>${tab==='cases'?`<div class="case-view-switch" role="group" aria-label="案例显示方式"><button type="button" data-case-layout="cards" aria-pressed="${layout==='cards'}">${ico('layout-grid')}卡片</button><button type="button" data-case-layout="list" aria-pressed="${layout==='list'}">${ico('list')}列表</button></div>`:''}</div></div>`;}
  function caseItems(items){return `<div class="case-layout-note"><span>拖动 ${ico('grip-vertical')} 手柄调整位置，也可点击 ↑ ↓；顺序自动保存。</span><span id="case-order-status" role="status" aria-live="polite"></span></div>${layout==='list'?caseTable(items):`<div class="case-grid">${items.map(card).join('')}</div>`}`;}
  async function loadLibrary(){
    const seq=++libraryToken;const container=document.getElementById('case-content');if(!container)return;
    container.innerHTML=libraryHeader()+'<div class="case-empty">正在读取…</div>';bindFilters();
    try{
      const params=new URLSearchParams({...filter,system:M.scopeSystem,limit:'20'});
      const data=await api(`/api/cases${tab==='history'?'/history':''}?${params}`);
      if(seq!==libraryToken||!document.getElementById('case-content'))return;
      const items=data.items||[];
      libraryItems=items;neighbors=data.neighbors||{};
      M.error='';container.parentElement?.querySelector(':scope > .case-error')?.remove();
      container.innerHTML=libraryHeader()+ (tab==='history'?`<p class="case-note">本系统此前未关联案例的计算记录。旧版结果保留原文件；可用性按模型版本标识。</p>${runsTable(items,null)}`:items.length?caseItems(items):`<div class="case-empty">${ico('folder-open')}<h2>${filter.q||filter.status?'没有符合条件的案例':`建立第一个${esc(systemName(M.scopeSystem))}案例`}</h2><p>先为工程命名，再上传本系统数据和运行模型。不同案例分别保存。</p><button class="case-primary" id="case-empty-new">新建案例</button></div>`)+`<div class="case-pagination"><span>共 ${Number(data.total)||0} ${tab==='cases'?'个案例':'条记录'}</span><div><button class="case-mini" id="case-prev" ${filter.offset===0?'disabled':''}>上一页</button><span>${Math.floor(filter.offset/20)+1}</span><button class="case-mini" id="case-next" ${filter.offset+20>=data.total?'disabled':''}>下一页</button></div></div>`;
      bindFilters();bindCardActions(container,items);
      if(tab==='cases')bindOrdering(container);
      document.getElementById('case-empty-new')?.addEventListener('click',()=>editCase());
      document.getElementById('case-prev').onclick=()=>{filter.offset=Math.max(0,filter.offset-20);loadLibrary();};
      document.getElementById('case-next').onclick=()=>{filter.offset+=20;loadLibrary();};paintIcons();
    }catch(error){if(seq===libraryToken){container.innerHTML=libraryHeader()+errorBox(error);bindFilters();document.getElementById('case-retry').onclick=loadLibrary;}}
  }
  function bindFilters(){
    document.querySelectorAll('[data-case-layout]').forEach(el=>el.onclick=()=>{layout=el.dataset.caseLayout;try{localStorage.setItem('case-library-layout',layout);}catch(_){}loadLibrary();});
    document.querySelectorAll('[data-case-tab]').forEach(el=>el.onclick=()=>{tab=el.dataset.caseTab;filter.offset=0;loadLibrary();});
    document.getElementById('case-filter').onsubmit=event=>{event.preventDefault();filter={q:document.getElementById('case-search').value.trim(),system:M.scopeSystem,status:document.getElementById('case-status-filter').value,offset:0};loadLibrary();};
  }
  function deleteButton(c,compact=false){const active=c.active_run_id||['running','queued'].includes(c.status);return `<button type="button" class="${compact?'case-delete':'case-mini case-danger'}" data-case-delete="${esc(c.id)}" aria-label="删除案例：${esc(c.name)}" title="${active?'计算完成后可删除':'删除案例及其全部计算记录'}" ${active?'disabled':''}>${ico('trash-2')}${compact?'删除':'删除案例'}</button>`;}
  function orderControls(c){const n=neighbors[c.id]||{};return `<div class="case-order-controls"><button type="button" class="case-drag" draggable="${!ordering}" data-case-drag="${esc(c.id)}" title="拖动调整位置；也可用键盘上下方向键" aria-label="拖动调整顺序：${esc(c.name)}" ${ordering?'disabled':''}>${ico('grip-vertical')}</button><button type="button" data-case-sort-id="${esc(c.id)}" data-case-shift="up" title="上移" aria-label="上移案例：${esc(c.name)}" ${ordering||!n.previous_id?'disabled':''}>${ico('arrow-up')}</button><button type="button" data-case-sort-id="${esc(c.id)}" data-case-shift="down" title="下移" aria-label="下移案例：${esc(c.name)}" ${ordering||!n.next_id?'disabled':''}>${ico('arrow-down')}</button></div>`;}
  function card(c){return `<article class="case-card" data-case-item data-case-id="${esc(c.id)}"><div class="case-card-top"><span class="case-system">${ico(systemIcon(c.system))}${esc(systemName(c.system))}</span><div class="case-card-tools">${badge(c.status)}${deleteButton(c,true)}</div></div><h2>${esc(c.name)}</h2><p class="case-region">${esc(c.region||'尚未填写评估区域')}</p><div class="case-card-stats"><div><span>计算记录</span><strong>${Number(c.run_count)||0}<small> 次</small></strong></div><div><span>最近更新</span><strong class="case-date">${esc(time(c.updated_at))}</strong></div></div>${c.description?`<p class="case-description">${esc(c.description)}</p>`:''}<div class="case-card-actions"><button class="case-primary" data-case-open="${esc(c.id)}">${c.status==='archived'?'查看案例':'进入案例'}${ico('arrow-up-right')}</button><button class="case-mini" data-case-history="${esc(c.id)}">运行历史</button><button class="case-more" data-case-edit="${esc(c.id)}" aria-label="编辑 ${esc(c.name)}" ${c.status==='archived'?'disabled':''}>${ico('pencil')}</button></div><div class="case-card-position"><span>调整位置</span>${orderControls(c)}</div></article>`;}
  function caseTable(items){return `<div class="case-table-scroll" tabindex="0" role="region" aria-label="案例列表，可横向滚动"><table class="case-table"><thead><tr><th scope="col">调整位置</th><th scope="col">案例名称 / 区域</th><th scope="col">工程系统</th><th scope="col">状态</th><th scope="col">计算记录</th><th scope="col">最近更新</th><th scope="col">操作</th></tr></thead><tbody>${items.map(c=>`<tr data-case-item data-case-id="${esc(c.id)}"><td>${orderControls(c)}</td><td class="case-table-name"><strong>${esc(c.name)}</strong><span>${esc(c.region||'尚未填写评估区域')}</span></td><td><span class="case-system">${esc(systemName(c.system))}</span></td><td>${badge(c.status)}</td><td>${Number(c.run_count)||0} 次</td><td class="case-table-date">${esc(time(c.updated_at))}</td><td><div class="case-table-actions"><button class="case-primary" data-case-open="${esc(c.id)}">${c.status==='archived'?'查看案例':'进入案例'}</button><button class="case-mini" data-case-history="${esc(c.id)}">运行历史</button><button class="case-more" data-case-edit="${esc(c.id)}" aria-label="编辑 ${esc(c.name)}" ${c.status==='archived'?'disabled':''}>${ico('pencil')}</button>${deleteButton(c,true)}</div></td></tr>`).join('')}</tbody></table></div>`;}
  function orderStatus(text,error=false){const el=document.getElementById('case-order-status');if(el){el.textContent=text;el.classList.toggle('case-error-text',error);}}
  async function moveCase(id,target,placement){
    if(ordering||!target||id===target)return;
    ordering=true;orderStatus('正在保存顺序…');
    document.querySelectorAll('[data-case-shift],[data-case-drag]').forEach(el=>{el.disabled=true;el.draggable=false;});
    try{await api('/api/cases/reorder','POST',{case_id:id,target_id:target,placement});ordering=false;await loadLibrary();orderStatus('顺序已保存');}
    catch(error){ordering=false;bindOrdering(document.getElementById('case-content'));orderStatus(error.message,true);}
  }
  function shiftCase(id,direction){const n=neighbors[id]||{};return moveCase(id,direction==='up'?n.previous_id:n.next_id,direction==='up'?'before':'after');}
  function clearDropMarks(){document.querySelectorAll('.case-drop-before,.case-drop-after').forEach(el=>el.classList.remove('case-drop-before','case-drop-after'));}
  function bindOrdering(container){
    if(!container)return;
    container.querySelectorAll('[data-case-shift]').forEach(el=>{const n=neighbors[el.dataset.caseSortId]||{};el.disabled=ordering||!(el.dataset.caseShift==='up'?n.previous_id:n.next_id);el.onclick=()=>shiftCase(el.dataset.caseSortId,el.dataset.caseShift);});
    container.querySelectorAll('[data-case-drag]').forEach(el=>{
      el.disabled=ordering;el.draggable=!ordering;
      el.onkeydown=event=>{if(['ArrowUp','ArrowDown'].includes(event.key)){event.preventDefault();shiftCase(el.dataset.caseDrag,event.key==='ArrowUp'?'up':'down');}};
      el.ondragstart=event=>{if(ordering){event.preventDefault();return;}draggingId=el.dataset.caseDrag;event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',draggingId);el.closest('[data-case-item]').classList.add('case-dragging');};
      el.ondragend=()=>{draggingId='';clearDropMarks();container.querySelectorAll('.case-dragging').forEach(node=>node.classList.remove('case-dragging'));};
    });
    container.querySelectorAll('[data-case-item]').forEach(el=>{
      const placement=event=>event.clientY<el.getBoundingClientRect().top+el.getBoundingClientRect().height/2?'before':'after';
      el.ondragover=event=>{if(ordering||!draggingId||draggingId===el.dataset.caseId)return;event.preventDefault();event.dataTransfer.dropEffect='move';clearDropMarks();el.classList.add('case-drop-'+placement(event));};
      el.ondragleave=event=>{if(!el.contains(event.relatedTarget))el.classList.remove('case-drop-before','case-drop-after');};
      el.ondrop=event=>{event.preventDefault();clearDropMarks();if(draggingId&&libraryItems.some(c=>c.id===draggingId))moveCase(draggingId,el.dataset.caseId,placement(event));};
    });
  }
  function bindCardActions(container,items){
    container.querySelectorAll('[data-case-open]').forEach(el=>el.onclick=()=>M.navigate(el.dataset.caseOpen,null,'input',items.find(c=>c.id===el.dataset.caseOpen)?.system||M.scopeSystem));
    container.querySelectorAll('[data-case-history]').forEach(el=>el.onclick=()=>{detail=el.dataset.caseHistory;loadDetail(detail);});
    container.querySelectorAll('[data-case-edit]').forEach(el=>el.onclick=()=>editCase(items.find(c=>c.id===el.dataset.caseEdit)));
    container.querySelectorAll('[data-case-delete]').forEach(el=>el.onclick=()=>deleteCase(items.find(c=>c.id===el.dataset.caseDelete)));
    container.querySelectorAll('[data-run-view]').forEach(el=>el.onclick=()=>M.navigate(el.dataset.caseId,el.dataset.runView,'analysis',el.dataset.runSystem||M.scopeSystem));
  }
  function safeLink(url){return typeof url==='string' && /^\/api\/(?:(?:road|buildings)\/)?jobs\/[a-f0-9]{32}\/download\/[a-z0-9.-]+$/.test(url)?url:null;}
  function artifactLinks(run){const assessmentUrls=new Set((run.assessments||[]).flatMap(a=>[a.report_url,a.json_url]));return (run.artifacts||[]).filter(a=>safeLink(a.url)&&!assessmentUrls.has(a.url)).map(a=>`<a class="case-download" href="${esc(a.url)}" download>${esc(a.name==='result.json'?'结果 JSON':a.name==='samples.csv'?'样本 CSV':a.name)}</a>`).join('');}
  function runSummary(run){const r=run.request_summary||{},method=run.summary?.hospital_function_method??r.hospital_function_method??'simplified';return [run.system==='medical'?({simplified:'原医院故障树与恢复模型',resource_reorganization:'资源重组方法已移除 · 仅保留历史文件下载',unknown:'方法记录异常'}[method]||method):run.system==='buildings'?'地震动特征模型 · 等效损伤':'',r.samples!=null?(run.system==='buildings'?`${r.samples} 次特征抽样`:`${r.samples} 样本`):'',r.teams!=null?`${r.teams} 组队伍`:'',r.scenario_mode==='workbook'?'逐场点强度输入':r.pga_g!=null?`PGA ${r.pga_g}g`:run.system==='buildings'&&r.pga!=null?`PGA ${r.pga}g`:'',r.seed!=null?`种子 ${r.seed}`:''].filter(Boolean).join(' · ')||'历史配置';}
  function metrics(run){const s=run.summary||{};const rows=[[run.system==='buildings'?'原始损失比（最大项）':'功能损失',s.loss_mean,100,'%'],['完全恢复时间',s.recovery_days_mean,1,' 天'],['恢复面积',s.resilience_area_mean,1,'']].filter(([,v])=>typeof v==='number'&&Number.isFinite(v));return rows.length?`<div class="case-run-metrics">${rows.map(([name,v,factor,unit])=>`<span>${name}<strong>${(v*factor).toFixed(2)}${unit}</strong></span>`).join('')}</div>`:'';}
  function runsTable(items,caseId){
    if(!items.length)return '<div class="case-empty"><h2>还没有计算记录</h2><p>进入案例，完成数据接入后即可运行首次计算。</p></div>';
    return `<div class="case-run-list">${items.map(run=>`<article class="case-run"><div class="case-run-title"><div><strong>${esc(time(run.created_at))}</strong><code>${esc(run.id.slice(0,8))}</code></div>${badge(run.status)}</div><p>${esc(runSummary(run))}</p><div class="case-run-meta">${esc(systemName(run.system))} · ${esc(run.model_version||'版本未记录')} ${run.availability!=='current'?`<span class="case-legacy">${esc({legacy_readonly:'历史只读 · 原始文件可下载',needs_rerun:'暂无可用结果',corrupt:'记录异常'}[run.availability]||'只读记录')}</span>`:''}</div>${metrics(run)}<div class="case-run-actions">${caseId&&run.availability==='current'?`<button class="case-primary" data-run-view="${esc(run.id)}" data-case-id="${esc(caseId)}">查看本次计算</button>`:''}${artifactLinks(run)}</div>${assessmentList(run.assessments||[])}</article>`).join('')}</div>`;
  }
  function assessmentRuleLabel(c={}){return c.functionalLossTarget!=null?`3 级规则 · 功能目标 ${c.functionalLossTarget} / 费用目标 ${c.repairCostTarget} / 伤亡目标 ${c.casualtyTarget} / 恢复目标 ${c.recoveryTarget} 天`:`${Number(c.count)||'—'} 级规则 · 损失目标 ${c.lossTarget??'—'} / 恢复目标 ${c.recoveryTarget??'—'} 天`;}
  function assessmentList(items){if(!items.length)return '';return `<details class="case-assessments"><summary>评估与报告 · ${items.length} 次</summary>${items.map(a=>`<div><span>${esc(time(a.created_at))} · ${esc(assessmentRuleLabel(a.criteria))}</span><span>${safeLink(a.report_url)?`<a href="${esc(a.report_url)}" download>HTML 报告</a>`:''} ${safeLink(a.json_url)?`<a href="${esc(a.json_url)}" download>评估 JSON</a>`:''}</span></div>`).join('')}</details>`;}
  async function loadDetail(id){
    const seq=++libraryToken;const container=document.getElementById('case-content');if(!container)return;
    container.innerHTML='<div class="case-empty">正在读取运行历史…</div>';
    try{
      await M.flushDraft();
      const [c,data]=await Promise.all([api(`/api/cases/${id}`),api(`/api/cases/${id}/runs`)]);
      if(seq!==libraryToken||!document.getElementById('case-content'))return;
      container.innerHTML=`<button class="case-back" id="case-back">${ico('arrow-left')}返回案例列表</button><section class="case-detail"><div><span class="case-system">${esc(systemName(c.system))} ${badge(c.status)}</span><h2>${esc(c.name)}</h2><p>${esc(c.region||'未填写区域')}${c.description?' · '+esc(c.description):''}</p></div><div class="case-detail-actions"><button class="case-primary" data-case-open="${esc(c.id)}">进入工作台</button><button class="case-mini" id="case-copy">复制案例</button><button class="case-mini" id="case-edit" ${c.status==='archived'?'disabled':''}>编辑信息</button><button class="case-mini case-danger" id="case-archive" ${['archived','running'].includes(c.status)||c.active_run_id?'disabled':''}>归档</button>${deleteButton(c)}</div></section><div class="case-section-heading"><h2>运行历史</h2><span>每次计算独立保存 · 历史结果保留输入与参数</span></div>${runsTable(data.items||[],id)}`;
      document.getElementById('case-back').onclick=()=>{detail=null;loadLibrary();};
      document.getElementById('case-edit').onclick=()=>editCase(c);
      document.getElementById('case-copy').onclick=()=>editCase(c,true);
      document.getElementById('case-archive').onclick=()=>archiveCase(c);
      bindCardActions(container,[c]);paintIcons();
    }catch(error){container.innerHTML=`<button class="case-back" id="case-back">返回案例列表</button>${errorBox(error)}`;document.getElementById('case-back').onclick=()=>{detail=null;loadLibrary();};document.getElementById('case-retry').onclick=()=>loadDetail(id);}
  }
  function dialog(content){document.getElementById('case-dialog')?.remove();const el=document.createElement('dialog');el.id='case-dialog';el.className='case-dialog';el.innerHTML=content;document.body.append(el);el.addEventListener('close',()=>el.remove());el.querySelector('[data-close]').onclick=()=>el.close();el.showModal();return el;}
  function editCase(existing=null,copy=false){
    if(!supportsCases(M.scopeSystem))return;
    if(existing&&existing.system!==M.scopeSystem){alert('请先从上方选择该案例所属的系统。');return;}
    const isEdit=existing&&!copy;
    const selectedSystem=existing?.system||M.scopeSystem;
    const d=dialog(`<form id="case-form"><div class="case-dialog-heading"><h2>${copy?'复制案例':isEdit?'编辑案例信息':'新建计算案例'}</h2><button type="button" data-close aria-label="关闭">×</button></div><p class="case-note">${copy?'复制基础信息、输入数据和参数，计算记录从零开始。':`此案例归属${esc(systemName(selectedSystem))}，为这项工程建立独立的计算档案。`}</p><label>案例名称 <span>*</span><input name="name" required maxlength="100" value="${esc(copy?existing.name+'（副本）':existing?.name||'')}" placeholder="例如：杨浦区${selectedSystem==='road'?'道路交通':selectedSystem==='buildings'?'建筑群':'医疗'}系统韧性评估"></label><div class="case-form-pair"><label>工程系统<input value="${esc(systemName(selectedSystem))}" readonly aria-label="所属工程系统"></label><label>评估区域<input name="region" maxlength="200" value="${esc(existing?.region||'')}" placeholder="例如：上海市杨浦区"></label></div><label>备注<textarea name="description" rows="3" maxlength="2000" placeholder="说明工程范围、方案用途等">${esc(existing?.description||'')}</textarea></label><label>标签<input name="tags" maxlength="500" value="${esc((existing?.tags||[]).join('，'))}" placeholder="用逗号分隔，例如：基准方案，2026"></label><p id="case-form-error" class="case-error-text" role="alert"></p><div class="case-dialog-actions"><button class="case-primary" type="submit">${copy?'创建副本':isEdit?'保存修改':'创建案例'}</button></div></form>`);
    d.querySelector('form').onsubmit=async event=>{
      event.preventDefault();const f=event.target;const button=f.querySelector('[type=submit]');button.disabled=true;
      try{
        const fields=new FormData(f);
        const payload={name:fields.get('name').trim(),region:fields.get('region').trim(),description:fields.get('description').trim(),tags:fields.get('tags').split(/[,，]/).map(x=>x.trim()).filter(Boolean)};
        if(!existing)payload.system=selectedSystem;
        const matches=await api(`/api/cases?q=${encodeURIComponent(payload.name)}&system=${selectedSystem}&limit=100`);
        if((matches.items||[]).some(c=>c.name===payload.name&&(!isEdit||c.id!==existing.id))&&!confirm('已有同名案例，仍然保存这个名称？'))return;
        await M.flushDraft();
        const c=await api(copy?`/api/cases/${existing.id}/copy`:isEdit?`/api/cases/${existing.id}`:'/api/cases',isEdit?'PATCH':'POST',payload);
        if(M.current?.id===c.id)M.current=c;
        d.close();
        if(!isEdit){await M.navigate(c.id,null,'input',c.system);return;}
        detail=c.id;loadDetail(c.id);
      }catch(error){d.querySelector('#case-form-error').textContent=error.message;}finally{button.disabled=false;}
    };
  }
  function archiveCase(c){
    const d=dialog(`<div class="case-dialog-heading"><h2>归档案例</h2><button type="button" data-close aria-label="关闭">×</button></div><p>将“${esc(c.name)}”设为只读。已有数据、计算结果与报告继续保留。</p><p class="case-error-text" role="alert" id="case-archive-error"></p><div class="case-dialog-actions"><button class="case-primary" id="case-confirm-archive">确认归档</button></div>`);
    document.getElementById('case-confirm-archive').onclick=async event=>{event.target.disabled=true;try{await M.flushDraft();await api(`/api/cases/${c.id}/archive`,'POST',{});if(M.current?.id===c.id){M.current.status='archived';M.readOnly=true;}d.close();loadDetail(c.id);}catch(error){document.getElementById('case-archive-error').textContent=error.message;event.target.disabled=false;}};
  }
  function deleteCase(c){
    const d=dialog(`<div class="case-dialog-heading"><h2>删除案例</h2><button type="button" data-close aria-label="关闭">×</button></div><p>确定删除“<strong>${esc(c.name)}</strong>”吗？</p><p class="case-note">该案例及其全部计算记录、输入快照和评估报告将永久删除，无法撤销。</p><p class="case-error-text" role="alert" id="case-delete-error"></p><div class="case-dialog-actions"><button type="button" class="case-mini" id="case-cancel-delete">取消</button><button type="button" class="case-primary case-confirm-danger" id="case-confirm-delete">确认删除</button></div>`);
    d.setAttribute('aria-label','删除案例确认');
    d.querySelector('#case-cancel-delete').onclick=()=>d.close();
    d.querySelector('#case-cancel-delete').focus();
    d.querySelector('#case-confirm-delete').onclick=async event=>{
      const button=event.currentTarget;button.disabled=true;button.textContent='正在删除…';
      try{
        await M.flushDraft();
        await api(`/api/cases/${c.id}/delete`,'POST',{});
        d.close();detail=null;filter.offset=0;
        if(M.current?.id===c.id){M.current=null;M.initialRun=null;M.readOnly=false;const url=new URL(location.href);url.search='?view=cases';url.searchParams.set('system',M.scopeSystem);location.replace(url.href);return;}
        await loadLibrary();
      }catch(error){d.querySelector('#case-delete-error').textContent=error.message;button.disabled=false;button.textContent='确认删除';}
    };
  }
  window.addEventListener('beforeunload',event=>{if(pending||saveError||writesInFlight||inputLoading()){event.preventDefault();event.returnValue='';}});
})();
