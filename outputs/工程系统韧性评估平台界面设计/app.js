const SYSTEMS = ["医疗"];
const SYSTEM_KEYS = {"医疗":"medical"};
const SYSTEM_NAMES = Object.fromEntries(Object.entries(SYSTEM_KEYS).map(([name, key]) => [key, name]));
const requestedSystem = new URLSearchParams(location.search).get("system");
let activeSystem = SYSTEM_NAMES[requestedSystem] || "医疗";
window.isMedicalActive = () => activeSystem === '医疗';
const GEO_DATA = window.REAL_GEO_DATA;

if (!GEO_DATA) {
  throw new Error("真实空间数据包未加载：data/yangpu-real-map.js");
}

const VIEW_META = {
  scenario: {
    status:'地震场景与强度输入',system:'道路',assistant:'地震场景上下文',
    prompt:'检查一致输入或非一致输入的场地强度、参数来源与计算适用范围',
    suggestions:['解释一致输入','检查地震动强度单位','查看场景来源'],actions:[]
  },
  enhancement: {
    status:'医疗系统随机优化',system:'医疗',assistant:'韧性提升上下文',
    prompt:'查看场景缩减、代表场景权重和优化方案的计算口径',
    suggestions:['场景缩减数如何设置','查看场景权重','解释优化目标','查看模型适用范围'],actions:[]
  },
  input: {
    status: "杨浦道路数据底座已就绪",
    system: "道路",
    assistant: "数据接入上下文",
    prompt: "检查上传文件的经纬度、端点关系与 OSM 图层匹配情况",
    suggestions: ["检查经纬度字段", "定位孤立节点", "核对端点编号", "解释统一 PGA"],
    actions: [
      ["scan-search", "完整性检查", "soft"],
      ["waypoints", "生成统一拓扑", "primary"]
    ]
  },
  analysis: {
    status: "道路恢复期功能分析",
    system: "道路",
    assistant: "功能分析上下文",
    prompt: "询问道路损伤、交通流损失、TTT变化、交通瓶颈或修复策略的影响",
    suggestions: ["解释严重受损路段", "分析TTT变化", "增加修复队伍", "查看 90% 恢复时间"],
    actions: [
      ["save", "保存场景", "soft"],
      ["upload", "加载结果", "primary"]
    ]
  },
  assessment: {
    status: "韧性分级规则配置",
    system: "道路",
    assistant: "韧性评估上下文",
    prompt: "让助手解释等级判定、优化建议或生成报告摘要",
    suggestions: ["解释二级判定", "比较三类地震", "生成提升建议", "撰写学术摘要"],
    actions: [
      ["file-down", "导出结果包", "soft"],
      ["file-text", "生成评估报告", "success"]
    ]
  }
};

const workspace = document.getElementById("workspace");
const systemSwitch = document.getElementById("systemSwitch");
const aiDock = document.getElementById("aiDock");
const app = document.getElementById("app");
const runStatus = document.getElementById("runStatus");
let readyTimer;

function icon(name) {
  return `<i data-lucide="${name}" aria-hidden="true"></i>`;
}

function panel(title, iconName, body, options = {}) {
  const classes = options.classes ? ` ${options.classes}` : "";
  const style = options.style ? ` style="${options.style}"` : "";
  const subtitle = options.subtitle ? `<small>${options.subtitle}</small>` : "";
  const status = options.status
    ? `<span class="head-spacer"></span><span class="head-status">${icon("circle-check-big")} ${options.status}</span>`
    : "";
  return `
    <section class="panel${classes}"${style}>
      <div class="panel-head">${icon(iconName)}<strong>${title}</strong>${subtitle}${status}</div>
      <div class="panel-body${options.flush ? " flush" : ""}">${body}</div>
    </section>`;
}

function renderSystemSwitch(selected) {
  systemSwitch.innerHTML = SYSTEMS.map(name => `
    <button type="button" class="system-chip${name === selected ? " is-selected" : ""}" data-system="${name}" aria-pressed="${name === selected}" title="进入${name === '综合' ? '跨系统综合' : `${name}系统`}案例中心">${name === "综合" ? "跨系统综合" : `${name}系统`}</button>
  `).join("");
  systemSwitch.querySelectorAll(".system-chip").forEach(button => {
    button.addEventListener("click", () => {
      window.CaseManager.selectSystem(SYSTEM_KEYS[button.dataset.system]);
    });
  });
}

function genericBox(title, content, iconName = "circle-dashed") {
  return `<section class="med-card generic-card"><h2>${icon(iconName)}<span>${title}</span></h2>${content}</section>`;
}

function genericPlaceholder(message) {
  return `<div class="med-empty generic-empty"><div><strong>${activeSystem}系统尚未接入计算</strong><br>${message}</div></div>`;
}

