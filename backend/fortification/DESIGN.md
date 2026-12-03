# 设防参数匹配：数据库、程序与智能体设计

交付版本：fortification-2.0.0（全国版）；整理日期：2026-10-20。

本模块位于地震动模块的第一步，向后续“地震动衰减”和“地震动谱匹配”提供有出处的地区基准与场地参数。建议采用**规范参数库＋确定性规则程序＋编排智能体**的结构。数值计算和取表由程序完成；智能体承担交互、缺项检查、工具调用和出处解释。

## 1. 本次交付了什么

| 内容 | 已实现范围 |
|---|---|
| 可运行数据库 | SQLite；两份规范的774页文本、文件SHA256、版本信息及来源页 |
| 已启用地名参数 | GB18306全国31个大陆省级地区40,485条；GB50011已图核中心条目50条（北京16、港澳台26、新疆直辖县级市8），合计40,535条 |
| 全国原始记录 | GB18306表C.1～C.31共40,488条，完整恢复省—地级市—区县—乡镇层级；2条异常隔离，1条同名同值重复保留来源、合并查询 |
| 全国建筑规范知识 | GB50011附录A全国46页全部可由智能体检索，覆盖34个省级地区；未图核的县级中心条目返回原文与待复核状态，不将OCR文字自动作为参数 |
| 规则库 | 11项来源可追溯规则，涵盖烈度、建筑分组、场地特征周期、Fa、场地分类、地震水准和适用范围 |
| 匹配程序 | 网页、Python函数、JSON/CSV批量命令、本地平台HTTP接口；双击启动，无需安装第三方计算依赖 |
| 智能体 | 可运行的本地规则编排器；大模型可接入的指令、工具定义与JSON输入约束 |
| 验证 | 数值、边界、缺项、历史名称、别名、数据追溯、接口与原平台健康检查 |

北京325条与建筑50条标为`source_checked`（已图核）。全国其余40,160条标为`structure_checked`，完成数值行对账、3,185个层级计数检查、断行恢复与异常页抽查，不表示逐条人工图核。表C.32暂缺港澳台行政数据，港澳台26条参数来自GB50011附录A.0.32，来源和适用范围独立保存。

两条原表异常：黑龙江省林口县刁翎镇Tg印为0.3s（PDF63），广东省越秀区东山街道Tg印为0.10s（PDF147），均经图像确认，保留原值但不参与计算。陕西户县甘河镇同名同值在PDF216重复出现，查询合并并保留两次记录。12项表头公布数与实际数值行的差异记录在`extraction_audit`，不补造缺行。

这里采用用户提供的2015/2016版本进行可复现建库，未将其标记为已经核查过2026年所有工程适用条件的“现行规范库”。数据库版本与规范版本分别管理。

## 2. 先统一概念和名称

| 统一名称 | 程序字段 | 单位 | 含义与使用边界 |
|---|---|---|---|
| Ⅱ类场地基本地震动峰值加速度 | basic_pga_ii_g | g | 原始区划基准；单独保存，场地调整不覆盖原值 |
| Ⅱ类场地基本地震动加速度反应谱特征周期 | basic_tg_ii_s | s | 0.35、0.40、0.45；用于场地Tg映射及建筑分组对应 |
| 地区抗震设防烈度 | regional_intensity | 度 | 原表或按GB18306附录G对应；不是医院设防类别调整后的最终设计要求 |
| 设计基本地震加速度 | design_basic_acceleration_g | g | 建筑方案字段；保留0.10/0.15、0.20/0.30的差异 |
| 建筑设计地震分组 | building_design_group | 组 | 仅建筑方案正式填充；从附录A读取或用Ⅱ类基准Tg对应 |
| 建筑分组参考 | building_group_reference | 组 | 跨系统时仅提供GB50011分组对应参考，不能替代专业系统规范 |
| 场地类别 | site_class | 无 | I0、I1、II、III、IV；须有勘察依据 |
| 场地加速度调整系数 | site_fa | 无 | GB18306资料性附录E；调用方明确选用后计算 |
| 场地基本地震动峰值加速度 | site_basic_pga_g | g | Fa×basic_pga_ii_g；不得回填成“设计基本地震加速度” |
| 场地基本特征周期 | site_basic_tg_s | s | 根据基准Tg/建筑分组和场地类别取表 |
| 目标地震水准特征周期 | target_tg_s | s | 按所选标准与水准处理；不确定时返回null |
| 水平地震影响系数最大值 | alpha_max | 无 | GB50011建筑多遇/罕遇表值；不是PGA |

