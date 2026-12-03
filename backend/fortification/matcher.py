"""Deterministic, source-bound matching. No nearest-town or language-model guesses."""
from __future__ import annotations

from bisect import bisect_right
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import unicodedata
import uuid

DEFAULT_DB = Path(__file__).resolve().parent / "data" / "fortification.sqlite3"
ENGINE_VERSION = "fortification-2.0.0"
PROFILES = ("regional_2015", "building_2016")
SITE_CLASSES = ("I0", "I1", "II", "III", "IV")


@contextmanager
def connect(path=DEFAULT_DB):
    db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
    finally:
        db.close()


def _name(value):
    if not isinstance(value,str) or len(value)>200:
        raise ValueError("地名须为不超过200字符的文本")
    return re.sub(r"\s+","",unicodedata.normalize("NFKC",value))


def _number(value,label,minimum=0,maximum=math.inf):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError(f"{label}须为有限数值")
    if not minimum<=value<=maximum:
        raise ValueError(f"{label}超出允许范围")
    return float(value)


def _keys(value,allowed,label):
    if not isinstance(value,dict):
        raise ValueError(f"{label}须为对象")
    extra=set(value)-set(allowed)
    if extra:
        raise ValueError(f"{label}不支持字段：{', '.join(sorted(extra))}")


def _validate(request):
    _keys(request,{"asset_id","system_type","profile","location","scope_confirmed","site",
                   "hazard_level","apply_appendix_e","rare_tg_increment_s"},"请求")
    if request.get("profile") not in PROFILES:
        raise ValueError("profile须明确选择regional_2015（通用区划）或building_2016（建筑）")
    for key in ("scope_confirmed","apply_appendix_e"):
        if key in request and not isinstance(request[key],bool):
            raise ValueError(f"{key}须为布尔值")
    for key in ("asset_id","system_type"):
        if key in request and (not isinstance(request[key],str) or len(request[key])>200):
            raise ValueError(f"{key}须为不超过200字符的文本")
    if request.get("hazard_level","basic") not in ("basic","frequent","rare","very_rare"):
        raise ValueError("hazard_level须为basic/frequent/rare/very_rare")
    loc=request.get("location",{})
    _keys(loc,{"province","prefecture","county","town","scope","longitude","latitude","crs"},"location")
    loc=dict(loc)
    for key in ("province","prefecture","county","town"):
        if key in loc: loc[key]=_name(loc[key])
    if "scope" in loc and loc["scope"] not in ("county_center","township_seat","city_seat","project_site"):
        raise ValueError("scope须为county_center/township_seat/city_seat/project_site")
    if ("longitude" in loc)!=("latitude" in loc):
        raise ValueError("经度和纬度须同时提供")
    if "longitude" in loc:
        _number(loc["longitude"],"经度",-180,180)
        _number(loc["latitude"],"纬度",-90,90)
        if loc.get("crs") not in ("EPSG:4326","EPSG:4490","GCJ-02","BD-09"):
            raise ValueError("提供坐标时须标明crs；支持记录EPSG:4326/EPSG:4490/GCJ-02/BD-09")
    elif "crs" in loc:
        raise ValueError("crs须与经纬度同时提供")
    if "rare_tg_increment_s" in request:
        _number(request["rare_tg_increment_s"],"罕遇特征周期增量",.05)
        if request.get("hazard_level","basic")!="rare":
            raise ValueError("rare_tg_increment_s仅用于rare水准")
        if request["profile"]=="building_2016" and request["rare_tg_increment_s"]!=.05:
            raise ValueError("建筑5.1.4按增加0.05s执行，不能替换为区划标准的下限规则")
    site=request.get("site",{})
    _keys(site,{"class","evidence","allow_appendix_d","cover_depth_m","equivalent_vs_m_s",
               "rock_vs_m_s","layers"},"site")
    if "evidence" in site and (not isinstance(site["evidence"],str) or len(site["evidence"])>4000):
        raise ValueError("site.evidence须为不超过4000字符的文本")
    if "allow_appendix_d" in site and not isinstance(site["allow_appendix_d"],bool):
        raise ValueError("allow_appendix_d须为布尔值")
    return loc


def _source(db,doc,page,clause,kind="normative",ident=None):
    row=db.execute("SELECT code,edition,file_sha256 FROM standard_document WHERE id=?",(doc,)).fetchone()
    p=db.execute("SELECT printed_page FROM source_page WHERE document_id=? AND pdf_page=?",(doc,page)).fetchone()
    return {"id":ident or f"{doc}:{page}:{clause}","document":row["code"],"edition":row["edition"],
            "pdf_page":page,"printed_page":p[0],"clause":clause,"source_kind":kind,
            "document_sha256":row["file_sha256"]}


