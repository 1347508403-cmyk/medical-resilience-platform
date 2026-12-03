"""Render the same fact-referenced document blocks as HTML, DOCX and PDF."""
from __future__ import annotations

import base64
from html import escape
from pathlib import Path

from .case_service import atomic_json
from .report_template import document, table


def number(value, digits=None):
    if value is None:
        return '未完全恢复或无可用统计'
    if isinstance(value, bool):
        return '是' if value else '否'
    if isinstance(value, (int, float)):
        return format(value, '.12g') if digits is None else format(value, f'.{digits}f')
    return str(value)


def build_blocks(facts):
    blocks = []
    def add(kind, **values):
        blocks.append(dict(kind=kind, **values))
    def heading(text): add('heading', text=text, refs=[])
    def paragraph(text, *refs): add('paragraph', text=text, refs=list(refs))
    def grid(headers, rows, *refs): add('table', headers=headers, rows=rows, refs=list(refs))
    runs, criteria = facts['runs'], facts['criteria']
    heading('研究对象与主要结果')
    paragraph(f"本报告面向区域医疗系统的工程研究与复核，固定案例“{facts['case_name']}”中的 {len(runs)} 组运行及其独立评价记录。"
              '所列指标、曲线和分级均来自已保存的结果。报告用于解释恢复期韧性及修复队伍配置差异。', 'case_name', 'runs')
    for i, run in enumerate(runs):
        for j, scene in enumerate(run['scenarios']):
            metric, row = scene['metrics'], run['assessment']['rows'][j]
            mean = row['deterministic']
            grade = f"{mean['grade']} 级" if mean.get('available') else '不可判定'
            paragraph(f"方案 {i+1} 采用 {run['config']['teams']} 支队伍，初始功能损失均值为 {number(metric['loss']['mean'],4)}，"
                      f"TRT 均值为 {number(metric['t100_days']['mean'],2)} 天，均值指标查表等级为 {grade}，"
                      f"逐样本达到目标等级的频率为 {number(row['meets_target_probability']*100,2)}%。",
                      f'runs.{i}.scenarios.{j}.metrics', f'runs.{i}.assessment.rows.{j}')
    heading('数据来源与模型方法')
    metadata = runs[0]['metadata']
    paragraph(f"冻结输入包含 {number(metadata.get('hospital_count'))} 所医院与 {number(metadata.get('node_count'))} 个人口点。"
              '数据来源仅按输入快照记录；未提供逐字段来源、调查年份或核验材料的内容标记为 legacy_unknown。'
              '本报告未补写实测来源、公开资料引用或情景 PGA。', 'runs.0.metadata', 'data_provenance')
    paragraph('采用现有 v7 模型的同情景 EDP 联合抽样，结构损伤与科室故障树共用同次模拟的工程需求参数；'
              '由科室与人员状态计算医院能力，再按既有服务可达性模型及重要度修复顺序推演系统恢复。'
              '非结构损伤计入震后即时功能，恢复延迟仅计结构维修。结构完好医院在 0+ 恢复功能，'
              '结构受损医院在结构修复完成后恢复；即时 0 与 0+ 在图中横坐标相同。', 'runs.0.model_version')
    paragraph('TRT 为系统功能首次恢复至震前水平的事件时刻。全部结构修复完成时间另行统计。'
              '恢复面积按控制期内事件阶梯曲线精确积分，平均曲线只作结果展示。P05–P95 表示样本分位区间，'
              '不是均值置信区间；平均 TRT 不等于平均曲线达到 100% 的时刻。', 'runs.0.scenarios')
    grid(['方案', '队伍数', '样本数', '随机种子', '控制期 天'], [
        [str(i+1), number(r['config']['teams']), number(r['sample_count']), number(r['seed']), number(r['config']['control_days'])]
        for i, r in enumerate(runs)], 'runs')
    heading('冻结的韧性评价规则')
    paragraph(f"功能损失目标为 {number(criteria['lossTarget'])}，恢复时间目标为 {number(criteria['recoveryTarget'])} 天，"
              f"目标等级为 {number(criteria['targetGrade'])} 级以内。RL 为功能损失除以损失目标，RT 为 TRT 除以恢复时间目标。"
              '分界取左闭右开，等于分界时进入后一档。采用所选 assessment 的原规则，导出时不重新评价。', 'criteria')
    paragraph('RL 分界：' + '，'.join(number(x) for x in criteria['rl']) + '。RT 分界：' +
              '，'.join(number(x) for x in criteria['rt']) + '。', 'criteria.rl', 'criteria.rt')
    grid(['RL 档位 / RT 档位'] + [str(i+1) for i in range(criteria['count'])],
         [[str(i+1)] + [number(v) for v in row] for i, row in enumerate(criteria['matrix'])], 'criteria.matrix')
    for i, run in enumerate(runs):
        for j, scene in enumerate(run['scenarios']):
            heading(f"方案 {i+1} 功能损失与恢复过程")
            paragraph(f"情景为“{scene['label']}”，修复队伍为 {run['config']['teams']} 支。"
                      f"运行 ID 为 {run['run_id']}，评价 ID 为 {run['assessment_id']}。", f'runs.{i}')
            metric = scene['metrics']
            grid(['指标', '样本均值', 'P05', 'P95', '单位'], [
                [label] + [number(metric[key][stat], digits) for stat in ('mean', 'p05', 'p95')] + [unit]
                for key, label, unit, digits in [('loss', '初始功能损失', '比例', 4),
                    ('t100_days', '功能恢复时间 TRT', '天', 2),
                    ('all_repairs_days', '全部结构修复完成时间', '天', 2),
                    ('resilience_area', '控制期恢复面积', '比例', 4)]], f'runs.{i}.scenarios.{j}.metrics')
            add('image', path=f'recovery-{i+1}-{j+1}.png', run_index=i, scenario_index=j,
                caption=f"方案 {i+1} 平均功能恢复曲线及 P05–P95 样本分位区间",
                refs=[f'runs.{i}.scenarios.{j}.curves'])
            representative = scene['representative']
            if representative:
                paragraph(f"冻结结果选择第 {number(representative.get('index',0)+1)} 个样本作代表，"
                          f"其 TRT 为 {number(representative.get('recovery_days'),2)} 天，"
                          f"全部结构修复完成时间为 {number(representative.get('all_repairs_days'),2)} 天。"
                          '代表样本仅说明一次模拟实现，不替代均值或分级频率。', f'runs.{i}.scenarios.{j}.representative')
            if scene['hospitals']:
                grid(['医院', '震后功能比', '平均结构工期 天', '代表样本损伤'], [
                    [str(h.get('name', h.get('id',''))), number(h.get('function_ratio'),3),
                     number(h.get('repair_days',{}).get('mean'),2), str(h.get('state_label','未记录'))]
                    for h in scene['hospitals']], f'runs.{i}.scenarios.{j}.hospitals')
            heading(f"方案 {i+1} 韧性评价结果")
            row = run['assessment']['rows'][j]
            mean = row['deterministic']
            if mean.get('available'):
                paragraph(f"以全部样本的两项指标均值查表，RL 为 {number(mean['rl'],4)}，RT 为 {number(mean['rt'],4)}，"
                          f"判定为 {mean['grade']} 级，{'达到' if mean['meets_target'] else '未达到'}所选目标。"
                          '该等级不是样本等级的平均值或众数。', f'runs.{i}.assessment.rows.{j}.deterministic')
            else:
                paragraph('冻结评价未提供可用的均值等级，报告保留此状态，不替代计算或补造等级。',
                          f'runs.{i}.assessment.rows.{j}.deterministic')
            grid(['逐样本等级', '样本数', '样本频率'], [
                [f'{k+1} 级', str(count), number(probability*100,2)+'%']
                for k,(count,probability) in enumerate(zip(row['counts'],row['probabilities']))] +
                [['未完全恢复或未分级', str(row['unresolved']), number(row['unresolved']/run['sample_count']*100,2)+'%']],
                f'runs.{i}.assessment.rows.{j}')
            paragraph(f"逐样本达标频率为 {number(row['meets_target_probability']*100,2)}%。"
                      f"原始结果中未完全恢复样本数为 {scene['unresolved_count']}。未恢复样本保留在总样本分母中。",
                      f'runs.{i}.assessment.rows.{j}', f'runs.{i}.scenarios.{j}.unresolved_count')
    if len(runs) > 1:
        heading('修复队伍数量比较')
        paragraph('比较已检查模型版本、输入文件哈希、抽样数量、随机种子、物理样本状态、控制期与评价规则一致。'
                  '修复队伍数量为比较变量。工作进程数属于执行设置，不改变所选评价规则。'
                  '下表以第一组为参照，TRT 差值为本组均值减去参照均值，负值表示所计算恢复时间较短。', 'runs')
        for j, _ in enumerate(runs[0]['scenarios']):
            baseline = runs[0]['scenarios'][j]['metrics']['t100_days']['mean']
            grid(['方案', '队伍数', '损失均值', 'TRT 天', 'TRT 差值 天', '达标频率'], [
                [str(i+1), str(r['config']['teams']), number(r['scenarios'][j]['metrics']['loss']['mean'],4),
                 number(r['scenarios'][j]['metrics']['t100_days']['mean'],2),
                 number(None if baseline is None or r['scenarios'][j]['metrics']['t100_days']['mean'] is None else
                        r['scenarios'][j]['metrics']['t100_days']['mean']-baseline,2),
                 number(r['assessment']['rows'][j]['meets_target_probability']*100,2)+'%'] for i,r in enumerate(runs)], 'runs')
        paragraph('以上为既有计算的条件比较，没有实施灾前加固、灾中应急或修复顺序优化，'
                  '也未完成独立样本外验证。队伍配置的工程适用性还需结合实际人员、设备和可调度条件判断。', 'report_type')
    heading('讨论与适用限制')
    for index, text in enumerate(facts['limitations']):
        paragraph(text, f'limitations.{index}')
    heading('结论')
    paragraph('报告提供了固定数据版本下的初始功能损失、恢复过程和两种韧性分级结果。'
              '工程解释应同时查看 TRT、全部结构修复完成时间与逐样本等级频率，并保留未恢复状态。'
              '本报告的结论范围限于所选地震情景、输入参数和仅结构修复假设。', 'runs', 'limitations')
    heading('附录 输入来源与可复现记录')
    paragraph(f"报告 ID 为 {facts['report_id']}，生成时间为 {facts['created_at']}。"
              f"案例 ID 为 {facts['case_id']}。所有格式共用 facts.json，叙述方式为确定性模板。", 'report_id', 'created_at', 'case_id')
    paragraph('使用对应运行的冻结输入和所列样本数、seed、teams、control_days，可在同一模型版本下复核。'
              '本报告仅记录输入哈希，完整工作簿仍位于原运行快照；导出行为没有执行任何重算。'
              '未添加无法核验的外部参考文献。', 'runs')
    grid(['输入文件', 'SHA256'], [[name, checksum] for name,checksum in runs[0]['input_hashes'].items()], 'runs.0.input_hashes')
    for i, run in enumerate(runs):
        paragraph(f"方案 {i+1} 模型版本：{run['model_version']}。", f'runs.{i}.model_version')
        grid(['复现字段', '冻结值'], [
            ['run_id',run['run_id']], ['assessment_id',run['assessment_id']],
            ['输入数据版本',str(run.get('dataset_id') or '历史请求未记录')],
            ['result_sha256',run['result_sha256']], ['assessment_sha256',run['assessment_sha256']],
            ['criteria_hash',facts['criteria_hash']], ['sample_state_hash',run['comparison']['sample_state_hash']],
            ['原始模型代码 SHA256',number(run['comparison']['source_sha256'])]], f'runs.{i}', 'criteria_hash')
    return blocks