时程峰值加速度、结构自振周期、阻尼比、反应谱形状系数等属于后续谱构建/谱匹配步骤，不用本模块的PGA或Tg字段代替。`ready_for_spectrum=true`仅表示本次选择的匹配参数已齐，不表示时程、完整目标谱和其他谱匹配输入均已准备完成。

## 3. 两本规范分别负责什么

| 来源 | 在本模块中的作用 | 适用位置 |
|---|---|---|
| GB50011第3.2节、附录A | 建筑地区烈度、设计基本加速度、建筑设计地震分组 | 附录A仅用于县级及以上城镇中心地区，如城关；不能覆盖整个县区 |
| GB18306附录C | Ⅱ类场地基本PGA、Ⅱ类场地基本Tg | 表列乡镇政府所在地及县级以上城市；不能覆盖整个乡镇辖区 |
| GB18306附录A/B | 按工程场址坐标查询地震动分区 | 任意工程场址；需要真正的区划图及其空间定位信息 |
| GB18306第8节、附录D/E/G | 场地调整、分类与烈度对应 | 分别记录规范性/资料性属性 |
| GB50011第5.1.4条 | 建筑特征周期、罕遇Tg增加量及αmax | 仅建筑规则方案 |

**上传的GB18306中，PDF第10、11页只显示A/B附录标题和“见图A.1/B.1”，未包含可用于空间查询的实际地图。** 因此当前不能从这两份PDF恢复全国分区边界，也不能实现任意经纬度的精确落区。程序对此返回`needs_spatial_data`。平台已有的区县行政边界不等于地震动分区，不能作为替代。

工程最终设防要求还可能受安评批复、设防分类和地方规定影响。数据库可后续扩展为独立的工程依据记录，不自动因“医院”“生命线”等名称上调地区PGA。

## 4. 数据库：三个逻辑层、十一张表

### A. 原文与参数层

| 表 | 关键字段 | 作用 |
|---|---|---|
| standard_document | id、code、edition、file_sha256、original_path、admin_vintage | 规范身份及版本；原文件路径仅作追溯，匹配时无需访问原PDF |
| source_page | document_id＋pdf_page、printed_page、section、extracted_text | 保留原文页与PDF页/印刷页区别 |
| extracted_row | table_no、province/prefecture/county/town、raw_fragment、pga_ii_g、tg_ii_s、review_status、location_id | 全国原始出现记录，含异常和重复；与启用主库关联 |
| source_section | document_id、section、province、first_page、last_page | 全国参数附录按省索引，直接供智能体检索 |
| extraction_audit | audit_kind、province、pdf_page、details_json | 3,185个层级计数核对；12项原表统计差异保留原值 |
| location_parameter | province、prefecture、county、town、original_name、admin_vintage、applicability、pga_ii_g、tg_ii_s、intensity、design_group、review_status | 已核对地名与参数；同一行政区不同适用范围分别建行 |
| place_alias | location_id、alias_province/prefecture/county/town、evidence、checked_by | 有证据的历史名称映射；当前为空，不自动将密云区替换成密云县 |

### B. 规则与空间层

| 表 | 关键字段 | 作用 |
|---|---|---|
| rule | id、document_id、pdf_page、clause、source_kind、payload_json | 取表、映射、插值、范围规则及来源属性；修改规则需要版本更新与验证 |
| spatial_zone | map_ref、geometry_geojson、crs、pga_ii_g、tg_ii_s、boundary_rule、authority、source_hash、review_status | 预留真正地震动区划几何，当前0条；当前程序尚未实现空间落区引擎 |

### C. 版本与追溯层

| 表 | 关键字段 | 作用 |
|---|---|---|
| metadata | key、value | 数据集版本 |
| match_run | id、created_at、engine_version、dataset_version、request_sha256、request_json、result_json | 经显式`--save`保存的输入与输出快照；不更改原始参数 |

关系为：`standard_document → source_page → location_parameter / rule / extracted_row`；`location_parameter → place_alias`。匹配结果保存已使用的来源及文件哈希，避免规则更新后无法解释旧结果。SQL原型见`schema.sql`，可直接运行的库见`data/fortification.sqlite3`。

默认采用SQLite，便于本地验证和交付。确实补齐全国空间数据、出现多人并发维护需求时，再迁移到PostgreSQL/PostGIS；表中的稳定ID、来源字段和单位保持一致。

## 5. 需要用户提供什么

