"""Search every supplied PDF page; retrieval text never becomes numeric input."""
from __future__ import annotations

import re
from .matcher import DEFAULT_DB, _keys, _name, _source, connect

BUILDING_SECTIONS = [
    ('北京市',189),('天津市',189),('河北省',189),('山西省',192),('内蒙古自治区',193),
    ('辽宁省',195),('吉林省',197),('黑龙江省',198),('上海市',200),('江苏省',200),
    ('浙江省',202),('安徽省',203),('福建省',204),('江西省',205),('山东省',207),
    ('河南省',209),('湖北省',211),('湖南省',212),('广东省',214),('广西壮族自治区',216),
    ('海南省',217),('重庆市',218),('四川省',218),('贵州省',221),('云南省',223),
    ('西藏自治区',225),('陕西省',227),('甘肃省',228),('青海省',230),('宁夏回族自治区',231),
    ('新疆维吾尔自治区',232),('香港特别行政区',234),('澳门特别行政区',234),('台湾省',234),
]


def search_sources(request, db_path=DEFAULT_DB):
    _keys(request, {'query','document_id','province','pdf_page','limit'}, '原文检索请求')
    query=request.get('query','')
    if not isinstance(query,str) or len(query)>200: raise ValueError('query须为不超过200字符的文本')
    doc=request.get('document_id','')
    if doc not in ('','gb18306','gb50011'): raise ValueError('document_id须为gb18306或gb50011')
    province=_name(request.get('province',''))
    limit=request.get('limit',5)
    if isinstance(limit,bool) or not isinstance(limit,int) or not 1<=limit<=50: raise ValueError('limit须为1～50的整数')
    page=request.get('pdf_page')
    if page is not None and (isinstance(page,bool) or not isinstance(page,int) or page<1): raise ValueError('pdf_page须为正整数')
    if not any((query,province,page)): raise ValueError('请提供关键词、省级地区或PDF页码')
    terms=[_name(t) for t in re.split(r'[\s,，;；]+',query) if t]
    with connect(db_path) as db:
        sql='SELECT * FROM source_page WHERE 1=1';args=[]
        if doc: sql+=' AND document_id=?';args.append(doc)
        if page is not None: sql+=' AND pdf_page=?';args.append(page)
        if province:
            sql+=' AND EXISTS (SELECT 1 FROM source_section s WHERE s.document_id=source_page.document_id AND s.province=? AND source_page.pdf_page BETWEEN s.first_page AND s.last_page)'
            args.append(province)
        ranked=[]
        for row in db.execute(sql,args):
            compact=_name_unlimited(row['extracted_text'])
            score=sum(compact.count(t) for t in terms)
            if terms and not score: continue
            ranked.append((score,dict(row)))
        ranked.sort(key=lambda x:(-x[0],x[1]['document_id'],x[1]['pdf_page']))
        results=[]
        for score,row in ranked[:limit]:
            source=_source(db,row['document_id'],row['pdf_page'],row['section'],kind='source_text')
            path=db.execute('SELECT original_path FROM standard_document WHERE id=?',(row['document_id'],)).fetchone()[0]
            results.append({**source,'document_id':row['document_id'],'text':row['extracted_text'],
                'original_path':path,'score':score,'numeric_use':'原文/OCR检索结果，未经逐条校正的文字不得自动转成计算参数'})
    return {'status':'source_results' if results else 'source_not_found','results':results,
        'total':len(ranked),'truncated':len(ranked)>limit,
        'note':'检索覆盖两份PDF全部774页。OCR可能含错字；数值匹配仅调用结构化匹配工具。省级筛选只覆盖地区参数附录。'}


def _name_unlimited(value):
    return re.sub(r'\s+','',value).replace('（','(').replace('）',')')


def list_locations(request, db_path=DEFAULT_DB):
    _keys(request, {'province','prefecture','county','town','applicability','query','limit','field'}, '地名查询')
    limit=request.get('limit',100)
    if isinstance(limit,bool) or not isinstance(limit,int) or not 1<=limit<=2000: raise ValueError('limit须为1～2000的整数')
    field=request.get('field')
    if field is not None and field not in ('province','prefecture','county','town'): raise ValueError('field须为province/prefecture/county/town')
    with connect(db_path) as db:
        sql="SELECT id,province,prefecture,county,town,applicability,review_status,document_id,pdf_page FROM location_parameter WHERE review_status IN ('source_checked','structure_checked')"
        args=[]
        for key in ('province','prefecture','county','town','applicability'):
            if key in request: sql+=f' AND {key}=?';args.append(_name(request[key]))
        if request.get('query'):
            sql+=" AND instr(province||prefecture||county||town,?)>0";args.append(_name(request['query']))
        if field:
            sql=f'SELECT DISTINCT {field} AS name FROM ({sql}) ORDER BY name LIMIT ?'
        else: sql+=' ORDER BY province,prefecture,county,town LIMIT ?'
        args.append(limit+1)
        rows=[dict(r) for r in db.execute(sql,args)]
    if field: return {'field':field,'values':[r['name'] for r in rows[:limit]],'truncated':len(rows)>limit}
    return {'locations':rows[:limit],'truncated':len(rows)>limit,
        'note':'保留规范原名。未出现的现代名称不能自动推断为历史条目；省级或地级列表可通过catalog查询。'}
