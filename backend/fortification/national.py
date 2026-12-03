"""Reconstruct GB18306 Appendix C in original column order, with count checks."""
from __future__ import annotations

from collections import Counter
import re

SKIP = {'行政区划','名称','峰值','加速度','g','反应谱','特征','周期/','s','GB18306—2015',
        '和基本地震动加速度反应谱特征周期值列表','*'}


def compact(text):
    return re.sub(r'\s+', '', text).replace('（','(').replace('）',')')


def parse_regional(pages):
    tokens=[]; pending=[]; started=False; province=''; table=0
    for page in pages[11:244]:
        n=page['pdf_page'];footnote=False
        for line in page['text'].splitlines():
            word=compact(line)
            heading=re.match(r'表C\.(\d+)(.*)',word)
            if heading:
                started=True
                if '(续)' not in heading[2]:
                    if pending: raise ValueError(('省界前存在未解析文本',pending))
                    table=int(heading[1]); province=heading[2].split('城镇')[0]
                    tokens.append({'kind':'province','name':province,'table':table,'page':n})
                continue
            if not started or table==32 or word in SKIP or word.isdigit() or not word: continue
            if word.startswith(('a北屯市','a三沙市')): continue
            if word.startswith('a'): footnote=True
            if footnote: continue
            # The supplied PDF places the closing parenthesis before 镇.
            if word=='(10街道,119乡)镇': word='(10街道,119乡镇)'
            if word=='铁山区': word='铁山区(1条目)'
            if word=='三沙市a': continue
            count=re.fullmatch(r'([^()]*?)\((\d+.*)\)a?',word)
            if count:
                name=''.join(pending)+count[1];pending=[]
                tokens.append({'kind':'header','name':name,'count':sum(map(int,re.findall(r'\d+',count[2]))),'page':n})
                continue
            values=re.fullmatch(r'(.*?)(0\.\d{2})(0\.\d{1,2})',word)
            if values:
                name=''.join(pending)+values[1];pending=[]
                tokens.append({'kind':'row','name':name,'pga':float(values[2]),'tg':float(values[3]),'page':n})
            else: pending.append(word)
    if pending: raise ValueError(('未解析文本',pending))
    rows=[]; audits=[]; pref=None; county=None
    def close_county():
        nonlocal county
        if county: audits.append({**county,'level':'county','actual':len(rows)-county['start']})
        county=None
    def close_pref():
        nonlocal pref
        if pref: audits.append({**pref,'level':'prefecture','actual':len(rows)-pref['start']})
        pref=None
    for i,t in enumerate(tokens):
        if t['kind']=='province':
            close_county();close_pref();province=t['name'];table=t['table']
        elif t['kind']=='header':
            close_county()
            if pref and len(rows)-pref['start']>=pref['count']: close_pref()
            entry={**t,'province':province,'start':len(rows)}
            if (i+1<len(tokens) and tokens[i+1]['kind']=='header') or t['name']=='大兴安岭地区':
                close_pref(); pref=entry
                if t['name']=='大兴安岭地区': county={**entry,'name':'','count':22}
            else: county=entry
        else:
            name=t['name'];scope='township_seat';cty=county['name'] if county else ''
            prefecture=pref['name'] if pref else ''
            if name in ('北屯市a','铁门关市a','三沙市'):
                close_county();close_pref();cty=name.removesuffix('a');name='';prefecture='';scope='city_seat'
            if not cty and prefecture!='大兴安岭地区': raise ValueError(('缺少区县',t))
            rows.append({'province':province,'prefecture':prefecture,'county':cty,'town':name,
                'applicability':scope,'pga_ii_g':t['pga'],'tg_ii_s':t['tg'],'pdf_page':t['page'],'table_no':table})
    close_county();close_pref()
    issues=[a for a in audits if a['count']!=a['actual']]
    identities=Counter((r['province'],r['prefecture'],r['county'],r['town']) for r in rows)
    duplicates=[(k,v) for k,v in identities.items() if v>1]
    if any(re.search(r'[0-9a-zA-Z*]',r[k]) for r in rows for k in ('province','prefecture','county','town')):
        raise ValueError('行政层级或地名仍混有标题/脚注/数值')
    raw_count=sum(len(re.findall(r'0\.\d{2}\s+0\.\d{1,2}(?!\d)',p['text'])) for p in pages[11:244])
    if raw_count != len(rows): raise ValueError(('原文数值行与结构化记录不一致',raw_count,len(rows)))
    return rows,{'rows':len(rows),'counts_checked':len(audits),'count_issues':issues,'duplicate_names':duplicates,
                 'provinces':dict(Counter(r['province'] for r in rows)), 'header_checks':audits,'raw_numeric_rows':raw_count}