function genericSystemScreen(view) {
  const boundary = `${activeSystem}系统当前仅展示统一界面结构，尚未接入专属数据校验、计算接口或评估规则。`;
  if(view==='scenario')return window.EarthquakeWorkspace.screen({system:SYSTEM_KEYS[activeSystem],dataReady:false,readOnly:true,knownMarkup:genericBox('场地强度输入',genericPlaceholder('接入本系统数据与计算接口后，可使用统一强度或经验衰减生成地震场。'))});
  if (view === "input") {
    return `<div class="med-shell generic-shell"><div class="med-warning">${boundary}此页面不会接收或保存上传文件，也不会生成模拟结果。</div>
      <div class="med-columns input generic-input-columns">
        <div>${genericBox("01 / 上传输入数据", `<div class="med-upload"><b>等待数据底座规范</b><p class="med-note">请先确定本系统所需数据字段、坐标要求、单位、模板和校验规则。</p><button class="med-primary" type="button" disabled>上传入口未接入</button></div>`)}
          ${genericBox("数据底座概览", genericPlaceholder("未加载数据；资产、节点和连接数量不会用示例值填充。"))}
          ${genericBox("数据来源与校验", genericPlaceholder("待定义来源登记、完整性检查和空间坐标校验。"))}</div>
        <div class="generic-input-visuals">${genericBox(`${activeSystem}空间拓扑网络`, genericPlaceholder("接入该系统真实坐标和连接关系后，在此展示拓扑。"))}</div>
      </div></div>`;
  }
  if (view === "analysis") {
    const kpis = ["功能指标", "损伤指标", "恢复指标", "样本统计"].map(label => `<div><span>${label}</span><strong>—</strong><small>尚未计算</small></div>`).join("");
    return `<div class="med-shell generic-shell"><div class="med-warning">${boundary}</div>
      <div class="med-controls generic-controls"><div class="med-static">分析方法<br><strong>等待模型口径确定</strong></div><span class="generic-control-note">输入参数和运行按钮将在专属算法与接口接入后启用。</span></div>
      <div class="med-status" role="status">当前无该系统的计算任务。</div><div class="med-kpis">${kpis}</div>
      <div class="med-columns generic-analysis-columns">${genericBox(`${activeSystem}功能状态与空间分布`, genericPlaceholder("运行本系统功能分析后展示状态图和关键组件。"))}
        <div>${genericBox("系统功能分析结果", genericPlaceholder("等待接入本系统的功能指标。"))}${genericBox("系统恢复曲线", genericPlaceholder("等待接入恢复模型与时间序列结果。"))}</div></div></div>`;
  }
  return `<div class="med-shell generic-shell"><div class="med-warning">${boundary}</div>
    <div class="med-columns assessment generic-assessment-columns">
      ${genericBox("韧性目标与等级规则", `<div class="generic-rule-placeholder">${genericPlaceholder("目标值、分级数量、阈值系数和矩阵须由本系统评价方法确定后配置。")}</div><button class="med-primary" type="button" disabled>评估规则未接入</button>`)}
      ${genericBox(`${activeSystem}韧性评估结果`, genericPlaceholder("尚无计算样本和评估规则，暂不显示等级、达标率或报告。"))}
    </div></div>`;
}

function renderAIDock(view) {
  if (activeSystem === '医疗' && window.MedicalAgent?.mount(view)) return;
  window.MedicalAgent?.deactivate();
  const meta = VIEW_META[view];
  const promptText = activeSystem === '建筑群' ? '查看建筑群数据、场景、损伤及恢复计算；本系统对话计算待接入' : activeSystem === "医疗" || activeSystem === "道路" ? meta.prompt : `询问${activeSystem}系统当前模块与接入状态`;
  aiDock.innerHTML = `
    <div class="assistant-id">
      <div class="assistant-mark">${icon("sparkles")}</div>
      <div><strong>任务助手</strong><span>${meta.assistant}</span></div>
    </div>
    <div class="assistant-compose">
      <div class="prompt-box">${icon("message-square-text")}<textarea id="assistantPrompt" rows="2" aria-label="人机交互指令" placeholder="${promptText}"></textarea><button class="send-button" aria-label="发送指令" type="button">${icon("arrow-up")}</button></div>
      <div class="assistant-footnote" role="status" id="assistantFeedback">本系统对话计算待接入，可使用工作空间完成计算与评估。</div>
    </div>`;
  aiDock.querySelector(".send-button").addEventListener("click", () => {
    const prompt = document.getElementById("assistantPrompt");
    document.getElementById("assistantFeedback").textContent = prompt.value.trim()
      ? "指令已保留在输入框；接入对话模型后可继续分析。" : "请输入要分析的问题。";
  });
}

