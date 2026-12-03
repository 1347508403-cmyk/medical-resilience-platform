"""Loopback-only development service; no public deployment or authentication implied."""
from __future__ import annotations
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import re
import shutil
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse, unquote
import uuid
import zipfile
from .medical_common import read_json

from .medical_faulttree_service import (ROOT, DEFAULT_DATA, FILES, DEFAULT_CRITERIA, describe_dataset,
    parse_config, run_case, write_json, assess, report_html)
from .road_service import (DEFAULT_DATA as ROAD_DEFAULT_DATA,
    MODEL_VERSION as ROAD_MODEL_VERSION,
    describe_dataset as describe_road_dataset,
    load_data as load_road_data,
    parse_config as parse_road_config,
    run_case as run_road_case,
    assess as assess_road,
    report_html as report_road_html,
    validate_result as validate_road_result)
from .case_service import CaseService, CaseError, atomic_json, now, request_hash
from .building_service import (DEFAULT_DATA as BUILDING_DEFAULT_DATA, MODEL_VERSION as BUILDING_MODEL_VERSION,
    BUILDING_FILES, describe_dataset as describe_building_dataset, load_data as load_building_data,
    parse_config as parse_building_config, run_case as run_building_case, assess as assess_buildings,
    report_html as report_buildings_html, validate_result as validate_building_result,
    upload_kind as building_upload_kind)
from .fortification import catalog as fortification_catalog, match_parameters as match_fortification
from .fortification.agent import run_agent as run_fortification_agent
from .fortification.knowledge import search_sources as fortification_sources, list_locations as fortification_locations
from .medical_enhancement_service import EnhancementService
from .medical_agent_bridge import context as medical_agent_context, run as medical_agent_run, assess as medical_agent_assess

FRONTEND = ROOT / "outputs" / "工程系统韧性评估平台界面设计"
STORE = ROOT / "outputs" / "medical-runs"
UPLOADS = ROOT / "outputs" / "medical-datasets"
ROAD_STORE = ROOT / "outputs" / "road-runs"
# Keep uploaded transportation workbooks in the user-facing test-data folder so
# they can be inspected and reused outside the running service.
ROAD_UPLOADS = ROOT / "4-测试文件" / "transportation-input-template"
jobs = {}
road_jobs = {}
building_jobs = {}
lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)
road_executor = ThreadPoolExecutor(max_workers=1)
building_executor = ThreadPoolExecutor(max_workers=1)
ID = re.compile(r"^[a-f0-9]{32}$")
# None keeps case storage alongside the configured run stores (also useful for
# isolated QA servers). Set an explicit path before get_case_service() if needed.
CASE_STORE = None
_case_service = None
_case_service_lock = threading.Lock()
_enhancement_service = None
_enhancement_lock = threading.Lock()
_conversation_service = None
_academic_report_service = None
_motion_service = None
_agent_service_lock = threading.RLock()


def get_academic_report_service():
    global _academic_report_service
    from .medical_academic_reports import AcademicReportService
    cases = get_case_service()
    with _agent_service_lock:
        if _academic_report_service is None or _academic_report_service.cases is not cases:
            _academic_report_service = AcademicReportService(STORE.parent / 'medical-reports', cases, STORE)
        return _academic_report_service


def get_conversation_service():
    global _conversation_service
    from .medical_conversation import MedicalConversationService
    from .medical_agent_bridge import actions
    cases = get_case_service()
    with _agent_service_lock:
        if _conversation_service is None or _conversation_service.cases is not cases:
            _conversation_service = MedicalConversationService(STORE.parent / 'medical-agent', cases, actions())
        return _conversation_service


def get_enhancement_service():
    global _enhancement_service
    cases = get_case_service()
    with _enhancement_lock:
        if _enhancement_service is None or _enhancement_service.cases is not cases:
            _enhancement_service = EnhancementService(STORE.parent / 'medical-enhancement', cases, STORE, road_resolver=road_dataset_path)
        return _enhancement_service


def _describe_case_dataset(system, key):
    if system == "buildings":
        return {**describe_building_dataset(building_dataset_path(key)), "id": key, "system": system}
    if system not in {"medical", "road"}:
        raise CaseError("该系统尚未接入计算")
    source = road_dataset_path(key) if system == "road" else dataset_path(key)
    metadata = describe_road_dataset(source) if system == "road" else {
        **describe_dataset(source), "default_criteria": DEFAULT_CRITERIA}
    return {**metadata, "id": key, "system": system}


def _describe_run_snapshot(system, source):
    if system == "buildings":
        return describe_building_dataset(source)
    if system == "road":
        return describe_road_dataset(source)
    return {**describe_dataset(source), "default_criteria": DEFAULT_CRITERIA}


def get_case_service():
    global _case_service
    root = Path(CASE_STORE) if CASE_STORE is not None else STORE.parent / "cases"
    signature = (root, STORE, ROAD_STORE, building_store())
    with _case_service_lock:
        if _case_service is None or getattr(_case_service, "store_signature", None) != signature:
            _case_service = CaseService(root, {"medical": STORE},
                dataset_resolver=_describe_case_dataset, snapshot_resolver=_describe_run_snapshot)
            _case_service.store_signature = signature
        return _case_service


def get_earthquake_service():
    from .earthquake_service import EarthquakeService
    return EarthquakeService(STORE.parent / 'earthquake-scenarios', get_case_service(),
                             dataset_path, road_dataset_path, ROAD_UPLOADS, _validate_xlsx,
                             building_resolver=building_dataset_path, building_uploads=building_uploads())


def get_motion_service():
    global _motion_service
    from .medical_motion_service import MedicalMotionService
    cases = get_case_service()
    with _agent_service_lock:
        if _motion_service is None or _motion_service.cases is not cases:
            _motion_service = MedicalMotionService(STORE.parent / 'medical-motion-jobs', cases)
        return _motion_service


