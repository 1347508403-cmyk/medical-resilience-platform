/* Read-only spatial summaries from the selected run's original capability samples. */
(() => {
  'use strict';
  const RADIUS = 25, SCALE = 1000;
  const COLORS = ['#c84942','#efa55d','#f2dc83','#85c9bd','#168c87'];
  const cache = new WeakMap(), pending = new Map(), modes = new Map(), boundaries = new Map();
  let sequence = 0;
  const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const number = value => typeof value === 'number' && Number.isFinite(value);
  const nonnegative = value => number(value) && value >= 0;
  const coordinate = p => number(p.lon) && number(p.lat) && Math.abs(p.lon)<=180 && Math.abs(p.lat)<85.051129;
  const pct = value => value == null ? '不适用' : `${(value*100).toFixed(1)}%`;
  const amount = value => (value*SCALE).toFixed(3);
  const unavailable = reason => ({available:false,reason});

  function compute(result, scenarioIndex=0) {
    if (!result) return unavailable('运行医疗模型后，展示该次运行的震后就医可达性。');
    if (result.model_version !== 'medical-faulttree-recovery-v7-joint-edp' || result.mode !== 'uncertain' || scenarioIndex !== 0)
      return unavailable('此运行缺少受支持的可达性计算快照，请使用当前医疗模型重新计算。');
    if (cache.has(result)) return cache.get(result);
    const meta=result.metadata, audit=result.audit, n=result.sample_count;
    if (!meta || !Array.isArray(meta.nodes) || !meta.nodes.length || !Array.isArray(meta.hospitals) || !meta.hospitals.length || !Number.isSafeInteger(n) || n<=0)
      return unavailable('此历史运行缺少人口点或样本信息，暂不能生成可达性热力图。');
    const nodes=meta.nodes, hospitals=meta.hospitals, times=meta.travel_times;
    const pre=audit?.weighted_pre, post=audit?.weighted_post;
    const unique = values => values.every(p=>p.id!=null) && new Set(values.map(p=>String(p.id))).size===values.length;
    if (!unique(nodes) || !unique(hospitals) || !nodes.every(p=>nonnegative(p.population)) ||
        !Array.isArray(pre) || pre.length!==hospitals.length || !pre.every(row=>Array.isArray(row)&&row.length===1&&nonnegative(row[0])) ||
        !Array.isArray(post) || post.length!==hospitals.length || !post.every(row=>Array.isArray(row)&&row.length===n&&row.every(nonnegative)))
      return unavailable('此运行的医院能力样本或人口数据不完整，无法可靠还原可达性。');
    if (!Array.isArray(times) || times.length!==nodes.length || !times.every(row=>Array.isArray(row)&&row.length===hospitals.length&&row.every(t=>Array.isArray(t)&&nonnegative(t[0]))))
      return unavailable('此运行的通行时间矩阵不完整，暂不能生成可达性热力图。');
    const means=post.map(row=>row.reduce((s,v)=>s+v,0)/n);
    const demand=hospitals.map((h,j)=>nodes.reduce((sum,p,i)=>sum+(times[i][j][0]<=RADIUS?p.population:0),0));
    const before=pre.map((row,j)=>demand[j]>0?row[0]/demand[j]:0);
    const after=means.map((value,j)=>demand[j]>0?value/demand[j]:0);
    const points=nodes.map((p,i)=>{
      let a=0,b=0,reachable=0;
      hospitals.forEach((h,j)=>{
        const t=times[i][j][0];
        if(t>RADIUS)return;
        reachable++;
        // Keep the source model's exact decay expression (no subtraction in numerator).
        const f=Math.exp(-0.5*(t/RADIUS)**2)/(1-Math.exp(-0.5));
        a+=f*before[j]; b+=f*after[j];
      });
      return {id:p.id,lon:p.lon,lat:p.lat,population:p.population,pre:a,post:b,ratio:a>0?b/a:null,reachableHospitals:reachable};
    });
    const totalPre=points.reduce((sum,p)=>sum+p.pre,0),totalPost=points.reduce((sum,p)=>sum+p.post,0);
    if(!Number.isFinite(totalPre)||!Number.isFinite(totalPost)||totalPre<=0)return unavailable('震前系统可达性为零或数据异常，无法归一化展示。');
    const value={available:true,points,totalPre,totalPost,systemRatio:totalPost/totalPre,sampleCount:n,invalidCoordinateCount:points.filter(p=>!coordinate(p)).length};
    cache.set(result,value);return value;
  }

  const metrics = {
    post:{title:'震后可达性',description:'震后初始 · 修复前 · 样本均值',unit:'2SFCA 可达性指数（×1000）'},
    pre:{title:'震前对照',description:'震前基准 · 与震后使用相同色标',unit:'2SFCA 可达性指数（×1000）'},
    ratio:{title:'可达性保有率',description:'震后均值 / 本点震前可达性',unit:'相对于震前'}
  };
  function colorFor(value, max) {
    if(value==null)return '#8b98a6';
    const t=Math.max(0,Math.min(1,value/(max||1)))*(COLORS.length-1),i=Math.min(COLORS.length-2,Math.floor(t)),f=t-i;
    const a=COLORS[i].match(/\w\w/g).map(v=>parseInt(v,16)),b=COLORS[i+1].match(/\w\w/g).map(v=>parseInt(v,16));
    return '#'+a.map((v,k)=>Math.round(v+(b[k]-v)*f).toString(16).padStart(2,'0')).join('');
  }
  function content(descriptor) {
    const {result,options,data,boundaryState}=descriptor,mode=modes.get(options.scope)||'post',metric=metrics[mode];
    const boundary=boundaryState.value?.available ? boundaryState.value.boundary : null;
    const boundaryName=boundary ? `${boundary.properties.city||boundary.properties.province||''}${boundary.properties.name}` : options.region||'输入区域';
    const boundaryStatus=boundary ? `显示范围：${boundaryName} · ${boundary.properties.year||''}年行政区边界` : boundaryState.status==='failed' ? boundaryState.reason : `正在加载${boundaryName}行政区边界…`;
    const valid=data.points.filter(coordinate),undefinedCount=data.points.filter(p=>p.ratio==null).length;
    const max=mode==='ratio'?Math.max(1,...data.points.map(p=>p.ratio||0)):Math.max(...data.points.map(p=>Math.max(p.pre,p.post)))*SCALE;
    const value=p=>mode==='ratio'?p.ratio:p[mode]*SCALE;
    const showValue=v=>mode==='ratio'?pct(v):Number(v).toFixed(3);
    const colorMeaning=mode==='ratio'?'可达性保有率':'可达性';
    const colorExplanation=mode==='ratio'
      ? '红色表示保有率低（相对震前损失较多），青绿色表示保有率高；不表示绝对可达性高低。灰色点震前为零，保有率不适用。'
      : '红色表示可达性低，青绿色表示可达性高。震前、震后共用同一数值色标，便于直接对照。';
    const chartPoints=valid.filter(p=>value(p)!=null).map(p=>({lon:p.lon,lat:p.lat,value:value(p)}));
    const missing=valid.filter(p=>value(p)==null);
    const map=window.PlatformMap?.markup({
      key:`medical-accessibility:${options.scope}:${options.scenario}:${boundary?.properties.code||'boundary-pending'}`,kind:'medical',title:'震后就医可达性热力图',showEdgesControl:false,
      nodes:valid.map(p=>({id:`demand:${p.id}`,lon:p.lon,lat:p.lat,label:String(p.id),radius:5,color:colorFor(value(p),max),
        popup:`人口需求点 ${p.id}\n人口：${p.population.toLocaleString('zh-CN')} 人\n震前可达性指数：${amount(p.pre)}（×1000）\n震后可达性指数：${amount(p.post)}（×1000）\n可达性保有率：${pct(p.ratio)}${p.ratio==null?'（震前为零）':''}\n25分钟内医院：${p.reachableHospitals} 家`})),
      facilities:result.metadata.hospitals.filter(coordinate).map(h=>({id:`hospital:${h.id}`,lon:h.lon,lat:h.lat,label:String(h.id),color:'#255789',radius:7,popup:`${h.name||h.id}\n医院 ${h.id}`})),edges:[],localBasemap:options.dataset==='example',
      heat:{points:chartPoints,min:0,max,colors:COLORS,label:`${metric.title} · ${metric.unit}`,minLabel:showValue(0)+`（${colorMeaning}低）`,maxLabel:showValue(max)+`（${colorMeaning}高）`,opacity:0.62,
        boundary,requireBoundary:true,boundaryStatus,
        note:boundary?`色面按${boundaryName}行政区边界裁切，区外不着色。沿用原空间插值方法，采样点覆盖之外为外推展示；请点击点位查看计算值。`:'行政区边界加载完成后显示区域色面。'},
      note:`25分钟服务范围 · ${data.sampleCount} 个样本 · 固定使用该次运行的通行时间。${missing.length?'灰色点震前可达性为零，保有率不适用；不参与保有率插值。':''}`
    })||'<div class="med-empty">地图组件未加载，请刷新页面。</div>';
    const unservedPopulation=data.points.filter(p=>p.pre===0).reduce((sum,p)=>sum+p.population,0);
    const rows=data.points.slice().sort((a,b)=>(a.ratio??Infinity)-(b.ratio??Infinity)).map(p=>`<tr><td>${esc(p.id)}</td><td>${p.population.toLocaleString('zh-CN')}</td><td>${amount(p.pre)}</td><td>${amount(p.post)}</td><td>${pct(p.ratio)}${p.ratio==null?'<br><small>震前为零</small>':''}</td><td>${p.reachableHospitals}</td></tr>`).join('');
    return `<div class="med-access-heading"><div><h2>震后就医可达性热力图</h2><p>${metric.description} · ${data.sampleCount} 个蒙特卡洛样本</p></div><span class="med-access-badge">25 分钟服务范围</span></div>
      <div class="med-access-boundary" role="status"><span>${esc(boundaryStatus)}</span>${boundaryState.status==='failed'?'<button type="button" data-boundary-retry>重试加载边界</button>':''}</div>
      <div class="med-access-metrics" role="group" aria-label="可达性展示指标">${Object.entries(metrics).map(([key,m])=>`<button type="button" data-access-metric="${key}" aria-pressed="${key===mode}" ${key===mode?'class="is-active"':''}>${m.title}</button>`).join('')}</div>
      <p class="med-access-color-key">${colorExplanation} 医院始终为蓝色。色面不透明度只调显示浓淡，不改变可达性。</p>
      <div class="med-access-layout"><div>${map}</div><aside class="med-access-summary"><div class="med-access-total"><span>区域可达性保有率</span><strong>${pct(data.systemRatio)}</strong><p>各需求点震后均值之和 / 震前之和</p></div><dl><div><dt>参与计算的人口需求点</dt><dd>${data.points.length} 个</dd></div><div><dt>震前可达性为零</dt><dd>${undefinedCount} 个</dd></div><div><dt>上述点位对应人口</dt><dd>${unservedPopulation.toLocaleString('zh-CN')} 人</dd></div></dl><p>${colorExplanation}</p><p>可达性同时考虑通行时间、医院救治能力和服务人口，不只由离最近医院的距离决定。</p><p>保有率比较同一点震前与震后；震前为零的点不计算保有率。</p>${boundary?`<p class="med-access-footnote">边界来源：${esc(boundary.properties.source||'本地区县边界数据')} · ${esc(boundary.properties.year)}。深色轮廓为行政区界。</p>`:''}${boundaryState.value?.outsideCount?`<p class="med-access-notice">${boundaryState.value.outsideCount} 个需求点位于区界外，仍保留原计算统计。</p>`:''}${data.invalidCoordinateCount?`<p class="med-access-notice">${data.invalidCoordinateCount} 个需求点缺少有效坐标，仅列入统计及明细。</p>`:''}<p class="med-access-footnote">此图展示修复开始前的资源可达性，采用医院 72 小时加权救治能力；不表示实时接诊人数。</p></aside></div>
      <details class="med-access-details"><summary>查看 ${data.points.length} 个人口需求点的可达性明细与计算口径</summary><p class="med-note">与现有两步移动搜索模型保持一致：医院能力除以25分钟范围内人口，再按原高斯时间衰减加总。通行时间和人口固定时，使用医院能力样本均值与逐样本计算可达性后取均值等价。震前／震后列均为2SFCA可达性指数×1000，仅为便于阅读的尺度换算，不代表实际接诊人数。保有率不适用的点列在最后。</p><div class="med-table-wrap"><table><thead><tr><th>需求点</th><th>人口</th><th>震前指数（×1000）</th><th>震后均值（×1000）</th><th>保有率</th><th>25分钟内医院</th></tr></thead><tbody>${rows}</tbody></table></div></details>`;
  }
  function markup(result,options={}) {
    const data=compute(result,options.scenario||0);
    if(!data.available)return `<section class="med-card med-accessibility"><h2>震后就医可达性热力图</h2><div class="med-empty">${esc(data.reason)}</div></section>`;
    const boundaryKey=`${options.scope||'current'}:${options.region||''}`;
    if(!boundaries.has(boundaryKey))boundaries.set(boundaryKey,{status:'idle',value:null,promise:null});
    const boundaryState=boundaries.get(boundaryKey);
    while(boundaries.size>48)boundaries.delete(boundaries.keys().next().value);
    const id=`medical-access-${++sequence}`,descriptor={result,options:{scope:'current',scenario:0,...options},data,boundaryState};
    pending.set(id,descriptor);while(pending.size>48)pending.delete(pending.keys().next().value);
    return `<section class="med-card med-accessibility" data-access-id="${id}">${content(descriptor)}</section>`;
  }
  function bindAll(root=document) {
    root.querySelectorAll('[data-access-id]').forEach(host=>{
      const descriptor=pending.get(host.dataset.accessId);if(!descriptor)return;
      pending.delete(host.dataset.accessId);
      const paint=()=>{if(!host.isConnected)return;host.innerHTML=content(descriptor);window.PlatformMap?.bindAll(host);window.lucide?.createIcons();};
      const loadBoundary=()=>{
        const state=descriptor.boundaryState;
        if(!state.promise){
          state.status='loading';
          state.promise=(window.AdminBoundary?window.AdminBoundary.resolve(descriptor.options.region,descriptor.data.points):Promise.reject(new Error('边界组件未加载，请刷新页面。')))
            .then(value=>{state.value=value;state.status=value.available?'ready':'failed';state.reason=value.reason||'';})
            .catch(error=>{state.status='failed';state.reason=error.message||'行政区边界读取失败，请重试。';});
        }
        state.promise.then(paint);
      };
      host.addEventListener('click',event=>{
        if(event.target.closest('[data-boundary-retry]')){descriptor.boundaryState.promise=null;descriptor.boundaryState.status='loading';paint();loadBoundary();return;}
        const button=event.target.closest('[data-access-metric]');if(!button||!host.contains(button))return;
        const mode=button.dataset.accessMetric;if(!metrics[mode])return;
        modes.set(descriptor.options.scope,mode);while(modes.size>48)modes.delete(modes.keys().next().value);
        paint();
        host.querySelector(`[data-access-metric="${mode}"]`)?.focus({preventScroll:true});
      });
      if(descriptor.boundaryState.status==='idle'||descriptor.boundaryState.status==='loading')loadBoundary();
    });
  }
  window.MedicalAccessibility=Object.freeze({compute,markup,bindAll});
})();