function mapToolbar(active = "综合图层") {
  return `
    <div class="view-segment" aria-label="地图模式">
      <button type="button" class="${active === "综合图层" ? "active" : ""}">综合图层</button>
      <button type="button" class="${active === "拓扑网络" ? "active" : ""}">拓扑网络</button>
      <button type="button" class="${active === "地震情景" ? "active" : ""}">地震情景</button>
    </div>
    <div class="map-toolbar">
      <button class="tool-button" title="图层" type="button">${icon("layers-3")}</button>
      <button class="tool-button" title="全图" type="button">${icon("maximize-2")}</button>
      <button class="tool-button" title="定位" type="button">${icon("locate-fixed")}</button>
    </div>`;
}

const MAP_WIDTH = 1080;
const MAP_HEIGHT = 690;
const MAP_PADDING = { top: 35, right: 48, bottom: 82, left: 62 };
const MAP_BOUNDS = GEO_DATA.metadata.bounds;

function mercatorPoint(lon, lat) {
  const lambda = Number(lon) * Math.PI / 180;
  const phi = Math.max(-85, Math.min(85, Number(lat))) * Math.PI / 180;
  return [lambda, Math.log(Math.tan(Math.PI / 4 + phi / 2))];
}

const [mercatorWest, mercatorSouth] = mercatorPoint(MAP_BOUNDS.west, MAP_BOUNDS.south);
const [mercatorEast, mercatorNorth] = mercatorPoint(MAP_BOUNDS.east, MAP_BOUNDS.north);
const mercatorScale = Math.min(
  (MAP_WIDTH - MAP_PADDING.left - MAP_PADDING.right) / (mercatorEast - mercatorWest),
  (MAP_HEIGHT - MAP_PADDING.top - MAP_PADDING.bottom) / (mercatorNorth - mercatorSouth)
);
const mappedWidth = (mercatorEast - mercatorWest) * mercatorScale;
const mappedHeight = (mercatorNorth - mercatorSouth) * mercatorScale;
const mappedLeft = MAP_PADDING.left + (MAP_WIDTH - MAP_PADDING.left - MAP_PADDING.right - mappedWidth) / 2;
const mappedTop = MAP_PADDING.top + (MAP_HEIGHT - MAP_PADDING.top - MAP_PADDING.bottom - mappedHeight) / 2;

function projectCoordinate(lon, lat) {
  const [x, y] = mercatorPoint(lon, lat);
  return [
    Number((mappedLeft + (x - mercatorWest) * mercatorScale).toFixed(3)),
    Number((mappedTop + (mercatorNorth - y) * mercatorScale).toFixed(3))
  ];
}

const projectedNodes = new Map(GEO_DATA.topology.nodes.map(node => [node.id, projectCoordinate(node.lon, node.lat)]));

