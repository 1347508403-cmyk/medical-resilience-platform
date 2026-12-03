/* The supplied algorithm matches response-spectrum statistics by selection and scaling. */
(() => {
  'use strict';
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt=value=>value!==null&&value!==undefined&&Number.isFinite(Number(value))?Number(value).toPrecision(4):'—';
  const validId=value=>typeof value==='string'&&/^[a-zA-Z0-9_-]{1,100}$/.test(value);
  // Preserve a POST reply if its panel or case changes before the reply arrives.
  const submissions=new Map();
  const active=state=>state.posting||state.loading||['queued','running'].includes(state.job?.status);
  const labels={queued:'等待计算',running:'正在计算',completed:'计算结束',failed:'计算失败'};

  function screen({config={},readOnly=false,dataReady=false}={}) {
    const disabled=readOnly||!dataReady?'disabled':'';
    return `<section class="eq-card motion-ui" data-motion-ui data-readonly="${readOnly}" data-ready="${dataReady}">
      <div class="eq-card-heading"><h2>条件谱匹配选波与调幅</h2><span class="motion-badge">CB2008 · Python 移植版</span></div>
      <p class="eq-help">使用所提供选波算法的 Python 移植版，根据上方参数匹配记录组的反应谱均值与离散性；上传对应原始加速度记录后，生成实际调幅时程。</p>
      <div class="motion-step-title"><b>01</b><h3>运行条件谱匹配选波</h3></div>
      <div class="eq-actions"><button type="button" class="med-primary" data-motion="run" ${disabled}>运行选波与谱匹配</button><button type="button" class="med-secondary" data-motion="refresh-selection" ${validId(config.selection_job_id)?'':'disabled'}>刷新选波结果</button><small>任务在后台执行，可切换模块后回来查看。</small></div>
      <p class="motion-status" data-motion="selection-status" role="status" aria-live="polite"></p>
      <div data-motion="selection-result"></div>
      <div class="motion-step-title motion-step-divider"><b>02</b><h3>上传原始记录并调幅</h3></div>
      <p class="eq-help">使用与选波清单对应的 AT2，或含 <code>time_s,acc_g</code> / <code>time_s,acc_m_s2</code> 两列的 CSV。文件名须能对应清单；每次最多 30 个文件、合计 20 MB。谱元数据本身不含加速度时程。</p>
      <fieldset data-motion="scale-fields" disabled><div class="motion-upload-row"><label class="motion-file-label">原始加速度记录<input type="file" data-motion="files" multiple accept=".at2,.AT2,.csv,.CSV"></label><span data-motion="file-status" class="eq-help">尚未选择文件</span></div>
      <div class="eq-fields motion-scale-options"><label>调幅方式<select data-motion="mode"><option value="conditional">按条件谱 Sa(T₁) 系数调幅</option><option value="pga">按指定峰值 PGA 调幅</option></select></label><label>目标 PGA（g，仅 PGA 模式）<input type="number" data-motion="pga" min="0.000001" max="10" step="any" value="${esc(config.selection?.target_pga_g??.2)}" disabled></label></div>
      <p class="eq-help">条件谱模式使用本次选波系数。PGA 模式按原始记录的实测峰值计算系数，会改变条件谱匹配效果，结果中将重新核验反应谱。</p>
      <button type="button" class="med-primary" data-motion="scale">生成调幅时程</button></fieldset>
      <div class="eq-actions"><button type="button" class="med-secondary" data-motion="refresh-scale" ${validId(config.scale_job_id)?'':'disabled'}>刷新调幅结果</button></div>
      <p class="motion-status" data-motion="scale-status" role="status" aria-live="polite"></p><div data-motion="scale-result"></div>
      <p class="motion-footnote">输出为记录选择、反应谱统计匹配及加速度倍数调幅。楼层 EDP 仍需将时程输入相应结构模型后计算。</p>
    </section>`;
  }

  async function api(path,body) {
    const response=await fetch('/api/earthquake/motion-jobs'+path,{cache:'no-store',signal:AbortSignal.timeout(body===undefined?30000:120000),...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
    let value;try{value=await response.json();}catch(_){throw new Error('地震动任务接口尚未就绪，请重启平台服务后重试。');}
    if(!response.ok)throw new Error(value.error||value.message||`请求失败（${response.status}）`);
    return value;
  }

  function links(downloads={}) {
    const names={'records.csv':'选波记录 CSV','selected-records.csv':'选波记录 CSV','selection.json':'完整选波结果','scaled-records.zip':'下载调幅时程 ZIP','result.json':'完整结果 JSON'};
    return Object.entries(downloads).filter(([,url])=>typeof url==='string'&&!url.includes('..')&&/^\/api\/earthquake\/motion-jobs\/[a-zA-Z0-9_-]+\/[a-zA-Z0-9_./-]+\.(zip|csv|json|txt)$/.test(url))
      .map(([name,url])=>`<a href="${esc(url)}" download>${esc(names[url.split('/').at(-1)]||name)}</a>`).join('');
  }

  function spectrumPlot(periods,series,title,unit,logY=false) {
    if(!Array.isArray(periods)||periods.length<2)return '';
    const cleaned=series.map(s=>({...s,points:periods.map((t,i)=>[t,s.values?.[i]]).filter(([t,y])=>Number.isFinite(t)&&t>0&&Number.isFinite(y)&&(logY?y>0:y>=0))})).filter(s=>s.points.length>=2);
    if(!cleaned.length)return '';
    const points=cleaned.flatMap(s=>s.points),xs=points.map(p=>Math.log10(p[0])),ys=points.map(p=>logY?Math.log10(p[1]):p[1]);
    const xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=logY?Math.min(...ys)-.06:0,ymax=Math.max(...ys)+(logY?.06:Math.max(...ys)*.12||.1);
    const x=t=>58+(Math.log10(t)-xmin)/(xmax-xmin||1)*464,y=v=>211-((logY?Math.log10(v):v)-ymin)/(ymax-ymin||1)*171;
    const grid=Array.from({length:5},(_,i)=>{const fraction=i/4,value=ymin+(ymax-ymin)*fraction,yy=211-171*fraction;return `<path d="M58 ${yy}H522" stroke="#e2eaf4"/><text x="49" y="${yy+4}" text-anchor="end">${fmt(logY?10**value:value)}</text>`;}).join('');
    const ticks=Array.from({length:5},(_,i)=>{const t=10**(xmin+(xmax-xmin)*i/4);return `<text x="${x(t)}" y="232" text-anchor="middle">${fmt(t)}</text>`;}).join('');
    return `<figure class="motion-spectrum"><figcaption>${esc(title)}</figcaption><svg viewBox="0 0 560 265" role="img" aria-label="${esc(title)}"><text x="58" y="18">${esc(unit)}${logY?' · 对数刻度':''}</text>${grid}<path d="M58 35V211H522" fill="none" stroke="#a8bbd3"/>${cleaned.map(s=>`<polyline points="${s.points.map(p=>`${x(p[0]).toFixed(2)},${y(p[1]).toFixed(2)}`).join(' ')}" fill="none" stroke="${s.color}" stroke-width="2.5" ${s.dash?'stroke-dasharray="6 4"':''}/>`).join('')}${ticks}<text x="292" y="257" text-anchor="middle">周期 T（s）· 对数刻度</text></svg><div class="motion-legend">${cleaned.map(s=>`<span><i style="background:${s.color}"></i>${esc(s.label)}</span>`).join('')}</div></figure>`;
  }

  function charts(result,partial=false) {
    const r={...result,...(result.spectral_comparison||{})},periods=r.periods_s;
    const actualMedian=r.matched_median_sa_g||r.actual_median_sa_g||r.sample_median_sa_g,actualStd=r.matched_ln_std||r.actual_ln_std||r.sample_ln_std;
    const originals=(result.processed_records||[]).map(record=>record.original_sa_g).filter(values=>Array.isArray(values)&&values.length===periods?.length&&values.every(value=>Number.isFinite(value)&&value>0));
    const originalMedian=r.raw_median_sa_g||(originals.length?periods.map((_,i)=>Math.exp(originals.reduce((sum,values)=>sum+Math.log(values[i]),0)/originals.length)):null);
    const suffix=partial?'（已处理部分记录）':'';
    const actualLabel=result.processed_records?'实际调幅记录组':'匹配后记录组';
    return `<div class="motion-plots">${spectrumPlot(periods,[{label:'目标谱',values:r.target_median_sa_g,color:'#145fd1',dash:true},{label:actualLabel,values:actualMedian,color:'#0d947b'},{label:'调幅前记录组',values:originalMedian,color:'#a0adbd'}],`谱中位值对比${suffix}`,'Sa（g）',true)}${spectrumPlot(periods,[{label:'目标离散性',values:r.target_ln_std,color:'#145fd1',dash:true},{label:actualLabel,values:actualStd,color:'#0d947b'}],`对数谱标准差${suffix}`,'σ[ln Sa]')}</div>`;
  }

  function metrics(values={}) {
    const names={candidate_count:'谱库候选分量数',eligible_candidate_count:'满足筛选条件的候选数',initial_objective:'初选目标函数值',final_objective:'优化后目标函数值',mean_log_rmse:'对数谱均值 RMSE',mean_ln_sa_rmse:'对数谱均值 RMSE',median_log_rmse:'谱中位值对数 RMSE',ln_mean_rmse:'对数谱均值 RMSE',log_mean_rmse:'对数谱均值 RMSE',ln_std_rmse:'对数谱标准差 RMSE',std_rmse:'对数谱标准差 RMSE',log_std_rmse:'对数谱标准差 RMSE',mean_relative_error:'平均相对误差',max_relative_error:'最大相对误差',max_median_relative_error:'谱中位值最大相对误差'};
    return `<div class="motion-metrics">${Object.entries(values).filter(([key,value])=>names[key]&&Number.isFinite(value)).map(([key,value])=>`<div><small>${names[key]}</small><b>${key.endsWith('_count')?value:fmt(value)}</b></div>`).join('')}</div>${Number.isFinite(values.final_objective)?'<p class="eq-help">目标函数值用于比较本次初选和优化结果；工程验收仍需依据所选周期范围与误差要求。</p>':''}`;
  }

  function provenance(result) {
    const p=result.provenance;if(!p||typeof p!=='object')return '';
    const differences=Array.isArray(p.differences_from_matlab)?p.differences_from_matlab:[];
    return `<div class="motion-provenance"><p><b>本次实际运行环境：</b>${esc(p.runtime||'未记录')}<span>移植版本：<code>${esc(p.port_version||'未记录')}</code></span></p>${differences.length?`<details><summary>与原 MATLAB 程序的执行差异（${differences.length} 项）</summary><ul>${differences.map(item=>`<li>${esc(item)}</li>`).join('')}</ul></details>`:''}</div>`;
  }

  function recordTable(records,scaled=false) {
    if(!records?.length)return '';
    return `<div class="eq-table-scroll motion-record-table"><table><thead><tr><th>序号</th><th>原始记录文件</th><th>调幅系数</th>${scaled?'<th>原始 PGA（g）</th><th>调幅后 PGA（g）</th>':'<th>元数据索引</th>'}</tr></thead><tbody>${records.map((r,i)=>`<tr><td>${i+1}</td><td>${esc(r.filename||r.source_filename||r.name)}</td><td>${fmt(r.scale_factor??r.applied_scale_factor)}</td>${scaled?`<td>${fmt(r.original_pga_g??r.raw_pga_g)}</td><td>${fmt(r.scaled_pga_g??r.output_pga_g)}</td>`:`<td>${esc(r.record_index??'—')}</td>`}</tr>`).join('')}</tbody></table></div>`;
  }

  function resultMarkup(result,kind,datasetId,selectionId) {
    const outdated=result.dataset_id&&result.dataset_id!==datasetId;
    const priorSelection=kind==='scale'&&result.selection_job_id&&result.selection_job_id!==selectionId;
    const partial=kind==='scale'&&result.status!=='completed';
    const records=kind==='scale'?(result.processed_records||result.records||[]):result.records||[];
    const missing=result.missing_records||[];
    const banner=(outdated?'<p class="eq-notice">当前案例数据集已变更。以下是原数据集的存档结果，请重新选波后再调幅。</p>':'')+(priorSelection?'<p class="eq-notice">这是以前选波任务的调幅存档，与当前选波清单不同。请按当前清单重新上传并调幅。</p>':'');
    const summary=kind==='selection'?`已选出 ${records.length} 条记录，并计算与目标条件谱的匹配误差。原始加速度文件需在下方上传。`:
      result.status==='completed'&&result.waveforms_generated?`已生成 ${records.length} 条实际调幅时程，可下载后输入结构分析。`:
      records.length?`已生成 ${records.length} 条调幅时程；记录未齐，仅展示已处理部分的谱统计。`:'尚未生成调幅时程，请补齐下列原始记录后重试。';
    return `${banner}<p class="motion-result-summary">${esc(summary)}</p>${kind==='selection'?provenance(result):''}${charts(result,partial)}${metrics(result.metrics||result.spectral_comparison?.metrics||result.spectral_comparison)}${recordTable(records,kind==='scale')}
      ${missing.length?`<details class="motion-missing" open><summary>需补充的原始记录（${missing.length} 条）</summary><ul>${missing.map(r=>`<li><code>${esc(typeof r==='string'?r:r.filename||r.name||r.record_index)}</code>${typeof r==='object'&&r.reason?` · ${esc(r.reason)}`:''}</li>`).join('')}</ul></details>`:''}
      ${(result.invalid_records||[]).length?`<details class="motion-missing" open><summary>需要修正的记录（${result.invalid_records.length} 条）</summary><ul>${result.invalid_records.map(r=>`<li><code>${esc(r.filename||r.name)}</code> · ${esc(r.reason||'无法读取有效加速度时程')}</li>`).join('')}</ul></details>`:''}
      ${(result.unused_uploads||[]).length?`<p class="eq-help">未对应本次选波清单的上传文件：${result.unused_uploads.map(esc).join('、')}</p>`:''}
      ${(result.warnings||[]).length?`<ul class="motion-warnings">${result.warnings.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>`:''}<div class="eq-downloads">${links(result.downloads)}</div>`;
  }

  function readFile(file) {
    return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve({name:file.webkitRelativePath||file.name,content:String(reader.result).split(',')[1]});reader.onerror=()=>reject(new Error(`无法读取文件：${file.name}`));reader.readAsDataURL(file);});
  }

  async function bind({root,getConfig,saveConfig,getSelectionParameters}) {
    const host=root?.dataset?.motionUi!==undefined?root:root?.querySelector('[data-motion-ui]');if(!host)return;
    host._motionDispose?.();
    const caseId=window.CaseManager?.current?.id,readonly=host.dataset.readonly==='true',dataReady=host.dataset.ready==='true';
    const nodes=key=>host.querySelector(`[data-motion="${key}"]`);
    let connected=true;
    const sameCase=()=>window.CaseManager?.current?.id===caseId;
    const current=()=>connected&&host.isConnected&&sameCase();
    const dataset=()=>window.CaseManager?.current?.dataset_id;
    const states={selection:{job:null,result:null,timer:null,error:'',posting:false,loading:false,version:0},scale:{job:null,result:null,timer:null,error:'',posting:false,loading:false,version:0}};
    const compatible=()=>states.selection.result&&(!states.selection.result.dataset_id||states.selection.result.dataset_id===dataset());
    const canPost=()=>current()&&!readonly&&dataReady&&caseId&&!submissions.get(caseId)?.pending;
    function controls() {
      if(!current())return;
      nodes('run').disabled=!canPost()||active(states.selection)||active(states.scale);
      nodes('scale-fields').disabled=!canPost()||!dataset()||!compatible()||active(states.selection)||active(states.scale);
      nodes('pga').disabled=nodes('mode').value!=='pga';
      for(const kind of ['selection','scale'])nodes('refresh-'+kind).disabled=!validId(states[kind].job?.id||getConfig()[kind+'_job_id']);
    }
    function paint(kind) {
      if(!current())return;
      const state=states[kind],status=nodes(kind+'-status');
      const percent=Number(state.job?.progress),progress=Number.isFinite(percent)?` · ${Math.round(Math.min(100,Math.max(0,percent<=1?percent*100:percent)))}%`:'';
      status.textContent=state.error||(state.posting?'正在提交任务…':state.job?`${labels[state.job.status]||'任务状态'}${progress}${state.job.message?' · '+state.job.message:''}`:'');
      status.classList.toggle('is-error',Boolean(state.error)||state.job?.status==='failed');
      if(state.result)nodes(kind+'-result').innerHTML=resultMarkup(state.result,kind,dataset(),states.selection.job?.id||getConfig().selection_job_id);
      if(kind==='selection'&&states.scale.result)nodes('scale-result').innerHTML=resultMarkup(states.scale.result,'scale',dataset(),states.selection.job?.id||getConfig().selection_job_id);
      controls();
    }
    function assertScope(value) {
      if(value.case_id&&value.case_id!==caseId)throw new Error('任务归属与当前案例不一致，已停止显示该结果。');
    }
    async function poll(kind,id) {
      if(!current()||!validId(id))return;
      const state=states[kind],version=++state.version;
      clearTimeout(state.timer);state.timer=null;
      state.loading=true;paint(kind);
      try {
        const job=await api('/'+encodeURIComponent(id));if(!current()||state.version!==version)return;assertScope(job);
        state.job={...job,id};state.error='';
        if(job.status==='completed') {
          const result=await api('/'+encodeURIComponent(id)+'/result');if(!current()||state.version!==version)return;assertScope(result);
          state.result={...result,case_id:result.case_id||job.case_id,dataset_id:result.dataset_id||job.dataset_id};
        } else if(job.status==='failed')state.error=job.error||job.message||'任务失败，请核查参数后重新运行。';
        else state.timer=setTimeout(()=>poll(kind,id),1800);
      }catch(error){if(current()&&state.version===version)state.error=`读取任务失败：${error.message} 已提交的任务仍保留，可点击刷新重试。`;}
      if(state.version===version){state.loading=false;paint(kind);}
    }
    async function persist(patch) {
      // A quick module switch must not lose a job submitted for this same case.
      if(!sameCase())return;
      saveConfig({...getConfig(),...patch});
      await window.CaseManager?.flushDraft?.();
    }
    const unchanged=entry=>(getConfig()[entry.kind+'_job_id']||null)===entry.before&&(entry.kind!=='scale'||getConfig().selection_job_id===entry.selectionId);
    async function start(kind) {
      if(!canPost()||active(states.selection)||active(states.scale)||(kind==='scale'&&(!dataset()||!compatible())))return;
      const state=states[kind],originalDataset=dataset();let submitted=false;
      let finish;const entry={pending:true,kind,before:getConfig()[kind+'_job_id']||null,selectionId:getConfig().selection_job_id,patch:null,consumed:false,finished:new Promise(resolve=>finish=resolve)};
      submissions.set(caseId,entry);
      state.posting=true;state.error='';paint(kind);
      try {
        let parameters,files;
        if(kind==='selection')parameters=getSelectionParameters();
        else {
          const selected=Array.from(nodes('files').files||[]);
          if(!selected.length)throw new Error('请先选择本次选波清单对应的 AT2 或 CSV 原始记录。');
          if(selected.length>30)throw new Error('单次最多上传 30 个选中记录对应的文件。');
          if(selected.some(f=>!(/\.(at2|csv)$/i.test(f.name))))throw new Error('请选择 AT2 或含时间与明确加速度单位列的 CSV 文件。');
          if(selected.reduce((sum,f)=>sum+f.size,0)>20*1024*1024)throw new Error('单次上传原始记录请控制在 20 MB 内。');
          parameters={mode:nodes('mode').value};
          if(parameters.mode==='pga') {
            const target=Number(nodes('pga').value);
            if(!nodes('pga').reportValidity()||!Number.isFinite(target)||target<=0)throw new Error('请输入有效的正数目标 PGA（g）。');
            parameters.target_pga_g=target;
          }
          files=await Promise.all(selected.map(readFile));
        }
        await window.CaseManager?.flushDraft?.();
        if(!current())return;
        const submissionDataset=dataset();
        if(!submissionDataset)throw new Error('当前案例的数据集尚未保存，请在数据接入中加载并保存后重试。');
        if(originalDataset&&submissionDataset!==originalDataset)throw new Error('数据集已变更，请使用当前案例的数据重新提交。');
        const path=kind==='selection'?'':'/'+encodeURIComponent(states.selection.job.id)+'/scale';
        const job=await api(path,{case_id:caseId,dataset_id:submissionDataset,parameters,...(files?{files}:{})});
        assertScope(job);if(!validId(job.id))throw new Error('任务接口未返回有效任务编号。');
        entry.patch={[kind+'_job_id']:job.id,...(kind==='selection'?{scale_job_id:null}:{})};
        if(!sameCase())return;
        if(!unchanged(entry)){entry.consumed=true;state.error='已有更新的任务引用，本次任务未覆盖它。';return;}
        submitted=true;state.version++;clearTimeout(state.timer);state.job={...job,dataset_id:job.dataset_id||submissionDataset};state.result=null;nodes(kind+'-result').innerHTML='';
        if(kind==='selection'){states.scale.version++;clearTimeout(states.scale.timer);states.scale.job=null;states.scale.result=null;states.scale.error='';nodes('scale-result').innerHTML='';paint('scale');}
        await persist(entry.patch);entry.consumed=true;
        state.posting=false;paint(kind);
        await poll(kind,job.id);
      }catch(error){if(current())state.error=(submitted?'任务已提交，但保存引用失败；请刷新任务状态。':'')+error.message;}
      finally{entry.pending=false;finish();if(entry.consumed||!entry.patch)submissions.delete(caseId);state.posting=false;paint(kind);}
    }
    nodes('run').addEventListener('click',()=>start('selection'));
    nodes('scale').addEventListener('click',()=>start('scale'));
    nodes('mode').addEventListener('change',controls);
    nodes('files').addEventListener('change',()=>{if(current())nodes('file-status').textContent=`已选择 ${nodes('files').files?.length||0} 个文件`;});
    for(const kind of ['selection','scale'])nodes('refresh-'+kind).addEventListener('click',()=>poll(kind,states[kind].job?.id||getConfig()[kind+'_job_id']));
    host._motionDispose=()=>{connected=false;for(const state of Object.values(states)){state.version++;clearTimeout(state.timer);}};
    controls();
    const pending=submissions.get(caseId);
    if(pending?.pending){nodes(pending.kind+'-status').textContent='正在恢复刚提交的任务…';await pending.finished;}
    if(!current())return host._motionDispose;
    if(pending?.patch&&!pending.consumed&&!readonly&&unchanged(pending)){
      try{await persist(pending.patch);pending.consumed=true;submissions.delete(caseId);}catch(error){states[pending.kind].error='恢复任务引用失败：'+error.message;paint(pending.kind);}
    }
    if(pending?.patch&&!unchanged(pending)&&!pending.pending)submissions.delete(caseId);
    controls();
    await Promise.all(['selection','scale'].map(kind=>{const id=getConfig()[kind+'_job_id'];return validId(id)?poll(kind,id):undefined;}));
    return host._motionDispose;
  }
  window.MedicalMotionUI={screen,bind};
})();
