"""Read-only workbook discovery and combined emergency input template.

Discovery never imports or validates decisions. Existing import endpoints remain
the authority for case binding, content validation and optimistic concurrency.
"""
import io
import zipfile
from xml.etree import ElementTree
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from .medical_emergency_inputs import distances_m


def inspect_workbook(raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=12*1024*1024:
        raise ValueError('请选择不超过12MB的xlsx工作簿')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            items=z.infolist()
            if len(items)>3000 or sum(i.file_size for i in items)>150*1024*1024 or any(i.flag_bits&1 for i in items):
                raise ValueError('工作簿展开体积或加密方式不支持')
            if z.getinfo('xl/workbook.xml').file_size>1024*1024:
                raise ValueError('工作簿定义过大')
            xml=z.read('xl/workbook.xml')
            if b'<!DOCTYPE' in xml.upper() or b'<!ENTITY' in xml.upper():
                raise ValueError('不支持工作簿中的XML实体')
            tree=ElementTree.fromstring(xml)
            sheets=[s.attrib.get('name','') for s in tree.findall('{*}sheets/{*}sheet')]
    except (zipfile.BadZipFile,KeyError,ElementTree.ParseError) as exc:
        raise ValueError('文件不是有效xlsx工作簿') from exc
    decision='候选医疗点' in sheets and bool({'伤员比例','伤员需求'}&set(sheets))
    od='需求点间时间_min' in sheets
    if not decision and not od:
        raise ValueError('未找到伤员与候选点或需求点间通行时间工作表；请使用当前模板')
    return dict(has_decision=decision,has_od=od,sheets=sheets,
        decision_format='proportions' if '伤员比例' in sheets else 'counts' if decision else None)


def combined_template(metadata, decision=None, od=None):
    decision=decision or {};nodes=metadata['nodes'];hospitals=metadata['hospitals']
    ids=[str(n['id']) for n in nodes]
    wb=Workbook();wb.remove(wb.active)
    def sheet(name,rows):
        ws=wb.create_sheet(name)
        for row in rows:ws.append(row)
        ws.freeze_panes='B2';ws.auto_filter.ref=ws.dimensions
        for cell in ws[1]:
            cell.fill=PatternFill('solid',fgColor='165B96');cell.font=Font(name='Microsoft YaHei',bold=True,color='FFFFFF')
        for row in ws.iter_rows(min_row=2):
            for cell in row:cell.font=Font(name='Microsoft YaHei',size=10)
        for col in ws.columns:ws.column_dimensions[col[0].column_letter].width=20
        return ws
    params=decision.get('proportion_parameters')
    # Counts imports retain their own supported format instead of silently
    # converting user-supplied counts to injury rates.
    if params is None and decision.get('demand') is not None:
        sheet('伤员需求',[['需求点编号','轻伤人数','中伤人数','重伤人数']]+[[ident,*decision['demand'][i]] for i,ident in enumerate(ids)])
        sheet('候选医疗点',[['编号','经度','纬度','可用面积平方米']]+[[c['id'],c['lon'],c['lat'],c['area']] for c in decision.get('candidates',[])])
        legacy=decision.get('legacy_travel',decision.get('travel'))
        if legacy is not None:
            sheet('转运时间',[['需求点编号','候选点编号','分钟']]+[[ident,c['id'],legacy[i][j]] for i,ident in enumerate(ids) for j,c in enumerate(decision.get('candidates',[]))])
        if decision.get('scenario_demand') is not None:
            sheet('场景伤员',[['场景编号','需求点编号','轻伤人数','中伤人数','重伤人数']]+[[k+1,ident,*values[i]] for k,values in enumerate(decision['scenario_demand']) for i,ident in enumerate(ids)])
    else:
        sheet('伤员比例',[['需求点编号','轻伤比例均值','轻伤比例标准差','中伤比例均值','中伤比例标准差','重伤比例均值','重伤比例标准差']]+[[ident,*(params[i] if params is not None else [None]*6)] for i,ident in enumerate(ids)])
        areas={str(c['id']):c['area'] for c in decision.get('candidates',[])}
        rows=[['需求点编号','可用面积平方米']]
        for n in nodes:
            near=distances_m([[n['lon'],n['lat']]],[[h['lon'],h['lat']] for h in hospitals]).min()<10
            if str(n['id']) not in {str(h['id']) for h in hospitals} and not near:
                rows.append([str(n['id']),areas.get(str(n['id']))])
        sheet('候选医疗点',rows)
    selected={str(v):i for i,v in enumerate((od or {}).get('ids',[]))}
    times=[['origin_id',*ids]];states=[['origin_id',*ids]]
    for a in ids:
        tr=[a];sr=[a]
        for b in ids:
            if a in selected and b in selected:
                i,j=selected[a],selected[b];value=od['times'][i][j];status=od['statuses'][i][j]
            else:value=0 if a==b else None;status='reachable' if a==b else 'missing'
            tr.append(value);sr.append(status)
        times.append(tr);states.append(sr)
    sheet('需求点间时间_min',times);sheet('需求点间状态',states)
    note=sheet('填写说明',[
        ['项目','填写方式'],
        ['伤员与候选点','伤员比例填小数（1%=0.01）；候选点填写真实可用面积。未选为候选的需求点请删除候选表对应行。'],
        ['需求点间时间','单位为分钟，行是起点、列是目的点；保留当前案例全部编号，不必对称。'],
        ['需求点间状态','填写时间后将对应状态改为 reachable；尚无数据保留 missing。不要把空白当作0。'],
        ['当前值','已有输入参数和当前已选OD会填入；未提供的数据留空，请核对后上传。'],
        ['上传方式','本工作簿可一次上传；也可一次选择原伤员候选表和单独OD表。'],
        ['既有医院时间','沿用当前基准医院时间；此模板只更新临时医疗点所需的需求点间OD。']])
    note.column_dimensions['B'].width=95
    for row in note.iter_rows():
        for cell in row:cell.alignment=Alignment(wrap_text=True,vertical='center')
    stream=io.BytesIO();wb.save(stream);wb.close();return stream.getvalue()