def render_curve(curves, path):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new('RGB', (1500, 670), 'white')
    draw = ImageDraw.Draw(image)
    candidates = [Path('C:/Windows/Fonts/msyh.ttc'), Path('C:/Windows/Fonts/simsun.ttc'),
                  Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')]
    font_path = next((p for p in candidates if p.is_file()), None)
    font = ImageFont.truetype(str(font_path), 27) if font_path else ImageFont.load_default(size=24)
    small = ImageFont.truetype(str(font_path), 23) if font_path else ImageFont.load_default(size=22)
    left, top, right, bottom = 120, 75, 1430, 555
    days = curves['days']
    xmax = max(days) or 1
    ymax = max(1, max(curves['curve_p95']))
    def xy(x,y): return (left+(right-left)*x/xmax,bottom-(bottom-top)*y/ymax)
    for i in range(6):
        x, y = xmax*i/5, ymax*i/5
        px, py = xy(x,0)[0], xy(0,y)[1]
        draw.line((left,py,right,py), fill='#e0e5e9', width=2)
        draw.text((left-75,py-17), f'{y:.1f}', font=small, fill='#263743')
        draw.text((px-18,bottom+12), f'{x:g}', font=small, fill='#263743')
    low = [xy(x,y) for x,y in zip(days,curves['curve_p05'])]
    high = [xy(x,y) for x,y in zip(days,curves['curve_p95'])]
    draw.polygon(low+high[::-1], fill='#dceaf3')
    draw.line([xy(x,y) for x,y in zip(days,curves['curve_mean'])], fill='#17618b', width=5)
    draw.line((left,top,left,bottom,right,bottom), fill='#273944',width=3)
    draw.text((left,15),'Normalized function',font=font,fill='#263743')
    draw.text((650,620),'Time after event (days)',font=font,fill='#263743')
    draw.line((1000,25,1060,25),fill='#17618b',width=5)
    draw.text((1075,7),'Mean',font=small,fill='#263743')
    draw.rectangle((1190,12,1245,38),fill='#dceaf3')
    draw.text((1260,7),'P05-P95',font=small,fill='#263743')
    image.save(path)


def _html(facts, blocks, folder):
    sections, content, title = [], [], None
    for b in blocks:
        if b['kind'] == 'heading':
            if title is not None: sections.append((title, ''.join(content)))
            title, content = b['text'], []
        elif b['kind'] == 'paragraph':
            content.append('<p data-fact-refs="'+escape(' '.join(b['refs']),quote=True)+'">'+escape(b['text'])+'</p>')
        elif b['kind'] == 'table': content.append(table(b['headers'], b['rows']))
        elif b['kind'] == 'image':
            encoded = base64.b64encode((folder/b['path']).read_bytes()).decode('ascii')
            content.append('<figure><img style="width:100%;height:auto" src="data:image/png;base64,'+encoded+
                           '" alt="'+escape(b['caption'],quote=True)+'"><figcaption>'+escape(b['caption'])+'</figcaption></figure>')
    if title is not None: sections.append((title,''.join(content)))
    (folder/'academic-report.html').write_text(document('医疗系统恢复期韧性评价学术报告',
        facts['case_name']+' · 冻结评价与运行事实',sections),encoding='utf-8')


def _docx(facts, blocks, folder):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(.75)
    section.left_margin = section.right_margin = Inches(.8)
    for name in ('Normal','Title','Heading 1','Heading 2','Caption'):
        style = doc.styles[name]
        style.font.name, style.font.color.rgb = 'Arial', RGBColor(0,0,0)
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'宋体')
        # The bundled default template gives Title an inherited blue bottom rule.
        # Explicitly remove it; changing the text colour does not remove borders.
        for border in list(style.element.iter(qn('w:pBdr'))):
            border.getparent().remove(border)
    normal = doc.styles['Normal']
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.line_spacing = 1.16
    for name, size in [('Title',21), ('Heading 1',14), ('Heading 2',12)]:
        style = doc.styles[name]
        style.font.size = Pt(size)
        style.paragraph_format.space_before = Pt(14)
        style.paragraph_format.space_after = Pt(8)
    doc.add_paragraph('医疗系统恢复期韧性评价学术报告','Title')
    doc.add_paragraph(facts['case_name'])
    for b in blocks:
        if b['kind'] == 'heading': doc.add_heading(b['text'], level=1)
        elif b['kind'] == 'paragraph': doc.add_paragraph(b['text'])
        elif b['kind'] == 'image':
            p=doc.add_paragraph(); p.paragraph_format.keep_with_next=True
            p.add_run().add_picture(str(folder/b['path']),width=Inches(6.9))
            caption=doc.add_paragraph(b['caption'],'Caption'); caption.alignment=WD_ALIGN_PARAGRAPH.CENTER
        elif b['kind'] == 'table':
            t=doc.add_table(rows=1, cols=len(b['headers'])); t.alignment=WD_TABLE_ALIGNMENT.CENTER
            t.autofit=False
            n=len(b['headers'])
            widths=([2.0,4.9] if n==2 else [2.15]+[(6.9-2.15)/(n-1)]*(n-1))
            for col,width in zip(t.columns,widths): col.width=Inches(width)
            border=OxmlElement('w:tblBorders')
            for side in ('top','left','bottom','right','insideH','insideV'):
                e=OxmlElement('w:'+side); e.set(qn('w:val'),'single');e.set(qn('w:sz'),'4');e.set(qn('w:color'),'D9D9D9');border.append(e)
            t._tbl.tblPr.append(border)
            for ridx,values in enumerate([b['headers']]+b['rows']):
                row=t.rows[0] if ridx==0 else t.add_row()
                if ridx==0:
                    repeat=OxmlElement('w:tblHeader');row._tr.get_or_add_trPr().append(repeat)
                cant=OxmlElement('w:cantSplit');row._tr.get_or_add_trPr().append(cant)
                for cidx,(cell,value) in enumerate(zip(row.cells,values)):
                    cell.width=Inches(widths[cidx]);cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
                    cell.text=str(value)
                    pr=cell._tc.get_or_add_tcPr()
                    margins=OxmlElement('w:tcMar')
                    for side in ('top','left','bottom','right'):
                        e=OxmlElement('w:'+side);e.set(qn('w:w'),'85');e.set(qn('w:type'),'dxa');margins.append(e)
                    pr.append(margins)
                    if ridx==0:
                        shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'E4EDF3');pr.append(shade)
                    for p in cell.paragraphs:
                        p.paragraph_format.space_after=Pt(2);p.paragraph_format.line_spacing=1.05
                        if len(b['rows']) <= 6:
                            p.paragraph_format.keep_with_next = ridx < len(b['rows'])
                        p.alignment=WD_ALIGN_PARAGRAPH.LEFT if cidx==0 or n==2 else WD_ALIGN_PARAGRAPH.CENTER
                        for r in p.runs:r.font.size=Pt(9);r.bold=ridx==0
            spacer=doc.add_paragraph()
            spacer.paragraph_format.line_spacing=Pt(2)
            spacer.paragraph_format.space_after=Pt(4)
            spacer.add_run().font.size=Pt(2)
    footer=section.footer.paragraphs[0];footer.alignment=WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run('医疗系统恢复期韧性评价  ')
    field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
    doc.save(folder/'academic-report.docx')