| 输入项 | 是否必需 | 格式/枚举 | 提供方式 |
|---|---|---|---|
| 资产编号 | 批量业务建议必填 | asset_id，文本 | 基础信息模块传递，不重新编造编号 |
| 系统类型 | 建议填写 | system_type，文本，如medical/water/road | 用于追溯；不凭此字段自动选择标准 |
| 标准规则方案 | 必需 | regional_2015 / building_2016 | 用户明确选择；前者是通用区划基准，后者仅建筑 |
| 行政位置 | 地名匹配必需 | 省、地级市（如存在）、区县、乡镇原名 | 表单、JSON或CSV；直辖市省字段写北京市，地级市可留空 |
| 查询适用范围 | 必需 | township_seat / county_center / city_seat / project_site | city_seat仅用于表C单列的三沙、北屯、铁门关政府所在地；不以行政归属代替 |
| 范围确认 | 表格匹配必需 | scope_confirmed，JSON布尔值 | 缺失或false时只提示补充，不输出匹配结论 |
| 经纬度和坐标系 | 工程场址查询必需 | longitude、latitude，数值；crs | 当前仅记录并返回空间数据缺项，不执行坐标转换 |
| 场地类别与依据 | 场地参数输出必需 | I0/I1/II/III/IV＋site.evidence | 来自勘察报告，不能由地址推断 |
| 土层与覆盖层资料 | 计算场地类别时必需 | 厚度m、剪切波速m/s、经确认的覆盖层厚度m | 与直接输入场地类别二选一；显式选择allow_appendix_d |
| 地震水准 | 可缺省为basic | basic/frequent/rare/very_rare | 本模块不把不同水准PGA混为单一字段 |
| 附录E选用 | 需要该调整时显式填 | apply_appendix_e=true | 不修改原始Ⅱ类基准，不自动推高烈度 |

城镇参数、对应规则和规范出处由后台库提供，用户无需逐项上传。图纸/勘察PDF可由智能体辅助识别位置、场地类别和报告编号，但必须保留原文证据并确认提取结果；本次程序未加入图纸OCR或在线地理编码。

## 6. 匹配程序怎么工作

```mermaid
flowchart LR
  A[表单 / JSON / CSV / 智能体] --> B[校验版本、位置、范围和场地依据]
  B --> C{查询位置}
  C -->|表列城镇所在地| D[已核对地名库精确匹配]
  C -->|普通工程场址| E[权威分区空间查询；当前返回缺项]
  D --> F[读取Ⅱ类基准PGA / Tg]
  F --> G[选择通用区划或建筑规则]
  G --> H[按勘察场地类别与地震水准处理]
  H --> I[统一JSON + 字段出处 + 缺项状态]
  I --> J[地震动衰减 / 谱构建与谱匹配]
```

具体规则如下：

1. **先校验，后匹配。** 数值必须有限；枚举和布尔类型严格校验。坐标必须成对并标明坐标系。未知字段报错，避免拼写错误被忽略。
2. **位置匹配只使用已启用库。** 接受`source_checked`和`structure_checked`，在输出中明确核对级别。名称仅作Unicode/空格/括号规范化；不模糊匹配、不自动删掉“地区”、不选择最近乡镇。别名只有在`place_alias`有证据时启用。多候选返回歧义。
3. **适用范围单独确认。** `county_center`走GB50011已核对中心条目；`township_seat`及三沙、北屯、铁门关的`city_seat`走GB18306附录C。不能因未命中乡镇就回退到区县。
4. **从Ⅱ类基准Tg对应建筑分组。** 0.35→第一组，0.40→第二组，0.45→第三组。对应依据为GB50011附录A条文说明，不用场地调整后的0.55、0.65等值倒推分组。
5. **场地类别不设默认值。** Ⅱ类是区划参数的参考条件，不能理解为工程现场天然属于Ⅱ类。场地资料缺失时仍可返回地区基准，场地输出留空。
6. **场地分类按有依据的计算输入执行。** 等效波速采用`vse=d0/Σ(di/vsi)`、`d0=min(覆盖层厚度,20m)`，对最后一个土层截断；按表D.1处理厚度和速度边界。覆盖层厚度须先按勘察确认，不能用“土层文件总厚度”代替地质判定。
7. **Tg按所选方案取表。** 建筑罕遇按GB50011增加0.05s；通用区划罕遇按GB18306的“增加值宜不低于0.05s”返回待选增量，不自行假定等于0.05。
8. **Fa明确选用后才调整。** 按附录E表格，节点间对Fa线性插值，端点外按端点行取值。保留基准PGA和调整PGA两个字段。
9. **地震水准保留下限或范围。** GB18306多遇PGA为宜不低于基本值1/3，罕遇宜为1.6～2.3倍，极罕遇宜为2.7～3.2倍。程序返回下限/范围，不自动选固定倍数。场地Fa应在最终选定的相应水准Ⅱ类PGA处取值，不能将调整后的基本PGA直接套倍数。
10. **每个结果可追溯。** 返回标准版本、PDF页、已知印刷页、条款/表号、来源属性、文件SHA256、数据集版本、字段来源与缺项列表。

