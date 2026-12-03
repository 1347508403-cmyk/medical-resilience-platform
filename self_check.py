"""Portable, isolated medical smoke test; never changes delivered cases."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import sys
import tempfile
import uuid
import zipfile

ROOT = Path(__file__).resolve().parent


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def main():
    import numpy as np
    import pandas
    import openpyxl
    import scipy
    import docx
    import reportlab
    import PIL
    from backend import server
    from backend import medical_faulttree_service as medical
    from backend.case_service import CaseService, CaseError, VERSIONS, atomic_json
    from backend.medical_academic_reports import AcademicReportService
    from backend.medical_enhancement_models import solve
    from backend.earthquake_service import uniform
    from backend.earthquake_models.provided_attenuation import calculate
    for module in [np,pandas,openpyxl,scipy,docx,reportlab,PIL,server,medical]:
        assert Path(module.__file__).resolve().is_relative_to(ROOT), module.__name__
    assert Path(sys.executable).resolve().is_relative_to(ROOT/'runtime')
    assert set(VERSIONS) == {'medical'}
    cases = [read(p) for p in (ROOT/'outputs/cases').glob('*/case.json')]
    assert cases and all(c['system']=='medical' for c in cases)
    for case in cases:
        data = medical.DEFAULT_DATA if case.get('dataset_id')=='example' else ROOT/'outputs/medical-datasets'/case['dataset_id']
        for name in medical.FILES:
            assert (data/'模型文件'/name).is_file(), (case['name'],name)
        if case.get('latest_run_id'):
            assert (ROOT/'outputs/medical-runs'/case['latest_run_id']/'result.json').is_file()
    registry = read(ROOT/'backend/emergency_osm_registry.json')
    checked_od = 0
    for source in registry['sources'].values():
        for record in source.get('files',{}).values():
            p=ROOT/record['path'];assert p.is_file(),p
            assert hashlib.sha256(p.read_bytes()).hexdigest()==record['sha256'],p
            checked_od += 1
    ui = ROOT/'outputs/工程系统韧性评估平台界面设计'
    page=(ui/'index.html').read_text(encoding='utf-8')
    assert 'road-ui.js' not in page and 'building-ui.js' not in page
    for ref in re.findall(r'(?:src|href)="([^"]+)"',page):
        if not ref.startswith(('http:','https:','data:','#')):
            assert (ui/ref.split('?')[0]).is_file(),ref
    assert uniform({'input_mode':'direct','pga_g':.237})['pga_g']==.237
    args=(6.5,118.2,39.6,1,30,118.4,39.8,360)
    assert calculate(*args,depth_km=10)[0]!=calculate(*args,depth_km=30)[0]
    chosen=next((c for c in cases if c['name']=='朝阳-0.2'),cases[0])
    dataset=medical.DEFAULT_DATA if chosen['dataset_id']=='example' else ROOT/'outputs/medical-datasets'/chosen['dataset_id']
    (ROOT/'results').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='check-', dir=ROOT/'results') as temporary:
        test=Path(temporary)
        service=CaseService(test/'cases',{'medical':test/'runs'})
        case=service.create({'name':'便携验收','system':'medical'})
        try:
            service.create({'name':'应拒绝','system':'road'})
            raise AssertionError('Nonmedical case accepted')
        except CaseError:
            pass
        run_id,assessment_id=uuid.uuid4().hex,uuid.uuid4().hex
        folder=test/'runs'/run_id
        payload=dict(method_confirmed=True,samples=6,workers=2,teams=5,seed=7,control_days=120)
        print('正在使用内置环境运行 6 样本医疗计算（2 进程）…',flush=True)
        result=medical.run_case(payload,dataset,folder)
        assert result['sample_count']==6
        shutil.copytree(dataset/'模型文件',folder/'input/模型文件')
        atomic_json(folder/'request.json',dict(payload,case_id=case['id']))
        atomic_json(folder/'status.json',dict(status='completed'))
        criteria=chosen.get('settings',{}).get('criteria') or medical.DEFAULT_CRITERIA
        assessment=medical.assess(result,criteria)
        assessment.update(id=assessment_id,run_id=run_id,case_id=case['id'])
        atomic_json(folder/f'assessment-{assessment_id}.json',assessment)
        service.refresh_run('medical',run_id)
        from backend.medical_enhancement_service import EnhancementService
        enhancement=EnhancementService(test/'enhancement',service,test/'runs')
        assert enhancement.context(case['id'],run_id)['road_sources']==[]
        reports=AcademicReportService(test/'reports',service,test/'runs')
        generated=reports.create(dict(case_id=case['id'],run_ids=[run_id],assessment_ids=[assessment_id]))
        for name in ['academic-report.html','academic-report.docx','academic-report.pdf','facts.json']:
            artifact=reports.download(generated['id'],name)
            assert artifact.stat().st_size>100
            if name.endswith('.docx'):
                with zipfile.ZipFile(artifact) as z:assert z.testzip() is None
            if name.endswith('.pdf'):assert artifact.read_bytes().startswith(b'%PDF')
        print('计算、韧性评价、HTML/Word/PDF 报告通过；正在检查非商业优化算法…',flush=True)
        optimized=solve('recovery',dict(algorithm='ga',reduced_count=3,reduction_seed=0,
            teams=5,control_days=120,solve_seconds=5,ga_population=8,ga_generations=1),result,{},test/'optimization')
        assert optimized['full_sample_validation']['sample_count']==6
        report=dict(ok=True,edition='medical-only',cases=len(cases),od_files=checked_od,
            bundled_runtime=True,python=sys.version.split()[0],samples=6,workers=2,
            model_version=result['model_version'],assessment=True,academic_formats=['HTML','DOCX','PDF'],
            recovery_ga=True,uniform_and_depth=True,nonmedical_cases_rejected=True)
        (ROOT/'results').mkdir(exist_ok=True)
        atomic_json(ROOT/'results/self-check.json',report)
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':
    main()