def _rule(db,ident,sources):
    row=db.execute("SELECT * FROM rule WHERE id=?",(ident,)).fetchone()
    if not row: raise ValueError(f"数据库缺少规则：{ident}")
    if not any(s["id"]==ident for s in sources):
        sources.append(_source(db,row["document_id"],row["pdf_page"],row["clause"],row["source_kind"],ident))
    return json.loads(row["payload_json"])


def _resolve(db,loc,scope):
    doc="gb50011" if scope=="county_center" else "gb18306"
    sql="SELECT * FROM location_parameter WHERE document_id=? AND applicability=? AND review_status IN ('source_checked','structure_checked')"
    args=[doc,scope]
    for k in ('province','prefecture','county','town'):
        if loc.get(k): sql+=f' AND {k}=?';args.append(loc[k])
    exact=db.execute(sql,args).fetchall()
    aliases=db.execute("SELECT p.*,a.location_id,a.alias_province,a.alias_prefecture,a.alias_county,a.alias_town,a.evidence "
                       "FROM place_alias a JOIN location_parameter p ON p.id=a.location_id "
                       "WHERE p.document_id=? AND p.applicability=? AND p.review_status IN ('source_checked','structure_checked')",(doc,scope)).fetchall()
    hits={r["id"]:dict(r) for r in exact}
    used=[]
    for r in aliases:
        if all(not loc.get(k) or _name(r["alias_"+k])==loc[k] for k in ("province","prefecture","county","town")):
            hits[r["location_id"]]=dict(r);used.append({"location_id":r["location_id"],"evidence":r["evidence"]})
    return list(hits.values()),used


def _site(site,db,sources):
    if not site: return None,{},["site.class及勘察依据，或经确认的场地分类计算资料"]
    evidence=site.get("evidence","").strip()
    if not evidence: return None,{},["site.evidence（勘察报告、页码或其他已确认依据）"]
    if "class" in site:
        if any(k in site for k in ("cover_depth_m","equivalent_vs_m_s","rock_vs_m_s","layers")):
            raise ValueError("场地类别直接输入与计算输入请分开，避免相互矛盾")
        cls=_name(site["class"]).replace("类场地","").replace("类","")
        if cls not in SITE_CLASSES: raise ValueError("场地类别须为I0/I1/II/III/IV，不能只填I类")
        return cls,{"method":"survey_class","evidence":evidence},[]
    if not site.get("allow_appendix_d"):
        return None,{},["site.allow_appendix_d=true（明确选择附录D分类方法）"]
    rule=_rule(db,"site_classification",sources)
    if "cover_depth_m" not in site: return None,{},["site.cover_depth_m（按勘察确认的覆盖层厚度）"]
    depth=_number(site["cover_depth_m"],"覆盖层厚度",0)
    if depth==0:
        if "equivalent_vs_m_s" in site or "layers" in site:
            raise ValueError("覆盖层厚度为0时须提供rock_vs_m_s")
        speed=_number(site.get("rock_vs_m_s"),"岩石剪切波速",0)
        for lower,upper,cls in rule["rock"]:
            if speed>lower and (upper is None or speed<=upper):
                return cls,{"method":"appendix_d","rock_vs_m_s":speed,"cover_depth_m":depth,"evidence":evidence},[]
        raise ValueError("该岩石波速与厚度组合不在表D.1给定单元内，需勘察判定")
    if "rock_vs_m_s" in site: raise ValueError("覆盖层厚度>0时应提供等效波速或土层资料")
    if ("equivalent_vs_m_s" in site)==("layers" in site):
        raise ValueError("应提供equivalent_vs_m_s或layers中的一种")
    details={"method":"appendix_d","cover_depth_m":depth,"evidence":evidence}
    if "layers" in site:
        layers=site["layers"]
        if not isinstance(layers,list) or not 1<=len(layers)<=1000: raise ValueError("layers须为1～1000个土层")
        target=min(depth,rule["equivalent_depth_cap_m"]);remaining=target;travel=0
        for layer in layers:
            _keys(layer,{"thickness_m","vs_m_s"},"土层")
            thick=_number(layer.get("thickness_m"),"土层厚度",0)
            vs=_number(layer.get("vs_m_s"),"土层波速",0)
            if thick<=0 or vs<=0: raise ValueError("土层厚度和波速须大于0")
            used=min(remaining,thick);travel+=used/vs;remaining-=used
        if remaining>1e-8: raise ValueError("土层厚度未覆盖min(覆盖层厚度,20m)")
        speed=target/travel;details["equivalent_depth_m"]=target
    else:
        speed=_number(site["equivalent_vs_m_s"],"等效剪切波速",0)
    details["equivalent_vs_m_s"]=round(speed,8)
    for row in rule["soil"]:
        if row["vs_min_exclusive"]<speed<=row["vs_max_inclusive"]:
            cls=row["classes"][bisect_right(row["depth_cuts_m"],depth)]
            return cls,details,[]
    raise ValueError("该土层波速与覆盖层厚度组合不在表D.1给定单元内，需勘察判定")


