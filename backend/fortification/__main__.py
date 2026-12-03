"""python -m backend.fortification catalog|match|batch|agent|sources|locations"""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
import sys
from .agent import run_agent
from .matcher import DEFAULT_DB, catalog, match_parameters, save_run
from .knowledge import search_sources, list_locations


def match_batch(requests,db_path=DEFAULT_DB):
    if not isinstance(requests,list) or not 1<=len(requests)<=2000:
        raise ValueError("批量请求须为1～2000条JSON对象")
    results=[]
    for index,request in enumerate(requests,1):
        try: results.append(match_parameters(request,db_path))
        except ValueError as exc:
            results.append({"row":index,"asset_id":request.get("asset_id") if isinstance(request,dict) else None,
                            "status":"invalid_request","message":str(exc),"parameters":None})
    return results


def read_csv(path):
    allowed={"asset_id","system_type","profile","province","prefecture","county","town","scope",
             "scope_confirmed","site_class","site_evidence","hazard_level","apply_appendix_e","longitude","latitude","crs"}
    def boolean(value):
        if value.lower() not in ("true","false"): raise ValueError("CSV布尔字段只接受true/false")
        return value.lower()=="true"
    out=[]
    with path.open(encoding="utf-8-sig",newline="") as stream:
        reader=csv.DictReader(stream)
        if not reader.fieldnames or set(reader.fieldnames)-allowed:
            raise ValueError("CSV列名不符合模板")
        for row in reader:
            if None in row: raise ValueError("CSV某行的列数多于表头")
            row={k:v.strip() for k,v in row.items() if v and v.strip()}
            req={k:row[k] for k in ("asset_id","system_type","profile","hazard_level") if k in row}
            req["location"]={k:row[k] for k in ("province","prefecture","county","town","scope","crs") if k in row}
            for k in ("longitude","latitude"):
                if k in row: req["location"][k]=float(row[k])
            for k in ("scope_confirmed","apply_appendix_e"):
                if k in row: req[k]=boolean(row[k])
            if "site_class" in row or "site_evidence" in row:
                req["site"]={"class":row.get("site_class",""),"evidence":row.get("site_evidence","")}
            out.append(req)
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["catalog","match","batch","agent","sources","locations"])
    parser.add_argument("--input",type=Path)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--db",type=Path,default=DEFAULT_DB)
    parser.add_argument("--save",action="store_true",help="将匹配输入、结果和版本追溯信息写入match_run")
    args=parser.parse_args()
    try:
        if args.action=="catalog":
            if args.save: raise ValueError("catalog不生成匹配记录")
            result=catalog(args.db)
        else:
            if not args.input: parser.error("此操作需要--input")
            payload=read_csv(args.input) if args.input.suffix.lower()==".csv" else json.loads(args.input.read_text(encoding="utf-8-sig"))
            if args.action=="match":
                result=match_parameters(payload,args.db)
                if args.save: result["run_id"]=save_run(payload,result,args.db)
            elif args.action=="batch":
                result=match_batch(payload,args.db)
                if args.save:
                    for req,res in zip(payload,result):
                        if res["status"]!="invalid_request": res["run_id"]=save_run(req,res,args.db)
            elif args.action in ('sources','locations'):
                if args.save: raise ValueError('检索不生成匹配记录')
                result=(search_sources if args.action=='sources' else list_locations)(payload,args.db)
            else:
                result=run_agent(payload,args.db)
                if args.save and result.get("tool_called") and result['tool_name']=='match_fortification_parameters':
                    result["run_id"]=save_run(result["tool_arguments"],result["result"],args.db)
        text=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
        if args.output:
            args.output.parent.mkdir(parents=True,exist_ok=True)
            args.output.write_text(text+"\n",encoding="utf-8")
        else: print(text)
    except (ValueError,OSError) as exc:
        print(json.dumps({"status":"error","message":str(exc)},ensure_ascii=False),file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