后续真正启用空间匹配时，需要分别处理PGA区和Tg区的叠加、坐标系转换以及区划界线附近取值。GB18306第6.1.2条对PGA界线附近要求按就高原则或专门研究确定；第7.1.2条对Tg界线附近要求按就高原则。不能在没有依据时编造一个固定的“边界缓冲距离”。

### 返回状态

| status | 平台应如何显示 |
|---|---|
| matched | 该方案的匹配参数已齐；仍应按输出说明使用 |
| matched_baseline | 已匹配地区基准；场地或目标水准待补充 |
| needs_location | 缺省/区县/乡镇等位置字段 |
| needs_scope_confirmation | 尚未确认中心/所在地的适用范围 |
| needs_spatial_data | 普通工程场址需要权威分区空间数据 |
| ambiguous_location | 存在同名候选，须补充上级层级 |
| not_in_active_library | 未命中规范原名；不能用相邻地点填充 |
| needs_source_review | 原表异常值，或县级中心尚未逐项图核；显示来源，不提供可计算参数 |
| invalid_request | 批量中的该行输入格式错误，其他行继续处理 |

## 7. 智能体具体做什么

采用“提取候选→确认→检查缺项→调用工具→解释结果”的工作流。工具定义见`tools.json`，系统指令见`AGENT_PROMPT.md`，可运行编排器见`agent.py`。

| 环节 | 行为 | 交付实现 |
|---|---|---|
| 识别输入 | 从描述提出地名候选，不猜场地/范围 | 当前对已启用地名执行规则提取；候选需确认 |
| 检查上下文 | 选择标准方案，核对范围确认与勘察证据 | 缺项返回问题；已有上下文与文字冲突则要求澄清 |
| 调用程序 | 调用match_fortification_parameters | 所有正式数值由相同匹配程序生成 |
| 全国检索 | 调用search_standard_sources与list_fortification_locations | 可查询两份PDF全部774页；县级中心未结构化时自动返回所在省附录原文 |
| 解释结果 | 说明基准、调整值、缺项及出处 | 本地规则模板生成回答，完整工具结果随响应提供 |
| 扩展大模型 | 提升自然语言理解和材料摘要 | 已提供工具契约与指令；本次未配置外部模型、账户或密钥 |

本地编排器无需模型密钥，可直接验证业务流程；它不声称已经具备通用大模型阅读图纸或自动审查全部勘察报告的能力。大模型接入时只替换交互理解层，数据库和确定性计算保持同一入口。

## 8. 两个示例及一个反例

以下“场地类别”均为验证程序的假设输入，不是对实际场址的勘察结论。

| 查询 | 原始区划基准 | 分组 | 假设Ⅲ类场地处理 | 结论 |
|---|---|---|---|---|
| 昌平区南邵镇政府所在地，建筑罕遇方案 | 0.20g、Ⅱ类Tg=0.40s | 第二组 | 基本Tg=0.55s；罕遇Tg=0.60s；αmax=0.90 | 与后续谱构建步骤对接 |
| 门头沟区清水镇政府所在地，通用区划基本方案 | 0.10g、Ⅱ类Tg=0.45s，7度 | 建筑分组参考为第三组 | Tg=0.65s；显式选附录E时Fa=1.25、场地PGA=0.125g | 0.125g不能覆盖原始0.10g，不能据此重判分组 |
| 门头沟区中心地区，建筑方案 | 0.20g、第二组 | 第二组 | 由实际场地类别决定 | 不能把这一组参数扩展至清水镇 |

数据出处：GB18306表C.1，PDF第13页（印刷第7页）；GB50011 A.0.1，PDF第189页（印刷第172页）；Tg与αmax见GB50011第5.1.4条，PDF第50页（印刷第33页）；Fa见GB18306附录E，PDF第246页（印刷第240页）。

## 9. 运行与接入

运行库仅用Python标准库，无需新装Web框架。首次从PDF重建库时需要pypdf；交付已包含可直接读取的SQLite库。

普通用户可双击项目根目录的`启动全国设防智能体.cmd`，浏览器打开`http://127.0.0.1:4176`。选择位置、规范规则和适用范围，确认表列所在地后查询。场地资料尚未提供时可以先查地区基准。全国版使用步骤见`全国设防智能体_使用说明.md`。