def site_factor(pga,cls,rule):
    col=rule["site_columns"].index(cls);knots=rule["pga_knots_g"];values=rule["values"]
    if pga<=knots[0]: return values[0][col]
    if pga>=knots[-1]: return values[-1][col]
    right=bisect_right(knots,pga);left=right-1
    fraction=(pga-knots[left])/(knots[right]-knots[left])
    return round(values[left][col]+fraction*(values[right][col]-values[left][col]),10)


def catalog(db_path=DEFAULT_DB):
    with connect(db_path) as db:
        return {"engine_version":ENGINE_VERSION,"dataset_version":db.execute("SELECT value FROM metadata WHERE key='dataset_version'").fetchone()[0],
            "profiles":{"regional_2015":"GB18306通用区划基准；建筑以外系统采用相应专业规范作后续处理",
                        "building_2016":"GB50011（2016年版）建筑规则"},
            "coverage":[dict(r) for r in db.execute("SELECT document_id,province,applicability,count(*) AS count FROM location_parameter WHERE review_status IN ('source_checked','structure_checked') GROUP BY 1,2,3")],
            "review_counts":[dict(r) for r in db.execute('SELECT document_id,review_status,count(*) AS count FROM location_parameter GROUP BY 1,2')],
            "national_raw_rows":db.execute("SELECT count(*) FROM extracted_row").fetchone()[0],
            "national_extracted_rows_pending_review":db.execute("SELECT count(*) FROM extracted_row WHERE review_status='source_exception'").fetchone()[0],
            "national_raw_status":[dict(r) for r in db.execute('SELECT review_status,count(*) AS count FROM extracted_row GROUP BY 1')],
            "source_count_differences":db.execute("SELECT count(*) FROM extraction_audit WHERE audit_kind='source_count_difference'").fetchone()[0],
            "knowledge_pages":db.execute('SELECT count(*) FROM source_page').fetchone()[0],
            "knowledge_sections":[dict(r) for r in db.execute('SELECT * FROM source_section ORDER BY document_id,first_page')],
            "review_note":"全国乡镇完成结构校验与异常页抽查，未逐条图像复核。建筑县级中心库仅启用已图核条目；其余全国附录A可检索原文，不由OCR直接计算。",
            "spatial_zones":db.execute("SELECT count(*) FROM spatial_zone WHERE review_status='source_checked'").fetchone()[0],
            "source_versions":[dict(r) for r in db.execute("SELECT id,code,edition,file_sha256,admin_vintage,source_note FROM standard_document")],
            "scope_note":"表格只适用于所列城镇中心/乡镇政府所在地；不能外推至整个行政区域。",
            "site_classes":list(SITE_CLASSES)}