function escapeMarkup(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function linePath(coords, close = false) {
  if (!coords || coords.length < 2) return "";
  const points = coords.map(([lon, lat]) => projectCoordinate(lon, lat));
  const commands = points.map(([x, y], index) => `${index ? "L" : "M"}${x},${y}`).join("");
  return close ? `${commands}Z` : commands;
}

function multiPath(features, close = false) {
  return features.map(feature => linePath(feature.coords, close)).filter(Boolean).join("");
}

const BUILDING_PATH = multiPath(GEO_DATA.basemap.buildings, true);
const ROAD_PATHS = {
  minor: multiPath(GEO_DATA.basemap.roads.filter(road => ["service", "living_street"].includes(road.type))),
  local: multiPath(GEO_DATA.basemap.roads.filter(road => road.type === "residential")),
  tertiary: multiPath(GEO_DATA.basemap.roads.filter(road => road.type === "tertiary")),
  secondary: multiPath(GEO_DATA.basemap.roads.filter(road => road.type === "secondary")),
  major: multiPath(GEO_DATA.basemap.roads.filter(road => ["primary", "trunk"].includes(road.type)))
};

const damageRank = { normal: 0, minor: 1, moderate: 2, severe: 3, destroyed: 4 };
const nodeDamage = new Map(GEO_DATA.topology.nodes.map(node => [node.id, "normal"]));
GEO_DATA.topology.edges.forEach(edge => {
  [edge.source, edge.target].forEach(nodeId => {
    if (damageRank[edge.status] > damageRank[nodeDamage.get(nodeId)]) nodeDamage.set(nodeId, edge.status);
  });
});

function graticuleSvg() {
  const longitudes = [121.48, 121.50, 121.52, 121.54, 121.56];
  const latitudes = [31.26, 31.28, 31.30, 31.32, 31.34];
  const bottom = mappedTop + mappedHeight;
  return `
    <g class="geo-graticule" aria-hidden="true">
      ${longitudes.map(lon => {
        const [x] = projectCoordinate(lon, MAP_BOUNDS.south);
        return `<path d="M${x},${mappedTop}V${bottom}"/><text x="${x}" y="${bottom + 18}" text-anchor="middle">${lon.toFixed(2)}°E</text>`;
      }).join("")}
      ${latitudes.map(lat => {
        const [, y] = projectCoordinate(MAP_BOUNDS.west, lat);
        return `<path d="M${mappedLeft},${y}H${mappedLeft + mappedWidth}"/><text x="${mappedLeft - 10}" y="${y + 4}" text-anchor="end">${lat.toFixed(2)}°N</text>`;
      }).join("")}
    </g>`;
}

function basemapSvg() {
  return `
    <g data-layer="osm-buildings" data-feature-count="${GEO_DATA.counts.osmBuildings}">
      <path class="osm-buildings" d="${BUILDING_PATH}"/>
    </g>
    <g data-layer="osm-roads" data-feature-count="${GEO_DATA.counts.osmRoads}" class="osm-roads">
      <path class="road-minor" d="${ROAD_PATHS.minor}"/>
      <path class="road-local" d="${ROAD_PATHS.local}"/>
      <path class="road-tertiary" d="${ROAD_PATHS.tertiary}"/>
      <path class="road-secondary" d="${ROAD_PATHS.secondary}"/>
      <path class="road-major" d="${ROAD_PATHS.major}"/>
    </g>`;
}

function topologyEdgesSvg(mode) {
  return `<g data-layer="topology-edges" class="topology-edges ${mode}">${GEO_DATA.topology.edges.map(edge => {
    const [x1, y1] = projectedNodes.get(edge.source);
    const [x2, y2] = projectedNodes.get(edge.target);
    const status = mode === "analysis" ? ` status-${window.analysisStatusForEdge?.(edge) || edge.status}` : "";
    const bridge = edge.componentType === 2 ? " is-bridge" : "";
    return `<path class="topology-edge${status}${bridge}" data-edge-id="${edge.id}" data-source-id="${edge.source}" data-target-id="${edge.target}" d="M${x1},${y1}L${x2},${y2}"><title>线路 ${edge.id}：节点 ${edge.source} → ${edge.target}</title></path>`;
  }).join("")}</g>`;
}

function topologyNodesSvg(mode) {
  return `<g data-layer="topology-nodes" class="topology-nodes ${mode}">${GEO_DATA.topology.nodes.map(node => {
    const [x, y] = projectedNodes.get(node.id);
    const currentStatus = GEO_DATA.topology.edges.filter(edge => edge.source === node.id || edge.target === node.id).reduce((worst, edge) => {
      const state = window.analysisStatusForEdge?.(edge) || edge.status;
      return damageRank[state] > damageRank[worst] ? state : worst;
    }, 'normal');
    const status = mode === "analysis" ? ` status-${currentStatus}` : "";
    const markEmergencyNode = activeSystem !== "道路" && node.emergency;
    const emergency = markEmergencyNode ? " is-emergency" : "";
    return `<circle class="topology-node${status}${emergency}" data-node-id="${node.id}" data-lon="${node.lon}" data-lat="${node.lat}" cx="${x}" cy="${y}" r="${markEmergencyNode ? 5.8 : 4.1}"><title>节点 ${node.id} · ${node.lon.toFixed(6)}°E, ${node.lat.toFixed(6)}°N${markEmergencyNode ? " · 应急节点" : ""}</title></circle>`;
  }).join("")}</g>`;
}

function facilityLayersSvg(mode) {
  const hospitals = GEO_DATA.topology.hospitals.map(item => {
    const [x, y] = projectCoordinate(item.lon, item.lat);
    return `<g class="hospital-marker" data-facility-id="${escapeMarkup(item.id)}" transform="translate(${x} ${y})"><title>${escapeMarkup(item.name)}</title><circle r="6.6"/><path d="M-3.2 0H3.2M0-3.2V3.2"/></g>`;
  }).join("");
  const bridges = GEO_DATA.topology.bridges.map(item => {
    const [x, y] = projectCoordinate(item.lon, item.lat);
    const status = mode === 'analysis' ? ` status-${window.analysisStatusForBridge?.(item) || 'normal'}` : '';
    return `<path class="bridge-marker${status}" data-component-id="${item.id}" d="M${x},${y - 7}L${x + 7},${y}L${x},${y + 7}L${x - 7},${y}Z"><title>桥梁组件 ${item.id}</title></path>`;
  }).join("");
  const substations = mode === "input" ? GEO_DATA.topology.powerStations.map(item => {
    const [x, y] = projectCoordinate(item.lon, item.lat);
    return `<rect class="substation-marker" data-facility-id="${item.id}" x="${x - 2.2}" y="${y - 2.2}" width="4.4" height="4.4"><title>${escapeMarkup(item.name)} · ${item.voltageKv} kV</title></rect>`;
  }).join("") : "";
  return `
    <g data-layer="power-stations">${substations}</g>
    <g data-layer="hospitals">${hospitals}</g>
    <g data-layer="bridges">${bridges}</g>`;
}

function realMapSvg(mode) {
  const clipId = `realGeoClip-${mode}`;
  const title = mode === "input" ? "杨浦区真实道路拓扑与 OSM 空间底图" : "杨浦区道路功能状态空间分析";
  return `
  <svg class="map-svg real-geo-map" data-real-map data-map-view="${mode}" data-map-ready="true" viewBox="${mappedLeft - 64} 15 ${mappedWidth + 88} ${mappedHeight + 80}" preserveAspectRatio="xMidYMid meet" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${title}">
    <title>${title}</title>
    <desc>工程节点与线路来自上传 Excel 经纬度和端点关系；道路中心线与建筑轮廓来自 OpenStreetMap。</desc>
    <defs><clipPath id="${clipId}"><rect x="${mappedLeft}" y="${mappedTop}" width="${mappedWidth}" height="${mappedHeight}"/></clipPath></defs>
    <rect class="geo-map-background" width="${MAP_WIDTH}" height="${MAP_HEIGHT}"/>
    <rect class="geo-map-frame" x="${mappedLeft}" y="${mappedTop}" width="${mappedWidth}" height="${mappedHeight}"/>
    ${graticuleSvg()}
    <g clip-path="url(#${clipId})">
      <rect class="uniform-pga-layer" x="${mappedLeft}" y="${mappedTop}" width="${mappedWidth}" height="${mappedHeight}"/>
      ${basemapSvg()}
      ${topologyEdgesSvg(mode)}
      ${topologyNodesSvg(mode)}
      ${facilityLayersSvg(mode)}
    </g>
    <text class="map-place-label" x="${mappedLeft + mappedWidth / 2}" y="${mappedTop + 24}" text-anchor="middle">上海市杨浦区 · 上传坐标覆盖范围</text>
  </svg>`;
}

function inputMapSvg() {
  return realMapSvg("input");
}

function groundMotionMapSvg() {
  const s = window.INPUT_STATE;
  const unit = s.boundMeasure === 'PGA' ? 'g' : 'cm/s';
  return `<svg class="map-svg real-geo-map" data-ground-motion-map data-measure="${s.boundMeasure}" data-value="${s.boundValue}" viewBox="${mappedLeft - 64} 15 ${mappedWidth + 88} ${mappedHeight + 80}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="${escapeMarkup(window.getCurrentScenarioLabel())}分布：统一场，无空间梯度">
    <defs><clipPath id="groundMotionClip"><rect x="${mappedLeft}" y="${mappedTop}" width="${mappedWidth}" height="${mappedHeight}"/></clipPath></defs>
    <rect class="geo-map-background" width="${MAP_WIDTH}" height="${MAP_HEIGHT}"/>
    <rect class="geo-map-frame" x="${mappedLeft}" y="${mappedTop}" width="${mappedWidth}" height="${mappedHeight}"/>
    ${graticuleSvg()}<g clip-path="url(#groundMotionClip)">${basemapSvg()}
    <rect x="${mappedLeft}" y="${mappedTop}" width="${mappedWidth}" height="${mappedHeight}" fill="#efb342" opacity="0.32"/>
    ${GEO_DATA.topology.nodes.map(node => {const [x,y] = projectedNodes.get(node.id); return `<circle data-field-node="${node.id}" cx="${x}" cy="${y}" r="4.2" fill="#cf8416" stroke="white" stroke-width="1.2"><title>节点 ${node.id}：${s.boundMeasure} ${s.boundValue} ${unit}</title></circle>`;}).join('')}</g>
    <text class="map-place-label" x="${mappedLeft + mappedWidth / 2}" y="${mappedTop + 24}" text-anchor="middle">${escapeMarkup(window.getCurrentScenarioLabel())} · 全域一致</text></svg>`;
}

function analysisMapSvg() {
  return realMapSvg("analysis");
}

function mapProvenance(extra = "") {
  return `<div class="map-provenance" aria-label="地图数据来源">
    <span><b>工程拓扑</b>上传 Excel</span>
    <span><b>底图</b>© OpenStreetMap contributors · ODbL</span>
    <span><b>坐标系</b>WGS84 / EPSG:4326</span>
    <span><b>地震情景</b>${escapeMarkup(window.getCurrentScenarioLabel())}</span>
    ${extra ? `<span class="provenance-note">${extra}</span>` : ""}
  </div>`;
}

function inputScreen() { return window.revisedInputScreen(); }

function functionSparkline() {
  return `
  <svg class="sparkline" viewBox="0 0 340 112" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
    <g stroke="#dfe7ef" stroke-width="1"><path d="M26 14H330M26 43H330M26 72H330M26 101H330"/><path d="M26 14V101M102 14V101M178 14V101M254 14V101M330 14V101"/></g>
    <path d="M26 21 L50 21 L52 76 C89 72 100 68 121 62 S160 55 178 49 S225 40 252 31 S300 24 330 21" fill="none" stroke="#177bd4" stroke-width="3"/>
    <path d="M52 76 C89 72 100 68 121 62 S160 55 178 49 S225 40 252 31 S300 24 330 21 L330 101 L52 101 Z" fill="#dceeff" opacity="0.75"/>
    <circle cx="52" cy="76" r="4" fill="#dc3d4b"/><circle cx="252" cy="31" r="4" fill="#e69b16"/><circle cx="330" cy="21" r="4" fill="#1f9d62"/>
    <g fill="#70849a" font-family="Microsoft YaHei UI, sans-serif" font-size="9"><text x="17" y="106">0</text><text x="95" y="111">6h</text><text x="169" y="111">1d</text><text x="242" y="111">3d</text><text x="318" y="111">7d</text></g>
  </svg>`;
}

function analysisScreen() { return window.revisedAnalysisScreen(); }

function resilienceChart() {
  return `
  <svg class="curve-chart" viewBox="0 0 900 360" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="lossArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f29b55" stop-opacity="0.38"/><stop offset="1" stop-color="#f6c98e" stop-opacity="0.08"/></linearGradient>
    </defs>
    <g stroke="#e1e8ef" stroke-width="1"><path d="M62 35H864M62 102H864M62 169H864M62 236H864M62 303H864"/><path d="M62 35V303M196 35V303M330 35V303M464 35V303M598 35V303M732 35V303M864 35V303"/></g>
    <path d="M62 35 L151 35 L153 150 C206 143 238 132 278 119 S351 104 397 91 S480 78 531 70 S638 54 705 45 S800 36 864 35 L864 35 Z" fill="url(#lossArea)"/>
    <path d="M62 35 L151 35" fill="none" stroke="#1f9d62" stroke-width="4"/>
    <path d="M151 35 L153 150" fill="none" stroke="#dc3d4b" stroke-width="4"/>
    <path d="M153 150 C206 143 238 132 278 119 S351 104 397 91 S480 78 531 70 S638 54 705 45 S800 36 864 35" fill="none" stroke="#1267d9" stroke-width="4"/>
    <path d="M153 150H864" stroke="#d7a05b" stroke-width="1.5" stroke-dasharray="7 6"/><path d="M705 45V303" stroke="#e69b16" stroke-width="1.5" stroke-dasharray="6 5"/><path d="M864 35V303" stroke="#1f9d62" stroke-width="1.5" stroke-dasharray="6 5"/>
    <circle cx="153" cy="150" r="6" fill="#dc3d4b" stroke="#fff" stroke-width="3"/><circle cx="705" cy="45" r="6" fill="#e69b16" stroke="#fff" stroke-width="3"/><circle cx="864" cy="35" r="6" fill="#1f9d62" stroke="#fff" stroke-width="3"/>
    <g fill="#627991" font-family="Microsoft YaHei UI, sans-serif" font-size="11"><text x="25" y="39">1.0</text><text x="25" y="106">0.8</text><text x="25" y="173">0.6</text><text x="25" y="240">0.4</text><text x="25" y="307">0.2</text><text x="57" y="328">0</text><text x="185" y="328">3</text><text x="320" y="328">7</text><text x="451" y="328">10</text><text x="585" y="328">14</text><text x="718" y="328">18</text><text x="851" y="328">21 天</text></g>
    <g font-family="Microsoft YaHei UI, sans-serif"><g transform="translate(164 156)"><rect width="132" height="47" rx="4" fill="#fff" stroke="#e4c1b4"/><text x="10" y="19" font-size="10" fill="#916052">震后剩余功能</text><text x="10" y="37" font-size="16" font-weight="700" fill="#dc3d4b">0.570</text></g><g transform="translate(594 62)"><rect width="118" height="43" rx="4" fill="#fff" stroke="#eed9ad"/><text x="9" y="17" font-size="10" fill="#7b6d4d">90% 恢复</text><text x="9" y="34" font-size="14" font-weight="700" fill="#cc8511">15.2 天</text></g><g transform="translate(737 104)"><rect width="126" height="43" rx="4" fill="#fff" stroke="#bfe1d1"/><text x="9" y="17" font-size="10" fill="#4c7561">完全恢复</text><text x="9" y="34" font-size="14" font-weight="700" fill="#1f8d5a">18.6 天</text></g></g>
    <g transform="translate(65 8)" font-family="Microsoft YaHei UI, sans-serif" font-size="10"><rect x="0" y="0" width="11" height="3" fill="#1f9d62"/><text x="17" y="5" fill="#60768e">震前基准</text><rect x="90" y="0" width="11" height="3" fill="#dc3d4b"/><text x="107" y="5" fill="#60768e">瞬时损失</text><rect x="182" y="0" width="11" height="3" fill="#1267d9"/><text x="199" y="5" fill="#60768e">恢复路径</text><rect x="274" y="-4" width="11" height="11" fill="#f0b765" opacity="0.45"/><text x="291" y="5" fill="#60768e">韧性损失面积</text></g>
  </svg>`;
}

function radarChart() {
  return `
  <svg class="radar-chart" viewBox="0 0 320 220" xmlns="http://www.w3.org/2000/svg">
    <g transform="translate(154 111)">
      <g fill="none" stroke="#dbe4ed" stroke-width="1"><polygon points="0,-82 78,-25 48,66 -48,66 -78,-25"/><polygon points="0,-61.5 58.5,-18.75 36,49.5 -36,49.5 -58.5,-18.75"/><polygon points="0,-41 39,-12.5 24,33 -24,33 -39,-12.5"/><polygon points="0,-20.5 19.5,-6.25 12,16.5 -12,16.5 -19.5,-6.25"/><path d="M0 0V-82M0 0L78-25M0 0L48 66M0 0L-48 66M0 0L-78-25"/></g>
      <polygon points="0,-70 63,-20 40,55 -39,54 -68,-22" fill="#2f83db" fill-opacity="0.22" stroke="#1267d9" stroke-width="2.5"/>
      <g fill="#1267d9" stroke="#fff" stroke-width="2"><circle cx="0" cy="-70" r="4"/><circle cx="63" cy="-20" r="4"/><circle cx="40" cy="55" r="4"/><circle cx="-39" cy="54" r="4"/><circle cx="-68" cy="-22" r="4"/></g>
    </g>
    <g fill="#5e748d" font-family="Microsoft YaHei UI, sans-serif" font-size="10" text-anchor="middle"><text x="154" y="16">功能保持</text><text x="267" y="83">恢复速度</text><text x="222" y="202">关键服务</text><text x="86" y="202">系统冗余</text><text x="41" y="83">资源适配</text></g>
  </svg>`;
}

function assessmentScreen() { return window.revisedAssessmentScreen(); }

let renderingView = false, queuedView = null;
function setView(view, updateUrl = true) {
  if(window.EarthquakeWorkspace?.busy)return;
  // Removing a focused edited input dispatches change/blur synchronously.
  // Finish the current DOM replacement before an adapter asks for another render.
  if (renderingView) { queuedView = {view,updateUrl}; return; }
  renderingView = true;
  try { renderView(view,updateUrl); }
  finally {
    renderingView = false;
    if (queuedView) { const next=queuedView;queuedView=null;queueMicrotask(()=>setView(next.view,next.updateUrl)); }
  }
}

function renderView(view, updateUrl = true) {
  window.PlatformMap?.disposeAll();
  if (!window.CaseManager?.current) view = 'cases';
  const isCases = view === 'cases';
  document.documentElement.classList.toggle('case-library', isCases);
  document.body.classList.toggle('case-library', isCases);
  document.querySelectorAll('.module-tab').forEach(button => {
    button.disabled = button.dataset.view !== 'cases' && !window.CaseManager?.current;
    if(button.dataset.view==='enhancement')button.disabled=!window.CaseManager?.current||activeSystem!=='医疗';
  });
  if (isCases) {
    renderSystemSwitch(activeSystem);
    window.MedicalAgent?.deactivate();
    clearTimeout(readyTimer);
    window.__ACTIVE_VIEW__='cases';
    workspace.dataset.view='cases';
    workspace.classList.remove('medical-workspace');
    document.documentElement.classList.remove('road-mode','building-mode','generic-mode');
    document.body.classList.remove('road-mode','building-mode','generic-mode');
    document.querySelectorAll('.module-tab').forEach(button=>button.classList.toggle('is-active',button.dataset.view==='cases'));
    runStatus.textContent=`${activeSystem === '综合' ? '跨系统综合' : `${activeSystem}系统`}案例中心`;
    workspace.innerHTML=window.CaseManager.screen();
    window.CaseManager.bind();
    if(updateUrl){const url=new URL(location.href);url.searchParams.set('view','cases');url.searchParams.set('system',SYSTEM_KEYS[activeSystem]);history.replaceState({},'',url);}
    window.lucide?.createIcons({attrs:{'stroke-width':1.9}});
    app.dataset.ready='true';
    return;
  }
  if (!VIEW_META[view]) view = "input";
  if(view==='enhancement' && activeSystem!=='医疗')view='input';
  const previousView = window.__ACTIVE_VIEW__;
  clearTimeout(readyTimer);
  app.dataset.ready = "false";
  const meta = VIEW_META[view];
  const systemStatus = activeSystem === "医疗"
    ? ({input:'医疗数据底座',scenario:'医疗地震场景 · 场地强度与 EDP',analysis:'医疗恢复期功能分析',assessment:'医疗韧性分级配置',enhancement:'医疗系统随机优化'})[view]
    : activeSystem === "道路"
      ? meta.status
      : activeSystem === '建筑群'
        ? ({input:'建筑群数据底座',scenario:'建筑群地震场景 · 特征模型强度输入',analysis:'建筑群损伤、损失与恢复分析',assessment:'建筑群韧性分级与报告'})[view]
      : `${activeSystem}系统界面预览 · 计算服务未接入`;
  document.querySelectorAll(".module-tab").forEach(button => button.classList.toggle("is-active", button.dataset.view === view));
  workspace.dataset.view = view;
  window.__ACTIVE_VIEW__ = view;
  workspace.classList.toggle('medical-workspace', activeSystem === '医疗');
  document.documentElement.classList.toggle('road-mode', activeSystem === '道路');
  document.body.classList.toggle('road-mode', activeSystem === '道路');
  document.documentElement.classList.toggle('building-mode', activeSystem === '建筑群');
  document.body.classList.toggle('building-mode', activeSystem === '建筑群');
  document.documentElement.classList.toggle('generic-mode', !['医疗', '道路', '建筑群'].includes(activeSystem));
  document.body.classList.toggle('generic-mode', !['医疗', '道路', '建筑群'].includes(activeSystem));
  runStatus.textContent = systemStatus;
  renderSystemSwitch(activeSystem);
  workspace.innerHTML = activeSystem === '医疗'
    ? view==='enhancement'?window.MedicalEnhancement.screen():window.medicalScreen(view)
    : activeSystem === '道路' ? window.roadScreen(view) : activeSystem === '建筑群' ? window.buildingScreen(view) : genericSystemScreen(view);
  if (previousView !== view) workspace.scrollTop = 0;
  renderAIDock(view);
  if (activeSystem === '医疗') {
    if(view==='enhancement')window.MedicalEnhancement.bind();else window.bindMedicalUI();
  }
  else if (activeSystem === '道路') {
    window.bindRoadUI();
  }
  else if (activeSystem === '建筑群') {
    window.bindBuildingUI();
  }
  window.PlatformMap?.bindAll(workspace);
  const contextTitle = document.querySelector('.project-context strong');
  const contextDetail = document.querySelector('.project-context span');
  if (contextTitle) contextTitle.textContent = ['医疗','道路','建筑群'].includes(activeSystem)
    ? `${activeSystem}系统当前案例`
    : `${activeSystem}系统 · 界面结构预览`;
  if (contextDetail) contextDetail.textContent = activeSystem === '医疗'
    ? '恢复期功能分析 · 故障树 · 样本不确定性'
    : activeSystem === '道路'
      ? '不确定性损伤 · 网络功能 · 恢复推演'
      : activeSystem === '建筑群'
        ? '地震动特征模型 · 等效损伤 · 损失与恢复'
      : '尚未接入专属数据底座与计算接口';
  window.CaseManager?.decorateWorkspace();
  if (window.lucide) {
    window.lucide.createIcons({ attrs: { "stroke-width": 1.9 } });
  }
  if (updateUrl) {
    const url = new URL(window.location.href);
    url.searchParams.set("view", view);
    window.history.replaceState({}, "", url);
  }
  readyTimer = setTimeout(() => {
    app.dataset.ready = "true";
  }, 180);
  window.__ACTIVE_VIEW__ = view;
}

document.querySelectorAll(".module-tab").forEach(button => button.addEventListener("click", () => setView(button.dataset.view)));

const initialView = new URLSearchParams(window.location.search).get("view") || (new URLSearchParams(location.search).has('case_id') ? 'input' : 'cases');

document.fonts.ready.then(async () => {
  await window.CaseManager.init();
  activeSystem=SYSTEM_NAMES[window.CaseManager.scopeSystem] || '医疗';
  if(window.CaseManager.current){
    activeSystem=SYSTEM_NAMES[window.CaseManager.current.system];
    const url=new URL(location.href);url.searchParams.set('system',window.CaseManager.current.system);history.replaceState({},'',url);
    if(activeSystem==='医疗') window.initMedicalCase?.();
    if(activeSystem==='道路') window.initRoadCase?.();
    if(activeSystem==='建筑群') window.initBuildingCase?.();
  }
  setView(initialView, false);
});
