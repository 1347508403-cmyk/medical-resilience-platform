"""Build a versioned source library from the two supplied PDFs.

PDF parsing needs pypdf; matching itself needs only Python's standard library.
National Appendix C rows pass structural checks; visual checks are labelled
separately. Anomalous values and repeated occurrences remain traceable.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from .national import parse_regional
from .knowledge import BUILDING_SECTIONS

PACKAGE = Path(__file__).resolve().parent
DEFAULT_DB = PACKAGE / "data" / "fortification.sqlite3"
DATASET_VERSION = "supplied-pdfs-2015-2016_national-v2"
CHECKED_SOURCE_HASHES = {
    "gb18306":"45e832081ea791006ba59573f4efaa39c44c94fd1d24a04cfec0dc6f01fa1931",
    "gb50011":"feb4fa0173b852fda75c80ea66206621bd1b07cb85c110600551a7b1fa1cb8a6",
}
BEIJING_COUNTS = {"东城区":17,"西城区":15,"朝阳区":42,"丰台区":21,"石景山区":9,
    "海淀区":29,"门头沟区":13,"房山区":28,"通州区":15,"顺义区":25,"昌平区":20,
    "大兴区":19,"怀柔区":16,"平谷区":18,"密云县":20,"延庆县":18}


def compact(value):
    return re.sub(r"\s+", "", value).replace("（", "(").replace("）", ")")


def beijing_rows(pages):
    county, pending, rows = "", [], []
    skip = {"附录C","规范性附录","行政区划","名称","峰值","加速度","反应谱","特征","周期"}
    for page in pages[11:14]:
        for line in page["text"].splitlines():
            word = compact(line)
            if re.fullmatch(r"[^()]+\(\d+[^)]*\)", word):
                county, pending = word.split("(")[0], []
                continue
            found = re.fullmatch(r"(.*?)\s+(0\.\d{2})\s+(0\.\d{2})", line)
            if found:
                town = "".join(pending) + compact(found[1])
                rows.append((county, town, float(found[2]), float(found[3]), page["pdf_page"]))
                pending = []
            elif re.fullmatch(r"[\u3400-\u9fff()]+", word) and word not in skip and len(word)<20:
                pending.append(word)
    if Counter(row[0] for row in rows) != Counter(BEIJING_COUNTS):
        raise ValueError("北京各区县行数与原表不一致，禁止自动建库")
    if any(not r[1].endswith(("镇","乡","街道")) for r in rows):
        raise ValueError("北京地名存在未处理的断行")
    if len({r[:2] for r in rows}) != 325:
        raise ValueError("北京存在重复或缺失地名")
    return rows


def add_rules(db):
    def add(ident, doc, page, clause, kind, name, values):
        db.execute("INSERT INTO rule VALUES (?,?,?,?,?,?,?)", (ident,doc,page,clause,kind,name,
            json.dumps(values,ensure_ascii=False)))

    pga = {"0.05":6,"0.10":7,"0.15":7,"0.20":8,"0.30":8,"0.40":9}
    tg = {"0.35":[.20,.25,.35,.45,.65],"0.40":[.25,.30,.40,.55,.75],
          "0.45":[.30,.35,.45,.65,.90]}
    add("design_intensity","gb50011",23,"表3.2.2","normative","设计基本加速度与烈度",pga)
    add("group_from_ii_tg","gb50011",332,"附录A条文说明对应表","commentary",
        "由Ⅱ类场地特征周期映射建筑设计地震分组",{"0.35":1,"0.40":2,"0.45":3})
    add("regional_tg","gb18306",9,"8.2 表1","normative","基本地震动场地特征周期",
        {"site_columns":["I0","I1","II","III","IV"],"values":tg})
    add("building_tg","gb50011",50,"5.1.4 表5.1.4-2","normative","建筑场地特征周期",
        {"site_columns":["I0","I1","II","III","IV"],"values":tg,"rare_increment_s":.05})
    add("alpha_max","gb50011",50,"表5.1.4-1及注","normative","水平地震影响系数最大值",
        {"pga_columns":[.05,.10,.15,.20,.30,.40],"frequent":[.04,.08,.12,.16,.24,.32],
         "rare":[.28,.50,.72,.90,1.20,1.40]})
    add("regional_intensity","gb18306",248,"附录G 表G.1","normative","Ⅱ类场地加速度与烈度",
        [[.04,.09,6],[.09,.19,7],[.19,.38,8],[.38,.75,9],[.75,None,10]])
    add("site_fa","gb18306",246,"附录E 表E.1、E.1及E.2","informational","场地加速度调整系数",
        {"site_columns":["I0","I1","II","III","IV"],"pga_knots_g":[.05,.10,.15,.20,.30,.40],
         "values":[[.72,.80,1,1.30,1.25],[.74,.82,1,1.25,1.20],[.75,.83,1,1.15,1.10],
                   [.76,.85,1,1,1],[.85,.95,1,1,.95],[.90,1,1,1,.90]],
         "between_knots":"linear","outside_knots":"constant_endpoint"})
    add("site_classification","gb18306",245,"附录D 表D.1、D.2","informational","场地类别划分与等效波速",
        {"equivalent_depth_cap_m":20,"rock":[[800,None,"I0"],[500,800,"I1"]],
         "soil":[{"vs_min_exclusive":250,"vs_max_inclusive":500,"depth_cuts_m":[5],"classes":["I1","II"]},
                 {"vs_min_exclusive":150,"vs_max_inclusive":250,"depth_cuts_m":[3,50],"classes":["I1","II","III"]},
                 {"vs_min_exclusive":0,"vs_max_inclusive":150,"depth_cuts_m":[3,15,80],"classes":["I1","II","III","IV"]}]})
    add("regional_hazard_levels","gb18306",9,"6.2及7.2","normative","地震水准约束及推荐值范围",
        {"basic":{"pga_factor":1,"exceedance":"50年10%"},
         "frequent":{"pga_factor_min":1/3,"minimum_inclusive":True,"exceedance":"50年63%"},
         "rare":{"pga_factor_range":[1.6,2.3],"tg_increment_min_s":.05,"exceedance":"50年2%"},
         "very_rare":{"pga_factor_range":[2.7,3.2],"exceedance":"年超越概率10^-4"}})
    add("scope_gb18306","gb18306",12,"附录C C.1、C.2；6.1.1、7.1.1见PDF8～9","normative",
        "城镇表适用范围",{"applicability":"township_seat","reference_site":"II"})
    add("scope_gb50011","gb50011",23,"3.2.4；附录A条文说明见PDF331","normative",
        "建筑附录A适用范围",{"applicability":"county_center"})


def build(cache, destination=DEFAULT_DB):
    cache, destination = Path(cache), Path(destination)
    history=[]
    if destination.exists():
        with closing(sqlite3.connect(destination)) as old:
            history=old.execute('SELECT * FROM match_run').fetchall()
    pages = {key:json.loads((cache/f"{key}_pages.json").read_text(encoding="utf-8"))
             for key in ("gb18306","gb50011")}
    # Temporary database + atomic replace prevents half-built libraries.
    destination.parent.mkdir(parents=True,exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=destination.parent,suffix=".sqlite3",delete=False)
    temporary = Path(handle.name)
    handle.close()
    db = sqlite3.connect(temporary)
    try:
        db.executescript((PACKAGE/"schema.sql").read_text(encoding="utf-8"))
        db.execute("INSERT INTO metadata VALUES ('dataset_version',?)",(DATASET_VERSION,))
        titles = {"gb18306":("GB 18306-2015","2015","中国地震动参数区划图","GB/T2260-2007；乡镇简册2014"),
                  "gb50011":("GB 50011-2010","2016年版","建筑抗震设计规范","行政区划简册2015及截至2015-09-12变更")}
        for key, values in titles.items():
            meta=json.loads((cache/f"{key}_metadata.json").read_text(encoding="utf-8"))
            if meta["sha256"]!=CHECKED_SOURCE_HASHES[key]:
                raise ValueError(f"{key}不是已核对的源文件；新版本须重新复核，禁止继承已核对状态")
            db.execute("INSERT INTO standard_document VALUES (?,?,?,?,?,?,?,?)",
                (key,*values[:3],meta["sha256"],meta["path"],values[3],
                 "按用户提供版本建库；不表示已核查2026年现行适用性"))
            for p in pages[key]:
                n=p["pdf_page"]
                printed = str(n-6) if key=="gb18306" and n>=7 else (str(n-17) if 189<=n<=234 else {23:"6",50:"33",331:"315",332:"316"}.get(n,""))
                section="附录C" if key=="gb18306" and 12<=n<=244 else ("附录A" if key=="gb50011" and 189<=n<=234 else "原文页")
                db.execute("INSERT INTO source_page VALUES (?,?,?,?,?)",
                    (key,n,printed,section,p["text"]))

        checked = "codex_render_check_2026-10-20"
        rows,audit=parse_regional(pages['gb18306'])
        seen={};bj_index=0
        for row in rows:
            key=tuple(row[k] for k in ('province','prefecture','county','town','applicability'))
            status='structure_checked';note='全附录数值行对账、行政层级和断行检查；经过异常页抽查，非逐条图像复核。'
            ident='c-'+hashlib.sha256('|'.join(key).encode()).hexdigest()[:20]
            if row['province']=='北京市':
                bj_index+=1;ident=f'c1-bj-{bj_index:03}'
                status='source_checked';note='对照PDF12～14页图像和各区县行数核对；保留规范历史名称。'
            if row['tg_ii_s'] not in (.35,.40,.45):
                status='source_exception';ident=None
                note=f"原PDF{row['pdf_page']}页{row['county']}{row['town']}特征周期印为{row['tg_ii_s']:g}，已核图；不猜测更正，不进入自动计算。"
            elif key in seen:
                previous=seen[key]
                if (previous['pga_ii_g'],previous['tg_ii_s'])!=(row['pga_ii_g'],row['tg_ii_s']):
                    raise ValueError(('同名条目数值冲突，需隔离',key))
                status='duplicate';ident=previous['id'];note='户县甘河镇在原PDF216页同名同值重复；查询合并，保留两个来源出现记录。'
            else:
                db.execute('INSERT INTO location_parameter VALUES ('+','.join('?' for _ in range(18))+')',
                    (ident,'gb18306',row['pdf_page'],f"表C.{row['table_no']}",*key[:4],row['town'] or row['county'],
                     'GB/T2260-2007；乡镇简册2014',row['applicability'],row['pga_ii_g'],row['tg_ii_s'],None,None,
                     status,checked if status=='source_checked' else 'national_structure_check_2026-10-20',note))
                seen[key]={**row,'id':ident}
            raw=f"{row['town'] or row['county']} {row['pga_ii_g']:.2f} {row['tg_ii_s']:g}"
            db.execute('INSERT INTO extracted_row VALUES (NULL,'+','.join('?' for _ in range(14))+')',
                ('gb18306',row['pdf_page'],row['table_no'],row['province'],raw,row['pga_ii_g'],row['tg_ii_s'],
                 status,ident,*key[:4],note))
        if bj_index!=325 or len(rows)!=40488: raise ValueError('全国/北京总行数校验失败')
        for check in audit['header_checks']:
            kind='count_match' if check['count']==check['actual'] else 'source_count_difference'
            db.execute('INSERT INTO extraction_audit VALUES(NULL,?,?,?,?,?)',
                ('gb18306',kind,check['province'],check['page'],json.dumps(check,ensure_ascii=False)))
        db.execute('INSERT INTO metadata VALUES (?,?)',('national_audit_summary',json.dumps({k:v for k,v in audit.items() if k!='header_checks'},ensure_ascii=False)))
        for province in audit['provinces']:
            pp=[r['pdf_page'] for r in rows if r['province']==province]
            table=next(r['table_no'] for r in rows if r['province']==province)
            db.execute('INSERT INTO source_section VALUES (?,?,?,?,?)',('gb18306',f'表C.{table}',province,min(pp),max(pp)))
        for i,(province,first) in enumerate(BUILDING_SECTIONS):
            last=BUILDING_SECTIONS[i+1][1] if i+1<len(BUILDING_SECTIONS) else 234
            db.execute('INSERT INTO source_section VALUES (?,?,?,?,?)',('gb50011',f'A.0.{min(i+1,32)}',province,first,last))
        for province in ('香港特别行政区','澳门特别行政区','台湾省'):
            db.execute('INSERT INTO source_section VALUES (?,?,?,?,?)',('gb18306','表C.32',province,244,244))
        for index,old_county in enumerate(BEIJING_COUNTS,1):
            county={"密云县":"密云区","延庆县":"延庆区"}.get(old_county,old_county)
            db.execute("INSERT INTO location_parameter VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"a-bj-{index:02}","gb50011",189,"A.0.1","北京市","",county,"",county,
                 "2015","county_center",.20,.40,8,2,"source_checked",checked,
                 "对照PDF189页原表核对；仅中心地区；Ⅱ类基准Tg由第二组及PDF332对应表反向映射"))
        # Exact transcription of the final page, including its historical names.
        appendix_rows=[
            ('香港特别行政区','香港',.15,2),('澳门特别行政区','澳门',.10,2),
            ('台湾省','嘉义县、嘉义市、云林县、南投县、彰化县、台中市、苗栗县、花莲县',.40,3),
            ('台湾省','台南县、台中县',.40,2),
            ('台湾省','台北市、台北县、基隆市、桃园县、新竹县、新竹市、宜兰县、台东县、屏东县',.30,3),
            ('台湾省','高雄市、高雄县、金门县',.20,3),('台湾省','澎湖县',.20,2),('台湾省','妈祖县',.05,3),
            ('新疆维吾尔自治区','石河子市、可克达拉市',.20,3),('新疆维吾尔自治区','铁门关市',.20,2),
            ('新疆维吾尔自治区','图木舒克市、五家渠市、双河市',.15,3),('新疆维吾尔自治区','北屯市、阿拉尔市',.10,2),
        ]
        for province,names,pga,group in appendix_rows:
            for name in names.split('、'):
                ident='a-'+hashlib.sha256((province+'|'+name).encode()).hexdigest()[:20]
                db.execute('INSERT INTO location_parameter VALUES ('+','.join('?' for _ in range(18))+')',
                    (ident,'gb50011',234,'A.0.31' if province=='新疆维吾尔自治区' else 'A.0.32',province,'',name,'',name,
                     '2015','county_center',pga,{1:.35,2:.40,3:.45}[group],{.05:6,.10:7,.15:7,.20:8,.30:8,.40:9}[pga],group,
                     'source_checked',checked,'对照PDF234页图像录入；历史地名照录（包括原文“妈祖县”）；Tg由分组映射。'))
        add_rules(db)
        db.executemany('INSERT INTO match_run VALUES (?,?,?,?,?,?,?)',history)
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("外键校验失败")
        db.commit()
        counts={t:db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ["source_page","extracted_row","location_parameter","rule","spatial_zone","source_section","match_run"]}
        db.close()
        temporary.replace(destination)
        return counts
    except BaseException:
        db.close()
        temporary.unlink(missing_ok=True)
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache",type=Path,help="extract_fortification_sources.py产生的缓存目录")
    parser.add_argument("--gb18306",type=Path)
    parser.add_argument("--gb50011",type=Path)
    parser.add_argument("--output",type=Path,default=DEFAULT_DB)
    args=parser.parse_args()
    if not args.cache:
        if not args.gb18306 or not args.gb50011:
            parser.error("提供--cache或同时提供两份PDF路径")
        from pypdf import PdfReader
        with tempfile.TemporaryDirectory() as folder:
            cache=Path(folder)
            for key,path in [("gb18306",args.gb18306),("gb50011",args.gb50011)]:
                pp=[{"pdf_page":i,"text":page.extract_text() or ""} for i,page in enumerate(PdfReader(path).pages,1)]
                (cache/f"{key}_pages.json").write_text(json.dumps(pp,ensure_ascii=False),encoding="utf-8")
                meta={"path":str(path.resolve()),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
                (cache/f"{key}_metadata.json").write_text(json.dumps(meta,ensure_ascii=False),encoding="utf-8")
            print(json.dumps(build(cache,args.output),ensure_ascii=False))
    else:
        print(json.dumps(build(args.cache,args.output),ensure_ascii=False))


if __name__=="__main__":
    main()
