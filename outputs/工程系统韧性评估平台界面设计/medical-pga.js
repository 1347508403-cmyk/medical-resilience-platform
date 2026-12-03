/* Spatial PGA polygons are display data, never floor PFA or fabricated values. */
(() => {
  let field=null, dataset=null;
  const esc=v=>String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  function draw(){
    const coords=field.features.flatMap(f=>f.geometry.coordinates.flat());
    const merc=([x,y])=>[x*Math.PI/180,Math.log(Math.tan(Math.PI/4+y*Math.PI/360))];
    const xy=coords.map(merc), xs=xy.map(p=>p[0]),ys=xy.map(p=>p[1]);
    const minx=Math.min(...xs),maxx=Math.max(...xs),miny=Math.min(...ys),maxy=Math.max(...ys);
    const scale=Math.min(800/(maxx-minx||1e-6),420/(maxy-miny||1e-6));
    const project=p=>{const [x,y]=merc(p);return [450+(x-(minx+maxx)/2)*scale,235-(y-(miny+maxy)/2)*scale];};
    const path=ring=>ring.map((p,i)=>(i?'L':'M')+project(p).join(',')).join('')+'Z';
    const values=field.features.map(f=>f.properties.pga_g),lo=Math.min(...values),hi=Math.max(...values);
    const color=v=>`hsl(${240-240*(hi===lo?.5:(v-lo)/(hi-lo))},80%,50%)`;
    const cells=field.features.map(f=>`<path d="${f.geometry.coordinates.map(path).join('')}" fill="${color(f.properties.pga_g)}" fill-rule="evenodd" opacity=".8"><title>PGA ${f.properties.pga_g} g</title></path>`).join('');
    const roads=(window.REAL_GEO_DATA?.basemap?.roads||[]).filter(f=>f.coords.some(p=>{const [x,y]=project(p);return x>=0&&x<=900&&y>=0&&y<=470;})).map(f=>`<path d="${f.coords.map((p,i)=>(i?'L':'M')+project(p).join(',')).join('')}"/>`).join('');
    return `<svg class="med-map" viewBox="0 0 900 530" aria-label="空间PGA场图" role="img"><defs><clipPath id="pga-clip"><rect width="900" height="470"/></clipPath><linearGradient id="pga-colors">${[0,.25,.5,.75,1].map(t=>`<stop offset="${t*100}%" stop-color="${color(lo+t*(hi-lo))}"/>`).join('')}</linearGradient></defs><rect width="900" height="530" fill="#f4f8fb"/><g clip-path="url(#pga-clip)">${cells}<g fill="none" stroke="#334155" stroke-width=".6" opacity=".3">${roads}</g></g><rect x="200" y="485" width="500" height="15" fill="url(#pga-colors)"/><text x="200" y="520" font-size="16">${lo.toFixed(3)} g</text><text x="650" y="520" font-size="16">${hi.toFixed(3)} g</text></svg><p class="med-note">情景：${esc(field.scenario)}<br>来源：${esc(field.source)}<br>WGS84 · PGA单位g · 原网格/分区值，不插值或外推。道路：© OpenStreetMap contributors / ODbL，杨浦本地快照。</p>`;
  }
  window.medicalPgaPanel=key=>{
    if(dataset!==key){dataset=key;field=null;}
    return `${field?draw():'<div class="med-empty"><div><b>尚未导入空间PGA场</b><br>当前医疗算例没有场地PGA空间网格。<br>导入后显示PGA分布与数值色标。</div></div>'}<div class="med-buttons"><button id="pga-upload">导入PGA场（GeoJSON）</button><input id="pga-file" type="file" accept=".geojson,.json" hidden></div><p id="pga-error" role="alert" class="med-error" hidden></p><p class="med-note">需提供WGS84 Polygon网格/分区；每个要素的pga_g为PGA值（g），顶层scenario为地震情景、source为数据来源。仅用于本次页面展示，不改变医疗EDP计算；刷新或更换工程后需重新导入。</p>`;
  };
  window.bindMedicalPga=refresh=>{
    const button=document.getElementById('pga-upload'),input=document.getElementById('pga-file');if(!button)return;
    button.onclick=()=>input.click();
    input.onchange=async()=>{
      const file=input.files[0];if(!file)return;
      try{
        if(file.size>1024*1024)throw Error('文件须小于1MB');
        const data=JSON.parse(await file.text());
        if(data.type!=='FeatureCollection'||!Array.isArray(data.features)||!data.features.length||data.features.length>5000)throw Error('须为含1–5000个Polygon的FeatureCollection');
        if(typeof data.scenario!=='string'||!data.scenario.trim()||typeof data.source!=='string'||!data.source.trim())throw Error('请填写scenario（情景）和source（来源）');
        if(data.crs&&!/4326|CRS84/.test(JSON.stringify(data.crs)))throw Error('须转换为WGS84经纬度');
        let total=0;
        for(const f of data.features){
          if(f.geometry?.type!=='Polygon'||typeof f.properties?.pga_g!=='number'||!Number.isFinite(f.properties.pga_g)||f.properties.pga_g<0||!Array.isArray(f.geometry.coordinates)||!f.geometry.coordinates.length)throw Error('网格须为Polygon，pga_g须为非负有限数');
          for(const ring of f.geometry.coordinates){
            if(!Array.isArray(ring)||ring.length<4||ring.some(p=>!Array.isArray(p)||!Number.isFinite(p[0])||!Number.isFinite(p[1])||Math.abs(p[0])>180||Math.abs(p[1])>85)||ring[0][0]!==ring.at(-1)[0]||ring[0][1]!==ring.at(-1)[1])throw Error('坐标须为有效WGS84闭合环');
            total+=ring.length;if(total>20000)throw Error('网格顶点不得超过20000');
          }
        }
        field=data;refresh();
      }catch(err){const out=document.getElementById('pga-error');out.hidden=false;out.textContent='导入失败：'+err.message;}
    };
  };
})();