def match_parameters(request,db_path=DEFAULT_DB):
    loc=_validate(request)
    with connect(db_path) as db:
        base={"engine_version":ENGINE_VERSION,"dataset_version":db.execute("SELECT value FROM metadata WHERE key='dataset_version'").fetchone()[0],
              "asset_id":request.get("asset_id"),"profile":request["profile"],"location_input":loc,
              "ready_for_spectrum":False,"parameters":None,"sources":[],"missing_fields":[]}
        def stop(status,message,missing=(),**extra):
            return {**base,"status":status,"message":message,"missing_fields":list(missing),**extra}
        if loc.get("scope")=="project_site" or ("longitude" in loc and not loc.get("scope")):
            return stop("needs_spatial_data","所给PDF未包含实际区划图A.1/B.1；尚无可用权威地震动分区几何。请补充空间数据或场址专门研究成果。")
        if not loc.get("province") or not (loc.get("county") or (loc.get('prefecture') and loc.get('town'))):
            return stop("needs_location","请提供省和区县；原表未列区县的条目可提供省、地级地区和乡镇。",["location.province","location.county或prefecture+town"])
        scope=loc.get("scope")
        if not scope or not request.get("scope_confirmed",False):
            return stop("needs_scope_confirmation","请确认查询位置为所列乡镇政府所在地或县级城镇中心；普通工程场址应按坐标区划查询。",
                        ["location.scope","scope_confirmed=true"])
        if scope=="township_seat" and not loc.get("town"):
            return stop("needs_location","乡镇所在地匹配需要规范原名，不能用区县参数代替。",["location.town"])
        if scope in ("county_center","city_seat") and loc.get("town"):
            raise ValueError("county_center/city_seat查询不得携带town；乡镇应明确选择township_seat")
        if scope=="county_center" and request["profile"]!="building_2016":
            return stop("needs_location","通用区划方案使用GB18306附录C的具体城镇条目；GB50011县级中心表仅为建筑方案启用。",["location.town","location.scope=township_seat"])
        rows,aliases=_resolve(db,loc,scope)
        if not rows:
            sql="SELECT * FROM extracted_row WHERE review_status='source_exception'";args=[]
            for k in ('province','prefecture','county','town'):
                if loc.get(k): sql+=f' AND {k}=?';args.append(loc[k])
            exceptions=[dict(r) for r in db.execute(sql,args)] if scope=='township_seat' else []
            if exceptions:
                return stop('needs_source_review','命中原表异常记录，保留原始值但不提供可计算参数。',exceptions=exceptions)
            if scope=='county_center':
                from .knowledge import search_sources
                refs=search_sources({'document_id':'gb50011','province':loc['province'],'query':loc.get('county',''),'limit':5},db_path)
                if not refs['results']:
                    refs=search_sources({'document_id':'gb50011','province':loc['province'],'limit':5},db_path)
                return stop('needs_source_review','该县级中心的全国附录A原文已收录，尚未完成该条OCR与参数的逐项图核。请核对原表；可另查附录C中的具体乡镇所在地。',source_lookup=refs)
            return stop("not_in_active_library","未命中规范原名，请核对历史名称和行政层级；可调用地名目录或原文检索，不由相邻城镇补值。")
        if len(rows)>1:
            return stop("ambiguous_location","存在多个同名记录，请补充上级行政层级。",["location.prefecture"],
                candidates=[{k:r[k] for k in ("id","province","prefecture","county","town")} for r in rows])
        row=rows[0];sources=base["sources"];sources.append(_source(db,row["document_id"],row["pdf_page"],row["clause"],ident=row["id"]))
        _rule(db,"scope_"+row["document_id"],sources)
        pga,tg_ii=row["pga_ii_g"],row["tg_ii_s"]
        group=row["design_group"] or _rule(db,"group_from_ii_tg",sources)[f"{tg_ii:.2f}"]
        if row["document_id"]=="gb50011": _rule(db,"group_from_ii_tg",sources)
        intensity=row["intensity"]
        if intensity is None:
            for low,high,value in _rule(db,"regional_intensity",sources):
                if low<=pga and (high is None or pga<high): intensity=value;break
        params={"basic_pga_ii_g":pga,"basic_tg_ii_s":tg_ii,"regional_intensity":intensity,
                "design_basic_acceleration_g":pga if request["profile"]=="building_2016" else None,
                "building_design_group":group if request["profile"]=="building_2016" else None,
                "building_group_reference":group,"site_class":None,"site_fa":None,
                "site_basic_pga_g":None,"site_basic_tg_s":None,"target_tg_s":None,"alpha_max":None}
        field_sources={"basic_pga_ii_g":[row["id"]],"basic_tg_ii_s":[row["id"]],
                       "regional_intensity":[row["id"] if row["intensity"] else "regional_intensity"],
                       "building_group_reference":[row["id"] if row["design_group"] else "group_from_ii_tg"]}
        if row["document_id"]=="gb50011": field_sources["basic_tg_ii_s"].append("group_from_ii_tg")
        if request["profile"]=="building_2016":
            _rule(db,"design_intensity",sources)
            field_sources["design_basic_acceleration_g"]=[row["id"],"design_intensity"]
            field_sources["building_design_group"]=field_sources["building_group_reference"]
        cls,site_details,missing=_site(request.get("site",{}),db,sources)
        level=request.get("hazard_level","basic");notes=[row['check_note']]
        constraint=None
        if request["profile"]=="regional_2015":
            levels=_rule(db,"regional_hazard_levels",sources);constraint=dict(levels[level])
            if "pga_factor_min" in constraint:
                constraint["pga_ii_lower_bound_g"]=round(pga*constraint["pga_factor_min"],8)
            if "pga_factor_range" in constraint:
                constraint["pga_ii_range_g"]=[round(pga*f,8) for f in constraint["pga_factor_range"]]
            if level!="basic":
                missing.append("目标地震水准Ⅱ类场地PGA选值及依据（本版仅返回规范下限或推荐范围）")
                notes.append("地震水准给出的PGA下限或推荐范围需另行确定取值；本程序不擅自选取倍数。场地Fa应在选定的相应水准Ⅱ类PGA处计算。")
        elif level=="very_rare":
            notes.append("本库未从GB50011录入极罕遇地震参数，需另行确定依据。")
        if cls:
            params["site_class"]=cls
            rule_id="building_tg" if request["profile"]=="building_2016" else "regional_tg"
            rule=_rule(db,rule_id,sources)
            params["site_basic_tg_s"]=rule["values"][f"{tg_ii:.2f}"][rule["site_columns"].index(cls)]
            field_sources["site_basic_tg_s"]=[row["id"],rule_id]
            params["target_tg_s"]=params["site_basic_tg_s"]
            if level=="rare":
                increment=.05 if request["profile"]=="building_2016" else request.get("rare_tg_increment_s")
                if increment is None:
                    params["target_tg_s"]=None;missing.append("rare_tg_increment_s（按GB18306选定≥0.05s的增量）")
                else: params["target_tg_s"]=round(params["target_tg_s"]+increment,8)
            elif level=="very_rare":
                params["target_tg_s"]=None;missing.append("极罕遇地震特征周期的专门依据")
            field_sources["target_tg_s"]=field_sources["site_basic_tg_s"]+(["regional_hazard_levels"] if level=="rare" and request["profile"]=="regional_2015" else [])
            if cls=="II":
                params["site_fa"]=1;params["site_basic_pga_g"]=pga
                field_sources["site_fa"]=[row["id"]]
                field_sources["site_basic_pga_g"]=[row["id"]]
            elif request.get("apply_appendix_e",False):
                factor=site_factor(pga,cls,_rule(db,"site_fa",sources))
                params["site_fa"]=factor;params["site_basic_pga_g"]=round(pga*factor,8)
                field_sources["site_basic_pga_g"]=[row["id"],"site_fa"]
                field_sources["site_fa"]=["site_fa"]
                notes.append("场地PGA按资料性附录E选用；调整后PGA不用于重新判定地区烈度或建筑分组。")
            elif request["profile"]=="regional_2015":
                missing.append("非Ⅱ类场地PGA调整方案（可明确选择apply_appendix_e=true）")
            if request["profile"]=="building_2016" and level in ("frequent","rare"):
                alpha=_rule(db,"alpha_max",sources)
                params["alpha_max"]=alpha[level][alpha["pga_columns"].index(pga)]
                field_sources["alpha_max"]=[row["id"],"alpha_max"]
        if request["profile"]=="regional_2015":
            notes.append("building_group_reference仅按GB50011条文说明提供建筑分组参考；专业系统规则须在后续模块单独选择。")
        ready=bool(cls and params["target_tg_s"] is not None and not missing)
        if request["profile"]=="regional_2015" and level!="basic": ready=False
        notes.append("本结果为所选标准版本下的地区地震动参数；抗震设防类别、安评批复和地方规定需作为独立依据，不由设施名称自动提高PGA。")
        return {**base,"status":"matched" if ready else "matched_baseline", "ready_for_spectrum":ready,
                "message":"已匹配，参数及出处见结果。" if ready else "已匹配地区基准；场地或所选地震水准仍有待补充项。",
                "matched_location":{k:row[k] for k in ("id","province","prefecture","county","town","admin_vintage","applicability","review_status")},
                "aliases_used":aliases,"scope_confirmation":"由调用方明确声明适用范围，程序未执行空间验证",
                "source_occurrences":[dict(r) for r in db.execute('SELECT id,document_id,pdf_page,raw_fragment,review_status,check_note FROM extracted_row WHERE location_id=?',(row['id'],))],
                "hazard_level":level,"parameters":params,"hazard_pga_constraint_ii":constraint,
                "site_resolution":site_details,"field_sources":field_sources,"missing_fields":missing,"notes":notes}


def save_run(request,result,db_path=DEFAULT_DB):
    """Append a trace without altering source records; called only by explicit save."""
    ident=uuid.uuid4().hex
    raw=json.dumps(request,ensure_ascii=False,sort_keys=True,allow_nan=False)
    with closing(sqlite3.connect(db_path)) as db:
        with db:
            db.execute("INSERT INTO match_run VALUES (?,?,?,?,?,?,?)",(ident,datetime.now(timezone.utc).isoformat(),
                ENGINE_VERSION,result["dataset_version"],hashlib.sha256(raw.encode()).hexdigest(),raw,
                json.dumps(result,ensure_ascii=False,allow_nan=False)))
    return ident