开发接入时，在项目根目录执行：

```powershell
python -m backend.fortification catalog
python -m backend.fortification match --input backend/fortification/examples/changping_building.json
python -m backend.fortification batch --input backend/fortification/examples/batch_template.csv --output outputs/fortification-batch.json
python -m backend.fortification agent --input backend/fortification/examples/agent_request.json
python -m backend.fortification sources --input backend/fortification/examples/national_sources.json
python -m backend.fortification locations --input backend/fortification/examples/national_locations.json
python -m unittest backend.fortification.test_fortification backend.fortification.test_national -v
```

若系统Python路径未配置，可将`python`替换为本机已提供的Python运行时，或使用双击启动入口自动寻找运行时。`--db 路径`可切换数据集；`--save`显式写入`match_run`。重建采用临时库原子替换并保留原库`match_run`记录；发布新版本仍建议输出到新路径后再切换。

```powershell
python -m backend.fortification.build_database --gb18306 "GB18306完整路径.pdf" --gb50011 "GB50011完整路径.pdf" --output "新版库.sqlite3"
```

已核对状态与源文件SHA256绑定。新PDF版本不会自动继承本次核对状态；程序会拒绝用未经核对的新文件重建成“已核对库”。

原平台`backend/server.py`已接入以下五个接口，启动方式保持`python -m backend.server --port 4174`。独立网页通过`python -m backend.fortification.web --port 4176`启动，也提供相同的五个接口：

| 方法 | 路径 | 数据格式 |
|---|---|---|
| GET | /api/fortification/catalog | 返回标准方案、库版本、数据覆盖情况 |
| POST | /api/fortification/match | application/json，内容与示例JSON一致 |
| POST | /api/fortification/agent | application/json，含message、context、提取确认字段 |
| POST | /api/fortification/sources | application/json，含document_id、query、省级地区或PDF页码 |
| POST | /api/fortification/locations | application/json，含层级筛选、query或field级联选项 |

HTTP接口继承现有平台的本机同源限制。输入/输出为UTF-8 JSON，批量模板为UTF-8 CSV。接口不自动保存请求；需要持久追溯时由平台案例层显式调用`save_run`。本次未更改医疗/道路的计算入口，也未把本模块结果自动接入原模型运行参数，避免未经选择就替换既有地震情景。

## 10. 后续补齐顺序

1. 全国查询前端已提供级联选址、范围确认、原文检索和结果下载；对实际非政府所在地资产按坐标路径补齐依据。
2. 全国40,488条原始记录已恢复行政层级并接入；后续可将`structure_checked`分批升级为逐条图核，并继续校正GB50011县级中心的扫描OCR。升级须记录具体证据，不得仅改变状态。
3. 取得权威A/B区划数据、坐标系和许可来源，进行空间几何质检并实现空间落区；加入分区边界及相邻区域测试后再启用坐标查询。
4. 补充行政区划沿革与别名依据，区分单纯更名和拆分/合并；拆分不能盲目继承旧区域参数。
5. 扩展专业系统标准规则，以及安评/审批依据、地方规定等独立来源，再决定是否接入大模型服务和图纸识别。

## 11. 原文核对索引

| 文档 | PDF页 / 印刷页 | 依据 |
|---|---|---|
| GB50011（2016年版） | 23 / 6 | 第3.2节、表3.2.2、城镇中心适用范围 |
| GB50011（2016年版） | 50 / 33 | 第5.1.4条、表5.1.4-1及-2、建筑罕遇Tg增加0.05s |
| GB50011（2016年版） | 189 / 172 | 附录A A.0.1，北京16个区中心条目 |
| GB50011（2016年版） | 331～332 / 315～316 | 附录A条文说明，中心外坐标查询及建筑分组对应 |
| GB18306-2015 | 8～9 / 2～3 | 地震水准、PGA/Tg获取、界线规则、场地Tg调整表 |
| GB18306-2015 | 10～11 / 4～5 | 上传文件中A/B附录仅有标题，未附实际图幅 |
| GB18306-2015 | 12～14 / 6～8 | 附录C适用范围、行政名称版本、北京325条记录 |
| GB18306-2015 | 245 / 239 | 资料性附录D，场地分类与等效波速 |
| GB18306-2015 | 246 / 240 | 资料性附录E，Fa及插值 |
| GB18306-2015 | 248 / 242 | 规范性附录G，烈度对应 |

原PDF仍保留在用户提供路径，交付包不重复复制整份PDF。库内保留页文本及原文件哈希；核对图页另附于交付目录，便于复查本次采用的表格。
