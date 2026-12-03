/* Resolve an assessment region to the bundled WGS84 administrative boundary. */
(() => {
  'use strict';
  const ROOT = 'data/admin-boundaries/';
  let catalogPromise;
  const geometries = new Map();
  const normalize = value => String(value||'').replace(/[\s,，/／·、>省]/g,'');
  const shortName = value => normalize(value).replace(/[市区县]$/,'');
  const validPoint = p => typeof p?.lon==='number' && typeof p?.lat==='number' && Number.isFinite(p.lon) && Number.isFinite(p.lat);
  function aliases(item) {
    const province=item.province||'',city=item.city||'',name=item.name||'';
    const values=[item.code];
    for(const n of [name,shortName(name)]){
      values.push(n);
      for(const c of [city,shortName(city)])values.push(c+n);
      for(const p of [province,shortName(province)]){
        values.push(p+n);
        for(const c of [city,shortName(city)])values.push(p+c+n);
      }
    }
    return new Set(values.map(normalize));
  }
  function matchRegion(entries,region) {
    const name=normalize(region);
    if(!name)return [];
    return entries.filter(item=>aliases(item).has(name));
  }
  function pointInRing(lon,lat,ring) {
    let inside=false;
    for(let i=0,j=ring.length-1;i<ring.length;j=i++){
      const [x,y]=ring[i],[xx,yy]=ring[j];
      const cross=(lon-x)*(yy-y)-(lat-y)*(xx-x);
      if(Math.abs(cross)<1e-12 && lon>=Math.min(x,xx) && lon<=Math.max(x,xx) && lat>=Math.min(y,yy) && lat<=Math.max(y,yy))return true;
      if((y>lat)!==(yy>lat) && lon<(xx-x)*(lat-y)/(yy-y)+x)inside=!inside;
    }
    return inside;
  }
  function contains(feature,point) {
    const geometry=feature?.geometry;
    const polygons=geometry?.type==='Polygon'?[geometry.coordinates]:geometry?.type==='MultiPolygon'?geometry.coordinates:[];
    return polygons.some(rings=>pointInRing(point.lon,point.lat,rings[0])&&!rings.slice(1).some(ring=>pointInRing(point.lon,point.lat,ring)));
  }
  async function read(file) {
    const response=await fetch(ROOT+file,{signal:AbortSignal.timeout(15000)});
    if(!response.ok)throw new Error('行政区边界文件读取失败，请重试。');
    return response.json();
  }
  function catalog() {
    if(!catalogPromise)catalogPromise=read('index.json').then(index=>{
      if(!Array.isArray(index?.entries||index?.regions||index?.boundaries))throw new Error('行政区目录无法读取。');
      return index;
    }).catch(error=>{catalogPromise=null;throw error;});
    return catalogPromise;
  }
  async function geometry(item,source) {
    if(!/^\d{6}$/.test(String(item.code)))throw new Error('行政区代码无效。');
    if(!geometries.has(item.code))geometries.set(item.code,read(`${item.code}.geojson`).then(feature=>{
      if(feature?.type!=='Feature'||!['Polygon','MultiPolygon'].includes(feature.geometry?.type))throw new Error('行政区边界格式无效。');
      return {...feature,properties:{...feature.properties,name:item.name,code:item.code,province:item.province,city:item.city,
        source:feature.properties?.source||source.source,year:feature.properties?.year||source.year}};
    }).catch(error=>{geometries.delete(item.code);throw error;}));
    return geometries.get(item.code);
  }
  async function resolve(region,points=[]) {
    const index=await catalog(),entries=index.entries||index.regions||index.boundaries;
    if(!Array.isArray(entries))throw new Error('行政区目录无法读取。');
    const positions=points.filter(validPoint);
    let candidates=matchRegion(entries,region);
    if(normalize(region) && !candidates.length)return {available:false,reason:`未找到“${region}”的区县边界，请在案例中心填写完整省市区县名称。`};
    if(!normalize(region)){
      if(!positions.length)return {available:false,reason:'请在案例中心填写评估区域，以匹配行政区边界。'};
      candidates=entries.filter(item=>{
        const b=item.bbox;
        return b?.length===4 && positions.filter(p=>p.lon>=b[0]&&p.lon<=b[2]&&p.lat>=b[1]&&p.lat<=b[3]).length/positions.length>=0.8;
      });
    }
    const values=await Promise.all(candidates.map(async item=>{
      const boundary=await geometry(item,index);
      return {boundary,inside:positions.filter(p=>contains(boundary,p)).length};
    }));
    let selected;
    if(normalize(region)&&values.length===1)selected=values[0];
    else {
      values.sort((a,b)=>b.inside-a.inside);
      if(values[0] && positions.length && values[0].inside/positions.length>=0.8 && (!values[1]||values[0].inside>values[1].inside))selected=values[0];
    }
    if(!selected)return {available:false,reason:'暂不能唯一确定行政区边界，请在案例中心填写完整省市区县名称。'};
    if(positions.length && !selected.inside)return {available:false,reason:'评估区域与输入点位不相符，请核对案例的行政区名称和经纬度。'};
    return {available:true,boundary:selected.boundary,inferred:!normalize(region),outsideCount:positions.length-selected.inside};
  }
  window.AdminBoundary=Object.freeze({resolve,helpers:Object.freeze({matchRegion,contains,pointInRing})});
})();