class RoadResultUnavailable(ValueError):
    """The task must be rerun before it can serve a recovery-period result."""


class PlatformHTTPServer(ThreadingHTTPServer):
    # A full-page case switch requests multiple scripts, styles and maps at
    # once. The default five waiting connections can drop bursts on Windows.
    request_queue_size = 64


def _with_case_reference(folder, result):
    try:
        request = json.loads((folder / "request.json").read_text(encoding="utf-8"))
        if isinstance(request, dict) and request.get("case_id"):
            return {**result, "case_id": request["case_id"], "case_name": request.get("case_name")}
    except (ValueError, OSError):
        pass
    return result


def _load_current_road_result(folder):
    """Reject persisted road outputs that predate the recovery-period contract."""
    path = folder / "result.json"
    if not path.is_file():
        raise RoadResultUnavailable("道路结果尚未生成")
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        return validate_road_result(result)
    except (ValueError, OSError) as exc:
        # Keep a stable HTTP-facing error type/message while allowing the
        # model validator to remain the single source of truth for the
        # recovery-period traffic contract.
        raise RoadResultUnavailable(str(exc)) from exc


def _validate_road_download(folder, filename):
    _load_current_road_result(folder)
    # A report belongs to the assessment JSON with the same immutable UUID.
    # Keep the old files on disk, but do not serve a legacy assessment/report
    # merely because its name passes the download whitelist.
    if filename.startswith("assessment-"):
        assessment_path = (folder / filename).with_suffix(".json")
        if not assessment_path.is_file():
            raise RoadResultUnavailable("道路报告缺少配套评估结果，请重新评估后下载")
        evaluation = json.loads(assessment_path.read_text(encoding="utf-8"))
        if not isinstance(evaluation, dict) or (
            evaluation.get("model_version") != ROAD_MODEL_VERSION
            or evaluation.get("system") != "road"
            or evaluation.get("mode") != "uncertain"
        ):
            raise RoadResultUnavailable("该道路报告是旧版结果，请重新运行道路分析并评估后下载")


def dataset_path(key):
    if key == "example":
        return DEFAULT_DATA
    if not isinstance(key, str) or not ID.fullmatch(key) or not (UPLOADS / key / "模型文件").is_dir():
        raise ValueError("数据集不存在，请重新上传")
    return UPLOADS / key


def road_dataset_path(key):
    if key in (None, "example"):
        return ROAD_DEFAULT_DATA
    if not isinstance(key, str) or not ID.fullmatch(key) or not (ROAD_UPLOADS / key / "模型文件").is_dir():
        raise ValueError("道路数据集不存在，请重新上传")
    return ROAD_UPLOADS / key


def building_store():
    return STORE.parent / "building-runs"


def building_uploads():
    return STORE.parent / "building-datasets"


def building_dataset_path(key):
    if key == "example":
        return BUILDING_DEFAULT_DATA
    if not isinstance(key, str) or not ID.fullmatch(key) or not (building_uploads() / key / "模型文件").is_dir():
        raise ValueError("建筑群数据集不存在，请重新上传")
    return building_uploads() / key


def building_state(job_id, **fields):
    with lock:
        if fields.get("status") == "running":
            fields.setdefault("started_at", now())
        if fields.get("status") in {"completed", "failed"}:
            fields.setdefault("finished_at", now())
        building_jobs[job_id].update(fields)
        snapshot = dict(building_jobs[job_id])
    atomic_json(building_store() / job_id / "status.json", snapshot)
    get_case_service().refresh_run("buildings", job_id)


def execute_building_job(job_id, request):
    target = building_store() / job_id
    building_state(job_id, status="running", message="正在计算建筑群损伤、损失与功能恢复")
    try:
        run_building_case(request, target / "input", target)
        building_state(job_id, status="completed", message="建筑群计算完成，可进入韧性评估")
    except Exception as exc:
        building_state(job_id, status="failed", message=f"建筑群计算失败：{exc}")


def _copy_building_inputs(source, target):
    target.mkdir(parents=True, exist_ok=True)
    for name, path in load_building_data(source)["files"].items():
        shutil.copyfile(path, target / name)


def _load_current_building_result(folder):
    try:
        return validate_building_result(read_json(folder / "result.json"))
    except (ValueError, OSError, TypeError) as exc:
        raise CaseError("建筑群结果尚未生成或版本不适用，请重新计算", 409) from exc


def _building_downloads(ident):
    return {name: f"/api/buildings/jobs/{ident}/download/{name}" for name in
            ("result.json", "buildings.csv", "recovery.csv", "building-result.xlsx")}


def state(job_id, **fields):
    with lock:
        if fields.get("status") == "running":
            fields.setdefault("started_at", now())
        if fields.get("status") in {"completed", "failed"}:
            fields.setdefault("finished_at", now())
        jobs[job_id].update(fields)
        snapshot = dict(jobs[job_id])
    atomic_json(STORE / job_id / "status.json", snapshot)
    get_case_service().refresh_run("medical", job_id)


def road_state(job_id, **fields):
    with lock:
        if fields.get("status") == "running":
            fields.setdefault("started_at", now())
        if fields.get("status") in {"completed", "failed"}:
            fields.setdefault("finished_at", now())
        road_jobs[job_id].update(fields)
        snapshot = dict(road_jobs[job_id])
    atomic_json(ROAD_STORE / job_id / "status.json", snapshot)
    get_case_service().refresh_run("road", job_id)


def execute_job(job_id, request):
    target = STORE / job_id
    state(job_id, status="running", message="正在计算医疗故障树、系统功能及恢复期指标")
    try:
        run_case(request, target / "input", target)
        state(job_id, status="completed", message="计算完成，可进入韧性评估")
    except Exception as exc:
        state(job_id, status="failed", message=f"计算失败：{exc}")