def _pdf(facts, blocks, folder):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether
    if 'STSong-Light' not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    styles={
        'body':ParagraphStyle('body',fontName='STSong-Light',fontSize=10.5,leading=16,spaceAfter=8,wordWrap='CJK'),
        'heading':ParagraphStyle('heading',fontName='STSong-Light',fontSize=14,leading=20,spaceBefore=13,spaceAfter=8,keepWithNext=True),
        'title':ParagraphStyle('title',fontName='STSong-Light',fontSize=21,leading=29,spaceAfter=14),
        'cell':ParagraphStyle('cell',fontName='STSong-Light',fontSize=9,leading=13,wordWrap='CJK'),
        'caption':ParagraphStyle('caption',fontName='STSong-Light',fontSize=9,leading=13,alignment=TA_CENTER,spaceAfter=10)}
    def p(text,style='body'):return Paragraph(escape(str(text)),styles[style])
    content=[p('医疗系统恢复期韧性评价学术报告','title'),p(facts['case_name'])]
    width=496.8
    for b in blocks:
        if b['kind']=='heading':content.append(p(b['text'],'heading'))
        elif b['kind']=='paragraph':content.append(p(b['text']))
        elif b['kind']=='image':content.append(KeepTogether([Image(str(folder/b['path']),width=width,height=width*670/1500),p(b['caption'],'caption')]))
        elif b['kind']=='table':
            n=len(b['headers']);widths=[144,width-144] if n==2 else [155]+[(width-155)/(n-1)]*(n-1)
            t=Table([[p(v,'cell') for v in row] for row in [b['headers']]+b['rows']],colWidths=widths,repeatRows=1,hAlign='LEFT')
            t.setStyle(TableStyle([('GRID',(0,0),(-1,-1),.5,colors.HexColor('#D9D9D9')),
                ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E4EDF3')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),
                ('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),
                ('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6)]))
            content.extend([t,Spacer(1,10)])
    def footer(canvas, doc):
        canvas.setFont('STSong-Light',9);canvas.drawCentredString(306,25,'医疗系统恢复期韧性评价  '+str(doc.page))
    SimpleDocTemplate(str(folder/'academic-report.pdf'),pagesize=letter,leftMargin=57.6,rightMargin=57.6,
        topMargin=48,bottomMargin=44,title='医疗系统恢复期韧性评价学术报告',author='医疗韧性评估平台').build(content,onFirstPage=footer,onLaterPages=footer)


def export_artifacts(facts, folder):
    blocks=build_blocks(facts)
    facts['document_blocks']=blocks
    atomic_json(folder/'facts.json',facts)
    for block in blocks:
        if block['kind']=='image':
            curve=facts['runs'][block['run_index']]['scenarios'][block['scenario_index']]['curves']
            render_curve(curve,folder/block['path'])
    _html(facts,blocks,folder)
    _docx(facts,blocks,folder)
    _pdf(facts,blocks,folder)
