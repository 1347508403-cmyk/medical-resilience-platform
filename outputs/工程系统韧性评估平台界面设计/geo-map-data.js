/* Geographic view adapters. Coordinates and analysis states always come from the selected dataset. */
(() => {
  'use strict';
  const colors = ['#21966b','#c7a327','#ee893b','#e55e42','#be3655'];
  const labels = ['基本完好','轻微破坏','中等破坏','严重破坏','完全破坏'];
  const numeric = value => value !== null && value !== undefined && String(value).trim() !== '' && Number.isFinite(Number(value));
  const valid = point => numeric(point.lon) && numeric(point.lat) && Math.abs(Number(point.lon)) <= 180 && Math.abs(Number(point.lat)) < 85.051129;
  const legend = () => labels.map((label,i) => ({label,color:colors[i]}));
  const coordinate = point => ({lon:Number(point.lon),lat:Number(point.lat)});

  function medical({metadata, dataset, scope='', scenario=0, analysis=false, damageById=new Map()}) {
    const nodes=(metadata.nodes || []).filter(valid).map(n => ({id:`demand:${n.id}`,...coordinate(n),label:String(n.id),color:'#258ac4',radius:3.5,
      popup:`人口需求点 ${n.id}\n人口：${n.population ?? '未提供'} 人`}));
    const facilities=(metadata.hospitals || []).filter(valid).map(h => {
      const damage=damageById.get(String(h.id));
      return {id:`hospital:${h.id}`,...coordinate(h),label:String(h.id),color:analysis ? (damage?.color || '#8a9aab') : '#1267d9',radius:8,
        popup:`${h.name || `医院 ${h.id}`}\n编号：${h.id}${analysis ? `\n最可能破坏状态：${damage?.summary || '无法判定'}` : ''}`};
    });
    const ids=new Set([...nodes,...facilities].map(n=>n.id)),edges=[];
    (metadata.nodes || []).forEach((n,i) => (metadata.hospitals || []).forEach((h,j) => {
      const time=metadata.travel_times?.[i]?.[j]?.[scenario];
      const source=`demand:${n.id}`,target=`hospital:${h.id}`;
      if (!numeric(time) || Number(time)<0 || Number(time)>25 || !ids.has(source) || !ids.has(target)) return;
      edges.push({id:`service:${n.id}:${h.id}`,source,target,color:'#218dc0',opacity:.30,weight:1.4,
        popup:`需求点 ${n.id} → ${h.name || `医院 ${h.id}`}\n通行时间：${Number(time).toFixed(1)} 分钟\n服务关系示意，不代表实际道路路径`});
    }));
    return {key:`medical:${scope}:${dataset}:${analysis?'analysis':'network'}:${scenario}`,kind:'medical',title:'医疗服务网络与地理底图',nodes,facilities,edges,
      localBasemap:dataset==='example',legend:analysis ? legend() : [{color:'#1267d9',label:'医院'},{color:'#258ac4',label:'人口需求点'},{color:'#218dc0',label:'≤25分钟服务关系'}],
      note:'点位来自当前工作簿的真实经纬度。服务连线表示通行时间≤25分钟的可达关系，不是道路中心线路由。'};
  }

  function road({metadata,dataset,scope='',analysis=false,lines=[]}) {
    const nodes=(metadata.nodes || []).filter(valid).map(n=>({id:String(n.id),...coordinate(n),label:String(n.id),color:'#185a89',radius:4,
      popup:`道路节点 ${n.id}${n.population!=null?`\n人口：${n.population} 人`:''}`}));
    const ids=new Set(nodes.map(n=>n.id)),states=new Map(lines.map(l=>[String(l.id),l.state]));
    const edges=(metadata.links || []).filter(l=>ids.has(String(l.source))&&ids.has(String(l.target))).map(l=>{
      const raw=states.get(String(l.id));
      const state=numeric(raw)&&Number.isInteger(Number(raw))&&Number(raw)>=0&&Number(raw)<=4 ? Number(raw) : null;
      return {id:String(l.id),source:String(l.source),target:String(l.target),color:analysis ? (state===null?'#8a9aab':colors[state]) : '#187bbb',weight:3,opacity:.92,
        popup:`线路 ${l.id} · 节点 ${l.source} → ${l.target}${analysis?`\n代表性随机场景：${state===null?'未提供状态':labels[state]}`:''}\n端点连接示意，不代表精确道路中心线`};
    });
    return {key:`road:${scope}:${dataset}:${analysis?'analysis':'input'}`,kind:'road',title:'道路网络与地理底图',nodes,edges,facilities:[],localBasemap:dataset==='example',
      legend:analysis ? legend() : [{color:'#187bbb',label:'道路连接'},{color:'#185a89',label:'路网节点'}],
      note:'节点按真实经纬度定位，线路按工作簿端点关系连接；未提供道路中心线几何，连线可能与弯曲街道不完全重合。'};
  }
  window.GeoMapData={medical,road};
})();