def execute_road_job(job_id, request):
    target = ROAD_STORE / job_id
    road_state(job_id, status="running", message="正在进行道路组件损伤抽样、恢复期 BPR/TTT 交通流功能与修复调度计算")
    try:
        run_road_case(request, target / "input", target)
        road_state(job_id, status="completed", message="计算完成，可进入道路韧性评估")
    except Exception as exc:
        road_state(job_id, status="failed", message=f"道路计算失败：{exc}")


def _road_upload_kind(name):
    """Return a canonical road workbook role without trusting a client path."""
    value = str(name or "")
    if not value.lower().endswith(".xlsx"):
        return None
    if "基础信息" in value and "道路" in value:
        return "info"
    if "修复时间" in value and ("组件" in value or "道路" in value):
        return "repair"
    if "易损性" in value and "道路" in value:
        return "fragility"
    if "韧性指标" in value:
        return "criteria"
    if "地震场景" in value or "地震动场景" in value:
        return "scenario"
    return None


def _validate_xlsx(raw):
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("单个工作簿不得超过8MB")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024 or len(archive.infolist()) > 4000:
            raise ValueError("工作簿展开体积过大")
        if "xl/workbook.xml" not in archive.namelist():
            raise ValueError("文件不是有效xlsx工作簿")


def _copy_road_inputs(source, target):
    """Materialize all files used by road_service, including bundled fallbacks."""
    data = load_road_data(source)
    target.mkdir(parents=True, exist_ok=True)
    copied = set()
    for path in (data["info_path"], data["repair_path"], data["fragility_path"], data["criteria_path"], *( [Path(data["path"]) / "道路地震场景输入.xlsx"] if (Path(data["path"]) / "道路地震场景输入.xlsx").is_file() else [])):
        path = path.resolve()
        if path in copied:
            continue
        shutil.copyfile(path, target / path.name)
        copied.add(path)


def submit_job(system, payload, token=None):
    service = get_case_service()
    if system not in {"medical", "road", "buildings"}:
        raise CaseError("该系统尚未接入计算")
    if payload.get("system", system) != system:
        raise CaseError("运行请求与接口的工程系统不一致")
    case_id = payload.get("case_id")
    token = token or payload.get("idempotency_key")
    # Serialize duplicate detection, case checks, input capture and job
    # reservation. Execution proceeds in its existing background executor.
    with service.lock:
        previous = service.find_submission(system, case_id, token, payload)
        if previous:
            return ({"id": previous["id"], "system": system,
                "case_id": case_id, "status": previous["status"], "idempotent_replay": True}, 202)
        case = service.require_writable(case_id, system) if case_id is not None else None
        key = payload.get("dataset", "example")
        if case and case.get("dataset_id") not in (None, key):
            raise CaseError("案例数据集已改变，请刷新案例后再提交运行", 409)
        source = {"medical": dataset_path, "road": road_dataset_path, "buildings": building_dataset_path}[system](key)
        metadata = _describe_case_dataset(system, key)
        if system == "road":
            parse_road_config(payload, load_road_data(source))
        elif system == "buildings":
            config = parse_building_config(payload, load_building_data(source))
            if not config['method_confirmed']:
                raise ValueError("请先核对并确认建筑群模型计算口径")
        else:
            parse_config(payload, source, STORE)
            if metadata["requires_legacy_mapping"] and payload.get("accept_legacy_mapping") is not True:
                raise ValueError("参数来源名称不一致，须确认历史位置映射，仅供兼容性测试")
        registry = {"medical": jobs, "road": road_jobs, "buildings": building_jobs}[system]
        store = {"medical": STORE, "road": ROAD_STORE, "buildings": building_store()}[system]
        setter = {"medical": state, "road": road_state, "buildings": building_state}[system]
        with lock:
            if sum(j["status"] in {"queued", "running"} for j in registry.values()) >= 3:
                raise CaseError("已有3个计算任务，请等待完成", 429)
            ident = uuid.uuid4().hex
            created = now()
            registry[ident] = {"id": ident, "system": system, "case_id": case_id,
                "created_at": created, "status": "queued", "message": "等待计算"}
        folder = store / ident
        request = {**payload, "dataset": key, "case_id": case_id,
            "case_name": case["name"] if case else None, "created_at": created,
            "idempotency_key": token, "_request_hash": request_hash(payload)}
        try:
            atomic_json(folder / "request.json", request)
            if system == "road":
                _copy_road_inputs(source, folder / "input" / "模型文件")
            elif system == "buildings":
                _copy_building_inputs(source, folder / "input" / "模型文件")
            else:
                inputs = folder / "input" / "模型文件"
                inputs.mkdir(parents=True)
                for name in FILES:
                    shutil.copyfile(source / "模型文件" / name, inputs / name)
            atomic_json(folder / "dataset-metadata.json", metadata)
            if case and not case.get("dataset_id"):
                service.update(case_id, {"dataset_id": key})
            setter(ident)
            {"medical": executor, "road": road_executor, "buildings": building_executor}[system].submit(
                {"medical": execute_job, "road": execute_road_job, "buildings": execute_building_job}[system], ident, request)
        except Exception as exc:
            setter(ident, status="failed", message=f"创建运行失败：{exc}")
            raise
        response = {"id": ident, "system": system, "case_id": case_id, "status": "queued"}
        if system in {"road", "buildings"}:
            response["metadata"] = metadata
        if case_id is None:
            response["warning"] = "未指定案例，此任务保存在未归档历史中"
        return response, 202

