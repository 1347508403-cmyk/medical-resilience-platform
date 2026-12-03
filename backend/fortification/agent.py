"""Local orchestration agent, also usable as the tool executor for an LLM agent.

Free text proposes location fields only. Their use requires confirmation;
scope, standard profile and survey evidence are always structured inputs.
"""
from __future__ import annotations

import copy
import unicodedata
from .matcher import DEFAULT_DB, PROFILES, _keys, _name, catalog, connect, match_parameters
from .knowledge import search_sources


def run_agent(payload,db_path=DEFAULT_DB):
    _keys(payload,{"message","context","confirm_extracted_location","action","source_query"},"智能体请求")
    message=payload.get("message","")
    if not isinstance(message,str) or len(message)>10000:
        raise ValueError("message须为不超过10000字符的文本")
    if "confirm_extracted_location" in payload and not isinstance(payload["confirm_extracted_location"],bool):
        raise ValueError("confirm_extracted_location须为布尔值")
    if payload.get('action','match') not in ('match','sources'): raise ValueError('action须为match或sources')
    if payload.get('action')=='sources':
        query=payload.get('source_query',{'query':message})
        result=search_sources(query,db_path)
        return {'agent_type':'local_rule_orchestrator','status':result['status'],'tool_called':True,
            'tool_name':'search_standard_sources','tool_arguments':query,'result':result,
            'answer':f"找到{result['total']}个原文页。以下内容作为检索证据，不直接转换为计算参数。"}
    if 'source_query' in payload: raise ValueError('source_query仅用于action=sources')
    context=payload.get("context",{})
    if not isinstance(context,dict): raise ValueError("context须为对象")
    request=copy.deepcopy(context)
    if not isinstance(request.get("location",{}),dict): raise ValueError("location须为对象")
    location=request.setdefault("location",{})
    proposal={};conflicts=[]
    normalized="".join(unicodedata.normalize("NFKC",message).split())
    with connect(db_path) as db:
        records=[dict(r) for r in db.execute("SELECT province,prefecture,county,town FROM location_parameter WHERE review_status IN ('source_checked','structure_checked') UNION SELECT province,prefecture,county,town FROM extracted_row WHERE review_status='source_exception'")]
    names_by_field={field:{r[field] for r in records if r[field]} for field in ('province','prefecture','county','town')}
    spans=[]
    for name in set().union(*names_by_field.values()):
        start=normalized.find(_name(name))
        while start>=0:
            spans.append((start,start+len(_name(name)),name))
            start=normalized.find(_name(name),start+1)
    # A county name embedded inside a longer township name is not a second place.
    maximal={name for start,end,name in spans if not any(s<=start and e>=end and e-s>end-start for s,e,_ in spans)}
    for field in ("province","prefecture","county","town"):
        names=names_by_field[field]&maximal
        if len(names)>1:
            # Two equal street names in different districts are handled by the matcher;
            # two different names in one sentence require explicit selection.
            conflicts.append({"field":field,"candidates":sorted(names)})
        elif names:
            value=next(iter(names))
            if location.get(field) and _name(location[field])!=_name(value):
                conflicts.append({"field":field,"context":location[field],"message_candidate":value})
            elif not location.get(field): proposal[field]=value
    merged={**location,**proposal}
    if proposal and not conflicts and not any(all(not merged.get(k) or _name(r[k])==_name(merged[k]) for k in names_by_field) for r in records):
        conflicts.append({'field':'administrative_path','proposed_location':proposal,
            'message':'这些地名不属于库中的同一行政层级，请检查省、市、区县和乡镇组合。'})
    if conflicts:
        return {"agent_type":"local_rule_orchestrator","status":"needs_clarification","conflicts":conflicts,
                "questions":["文字中含多个地名或与已有上下文不一致，请在context.location中明确选择。"],"tool_called":False}
    if proposal and not payload.get("confirm_extracted_location",False):
        return {"agent_type":"local_rule_orchestrator","status":"needs_location_confirmation",
                "proposed_location":proposal,"context":request,"tool_called":False,
                "questions":["请确认提取的地名；确认后传confirm_extracted_location=true。适用范围和场地类别仍需单独提供。"]}
    location.update(proposal)
    if request.get("profile") not in PROFILES:
        return {"agent_type":"local_rule_orchestrator","status":"needs_profile","context":request,"tool_called":False,
                "questions":["请选择regional_2015（通用区划基准）或building_2016（建筑规范）。"]}
    result=match_parameters(request,db_path)
    answer=result["message"]
    if result["parameters"]:
        p=result["parameters"]
        answer+=f" Ⅱ类场地基本PGA为{p['basic_pga_ii_g']:.2f}g，基本特征周期为{p['basic_tg_ii_s']:.2f}s。"
        if p["building_design_group"]: answer+=f" 建筑设计地震分组为第{p['building_design_group']}组。"
        if p["site_basic_tg_s"] is not None: answer+=f" {p['site_class']}类场地基本特征周期为{p['site_basic_tg_s']:.2f}s。"
    return {"agent_type":"local_rule_orchestrator","status":result["status"],"tool_called":True,
            "tool_name":"match_fortification_parameters","tool_arguments":request,"answer":answer,
            "questions":result["missing_fields"],"result":result}


def agent_catalog(db_path=DEFAULT_DB):
    return {"agent_type":"local_rule_orchestrator","external_model_required":False,
            "tool_contract":"tools.json","workflow":"提取地名候选→确认→检查缺项→确定性匹配→解释出处",
            "library":catalog(db_path)}
