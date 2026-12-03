/* Shared geographic views. Requires the bundled Leaflet 1.9.4 runtime. */
(() => {
  'use strict';
  const descriptors = new Map(), active = new Map(), savedViews = new Map();
  const MAX_VIEWS = 48, MAX_PENDING = 128;
  const PROVIDERS = ['osm', 'tdt-vector', 'tdt-satellite', 'local'];
  const OSM_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>';
  const TDT_ATTRIBUTION = '&copy; <a href="https://www.tianditu.gov.cn/" target="_blank" rel="noopener noreferrer">天地图</a>';
  let sequence = 0, localGeometry;
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const numeric = value => value !== null && value !== undefined && String(value).trim() !== '' && Number.isFinite(Number(value));
  const validPoint = point => point && numeric(point.lon) && numeric(point.lat) && Math.abs(Number(point.lon)) <= 180 && Math.abs(Number(point.lat)) < 85.051129;
  const clamp = (value, low, high, fallback) => numeric(value) ? Math.max(low, Math.min(high, Number(value))) : fallback;
  const color = (value, fallback = '#187bbb') => /^#[\da-f]{3,8}$/i.test(String(value)) ? String(value) : fallback;
  const sessionRead = key => { try { return window.sessionStorage.getItem(key); } catch (_) { return null; } };
  const sessionWrite = (key, value) => { try { window.sessionStorage.setItem(key, value); } catch (_) { /* Private/file contexts may disable storage. */ } };
  const getKey = () => String(window.PLATFORM_MAP_CONFIG?.tiandituKey || sessionRead('platform-map-tianditu-key') || '').trim();
  const validKey = key => /^[a-z\d_-]{16,128}$/i.test(key);
  const HEAT_COLORS = ['#c84942','#efa55d','#f2dc83','#85c9bd','#168c87'];

  function normalizeBoundary(input) {
    if (!input || input.type !== 'Feature' || !['Polygon','MultiPolygon'].includes(input.geometry?.type)) return null;
    const geometry = input.geometry, polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
    if (!Array.isArray(polygons) || !polygons.length) return null;
    const result = [];
    for (const polygon of polygons) {
      if (!Array.isArray(polygon) || !polygon.length) return null;
      const rings = [];
      for (const ring of polygon) {
        if (!Array.isArray(ring) || ring.length < 4) return null;
        if (ring.some(pair => !Array.isArray(pair) || pair.length < 2 || !pair.slice(0,2).every(value => typeof value === 'number' && Number.isFinite(value)) || !validPoint({lon:pair[0],lat:pair[1]}))) return null;
        const first = ring[0], last = ring[ring.length-1];
        if (first[0] !== last[0] || first[1] !== last[1]) return null;
        // Translate before computing area to avoid cancellation for small geographic rings.
        const twiceArea = ring.slice(1).reduce((sum,pair,index) => sum+(ring[index][0]-first[0])*(pair[1]-first[1])-(pair[0]-first[0])*(ring[index][1]-first[1]),0);
        if (Math.abs(twiceArea) < 1e-14) return null;
        rings.push(ring.map(pair => [pair[0],pair[1]]));
      }
      result.push(rings);
    }
    return {type:'Feature',properties:{...(input.properties || {})},geometry:{type:geometry.type,coordinates:geometry.type === 'Polygon' ? result[0] : result}};
  }

  function boundaryPolygons(boundary) {
    if (!boundary) return [];
    return boundary.geometry.type === 'Polygon' ? [boundary.geometry.coordinates] : boundary.geometry.coordinates;
  }

  function coordinateBounds(polygons) {
    let west = Infinity, south = Infinity, east = -Infinity, north = -Infinity;
    for (const polygon of polygons) for (const ring of polygon) for (const [lon,lat] of ring) {
      west = Math.min(west,lon); south = Math.min(south,lat); east = Math.max(east,lon); north = Math.max(north,lat);
    }
    return Number.isFinite(west) ? [[south,west],[north,east]] : null;
  }

  function pointInRing(x,y,ring) {
    let inside = false;
    for (let i = 0, j = ring.length-1; i < ring.length; j = i++) {
      const a = ring[j], b = ring[i], cross = (b.x-a.x)*(y-a.y)-(b.y-a.y)*(x-a.x);
      if (Math.abs(cross) < 1e-10 && x >= Math.min(a.x,b.x) && x <= Math.max(a.x,b.x) && y >= Math.min(a.y,b.y) && y <= Math.max(a.y,b.y)) return true;
      if ((a.y > y) !== (b.y > y) && x < (b.x-a.x)*(y-a.y)/(b.y-a.y)+a.x) inside = !inside;
    }
    return inside;
  }

  function pointInPolygons(x,y,polygons) {
    return polygons.some(rings => pointInRing(x,y,rings[0]) && !rings.slice(1).some(ring => pointInRing(x,y,ring)));
  }

  function clipPolygons(context,polygons) {
    context.beginPath();
    for (const rings of polygons) for (const ring of rings) {
      ring.forEach((point,index) => index ? context.lineTo(point.x,point.y) : context.moveTo(point.x,point.y));
      context.closePath();
    }
    // The even-odd rule keeps holes transparent regardless of GeoJSON ring winding.
    context.clip('evenodd');
  }

  function normalizeHeat(input) {
    if (!input || typeof input !== 'object') return null;
    // Multiple demand records at the same location represent one measured location.
    const locations = new Map();
    for (const point of Array.isArray(input.points) ? input.points : []) {
      if (!validPoint(point) || !numeric(point.value)) continue;
      const lon = Number(point.lon), lat = Number(point.lat), key = `${lon},${lat}`;
      const item = locations.get(key) || {lon,lat,total:0,count:0};
      item.total += Number(point.value); item.count++; locations.set(key,item);
    }
    const points = [...locations.values()].map(p => ({lon:p.lon,lat:p.lat,value:p.total/p.count}));
    const min = numeric(input.min) ? Number(input.min) : 0;
    const max = numeric(input.max) && Number(input.max) > min ? Number(input.max) : points.reduce((value,point) => Math.max(value,point.value),min+1);
    const colors = (Array.isArray(input.colors) ? input.colors : []).filter(c => /^#[\da-f]{6}$/i.test(String(c)));
    const boundary = normalizeBoundary(input.boundary);
    return {...input,points,min,max,boundary,boundaryInvalid:Boolean(input.boundary && !boundary),requireBoundary:input.requireBoundary === true,colors:colors.length > 1 ? colors : HEAT_COLORS,opacity:clamp(input.opacity,0,1,0.62)};
  }

  function convexHull(points) {
    const sorted = points.slice().sort((a,b) => a.x-b.x || a.y-b.y);
    const unique = sorted.filter((point,index) => !index || point.x !== sorted[index-1].x || point.y !== sorted[index-1].y);
    if (unique.length < 3) return unique;
    const cross = (a,b,c) => (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x);
    const half = values => {
      const result = [];
      for (const point of values) {
        while (result.length > 1 && cross(result[result.length-2],result[result.length-1],point) <= 0) result.pop();
        result.push(point);
      }
      return result;
    };
    return half(unique).slice(0,-1).concat(half(unique.slice().reverse()).slice(0,-1));
  }

  function pointInHull(x,y,hull) {
    if (hull.length < 3) return false;
    let direction = 0;
    for (let i = 0; i < hull.length; i++) {
      const a = hull[i], b = hull[(i+1)%hull.length];
      const cross = (b.x-a.x)*(y-a.y)-(b.y-a.y)*(x-a.x);
      if (Math.abs(cross) < 1e-9) continue;
      const sign = Math.sign(cross);
      if (direction && sign !== direction) return false;
      direction = sign;
    }
    return true;
  }

  function interpolateValue(x,y,points) {
    let numerator = 0, denominator = 0, exact = 0, exactCount = 0;
    for (const point of points) {
      const distanceSquared = (x-point.x)**2 + (y-point.y)**2;
      if (distanceSquared < 1e-12) { exact += point.value; exactCount++; continue; }
      const weight = 1/distanceSquared;
      numerator += weight*point.value; denominator += weight;
    }
    return exactCount ? exact/exactCount : denominator ? numerator/denominator : null;
  }

  function heatColor(value,heat) {
    const t = clamp((value-heat.min)/(heat.max-heat.min),0,1,0)*(heat.colors.length-1);
    const index = Math.min(Math.floor(t),heat.colors.length-2), fraction = t-index;
    const rgb = hex => [1,3,5].map(offset => parseInt(hex.slice(offset,offset+2),16));
    const from = rgb(heat.colors[index]), to = rgb(heat.colors[index+1]);
    return from.map((channel,i) => Math.round(channel+(to[i]-channel)*fraction));
  }

  function heatGeometry(heat) {
    const points = heat.points.map(point => ({...point,x:point.lon,y:180/Math.PI*Math.log(Math.tan(Math.PI/4 + point.lat*Math.PI/360))}));
    const polygons = boundaryPolygons(heat.boundary).map(rings => rings.map(ring => ring.map(([lon,lat]) => ({lon,lat,x:lon,y:180/Math.PI*Math.log(Math.tan(Math.PI/4+lat*Math.PI/360))}))));
    return {points,hull:convexHull(points),polygons};
  }

  function heatAvailability(heat,geometry = heatGeometry(heat)) {
    if (heat.requireBoundary && !heat.boundary) return heat.boundaryInvalid ? 'invalid-boundary' : 'missing-boundary';
    if (!heat.points.length) return 'insufficient';
    return geometry.polygons.length || geometry.hull.length >= 3 ? 'ready' : 'insufficient';
  }

  const layerVisible = (preferences,name,heatAvailable) => Boolean(preferences[name] && (name !== 'labels' || preferences.nodes) && (name !== 'heat' || heatAvailable !== false));

  function normalize(spec = {}) {
    const seen = new Set();
    const pointList = values => (Array.isArray(values) ? values : []).filter(p => {
      if (!validPoint(p) || p.id === undefined || seen.has(String(p.id))) return false;
      seen.add(String(p.id)); return true;
    }).map(p => ({...p, id:String(p.id), lon:Number(p.lon), lat:Number(p.lat)}));
    const nodes = pointList(spec.nodes), facilities = pointList(spec.facilities);
    const edges = (Array.isArray(spec.edges) ? spec.edges : []).filter(e => e && seen.has(String(e.source)) && seen.has(String(e.target)))
      .map((e, i) => ({...e, id:String(e.id ?? i), source:String(e.source), target:String(e.target)}));
    return {...spec, key:String(spec.key || `map-${sequence}`), kind:spec.kind === 'medical' ? 'medical' : 'road', nodes, facilities, edges,heat:normalizeHeat(spec.heat)};
  }

  function tileSources(provider, key = '') {
    if (provider === 'osm') return [{url:'https://tile.openstreetmap.org/{z}/{x}/{y}.png', attribution:OSM_ATTRIBUTION, maxNativeZoom:19}];
    if (!provider.startsWith('tdt-') || !validKey(key)) return [];
    const layers = provider === 'tdt-satellite' ? ['img', 'cia'] : ['vec', 'cva'];
    return layers.map(layer => ({url:`https://t{s}.tianditu.gov.cn/${layer}_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=${layer}&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=${encodeURIComponent(key)}`, attribution:TDT_ATTRIBUTION, subdomains:'01234567', maxNativeZoom:18}));
  }

  function markup(input) {
    const id = `platform-geo-${++sequence}`, spec = normalize(input);
    descriptors.set(id, spec);
    while (descriptors.size > MAX_PENDING) descriptors.delete(descriptors.keys().next().value);
    const legend = (spec.legend || []).map(item => `<span><i style="background:${color(item.color)}"></i>${escape(item.label)}</span>`).join('');
    const boundary = spec.heat?.boundary, fitLabel = boundary ? '定位整个行政区域' : '定位全部网络点位';
    const defaultHeatNote = boundary ? '颜色按需求点数值平滑插值并按行政边界裁切；样点覆盖范围外为趋势外推。' : spec.heat?.requireBoundary ? '需要有效的行政区边界后显示区域热力面。' : '颜色按需求点数值平滑插值，仅展示有效需求点围成的范围。';
    const heatLegend = spec.heat ? `<div class="geo-map-heat-legend"><div class="geo-map-heat-legend-heading"><strong>${escape(spec.heat.label || '区域数值分布')}</strong><span class="geo-map-heat-status" role="status" aria-live="polite"></span></div><div class="geo-map-heat-ramp" style="background:linear-gradient(90deg,${spec.heat.colors.join(',')})" aria-hidden="true"></div><div class="geo-map-heat-endpoints"><span>${escape(spec.heat.minLabel ?? spec.heat.min)}</span><span>${escape(spec.heat.maxLabel ?? spec.heat.max)}</span></div><p>${escape(spec.heat.note || defaultHeatNote)} 点位弹窗中的计算值为准，连续色面用于空间趋势展示。</p></div>` : '';
    return `<section class="geo-map" data-geo-id="${id}" data-map-kind="${spec.kind}" aria-label="${escape(spec.title || '真实地理网络地图')}">
      <div class="geo-map-toolbar"><label class="geo-map-provider-label">底图<select class="geo-map-provider" aria-label="选择地理底图"><option value="osm">OpenStreetMap 街道</option><option value="tdt-vector">天地图 · 街道</option><option value="tdt-satellite">天地图 · 影像</option><option value="local" ${spec.localBasemap ? '' : 'disabled'}>本地 OSM · 杨浦快照</option></select></label><div class="geo-map-actions"><button type="button" data-geo-action="fit" title="${fitLabel}" aria-label="${fitLabel}"><i data-lucide="locate-fixed" aria-hidden="true"></i></button><button type="button" data-geo-action="expand" aria-expanded="false" title="放大地图" aria-label="放大地图"><i data-lucide="maximize" aria-hidden="true"></i></button></div></div>
      <form class="geo-map-key-form" hidden><label>天地图 Key <input class="geo-map-key" type="password" autocomplete="off" spellcheck="false" aria-label="自己的天地图访问 Key" placeholder="输入自己的浏览器端 Key"></label><button type="submit">应用 Key</button><span>仅在本次浏览器会话保存</span></form>
      <div class="geo-map-layerbar">${spec.showEdgesControl === false ? '' : '<label><input type="checkbox" data-geo-layer="edges" checked>连线</label>'}${spec.heat ? '<label><input type="checkbox" data-geo-layer="heat" checked>热力</label>' : ''}${boundary ? '<label class="geo-map-boundary-control"><input type="checkbox" data-geo-layer="boundary" checked>边界</label>' : ''}<label><input type="checkbox" data-geo-layer="nodes" checked>节点</label><label><input type="checkbox" data-geo-layer="labels" checked>标注</label>${spec.heat ? `<label class="geo-map-heat-opacity" title="只调整色面显示浓淡：0%完全透明，100%不透明；不改变计算值。">色面不透明度<input type="range" min="0" max="100" value="${Math.round(spec.heat.opacity*100)}" aria-label="色面不透明度（仅影响显示）"><output>${Math.round(spec.heat.opacity*100)}%</output><span class="geo-map-opacity-hint">仅影响显示</span></label>` : ''}<label class="geo-map-opacity">底图强度<input type="range" min="15" max="100" value="85" aria-label="底图显示强度"><output>85%</output></label></div>
      <div class="geo-map-stage"><div class="geo-map-canvas" id="${id}" tabindex="0" role="region" aria-label="${escape(spec.title || '交互式地理网络地图')}，可拖动平移并使用加减号缩放"></div><div class="geo-map-north" aria-label="北向"><b>N</b><span>▲</span></div><div class="geo-map-summary">${spec.heat ? `<b>${spec.nodes.length}</b> 需求点 <span>·</span> <b>${spec.facilities.length}</b> ${escape(spec.facilitiesLabel||'医院')}` : `<b>${spec.nodes.length + spec.facilities.length}</b> 点位 <span>·</span> <b>${spec.edges.length}</b> 连线`}</div></div>
      <div class="geo-map-statusbar"><span class="geo-map-status" role="status" aria-live="polite">正在初始化地图…</span><button type="button" data-geo-action="fallback" hidden>使用杨浦离线快照</button><button type="button" data-geo-action="retry" hidden>重试底图</button></div>
      ${heatLegend}${legend ? `<div class="geo-map-legend">${legend}</div>` : ''}<p class="geo-map-note">${escape(spec.note || '点位按输入数据中的真实经纬度定位。')}${boundary ? `<span class="geo-map-boundary-note">行政边界：${escape(boundary.properties.name || '当前区域')}${boundary.properties.source ? ` · ${escape(boundary.properties.source)}` : ''}${boundary.properties.year ? ` · ${escape(boundary.properties.year)}` : ''}</span>` : ''}<span class="geo-map-coordinate-note">WGS84 经纬度 · Web Mercator 地图投影</span></p>
    </section>`;
  }

  function snapshotGeometry() {
    const source = window.REAL_GEO_DATA?.basemap;
    if (localGeometry?.source === source) return localGeometry;
    const clean = values => (values || []).map(feature => (feature.coords || []).filter(pair => Array.isArray(pair) && validPoint({lon:pair[0],lat:pair[1]})).map(pair => [Number(pair[1]), Number(pair[0])])).filter(coords => coords.length > 1);
    const roads = clean(source?.roads), buildings = clean(source?.buildings);
    let south = Infinity, west = Infinity, north = -Infinity, east = -Infinity;
    for (const shape of [...roads, ...buildings]) for (const [lat, lon] of shape) {
      south = Math.min(south, lat); north = Math.max(north, lat); west = Math.min(west, lon); east = Math.max(east, lon);
    }
    localGeometry = {source, roads, buildings, bounds:roads.length || buildings.length ? [[south,west],[north,east]] : null};
    return localGeometry;
  }

  function remember(record) {
    if (!record.map || record.disposed) return;
    const center = record.map.getCenter();
    const state = {...record.preferences, center:[center.lat,center.lng], zoom:record.map.getZoom(),boundaryViewKey:record.boundaryViewKey};
    savedViews.delete(record.spec.key); savedViews.set(record.spec.key, state);
    while (savedViews.size > MAX_VIEWS) savedViews.delete(savedViews.keys().next().value);
  }

  function setStatus(record, text, tone = '', fallback = false, retry = false) {
    if (record.disposed) return;
    const status = record.el.querySelector('.geo-map-status');
    status.textContent = text; status.dataset.tone = tone;
    record.el.querySelector('[data-geo-action="fallback"]').hidden = !(fallback && record.spec.localBasemap && snapshotGeometry().bounds);
    record.el.querySelector('[data-geo-action="retry"]').hidden = !retry;
  }

  function savePreference(record) {
    sessionWrite('platform-map-provider', record.preferences.provider);
    remember(record);
  }

  function localStatus(record) {
    const geometry = snapshotGeometry();
    if (!geometry.bounds) return setStatus(record, '杨浦本地底图文件未加载；当前仅显示输入点位与连线。', 'warning');
    const intersects = record.map.getBounds().intersects(geometry.bounds);
    const date = window.REAL_GEO_DATA?.metadata?.osmRetrieved || '本地';
    setStatus(record, intersects ? `已显示杨浦 OSM 快照（${date}）；仅覆盖已保存道路与建筑，范围外无底图。` : '当前视野超出杨浦快照范围；仍按真实坐标显示网络，可切换在线底图。', intersects ? '' : 'warning');
  }

  function changeProvider(record, requested) {
    const {map, el, preferences} = record, L = window.L;
    const provider = PROVIDERS.includes(requested) && (requested !== 'local' || record.spec.localBasemap) ? requested : 'osm';
    preferences.provider = provider; savePreference(record);
    el.querySelector('.geo-map-provider').value = provider;
    el.querySelector('.geo-map-key-form').hidden = !provider.startsWith('tdt-');
    el.querySelector('.geo-map-key').value = getKey();
    clearTimeout(record.tileTimer); record.generation++;
    for (const layer of record.baseLayers) { layer.off(); map.removeLayer(layer); }
    record.baseLayers = [];
    map.attributionControl.removeAttribution(OSM_ATTRIBUTION);
    map.attributionControl.removeAttribution(TDT_ATTRIBUTION);
    if (record.localAttribution) { map.attributionControl.removeAttribution(record.localAttribution); record.localAttribution = null; }
    map.getPane('geo-basemap').style.opacity = String(preferences.opacity);
    el.dataset.provider = provider;
    el.dataset.activeProvider = provider;
    if (!record.spec.nodes.length && !record.spec.facilities.length) {
      el.dataset.activeProvider = 'none';
      setStatus(record, '当前数据没有有效经纬度，无法定位网络；未请求在线底图。', 'warning');
      return;
    }
    if (provider === 'local') {
      const geometry = snapshotGeometry(), renderer = L.canvas({pane:'geo-basemap', padding:0.4});
      const group = L.layerGroup();
      geometry.buildings.forEach(coords => L.polygon(coords, {renderer,pane:'geo-basemap',interactive:false,color:'#cbd6df',weight:0.5,fillColor:'#e0e7eb',fillOpacity:0.78}).addTo(group));
      geometry.roads.forEach(coords => L.polyline(coords, {renderer,pane:'geo-basemap',interactive:false,color:'#aebdcc',weight:1.3,opacity:0.9}).addTo(group));
      group.addTo(map); record.baseLayers.push(group,renderer);
      map.attributionControl.addAttribution(OSM_ATTRIBUTION + ' · ODbL');
      record.localAttribution = OSM_ATTRIBUTION + ' · ODbL';
      localStatus(record); return;
    }
    const missingKey = provider.startsWith('tdt-') && !validKey(getKey());
    const sourceProvider = missingKey ? 'osm' : provider;
    const sources = tileSources(sourceProvider, getKey());
    const keyNotice = missingKey ? '天地图需要自己的访问 Key；当前继续显示 OpenStreetMap。' : '';
    el.dataset.activeProvider = sourceProvider;
    const generation = record.generation, tiles = new Map();
    let timedOut = false;
    const report = () => {
      if (record.disposed || generation !== record.generation) return;
      let loaded = 0, errors = 0, pending = 0;
      tiles.forEach(state => { if (state === 'loaded') loaded++; else if (state === 'error') errors++; else pending++; });
      const name = sourceProvider === 'osm' ? 'OpenStreetMap' : '天地图';
      if (pending && !timedOut) setStatus(record, `${keyNotice}${name} 底图加载中…${loaded ? ` 已加载 ${loaded} 块` : ''}${errors ? `，${errors} 块失败` : ''}`, errors || missingKey ? 'warning' : '', errors > 0, errors > 0);
      else if (errors || pending || !loaded) setStatus(record, `${keyNotice}${name} ${loaded ? '底图部分可用' : '底图暂不可用'}（${errors ? `${errors} 块失败` : '加载超时'}${pending ? `，${pending} 块待响应` : ''}）；网络点线仍按真实坐标显示。`, 'warning', true, true);
      else setStatus(record, `${keyNotice}${name} 底图已加载 · ${loaded} 块瓦片 · 点位与底图使用同一地理投影`, missingKey ? 'warning' : '');
    };
    const deadline = () => {
      clearTimeout(record.tileTimer);
      record.tileTimer = setTimeout(() => { timedOut = true; report(); }, 12000);
    };
    setStatus(record, `${keyNotice}${sourceProvider === 'osm' ? 'OpenStreetMap' : '天地图'} 底图加载中…`, missingKey ? 'warning' : '');
    sources.forEach(source => {
      const layer = L.tileLayer(source.url, {...source,pane:'geo-basemap',maxZoom:20,minZoom:1,keepBuffer:1,updateWhenIdle:true});
      layer.on('loading', () => { timedOut = false; deadline(); });
      layer.on('tileloadstart', event => { tiles.set(event.tile, 'pending'); report(); });
      layer.on('tileload', event => { tiles.set(event.tile, 'loaded'); report(); });
      layer.on('tileerror', event => { tiles.set(event.tile, 'error'); report(); });
      layer.on('tileunload', event => { tiles.delete(event.tile); });
      layer.on('load', report);
      record.baseLayers.push(layer); layer.addTo(map);
    });
    deadline();
  }

  function createHeatLayer(record) {
    const L = window.L, heat = record.spec.heat, geometry = heatGeometry(heat);
    const availability = heatAvailability(heat,geometry);
    record.heatAvailable = availability === 'ready';
    const message = record.el.querySelector('.geo-map-heat-status');
    if (!record.heatAvailable) {
      message.textContent = availability === 'missing-boundary' ? (heat.boundaryStatus || '尚未取得行政区边界，暂不显示热力面；仍可查看点位结果。') : availability === 'invalid-boundary' ? '行政区边界无效，暂不显示热力面；仍可查看点位结果。' : heat.boundary ? '当前指标没有有效需求点数值，暂不显示热力面。' : '有效需求点不足 3 个或共线，暂不能形成热力面；可查看点位结果。';
      message.dataset.tone = 'warning';
      record.el.dataset.heatState = availability;
      return L.layerGroup();
    }
    message.textContent = geometry.polygons.length ? `按${heat.boundary.properties.name || '当前区域'}行政边界裁切，区域内插值展示 · ${heat.points.length} 个有效需求点` : `${heat.points.length} 个有效需求点 · 仅在点位覆盖范围内插值`;
    record.el.dataset.heatState = 'ready';
    const Surface = L.Layer.extend({
      onAdd(map) {
        this._canvas = L.DomUtil.create('canvas','geo-map-heat-canvas leaflet-zoom-hide',map.getPane('geo-heat'));
        this._canvas.setAttribute('aria-hidden','true');
        this._buffer = document.createElement('canvas');
        this._schedule = () => {
          if (this._frame) return;
          this._frame = window.requestAnimationFrame(() => { this._frame = null; if (this._map && !record.disposed) this._draw(); });
        };
        map.on('moveend zoomend resize',this._schedule);
        this._schedule();
      },
      onRemove(map) {
        map.off('moveend zoomend resize',this._schedule);
        if (this._frame) window.cancelAnimationFrame(this._frame);
        this._frame = null;
        L.DomUtil.remove(this._canvas);
        this._canvas = null; this._buffer = null;
      },
      _draw() {
        const map = this._map, canvas = this._canvas, size = map.getSize();
        if (!canvas || !size.x || !size.y) return;
        const ratio = Math.min(window.devicePixelRatio || 1,2);
        L.DomUtil.setPosition(canvas,map.containerPointToLayerPoint([0,0]));
        canvas.style.width = `${size.x}px`; canvas.style.height = `${size.y}px`;
        canvas.width = Math.ceil(size.x*ratio); canvas.height = Math.ceil(size.y*ratio);
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        ctx.setTransform(ratio,0,0,ratio,0,0);
        const project = point => ({...map.latLngToContainerPoint([point.lat,point.lon]),value:point.value});
        const points = heat.points.map(project), polygons = geometry.polygons.length ? geometry.polygons.map(rings => rings.map(ring => ring.map(project))) : [[geometry.hull.map(project)]];
        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (const rings of polygons) for (const point of rings[0]) {
          minX = Math.min(minX,point.x); minY = Math.min(minY,point.y); maxX = Math.max(maxX,point.x); maxY = Math.max(maxY,point.y);
        }
        const left = Math.max(0,Math.floor(minX)), top = Math.max(0,Math.floor(minY));
        const right = Math.min(size.x,Math.ceil(maxX)), bottom = Math.min(size.y,Math.ceil(maxY));
        if (right <= left || bottom <= top) return;
        // Sample a bounded grid; canvas smoothing supplies continuous color between samples.
        // Each sample is an inverse-distance weighted VALUE, never a sum of point density.
        const budget = Math.max(1200,Math.min(28000,2000000/points.length));
        const step = Math.max(4,Math.sqrt((right-left)*(bottom-top)/budget));
        const columns = Math.max(2,Math.ceil((right-left)/step)), rows = Math.max(2,Math.ceil((bottom-top)/step));
        const buffer = this._buffer; buffer.width = columns; buffer.height = rows;
        const bufferContext = buffer.getContext('2d'); if (!bufferContext) return;
        const pixels = bufferContext.createImageData(columns,rows);
        for (let row = 0; row < rows; row++) for (let column = 0; column < columns; column++) {
          const x = left+(column+0.5)*(right-left)/columns, y = top+(row+0.5)*(bottom-top)/rows;
          const value = interpolateValue(x,y,points), rgb = heatColor(value,heat), offset = (row*columns+column)*4;
          pixels.data[offset] = rgb[0]; pixels.data[offset+1] = rgb[1]; pixels.data[offset+2] = rgb[2]; pixels.data[offset+3] = 255;
        }
        bufferContext.putImageData(pixels,0,0);
        ctx.save(); clipPolygons(ctx,polygons);
        ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(buffer,left,top,right-left,bottom-top);
        ctx.restore();
      }
    });
    return new Surface();
  }

  function mount(el, spec) {
    if (!window.L) { el.querySelector('.geo-map-status').textContent = '地图组件未加载，请检查本地 Leaflet 文件。'; return; }
    const L = window.L, state = savedViews.get(spec.key);
    const provider = state?.provider || sessionRead('platform-map-provider') || 'osm';
    const preferences = {provider,edges:true,nodes:true,labels:true,opacity:0.85,expanded:false,heat:true,boundary:true,heatOpacity:spec.heat?.opacity ?? 0.62,...state};
    const map = L.map(el.querySelector('.geo-map-canvas'), {zoomControl:true,attributionControl:true,minZoom:1,maxZoom:20,zoomSnap:0.5,scrollWheelZoom:true,preferCanvas:false});
    const adminBounds = coordinateBounds(boundaryPolygons(spec.heat?.boundary));
    const boundaryViewKey = spec.heat?.boundary ? `${spec.heat.boundary.properties.code || spec.heat.boundary.properties.name || ''}:${JSON.stringify(adminBounds)}` : '';
    const record = {el,spec,map,preferences,baseLayers:[],generation:0,tileTimer:null,disposed:false,cleanups:[],boundaryViewKey};
    active.set(el, record);
    map.createPane('geo-basemap').style.zIndex = 200;
    if (spec.heat) {
      const pane = map.createPane('geo-heat');
      pane.style.zIndex = 350; pane.style.pointerEvents = 'none'; pane.style.opacity = String(preferences.heatOpacity);
      if (spec.heat.boundary) {
        const boundaryPane = map.createPane('geo-boundary');
        boundaryPane.style.zIndex = 390; boundaryPane.style.pointerEvents = 'none';
      }
    }
    map.createPane('geo-links').style.zIndex = 410;
    if(spec.referenceRoads){
      const pane=map.createPane('geo-reference-roads');pane.style.zIndex=365;pane.style.pointerEvents='none';
      L.geoJSON(spec.referenceRoads,{pane:'geo-reference-roads',renderer:L.canvas({pane:'geo-reference-roads'}),
        interactive:false,filter:feature=>['LineString','MultiLineString'].includes(feature.geometry?.type),
        style:{color:'#74899a',weight:.85,opacity:.48}}).addTo(map);
    }
    map.createPane('geo-points').style.zIndex = 430;
    map.createPane('geo-labels').style.zIndex = 450;
    map.getPane('geo-labels').style.pointerEvents = 'none';
    map.attributionControl.setPrefix('<a href="https://leafletjs.com/" target="_blank" rel="noopener noreferrer">Leaflet</a>');
    L.control.scale({imperial:false,metric:true,position:'bottomleft',maxWidth:125}).addTo(map);
    const groups = {edges:L.layerGroup(),nodes:L.layerGroup(),labels:L.layerGroup()};
    if (spec.heat) {
      groups.heat = createHeatLayer(record);
      if (spec.heat.boundary) groups.boundary = L.geoJSON(spec.heat.boundary,{pane:'geo-boundary',interactive:false,style:{color:'#174b78',weight:3,opacity:1,fill:false,smoothFactor:0,className:'geo-admin-boundary'}});
      if (!record.heatAvailable) {
        el.querySelector('[data-geo-layer="heat"]').disabled = true;
        el.querySelector('.geo-map-heat-opacity input').disabled = true;
      }
    }
    const allPoints = [...spec.nodes, ...spec.facilities], byId = new Map(allPoints.map(p => [p.id,p]));
    const edgePaths = [], nodePaths = [];
    const bounds = L.latLngBounds(adminBounds || allPoints.map(p => [p.lat,p.lon]));
    const fit = () => {
      if (bounds.isValid()) map.fitBounds(bounds, {padding:[34,34],maxZoom:16,animate:false});
      else { map.setView([0,0],2); setStatus(record, '当前数据没有有效经纬度，无法定位网络。', 'warning'); }
    };
    const highlight = id => {
      edgePaths.forEach(({edge,path,style}) => { const connected = edge.source === id || edge.target === id; path.setStyle(id == null ? style : {...style, opacity:connected ? 1 : 0.08,weight:connected ? style.weight + 1.7 : style.weight}); if (connected) path.bringToFront(); });
      nodePaths.forEach(({point,path,radius}) => path.setRadius(point.id === id ? radius + 2 : radius));
    };
    const annotate = (path, kind, id, label, onActivate) => {
      path.on('add', () => {
        const element = path.getElement(); if (!element) return;
        element.setAttribute(`data-${kind}-id`,id);
        element.setAttribute('aria-label',label);
        element.setAttribute('role','button'); element.setAttribute('tabindex','0');
        element.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onActivate(); path.openPopup(); } };
      });
    };
    for (const edge of spec.edges) {
      const from = byId.get(edge.source), to = byId.get(edge.target);
      const style = {color:color(edge.color),weight:clamp(edge.weight,0.5,12,2),opacity:clamp(edge.opacity,0,1,0.7)};
      const path = L.polyline([[from.lat,from.lon],[to.lat,to.lon]],{...style,pane:'geo-links',className:'geo-network-edge',bubblingMouseEvents:false});
      path.bindPopup(`<div class="geo-map-popup"><strong>${escape(edge.popup || `线路 ${edge.id}`).replace(/\n/g,'<br>')}</strong><small>端点：${from.lon.toFixed(5)}, ${from.lat.toFixed(5)} → ${to.lon.toFixed(5)}, ${to.lat.toFixed(5)}</small></div>`, {maxWidth:340});
      path.bindTooltip(escape(`线路 ${edge.id}`), {sticky:true});
      annotate(path,'edge',edge.id,`线路 ${edge.id}`,() => highlight(null));
      edgePaths.push({edge,path,style}); path.addTo(groups.edges);
    }
    const facilityIds = new Set(spec.facilities.map(p => p.id));
    for (const point of allPoints) {
      const facility = facilityIds.has(point.id), radius = clamp(point.radius,2,20,facility ? 8 : 4);
      const path = L.circleMarker([point.lat,point.lon],{pane:'geo-points',radius,fillColor:color(point.color,facility ? '#1267d9' : '#258ac4'),fillOpacity:1,color:'#fff',weight:facility ? 2 : 1,opacity:1,className:facility ? 'geo-network-node geo-facility' : 'geo-network-node',bubblingMouseEvents:false});
      path.bindPopup(`<div class="geo-map-popup"><strong>${escape(point.popup || point.label || point.id).replace(/\n/g,'<br>')}</strong><small>经度 ${point.lon.toFixed(6)}° · 纬度 ${point.lat.toFixed(6)}°<br>WGS84</small></div>`,{maxWidth:350});
      path.bindTooltip(escape(point.label || point.id),{direction:'top',offset:[0,-radius],className:'geo-map-hover'});
      path.on('click', () => highlight(point.id));
      annotate(path,'node',point.id,String(point.popup || point.label || point.id),() => highlight(point.id));
      nodePaths.push({point,path,radius}); path.addTo(groups.nodes);
      if (!spec.facilities.length || facility) L.marker([point.lat,point.lon], {pane:'geo-labels',interactive:false,keyboard:false,icon:L.divIcon({className:'geo-map-label',html:`<span>${escape(point.label || point.id)}</span>`,iconSize:[0,0],iconAnchor:[-radius-4,8]})}).addTo(groups.labels);
    }
    const layers = () => {
      Object.entries(groups).forEach(([name,group]) => { const visible = layerVisible(preferences,name,record.heatAvailable); if (visible && !map.hasLayer(group)) group.addTo(map); else if (!visible && map.hasLayer(group)) map.removeLayer(group); });
      el.querySelectorAll('[data-geo-layer]').forEach(input => { const name = input.dataset.geoLayer; input.checked = name === 'heat' ? layerVisible(preferences,name,record.heatAvailable) : Boolean(preferences[name]); });
      savePreference(record);
    };
    if (state?.center && Number.isFinite(state.zoom) && (!boundaryViewKey || state.boundaryViewKey === boundaryViewKey)) map.setView(state.center,state.zoom,{animate:false}); else fit();
    layers();
    const listen = (target, event, handler) => { target.addEventListener(event,handler); record.cleanups.push(() => target.removeEventListener(event,handler)); };
    const expandButton = el.querySelector('[data-geo-action="expand"]');
    const setExpanded = expanded => {
      preferences.expanded = expanded; el.classList.toggle('geo-map-expanded',expanded);
      const action = expanded ? '收起地图' : '放大地图';
      expandButton.innerHTML = `<i data-lucide="${expanded ? 'minimize' : 'maximize'}" aria-hidden="true"></i>`;
      expandButton.setAttribute('aria-label',action); expandButton.title = action; expandButton.setAttribute('aria-expanded',String(expanded));
      window.lucide?.createIcons();
      map.invalidateSize({pan:false}); savePreference(record);
    };
    listen(expandButton,'click',() => setExpanded(!preferences.expanded));
    listen(document,'keydown',event => { if (event.key === 'Escape' && preferences.expanded) setExpanded(false); });
    listen(el.querySelector('[data-geo-action="fit"]'),'click',() => { highlight(null); fit(); });
    listen(el.querySelector('.geo-map-provider'),'change',event => changeProvider(record,event.target.value));
    listen(el.querySelector('[data-geo-action="fallback"]'),'click',() => changeProvider(record,'local'));
    listen(el.querySelector('[data-geo-action="retry"]'),'click',() => changeProvider(record,preferences.provider));
    listen(el.querySelector('.geo-map-key-form'),'submit',event => {
      event.preventDefault();
      const key = el.querySelector('.geo-map-key').value.trim();
      if (!validKey(key)) { setStatus(record,'请输入有效的天地图 Key（16–128 位字母、数字、下划线或连字符）。','warning'); return; }
      sessionWrite('platform-map-tianditu-key',key);
      // An explicit user entry applies immediately, including when a deployment default exists.
      window.PLATFORM_MAP_CONFIG = {...window.PLATFORM_MAP_CONFIG,tiandituKey:key};
      changeProvider(record,preferences.provider);
    });
    el.querySelectorAll('[data-geo-layer]').forEach(input => listen(input,'change',() => { preferences[input.dataset.geoLayer] = input.checked; layers(); }));
    const opacity = el.querySelector('.geo-map-opacity input'), output = el.querySelector('.geo-map-opacity output');
    opacity.value = Math.round(preferences.opacity*100); output.value = `${opacity.value}%`;
    listen(opacity,'input',() => { preferences.opacity = Number(opacity.value)/100; output.value = `${opacity.value}%`; map.getPane('geo-basemap').style.opacity = String(preferences.opacity); savePreference(record); });
    if (spec.heat) {
      const heatOpacity = el.querySelector('.geo-map-heat-opacity input'), heatOutput = el.querySelector('.geo-map-heat-opacity output');
      heatOpacity.value = Math.round(preferences.heatOpacity*100); heatOutput.value = `${heatOpacity.value}%`;
      listen(heatOpacity,'input',() => { preferences.heatOpacity = Number(heatOpacity.value)/100; heatOutput.value = `${heatOpacity.value}%`; map.getPane('geo-heat').style.opacity = String(preferences.heatOpacity); savePreference(record); });
    }
    map.on('click',() => highlight(null));
    map.on('moveend zoomend',() => { remember(record); if (preferences.provider === 'local') localStatus(record); });
    if (window.ResizeObserver) {
      const observer = new ResizeObserver(() => { if (!record.disposed) map.invalidateSize({pan:false}); });
      observer.observe(el.querySelector('.geo-map-canvas')); record.cleanups.push(() => observer.disconnect());
    }
    changeProvider(record,preferences.provider);
    setExpanded(preferences.expanded);
    el.dataset.geoMounted = 'true';
  }

  function dispose(record) {
    if (record.disposed) return;
    remember(record); record.disposed = true; clearTimeout(record.tileTimer);
    record.cleanups.forEach(cleanup => cleanup());
    record.baseLayers.forEach(layer => layer.off()); record.map.remove(); active.delete(record.el);
  }

  function bindAll(root = document) {
    for (const record of active.values()) if (!record.el.isConnected) dispose(record);
    const elements = root.matches?.('.geo-map') ? [root,...root.querySelectorAll('.geo-map')] : root.querySelectorAll('.geo-map');
    for (const el of elements) {
      if (active.has(el)) continue;
      const spec = descriptors.get(el.dataset.geoId); if (!spec) continue;
      mount(el,spec); descriptors.delete(el.dataset.geoId);
    }
  }

  function disposeAll() {
    for (const record of [...active.values()]) dispose(record);
    // Rendering registers descriptors before the previous DOM is disposed. Keep pending descriptors.
  }

  window.PlatformMap = Object.freeze({markup,bindAll,disposeAll,helpers:Object.freeze({escape,validPoint,normalize,tileSources,normalizeHeat,normalizeBoundary,boundaryPolygons,coordinateBounds,pointInRing,pointInPolygons,clipPolygons,convexHull,pointInHull,interpolateValue,heatColor,heatGeometry,heatAvailability,layerVisible})});
})();