def save_assessment(system, ident, payload):
    service = get_case_service()
    with service.lock:
        run = service.assert_assessable(system, ident)
        folder = {"medical": STORE, "road": ROAD_STORE, "buildings": building_store()}[system] / ident
        result = _load_current_building_result(folder) if system == "buildings" else _load_current_road_result(folder) if system == "road" else json.loads(
            (folder / "result.json").read_text(encoding="utf-8"))
        criteria = payload.get("criteria") if isinstance(payload.get("criteria"), dict) else payload
        if system == "road" and not criteria:
            criteria = result.get("metadata", {}).get("default_criteria")
        if system == "buildings" and not criteria:
            criteria = result['default_criteria']
        evaluation = {"medical": assess, "road": assess_road, "buildings": assess_buildings}[system](result, criteria)
        if system == "buildings":
            evaluation['mode'] = 'uncertain'
        version = uuid.uuid4().hex
        stem = "assessment-" + version
        evaluation.update(id=version, run_id=ident, case_id=run.get("case_id"), created_at=now())
        atomic_json(folder / (stem + ".json"), evaluation)
        (folder / (stem + ".html")).write_text(
            {"medical": report_html, "road": report_road_html, "buildings": report_buildings_html}[system](result, evaluation), encoding="utf-8")
        service.refresh_run(system, ident)
        prefix = {"medical": "/api/jobs", "road": "/api/road/jobs", "buildings": "/api/buildings/jobs"}[system]
        return ({**evaluation, "report_url": f"{prefix}/{ident}/download/{stem}.html",
            "json_url": f"{prefix}/{ident}/download/{stem}.json",
            "downloads": {"report.html": f"{prefix}/{ident}/download/{stem}.html",
                          "assessment.json": f"{prefix}/{ident}/download/{stem}.json"}})

class Handler(SimpleHTTPRequestHandler):
    def building_get(self, path):
        if path == '/api/buildings/template.zip':
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
                for name, source in load_building_data(BUILDING_DEFAULT_DATA)['files'].items():
                    archive.write(source, name)
            return self.building_file(stream.getvalue(), 'building-input-template.zip')
        if path.startswith('/api/buildings/datasets/'):
            key = path.split('/')[-1]
            return self.send_json({'id': key, 'dataset_id': key, **describe_building_dataset(building_dataset_path(key))})
        match = re.fullmatch(r'/api/buildings/jobs/([a-f0-9]{32})(?:/(result|download/[^/]+))?', path)
        if not match:
            return self.send_json({'error': '建筑群接口不存在'}, 404)
        ident, action = match.groups()
        folder = building_store() / ident
        if not folder.is_dir():
            return self.send_json({'error': '建筑群任务不存在'}, 404)
        if action == 'result':
            result = _with_case_reference(folder, _load_current_building_result(folder))
            result['downloads'] = _building_downloads(ident)
            result['dataset_id'] = read_json(folder / 'request.json').get('dataset')
            # Restore the latest valid immutable assessment when reopening a run.
            evaluations = []
            for file in folder.glob('assessment-*.json'):
                try:
                    evaluation = read_json(file)
                    if isinstance(evaluation, dict) and evaluation.get('model_version') == BUILDING_MODEL_VERSION and evaluation.get('system') == 'buildings' and evaluation.get('mode') == 'uncertain':
                        evaluation['downloads'] = {'assessment.json': f'/api/buildings/jobs/{ident}/download/{file.name}',
                            'report.html': f'/api/buildings/jobs/{ident}/download/{file.stem}.html'}
                        evaluations.append(evaluation)
                except (ValueError, OSError, TypeError):
                    continue
            if evaluations:
                result['assessment'] = max(evaluations, key=lambda value: (value.get('created_at', ''), value.get('id', '')))
            return self.send_json(result)
        if action and action.startswith('download/'):
            filename = action.split('/')[-1]
            allowed = filename in _building_downloads(ident) or re.fullmatch(r'assessment-[a-f0-9]{32}\.(html|json)', filename)
            if not allowed or not (folder / filename).is_file():
                return self.send_json({'error': '建筑群文件不存在'}, 404)
            _load_current_building_result(folder)
            if filename.startswith('assessment-'):
                evaluation = read_json((folder / filename).with_suffix('.json'))
                if not isinstance(evaluation, dict) or evaluation.get('model_version') != BUILDING_MODEL_VERSION or evaluation.get('system') != 'buildings' or evaluation.get('mode') != 'uncertain':
                    raise CaseError('建筑群报告版本不适用，请重新评估', 409)
            return self.building_file((folder / filename).read_bytes(), filename)
        return self.send_json(read_json(folder / 'status.json'))

    def building_file(self, body, filename):
        self.send_response(200)
        self.send_header('Content-Type', {'.json': 'application/json; charset=utf-8', '.html': 'text/html; charset=utf-8',
            '.csv': 'text/csv; charset=utf-8', '.zip': 'application/zip',
            '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}[Path(filename).suffix])
        self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def building_upload(self, payload):
        if payload.get('system', 'buildings') != 'buildings':
            raise CaseError('上传请求与建筑群接口不一致')
        items = payload.get('files', [])
        if not isinstance(items, list) or not 3 <= len(items) <= 7:
            raise ValueError('请上传建筑群基础信息、修复时间、其他输入数据三个工作簿，可附带场景、费用、人员和分级表')
        decoded = {}
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('建筑群文件条目格式无效')
            name = building_upload_kind(item.get('name'))
            if not name or name in decoded:
                raise ValueError('建筑群工作簿类型重复或无法识别')
            raw = base64.b64decode(item['content'], validate=True)
            _validate_xlsx(raw)
            decoded[name] = raw
        if not set(BUILDING_FILES).issubset(decoded):
            raise ValueError('缺少建筑群基础信息、修复时间或其他输入数据')
        if sum(map(len, decoded.values())) > 20 * 1024 * 1024:
            raise ValueError('建筑群工作簿总大小不得超过20MB')
        key = uuid.uuid4().hex
        folder = building_uploads() / key / '模型文件'
        folder.mkdir(parents=True)
        for name, raw in decoded.items():
            (folder / name).write_bytes(raw)
        metadata = describe_building_dataset(folder.parent)
        return self.send_json({'id': key, 'dataset_id': key, **metadata}, 201)

    def log_message(self, format, *args):
        # pythonw has no stderr; default request logging would abort every response.
        if sys.stderr is not None:
            super().log_message(format, *args)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FRONTEND), **kwargs)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, value, code=200):
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def trusted_request(self):
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://{h}" for h in hosts}

    def create_job(self, system, payload):
        body, status = submit_job(system, payload, self.headers.get("Idempotency-Key"))
        return self.send_json(body, status)

    def create_assessment(self, system, ident, payload):
        return self.send_json(save_assessment(system, ident, payload))

    def do_PATCH(self):
        if not self.trusted_request() or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.send_json({"error": "仅支持本机同源JSON请求"}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 32768:
                raise CaseError("案例更新请求须小于32KB")
            payload = json.loads(self.rfile.read(length))
            match = re.fullmatch(r"/api/cases/([^/]+)", unquote(urlparse(self.path).path))
            if not match:
                return self.send_json({"error": "接口不存在"}, 404)
            return self.send_json(get_case_service().update(match[1], payload))
        except CaseError as exc:
            return self.send_json({"error": str(exc)}, exc.status)
        except (ValueError, TypeError, OSError) as exc:
            return self.send_json({"error": str(exc)}, 400)

    def do_GET(self):
        requested_system = parse_qs(urlparse(self.path).query).get('system', ['medical'])[0]
        if requested_system not in ('medical', ''):
            return self.send_json({'error': 'Medical edition only'}, 403)
        if unquote(urlparse(self.path).path).startswith(('/api/road', '/api/buildings')):
            return self.send_json({"error": "医疗独立版未启用其他系统"}, 403)
        if not self.trusted_request():
            self.send_json({"error": "仅允许本机同源访问"}, 403)
            return
        request_url = urlparse(self.path)
        path = unquote(request_url.path)
        requested_system = parse_qs(request_url.query).get("system", [""])[0].lower()
        if path.startswith('/api/medical/agent/') or path.startswith('/api/medical/reports/'):
            try:
                if path == '/api/medical/agent/capabilities':
                    return self.send_json(get_conversation_service().capabilities())
                match = re.fullmatch(r'/api/medical/agent/(sessions|tasks)/([a-f0-9]{32})', path)
                if match:
                    service = get_conversation_service()
                    return self.send_json((service.get_session if match[1] == 'sessions' else service.get_task)(match[2]))
                match = re.fullmatch(r'/api/medical/reports/([a-f0-9]{32})(?:/download/([^/]+))?', path)
                if match:
                    service = get_academic_report_service()
                    if not match[2]:
                        return self.send_json(service.get(match[1]))
                    file = service.download(match[1], match[2])
                    body = file.read_bytes()
                    mime = {'.html':'text/html; charset=utf-8','.json':'application/json; charset=utf-8',
                            '.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                            '.pdf':'application/pdf','.png':'image/png'}
                    self.send_response(200)
                    self.send_header('Content-Type', mime.get(file.suffix,'application/octet-stream'))
                    self.send_header('Content-Disposition', f'inline; filename="{file.name}"')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers(); self.wfile.write(body)
                    return
                return self.send_json({'error':'医疗助手或报告接口不存在'},404)
            except CaseError as exc: return self.send_json({'error':str(exc)},exc.status)
            except (ValueError, OSError, KeyError, TypeError) as exc: return self.send_json({'error':str(exc)},400)
        if path.startswith('/api/medical/enhancement/'):
            try:
                service = get_enhancement_service()
                query = {k:v[0] for k,v in parse_qs(request_url.query).items()}
                if path == '/api/medical/enhancement/emergency-template':
                    body=service.emergency_template(query)
                    self.send_response(200)
                    self.send_header('Content-Type','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                    self.send_header('Content-Disposition','attachment; filename="medical-emergency-combined.xlsx"')
                    self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                    return
                if path == '/api/medical/enhancement/emergency-od':
                    return self.send_json(service.emergency_od_context(query.get('case_id'),query.get('baseline_run_id')))
                if path == '/api/medical/enhancement/emergency-od-validation':
                    body=service.emergency_od_download(query)
                    self.send_response(200)
                    self.send_header('Content-Type','text/csv; charset=utf-8')
                    self.send_header('Content-Disposition','attachment; filename="emergency-od-validation.csv"')
                    self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                    return
                if path.endswith('/context'):
                    return self.send_json(service.context(query.get('case_id'), query.get('baseline_run_id')))
                match = re.fullmatch(r'/api/medical/enhancement/jobs/([a-f0-9]{32})(?:/(result|download/[^/]+))?', path)
                if match:
                    ident, action = match.groups()
                    if action == 'result': return self.send_json(service.result(ident))
                    if action and action.startswith('download/'):
                        file = service.download(ident, action.split('/')[-1]); body=file.read_bytes()
                        self.send_response(200)
                        self.send_header('Content-Type', {'.json':'application/json','.csv':'text/csv; charset=utf-8','.html':'text/html; charset=utf-8'}[file.suffix])
                        self.send_header('Content-Disposition', f'attachment; filename="medical-{file.name}"')
                        self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
                        return
                    return self.send_json(service.job(ident))
                return self.send_json({'error':'医疗提升接口不存在'},404)
            except CaseError as exc: return self.send_json({'error':str(exc)},exc.status)
            except (ValueError, OSError, KeyError, TypeError) as exc: return self.send_json({'error':str(exc)},400)
        try:
            motion_job = re.fullmatch(r'/api/earthquake/motion-jobs/([a-f0-9]{32})(?:/(result|download/[^/]+))?', path)
            if motion_job:
                ident, action = motion_job.groups()
                service = get_motion_service()
                if action == 'result': return self.send_json(service.result(ident))
                if action and action.startswith('download/'):
                    file = service.download(ident, action.split('/')[-1])
                    body = file.read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Type', {'.json':'application/json; charset=utf-8','.csv':'text/csv; charset=utf-8','.zip':'application/zip'}[file.suffix])
                    self.send_header('Content-Disposition', f'attachment; filename="{file.name}"')
                    self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
                    return
                return self.send_json(service.job(ident))
            if path == '/api/earthquake/capabilities':
                from .earthquake_service import capabilities
                return self.send_json(capabilities())
            earthquake_file = re.fullmatch(r'/api/earthquake/scenarios/([a-f0-9]{32})/(result\.json|field\.csv|field\.geojson|selection\.zip)', path)
            if earthquake_file:
                file = get_earthquake_service().artifact(*earthquake_file.groups())
                body = file.read_bytes()
                mime = {'.json': 'application/json; charset=utf-8', '.geojson': 'application/geo+json; charset=utf-8',
                        '.csv': 'text/csv; charset=utf-8', '.zip': 'application/zip'}
                self.send_response(200)
                self.send_header('Content-Type', mime[file.suffix])
                self.send_header('Content-Disposition', f'attachment; filename="{file.name}"')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/fortification/catalog":
                return self.send_json(fortification_catalog())
            if path == "/api/cases" or path.startswith("/api/cases/"):
                service = get_case_service()
                query = {key: values[0] for key, values in parse_qs(request_url.query).items()}
                if path == "/api/cases":
                    return self.send_json(service.list_cases(**{key: query[key] for key in
                        ("q", "system", "status", "limit", "offset") if key in query}))
                if path == "/api/cases/history":
                    return self.send_json(service.history(**query))
                match = re.fullmatch(r"/api/cases/([^/]+)(?:/runs(?:/([^/]+))?)?", path)
                if match:
                    ident, run_id = match.groups()
                    if run_id:
                        return self.send_json(service.get_run(ident, run_id))
                    if path.endswith("/runs"):
                        return self.send_json(service.list_runs(ident))
                    return self.send_json(service.get(ident))
                return self.send_json({"error": "接口不存在"}, 404)
            if path == "/api/health":
                return self.send_json({"ok": True, "service": "medical-faulttree-recovery-v7-joint-edp", "platform": "resilience-platform", "systems": ["medical"], "edition": "medical-portable-20261124", "medical_enhancement": "multi-search-v5", "emergency_od_supported": True, "emergency_od": "directed-od-v1", "medical_agent":"medical-conversation-v1", "medical_academic_reports":True})
            if path.startswith('/api/buildings/'):
                return self.building_get(path)
            if path.startswith("/api/road/datasets/"):
                key = path.split("/")[-1]
                return self.send_json({"id": key, **describe_road_dataset(road_dataset_path(key))})
            road_match = re.fullmatch(r"/api/road/jobs/([a-f0-9]{32})(?:/(result|download/[^/]+))?", path)
            if road_match:
                job_id, action = road_match.groups()
                folder = ROAD_STORE / job_id
                if not folder.is_dir():
                    return self.send_json({"error": "道路任务不存在"}, 404)
                if action == "result":
                    if not (folder / "result.json").exists():
                        return self.send_json({"error": "道路结果尚未生成"}, 409)
                    return self.send_json(_with_case_reference(folder, _load_current_road_result(folder)))
                if action and action.startswith("download/"):
                    filename = action.split("/")[-1]
                    allowed = filename in {"result.json", "samples.csv"} or re.fullmatch(r"assessment-[a-f0-9]{32}\.(html|json)", filename)
                    if not allowed or not (folder / filename).is_file():
                        return self.send_json({"error": "道路文件不存在"}, 404)
                    _validate_road_download(folder, filename)
                    body = (folder / filename).read_bytes()
                    content_types = {".html": "text/html; charset=utf-8", ".json": "application/json", ".csv": "text/csv; charset=utf-8"}
                    self.send_response(200)
                    self.send_header("Content-Type", content_types[(folder / filename).suffix])
                    self.send_header("Content-Disposition", f'attachment; filename="road-{filename}"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return self.send_json(read_json(folder / "status.json"))
            if path.startswith("/api/datasets/"):
                key = path.split("/")[-1]
                if requested_system == 'buildings':
                    return self.send_json({'id': key, 'dataset_id': key, **describe_building_dataset(building_dataset_path(key))})
                # The generic platform contract is shared by medical and road
                # systems.  The explicit query keeps the example dataset
                # unambiguous while uploaded IDs can also be inferred from
                # their storage location.
                if requested_system == "road" or (key != "example" and (ROAD_UPLOADS / key).is_dir()):
                    metadata = describe_road_dataset(road_dataset_path(key))
                    return self.send_json({"id": key, "dataset_id": key, **metadata})
                return self.send_json({"id": key, "dataset_id": key, **describe_dataset(dataset_path(key)), "default_criteria": DEFAULT_CRITERIA})
            match = re.fullmatch(r"/api/jobs/([a-f0-9]{32})(?:/(result|download/[^/]+))?", path)
            if match:
                job_id, action = match.groups()
                is_road = requested_system == "road"
                folder = (ROAD_STORE if is_road else STORE) / job_id
                if not folder.is_dir() and not is_road:
                    folder = ROAD_STORE / job_id
                    is_road = folder.is_dir()
                if not folder.is_dir():
                    return self.send_json({"error": "道路任务不存在" if is_road else "任务不存在"}, 404)
                if action == "result":
                    if not (folder / "result.json").exists():
                        return self.send_json({"error": "道路结果尚未生成" if is_road else "结果尚未生成"}, 409)
                    result = _load_current_road_result(folder) if is_road else json.loads((folder / "result.json").read_text(encoding="utf-8"))
                    return self.send_json(_with_case_reference(folder, result))
                if action and action.startswith("download/"):
                    filename = action.split("/")[-1]
                    allowed = filename in {"result.json", "samples.csv"} or re.fullmatch(r"assessment-[a-f0-9]{32}\.(html|json)", filename)
                    if not allowed or not (folder / filename).is_file():
                        return self.send_json({"error": "文件不存在"}, 404)
                    if is_road:
                        _validate_road_download(folder, filename)
                    body = (folder / filename).read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", {".html": "text/html; charset=utf-8", ".json": "application/json", ".csv": "text/csv; charset=utf-8"}[(folder / filename).suffix])
                    prefix = "road" if is_road else "medical"
                    self.send_header("Content-Disposition", f'attachment; filename="{prefix}-{filename}"')
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                return self.send_json(read_json(folder / "status.json"))
            if path.startswith("/api/"):
                return self.send_json({"error": "接口不存在"}, 404)
            # Never expose source code / input workbooks via the static directory.
            return super().do_GET()
        except CaseError as exc:
            self.send_json({"error": str(exc)}, exc.status)
        except RoadResultUnavailable as exc:
            self.send_json({"error": str(exc)}, 409)
        except (ValueError, OSError, KeyError) as exc:
            self.send_json({"error": str(exc)}, 400)

    def do_POST(self):
        if unquote(urlparse(self.path).path).startswith(('/api/road', '/api/buildings')):
            return self.send_json({"error": "医疗独立版未启用其他系统"}, 403)
        if not self.trusted_request() or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.send_json({"error": "仅支持本机同源JSON请求"}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 30 * 1024 * 1024:
                raise ValueError("请求须小于30MB")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("请求须为JSON对象")
            if payload.get("system", "medical") != "medical":
                return self.send_json({"error": "医疗独立版仅支持 medical 系统"}, 403)
            path = urlparse(self.path).path
            if path.startswith('/api/earthquake/'):
                if path == '/api/earthquake/motion-jobs':
                    return self.send_json(get_motion_service().create(payload), 202)
                motion_scale = re.fullmatch(r'/api/earthquake/motion-jobs/([a-f0-9]{32})/scale', path)
                if motion_scale:
                    return self.send_json(get_motion_service().scale(motion_scale[1],payload), 202)
                from .earthquake_service import uniform
                if path == '/api/earthquake/uniform':
                    return self.send_json(uniform(payload))
                service = get_earthquake_service()
                methods = {'/api/earthquake/attenuation': service.generate,
                           '/api/earthquake/scenario-upload': service.upload,
                           '/api/earthquake/selection-package': service.selection_package}
                if path in methods:
                    return self.send_json(methods[path](payload), 201)
                return self.send_json({'error': '地震场景接口不存在'}, 404)
            if path.startswith('/api/medical/agent/'):
                if length > 32768: raise CaseError('对话请求最多32KB')
                service = get_conversation_service()
                if path == '/api/medical/agent/sessions':
                    return self.send_json(service.create_session(payload),201)
                match = re.fullmatch(r'/api/medical/agent/sessions/([a-f0-9]{32})/messages', path)
                if match:
                    return self.send_json(service.send_message(match[1],payload),202)
                return self.send_json({'error':'医疗助手接口不存在'},404)
            if path == '/api/medical/reports':
                return self.send_json(get_academic_report_service().create(payload),201)
            if path.startswith('/api/medical/enhancement/'):
                service = get_enhancement_service()
                if path == '/api/medical/enhancement/emergency-workbook-inspect':
                    return self.send_json(service.emergency_workbook_inspect(payload))
                if path == '/api/medical/enhancement/emergency-od':
                    return self.send_json(service.emergency_od_upload(payload),201)
                if path == '/api/medical/enhancement/emergency-validation':
                    return self.send_json(service.emergency_validation(payload))
                if path.endswith('/draft'): return self.send_json(service.save_draft(payload))
                if path.endswith('/inputs'): return self.send_json(service.upload(payload),201)
                if path.endswith('/jobs'): return self.send_json(service.submit(payload),202)
                return self.send_json({'error':'医疗提升接口不存在'},404)
            if path == "/api/fortification/match":
                return self.send_json(match_fortification(payload))
            if path == "/api/fortification/agent":
                return self.send_json(run_fortification_agent(payload))
            if path == "/api/fortification/sources":
                return self.send_json(fortification_sources(payload))
            if path == "/api/fortification/locations":
                return self.send_json(fortification_locations(payload))
            if path == "/api/cases":
                if length > 32768:
                    raise CaseError("案例创建请求须小于32KB")
                return self.send_json(get_case_service().create(payload), 201)
            if path == "/api/cases/reorder":
                return self.send_json(get_case_service().move(payload))
            case_action = re.fullmatch(r"/api/cases/([^/]+)/(copy|archive|delete)", path)
            if case_action:
                ident, action = case_action.groups()
                service = get_case_service()
                if action == "copy":
                    return self.send_json(service.copy(ident, payload), 201)
                if action == "delete":
                    with service.lock:
                        runs = service.list_runs(ident)["items"]
                        deleted = service.delete(ident)
                        with lock:
                            for run in runs:
                                {"medical": jobs, "road": road_jobs, "buildings": building_jobs}[run['system']].pop(run["id"], None)
                    return self.send_json(deleted)
                return self.send_json(service.archive(ident))
            if path == '/api/buildings/datasets' or (path == '/api/datasets' and payload.get('system') == 'buildings'):
                return self.building_upload(payload)
            if path == '/api/buildings/jobs' or (path == '/api/jobs' and payload.get('system') == 'buildings'):
                return self.create_job('buildings', payload)
            building_assessment = re.fullmatch(r'/api/buildings/jobs/([a-f0-9]{32})/assessment', path)
            if building_assessment:
                return self.create_assessment('buildings', building_assessment[1], payload)
            if path == "/api/road/datasets" or (path == "/api/datasets" and payload.get("system") == "road"):
                items = payload.get("files", [])
                if not isinstance(items, list) or not 2 <= len(items) <= 5:
                    raise ValueError("道路数据集须上传基础信息和组件修复时间工作簿，可附带易损性、分级表或地震场景表")
                decoded = {}
                for item in items:
                    if not isinstance(item, dict):
                        raise ValueError("道路文件条目格式无效")
                    kind = _road_upload_kind(item.get("name"))
                    if kind is None:
                        raise ValueError("道路上传文件名须明确包含：道路基础信息、组件修复时间、易损性或韧性指标")
                    if kind in decoded:
                        raise ValueError(f"道路文件重复：{kind}")
                    try:
                        raw = base64.b64decode(item.get("content", ""), validate=True)
                    except (ValueError, TypeError):
                        raise ValueError("道路文件内容不是有效的Base64")
                    _validate_xlsx(raw)
                    decoded[kind] = raw
                if "info" not in decoded or "repair" not in decoded:
                    raise ValueError("道路数据集必须同时包含基础信息和组件修复时间工作簿")
                key = uuid.uuid4().hex
                folder = ROAD_UPLOADS / key / "模型文件"
                folder.mkdir(parents=True)
                names = {
                    "info": "1 道路交通系统基础信息.xlsx",
                    "repair": "2 组件修复时间.xlsx",
                    "fragility": "道路交通系统组件地震易损性数据.xlsx",
                    "criteria": "韧性指标目标值及韧性等级划分.xlsx",
                    "scenario": "道路地震场景输入.xlsx",
                }
                for kind, raw in decoded.items():
                    (folder / names[kind]).write_bytes(raw)
                metadata = describe_road_dataset(folder.parent)
                return self.send_json({"id": key, "dataset_id": key, **metadata}, 201)
            if path == "/api/road/jobs" or (path == "/api/jobs" and payload.get("system") == "road"):
                return self.create_job("road", payload)
            road_assessment_match = re.fullmatch(r"/api/(?:road/)?jobs/([a-f0-9]{32})/assessment", path)
            if road_assessment_match:
                job_id = road_assessment_match[1]
                folder = ROAD_STORE / job_id
                if not folder.is_dir():
                    # The generic path is also used by medical jobs.  Let the
                    # medical handler below own those folders while retaining
                    # the explicit /api/road error for legacy callers.
                    if path.startswith("/api/road/") or payload.get("system") == "road":
                        return self.send_json({"error": "道路任务不存在"}, 404)
                else:
                    return self.create_assessment("road", job_id, payload)
            if path == "/api/datasets":
                items = payload.get("files", [])
                if not isinstance(items,list) or not all(isinstance(item,dict) for item in items):
                    raise ValueError('files须为文件对象列表')
                if any(item.get("name") in {"1 医院基本信息.xlsx", "3 其他.xlsx"} for item in items):
                    raise ValueError("检测到旧版医疗四文件格式，当前故障树接口尚未适配。旧EDP表的0.1g–0.4g为四个独立情景，不能混合作为同一情景随机扩样记录；不能仅重命名文件。请使用14-软件设计配套输入进行当前模型测试。")
                def canonical_medical_name(value):
                    name = str(value or "").strip()
                    stem = re.sub(r"\.xlsx$", "", name, flags=re.I)
                    stem = re.sub(r"\s*\(\d+\)\s*$", "", stem)
                    stem = re.sub(r"^\d+\s*[._、-]?\s*", "", stem)
                    if "医疗系统基础信息" in stem or "医疗系统基本信息" in stem or "医院基本信息" in stem:
                        return "1 医疗系统基础信息.xlsx"
                    if "震后医院修复时间" in stem or "震后建筑修复时间" in stem:
                        return "2 震后医院修复时间.xlsx"
                    if "其他输入数据" in stem or stem == "其他":
                        return "3 其他输入数据.xlsx"
                    if "构件地震易损性" in stem:
                        return "构件地震易损性数据.xlsx"
                    return name
                normalized = [(canonical_medical_name(item.get("name")), item) for item in items]
                if len(items) != 4 or {name for name, _ in normalized} != set(FILES):
                    raise ValueError("请同时上传医疗系统基础信息、震后医院修复时间、其他输入数据、构件地震易损性数据四个工作簿")
                decoded = []
                for normalized_name, item in normalized:
                    raw = base64.b64decode(item["content"], validate=True)
                    if len(raw) > 6 * 1024 * 1024:
                        raise ValueError("单个工作簿不得超过6MB")
                    with zipfile.ZipFile(io.BytesIO(raw)) as z:
                        if sum(i.file_size for i in z.infolist()) > 80 * 1024 * 1024 or len(z.infolist()) > 3000:
                            raise ValueError("工作簿展开体积过大")
                        if "xl/workbook.xml" not in z.namelist():
                            raise ValueError("文件不是有效xlsx工作簿")
                    decoded.append((normalized_name, raw))
                key = uuid.uuid4().hex
                folder = UPLOADS / key / "模型文件"
                folder.mkdir(parents=True)
                for name, raw in decoded:
                    (folder / name).write_bytes(raw)
                metadata = describe_dataset(folder.parent)
                return self.send_json({"id": key, **metadata, "default_criteria": DEFAULT_CRITERIA}, 201)
            if path == "/api/jobs":
                return self.create_job("medical", payload)
            match = re.fullmatch(r"/api/jobs/([a-f0-9]{32})/assessment", path)
            if match:
                return self.create_assessment("medical", match[1], payload)
            return self.send_json({"error": "接口不存在"}, 404)
        except CaseError as exc:
            return self.send_json({"error": str(exc)}, exc.status)
        except RoadResultUnavailable as exc:
            return self.send_json({"error": str(exc)}, 409)
        except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            return self.send_json({"error": str(exc)}, 400)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=4180)
    args = parser.parse_args()
    STORE.mkdir(parents=True, exist_ok=True)
    # Rebuild only changed run summaries, retaining drafts and old model files.
    get_case_service().reconcile_interrupted()
    server = PlatformHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Resilience platform: http://127.0.0.1:{args.port}/index.html?view=cases", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        executor.shutdown(wait=True)
        road_executor.shutdown(wait=True)
        building_executor.shutdown(wait=True)


if __name__ == "__main__":
    main()
