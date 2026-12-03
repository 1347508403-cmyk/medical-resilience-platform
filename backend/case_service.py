"""Small, atomic case index over the existing immutable model run folders.

Per-case JSON is authoritative for drafts. The rebuildable index caches run
summaries; neither case nor history listing opens large result files.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

ID = re.compile(r"^[a-f0-9]{32}$")
ASSESSMENT = re.compile(r"^assessment-([a-f0-9]{32})\.json$")
VERSIONS = {"medical": "medical-faulttree-recovery-v7-joint-edp"}
SCHEMA = 1
ACTIVE = {"queued", "running"}
STATUS = {"draft", "ready", "running", "completed", "failed", "archived"}
MEDICAL_SETTINGS = {"scenario", "ground_pga", "ground_motion_mode", "groundMotionApplied", "mode",
    "teams", "control_days", "samples", "seed", "workers", "strategy", "idr_unit", "method_confirmed",
    "accept_legacy_mapping", "topologyShown", "criteria"}
ROAD_CONFIG = {"mode", "scenario_mode", "pga_g", "road_rgd_m", "scenario_applied", "teams", "samples",
    "seed", "control_days", "workers", "strategy", "demand_mapping_confirmed"}
BUILDING_CONFIG = {"mode", "samples", "seed", "pga", "scenario_mode", "method_confirmed", "scenario_applied"}
REQUEST_FIELDS = MEDICAL_SETTINGS | ROAD_CONFIG | BUILDING_CONFIG | {"dataset", "system", "hospital_function_method"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
        # Windows may briefly refuse replacement while a browser poll has the
        # old status file open. Keep the previous file intact until replacement.
        for attempt in range(12):
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(.05 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


def _read(path):
    def invalid_constant(_):
        raise ValueError("Non-finite JSON value")
    value = json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise ValueError("JSON object required")
    return value


def _stamp(path):
    try:
        stat = path.stat()
        return [stat.st_size, stat.st_mtime_ns]
    except OSError:
        return None


def _file_time(path):
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat().replace("+00:00", "Z")


def _timestamp(value, fallback, errors, field):
    if value is None:
        return fallback
    try:
        if not isinstance(value, str):
            raise ValueError("invalid timestamp")
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("timestamp needs a timezone")
        return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, TypeError, OverflowError):
        errors.append(field)
        return fallback


class CaseError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def valid_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise CaseError("案例或运行 ID 格式无效")
    return value


def _text(value, name, maximum, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise CaseError(f"{name}须为{'非空' if required else ''}文本，最多 {maximum} 字")
    return value.strip()


def _settings(value, system):
    if system not in VERSIONS:
        raise CaseError("工程系统尚未接入计算")
    if system == "medical" and isinstance(value, dict) and value.get("hospital_function_method") == "simplified":
        value = {key: item for key, item in value.items() if key != "hospital_function_method"}
    allowed = (MEDICAL_SETTINGS if system == "medical" else {"config", "criteria"}) | {"earthquake"}
    if not isinstance(value, dict) or set(value) - allowed:
        raise CaseError("草稿设置包含不支持的字段")
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise CaseError("草稿设置必须为有效 JSON")
    if len(encoded.encode("utf-8")) > 16384:
        raise CaseError("草稿设置不得超过16KB")
    for key, item in value.items():
        if key == "earthquake":
            # Only small configuration and result references belong in a draft, not field arrays.
            def small_config(data, depth=0):
                if depth > 4:
                    return False
                if isinstance(data, dict):
                    return len(data) <= 40 and all(isinstance(k, str) and len(k) <= 80 and small_config(v, depth + 1) for k, v in data.items())
                if isinstance(data, list):
                    return len(data) <= 20 and all(small_config(v, depth + 1) for v in data)
                return data is None or type(data) in {bool, int, float} or isinstance(data, str) and len(data) <= 500
            if not isinstance(item, dict) or not small_config(item):
                raise CaseError("地震场景草稿仅支持小型配置与结果引用")
            continue
        if key == "config":
            fields = BUILDING_CONFIG if system == "buildings" else ROAD_CONFIG
            if not isinstance(item, dict) or set(item) - fields:
                raise CaseError(("建筑群" if system == "buildings" else "道路") + "草稿参数包含不支持的字段")
            values = item.values()
        elif key == "criteria":
            allowed_criteria = ({"functionalLossTarget", "repairCostTarget", "casualtyTarget", "recoveryTarget",
                                 "lossThresholds", "recoveryThresholds"} if system == "buildings" else
                                {"count", "lossTarget", "recoveryTarget", "targetGrade", "rl", "rt", "matrix"})
            if not isinstance(item, dict) or set(item) - allowed_criteria:
                raise CaseError("分级规则格式无效")
            # Draft thresholds may temporarily be incomplete while edited.
            def small_numeric(data, depth=0):
                if depth > 3:
                    return False
                if isinstance(data, list):
                    return len(data) <= 20 and all(small_numeric(x, depth + 1) for x in data)
                return data is None or type(data) in {int, float} and math.isfinite(data)
            if not all(small_numeric(x) for x in item.values()):
                raise CaseError("分级规则须为有限数值和小型数值数组")
            continue
        else:
            values = [item]
        if any(not (x is None or type(x) in {bool, int, float} or isinstance(x, str) and len(x) <= 100) for x in values):
            raise CaseError("草稿参数须为简短标量")
    return deepcopy(value)


def dataset_summary(metadata):
    return {key: deepcopy(metadata[key]) for key in (
        "id", "system", "model_version", "files", "hospital_count", "node_count", "link_count",
        "component_count", "od_pair_count", "coordinate_system", "building_count", "total_floor_area_m2",
        "total_population", "has_scene") if key in metadata}


def request_hash(payload):
    cleaned = {key: value for key, value in payload.items() if key not in {
        "case_name", "created_at", "idempotency_key", "_request_hash"}}
    try:
        encoded = json.dumps(cleaned, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    except (ValueError, TypeError):
        raise CaseError("运行参数须为有效 JSON")
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class CaseService:
    def __init__(self, root, stores, dataset_resolver=None, snapshot_resolver=None):
        if set(stores) - VERSIONS.keys():
            raise CaseError("运行存储包含尚未接入的工程系统")
        self.root = Path(root)
        self.stores = {key: Path(value) for key, value in stores.items()}
        self.dataset_resolver = dataset_resolver
        self.snapshot_resolver = snapshot_resolver
        self.lock = threading.RLock()
        self.cases, self.runs = {}, {}
        self.case_order = []
        self.warnings = []
        self._load()

    def _load(self):
        index = self.root / "index.json"
        if index.exists():
            try:
                cached = _read(index)
                if cached.get("case_schema_version") != SCHEMA or not isinstance(cached.get("runs"), dict):
                    raise ValueError("outdated index")
                self.runs = cached["runs"]
            except (OSError, ValueError):
                backup = self.root / ("index.invalid-" + uuid.uuid4().hex + ".json")
                index.replace(backup)
                self.warnings.append("案例索引损坏或过旧，已保留原文件并重建")
        for file in self.root.glob("*/case.json"):
            if not ID.fullmatch(file.parent.name):
                continue
            try:
                case = _read(file)
                if case.get("id") != file.parent.name or case.get("system") not in VERSIONS:
                    raise ValueError("invalid case metadata")
                self.cases[case["id"]] = case
            except (ValueError, OSError):
                self.warnings.append(f"案例 {file.parent.name} 元数据损坏，原文件已保留")
        seen = set()
        for system, store in self.stores.items():
            for folder in store.iterdir() if store.is_dir() else []:
                if folder.is_dir() and ID.fullmatch(folder.name):
                    key = system + ":" + folder.name
                    seen.add(key)
                    self.runs[key] = self._scan_run(system, folder.name, self.runs.get(key))
        self.runs = {key: value for key, value in self.runs.items() if key in seen}
        for ident in self.cases:
            self._reconcile_case(ident)
        order_file = self.root / "order.json"
        if order_file.exists():
            try:
                order = _read(order_file).get("case_ids")
                if not isinstance(order, list) or any(not isinstance(x, str) or not ID.fullmatch(x) for x in order) or len(set(order)) != len(order):
                    raise ValueError("invalid case order")
                self.case_order = order
            except (OSError, ValueError):
                self.warnings.append("案例顺序文件异常，暂按最近更新显示；案例数据已保留")
        self._save_index()

    def _save_index(self):
        atomic_json(self.root / "index.json", {"case_schema_version": SCHEMA,
            "updated_at": now(), "cases": self.cases, "runs": self.runs})

    def _save_case(self, case):
        atomic_json(self.root / case["id"] / "case.json", case)

    def _case(self, ident):
        valid_id(ident)
        if ident not in self.cases:
            raise CaseError("案例不存在", 404)
        return self.cases[ident]

    def get(self, ident):
        with self.lock:
            return deepcopy(self._case(ident))

    def require_writable(self, ident, system=None):
        with self.lock:
            case = self._case(ident)
            if system is not None and case["system"] != system:
                raise CaseError("案例与数据或运行的工程系统不一致")
            if case["status"] == "archived":
                raise CaseError("归档案例只能查看和下载，请复制案例后重新计算", 409)
            if case.get("dataset_id") == "resource-example":
                raise CaseError("资源重组方法已移除，历史案例只读；请新建或复制案例并绑定原模型输入", 409)
            return deepcopy(case)

    def _fields(self, payload, system, creating=False):
        allowed = {"name", "region", "description", "tags", "settings", "dataset_id"}
        if creating:
            allowed.add("system")
        if not isinstance(payload, dict) or set(payload) - allowed:
            raise CaseError("案例包含不可修改的字段")
        fields = {}
        for key, maximum in (("name", 120), ("region", 200), ("description", 2000)):
            if key in payload:
                fields[key] = _text(payload[key], key, maximum, key == "name")
        if "tags" in payload:
            tags = payload["tags"]
            if not isinstance(tags, list) or len(tags) > 20:
                raise CaseError("标签须为最多20项的列表")
            fields["tags"] = list(dict.fromkeys(_text(x, "标签", 40, True) for x in tags))
        if "settings" in payload:
            fields["settings"] = _settings(payload["settings"], system)
        if "dataset_id" in payload:
            dataset = payload["dataset_id"]
            if dataset == "resource-example":
                raise CaseError("资源重组试算数据已移除，请上传原模型的四个工作簿")
            if dataset is not None and dataset != "example":
                valid_id(dataset)
            if dataset is not None and not self.dataset_resolver:
                raise CaseError("数据集校验服务不可用")
            metadata = self.dataset_resolver(system, dataset) if dataset is not None else {}
            fields.update(dataset_id=dataset, dataset_metadata=dataset_summary(metadata))
        return fields

    def create(self, payload):
        with self.lock:
            system = payload.get("system")
            if system not in VERSIONS:
                raise CaseError("请选择医疗、道路或建筑群工程系统")
            fields = self._fields(payload, system, True)
            if "name" not in fields:
                raise CaseError("案例名称不能为空")
            stamp = now()
            case = dict(id=uuid.uuid4().hex, name=fields["name"], system=system, region="", description="",
                tags=[], settings={}, dataset_id=None, dataset_metadata={}, status="draft", created_at=stamp,
                updated_at=stamp, archived_at=None, scenario_id=None, latest_run_id=None, active_run_id=None,
                run_count=0, model_version=VERSIONS[system])
            case.update(fields)
            if case["dataset_id"]:
                case["status"] = "ready"
            self.cases[case["id"]] = case
            self._save_case(case)
            self._save_index()
            return deepcopy(case)

    def update(self, ident, payload):
        with self.lock:
            case = self.require_writable(ident)
            fields = self._fields(payload, case["system"])
            case.update(fields, updated_at=now())
            self.cases[ident] = case
            self._reconcile_case(ident)
            self._save_case(case)
            self._save_index()
            return deepcopy(case)

    def copy(self, ident, payload):
        with self.lock:
            original = self._case(ident)
            if not isinstance(payload, dict) or set(payload) - {"name", "region", "description", "tags"}:
                raise CaseError("复制只接受名称、区域、备注和标签")
            data = {key: deepcopy(original[key]) for key in ("name", "system", "region", "description", "tags", "settings")}
            if original["system"] == "medical":
                data["settings"].pop("hospital_function_method", None)
            data["name"] = (original["name"][:115] + "（副本）")
            data.update(payload)
            # Copy a validated immutable dataset reference even if its source was subsequently moved.
            copied = self.create(data)
            case = self.cases[copied["id"]]
            if original.get("dataset_id") != "resource-example":
                case.update(dataset_id=original.get("dataset_id"), dataset_metadata=deepcopy(original.get("dataset_metadata", {})))
            self._reconcile_case(case["id"])
            self._save_case(case)
            self._save_index()
            return deepcopy(case)

    def archive(self, ident):
        with self.lock:
            case = self._case(ident)
            if case.get("active_run_id"):
                raise CaseError("案例仍有排队或运行任务，完成后才能归档", 409)
            if case["status"] != "archived":
                case.update(status="archived", archived_at=now(), updated_at=now())
                self._save_case(case)
                self._save_index()
            return deepcopy(case)

    def delete(self, ident):
        with self.lock:
            case = self._case(ident)
            runs = [(key, run) for key, run in self.runs.items() if run.get("case_id") == ident]
            if case.get("active_run_id") or any(run["status"] in ACTIVE for _, run in runs):
                raise CaseError("案例仍有排队或运行任务，完成后才能删除", 409)
            targets = [(self.stores[run["system"]], run["id"], key) for key, run in runs]
            targets.append((self.root, ident, None))
            # Validate every exact child before removing any case or run data.
            for parent, folder_id, _ in targets:
                valid_id(folder_id)
                if (parent / folder_id).resolve() != parent.resolve() / folder_id:
                    raise CaseError("案例文件目录异常，已停止删除", 409)
            try:
                for parent, folder_id, key in targets:
                    folder = parent / folder_id
                    if folder.exists():
                        shutil.rmtree(folder)
                    if key is not None:
                        self.runs.pop(key, None)
            except OSError as exc:
                self._reconcile_case(ident)
                self._save_case(case)
                self._save_index()
                raise CaseError("部分文件无法删除，请关闭占用的文件后重试", 409) from exc
            del self.cases[ident]
            self._save_index()
            return {"id": ident, "deleted": True, "deleted_runs": len(runs)}

    def _page(self, items, limit=50, offset=0):
        try:
            limit, offset = int(limit), int(offset)
        except (TypeError, ValueError):
            raise CaseError("分页参数无效")
        if not 1 <= limit <= 200 or not 0 <= offset <= 1000000:
            raise CaseError("limit 须为1–200，offset 须为非负整数")
        return {"items": deepcopy(items[offset:offset + limit]), "total": len(items)}

    def _ordered_case_ids(self):
        recent = sorted(self.cases, key=lambda ident: (self.cases[ident]["updated_at"], ident), reverse=True)
        saved = [ident for ident in self.case_order if ident in self.cases]
        known = set(saved)
        return [ident for ident in recent if ident not in known] + saved

    def move(self, payload):
        if not isinstance(payload, dict) or set(payload) != {"case_id", "target_id", "placement"}:
            raise CaseError("调整顺序须指定案例、目标案例和前后位置")
        ident, target, placement = payload["case_id"], payload["target_id"], payload["placement"]
        with self.lock:
            self._case(ident)
            self._case(target)
            if ident == target or placement not in ("before", "after"):
                raise CaseError("请选择不同的目标案例和有效位置")
            order = self._ordered_case_ids()
            order.remove(ident)
            order.insert(order.index(target) + (placement == "after"), ident)
            atomic_json(self.root / "order.json", {"case_ids": order})
            self.case_order = order
            return {"case_ids": order}

    def list_cases(self, q="", system="", status="", limit=50, offset=0):
        with self.lock:
            if system and system not in VERSIONS or status and status not in STATUS:
                raise CaseError("案例筛选条件无效")
            q = _text(q, "搜索", 200).casefold()
            items = [self.cases[ident] for ident in self._ordered_case_ids()]
            items = [value for value in items if (not system or value["system"] == system)
                and (not status or value["status"] == status)
                and (not q or q in " ".join([value["name"], value.get("region", ""), value.get("description", ""), *value.get("tags", [])]).casefold())]
            result = self._page(items, limit, offset)
            page_ids = {item["id"] for item in result["items"]}
            result["neighbors"] = {item["id"]: {
                "previous_id": items[i - 1]["id"] if i else None,
                "next_id": items[i + 1]["id"] if i + 1 < len(items) else None,
            } for i, item in enumerate(items) if item["id"] in page_ids}
            if self.warnings:
                result["warnings"] = list(self.warnings)
            return result

    def _public_run(self, value):
        return deepcopy({key: item for key, item in value.items() if not key.startswith("_")})

    def list_runs(self, ident):
        with self.lock:
            self._case(ident)
            items = [self._public_run(run) for run in self.runs.values() if run.get("case_id") == ident]
            return {"items": sorted(items, key=lambda r: (r["created_at"], r["id"]), reverse=True)}

    def history(self, system="", limit=50, offset=0, **_):
        with self.lock:
            if system and system not in VERSIONS:
                raise CaseError("工程系统筛选条件无效")
            items = [self._public_run(run) for run in self.runs.values()
                     if run.get("case_id") not in self.cases and (not system or run["system"] == system)]
            return self._page(sorted(items, key=lambda r: (r["created_at"], r["id"]), reverse=True), limit, offset)

    def get_run(self, ident, run_id):
        with self.lock:
            case = self._case(ident)
            valid_id(run_id)
            value = self.runs.get(case["system"] + ":" + run_id)
            if not value or value.get("case_id") != ident:
                raise CaseError("该案例中不存在此运行", 404)
            result = self._public_run(value)
            folder = self.stores[case["system"]] / run_id
            try:
                result["request"] = _read(folder / "request.json")
            except (ValueError, OSError):
                result["request"] = {}
            try:
                metadata = _read(folder / "dataset-metadata.json")
            except (ValueError, OSError):
                metadata = {}
                try:
                    if self.snapshot_resolver and (folder / "input").is_dir():
                        metadata = self.snapshot_resolver(case["system"], folder / "input")
                except (ValueError, OSError, KeyError):
                    pass
                if not metadata and (folder / "result.json").is_file():
                    try:
                        metadata = _read(folder / "result.json").get("metadata", {})
                    except (ValueError, OSError):
                        pass
            result["dataset_metadata"] = metadata
            return result

    def find_submission(self, system, case_id, token, payload):
        if token is None:
            return None
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", token):
            raise CaseError("Idempotency-Key 须为最多128位字母数字或 . _ : -")
        fingerprint = request_hash(payload)
        with self.lock:
            for run in self.runs.values():
                if run["system"] == system and run.get("case_id") == case_id and run.get("_idempotency_key") == token:
                    if run.get("_request_hash") != fingerprint:
                        raise CaseError("同一提交令牌不能用于不同参数，请创建新的计算请求", 409)
                    return self._public_run(run)
        return None

    def _reconcile_case(self, ident):
        case = self.cases[ident]
        runs = sorted((run for run in self.runs.values() if run.get("case_id") == ident
                       and run["system"] == case["system"]), key=lambda r: (r["created_at"], r["id"]), reverse=True)
        active = next((run for run in runs if run["status"] in ACTIVE), None)
        successful = next((run for run in runs if run["status"] == "completed" and run["availability"] == "current"), None)
        case.update(run_count=len(runs), active_run_id=active["id"] if active else None,
                    latest_run_id=successful["id"] if successful else None)
        if case.get("status") != "archived":
            case["status"] = "running" if active else ("completed" if runs[0]["status"] == "completed" else "failed") if runs else "ready" if case.get("dataset_id") else "draft"
        case["latest_run_at"] = successful["created_at"] if successful else None
        case["latest_run_status"] = runs[0]["status"] if runs else None

    def refresh_run(self, system, ident):
        valid_id(ident)
        if system not in self.stores:
            raise CaseError("工程系统无效")
        with self.lock:
            key = system + ":" + ident
            previous = self.runs.get(key)
            value = self._scan_run(system, ident, previous)
            if value == previous:
                return self._public_run(value)
            self.runs[key] = value
            case_id = value.get("case_id")
            if case_id in self.cases and self.cases[case_id]["system"] == system:
                case = self.cases[case_id]
                case["updated_at"] = now()
                self._reconcile_case(case_id)
                self._save_case(case)
            self._save_index()
            return self._public_run(value)

    def _eligibility(self, system, result):
        config = result.get("config") if isinstance(result.get("config"), dict) else {}
        if system == "medical" and "resource_reorganization" in (result.get("hospital_function_method"), config.get("hospital_function_method")):
            return "legacy_readonly"
        if (result.get("model_version") != VERSIONS[system] or result.get("schema_version") != 2
                or result.get("mode") != "uncertain" or result.get("system") != system
                or result.get("scope") != {"medical": "recovery_only", "road": "road_network_recovery",
                                           "buildings": "building_stock_recovery"}[system]):
            return "legacy_readonly"
        try:
            if system == "road":
                from .road_service import validate_result
                validate_result(result)
            elif system == "buildings":
                # Building samples are ground-motion features; they are not medical recovery scenarios.
                def finite(value, maximum=None):
                    return type(value) in {int, float} and math.isfinite(value) and value >= 0 and (maximum is None or value <= maximum)
                if type(result.get("sample_count")) is not int or not 1 <= result["sample_count"] <= 1500:
                    return "corrupt"
                values = result["summary"]
                ratios = {"functional_loss_ratio", "repair_cost_ratio", "casualty_ratio", "system_loss"}
                totals = {"recovery_days", "total_floor_area_m2", "total_repair_cost_yuan", "day_casualties", "night_casualties"}
                if (not isinstance(values, dict) or not all(finite(values.get(key), 1) for key in ratios)
                        or not all(finite(values.get(key)) for key in totals)):
                    return "corrupt"
                buildings = result["buildings"]
                count = result["metadata"]["building_count"]
                if (not isinstance(buildings, list) or not buildings or type(count) is not int
                        or count != len(buildings) or not all(isinstance(row, dict) for row in buildings)):
                    return "corrupt"
                days, functionality = result["recovery"]["days"], result["recovery"]["functionality"]
                if (not isinstance(days, list) or not isinstance(functionality, list) or not days
                        or len(days) != len(functionality) or not all(finite(day) for day in days)
                        or not all(finite(value, 1) for value in functionality)
                        or any(a > b for a, b in zip(days, days[1:]))):
                    return "corrupt"
            else:
                scenarios = result["scenarios"]
                if not isinstance(scenarios, list) or not scenarios:
                    return "corrupt"
                for scenario in scenarios:
                    samples = scenario["strategies"]["importance"]["samples"]
                    if not samples or len(samples) != result["sample_count"]:
                        return "corrupt"
                    for sample in samples:
                        if not 0 <= float(sample["loss"]) <= 1 or (sample["recovery_days"] is not None and (not math.isfinite(float(sample["recovery_days"])) or float(sample["recovery_days"]) < 0)):
                            return "corrupt"
        except (ValueError, TypeError, KeyError, OverflowError):
            return "corrupt"
        return "current"

    def _result_summary(self, system, result):
        count = result.get("sample_count")
        summary = {"sample_count": count if type(count) is int and 0 <= count <= 10000000 else None}
        if system == "buildings":
            values = result.get("summary", {})
            if isinstance(values, dict):
                for target, key in (("loss_mean", "system_loss"), ("recovery_days_mean", "recovery_days")):
                    val = values.get(key)
                    if type(val) in {int, float} and math.isfinite(val):
                        summary[target] = val
            metadata = result.get("metadata", {})
            if isinstance(metadata, dict) and type(metadata.get("building_count")) is int:
                summary["building_count"] = metadata["building_count"]
            return summary
        if system == "medical":
            config = result.get("config") if isinstance(result.get("config"), dict) else {}
            method = config.get("hospital_function_method", result.get("hospital_function_method", "simplified"))
            if "resource_reorganization" in (result.get("hospital_function_method"), config.get("hospital_function_method")):
                method = "resource_reorganization"
            summary["hospital_function_method"] = method if method in {"simplified", "resource_reorganization"} else "unknown"
        try:
            values = result.get("summary", {}) if system == "road" else result["scenarios"][0]["strategies"]["importance"]
            if not isinstance(values, dict):
                return summary
            for target, key in (("loss_mean", "traffic_loss" if system == "road" else "loss"),
                    ("recovery_days_mean", "recovery_days" if system == "road" else "t100_days"),
                    ("resilience_area_mean", "resilience_area")):
                val = values.get(key, {})
                if isinstance(val, dict) and isinstance(val.get("mean"), (int, float)) and math.isfinite(val["mean"]):
                    summary[target] = val["mean"]
            if system == "road" and "loss_mean" in summary:
                summary["traffic_loss_mean"] = summary["loss_mean"]
        except (TypeError, KeyError, IndexError, OverflowError, AttributeError):
            pass
        return summary

    def _scan_run(self, system, ident, previous=None):
        folder = self.stores[system] / ident
        if not folder.is_dir():
            raise CaseError("运行不存在", 404)
        previous = previous if isinstance(previous, dict) else {}
        request, status = {}, {}
        metadata_errors = []
        for name, target in (("request.json", request), ("status.json", status)):
            try:
                target.update(_read(folder / name))
            except (ValueError, OSError):
                if (folder / name).exists():
                    metadata_errors.append(name)
        fallback_time = _file_time(folder / "request.json" if (folder / "request.json").exists() else folder)
        previous_time = _timestamp(previous.get("created_at"), fallback_time, [], "created_at")
        created = _timestamp(request.get("created_at", status.get("created_at")), previous_time, metadata_errors, "created_at")
        case_id = request.get("case_id", status.get("case_id"))
        if case_id is not None and (not isinstance(case_id, str) or not ID.fullmatch(case_id)):
            metadata_errors.append("case_id")
            case_id = None
        if case_id in self.cases and self.cases[case_id]["system"] != system:
            metadata_errors.append("case_id/system")
            case_id = None
        run_status = status.get("status", "completed" if (folder / "result.json").is_file() else "failed")
        if not isinstance(run_status, str) or run_status not in ACTIVE | {"completed", "failed"}:
            metadata_errors.append("status")
            run_status = "failed"
        value = dict(id=ident, case_id=case_id, system=system,
            dataset_id=request.get("dataset", "example"), scenario_id=None,
            case_name=request.get("case_name") if isinstance(request.get("case_name"), str) else None,
            created_at=created, started_at=_timestamp(status.get("started_at"), None, metadata_errors, "started_at"),
            finished_at=_timestamp(status.get("finished_at"), None, metadata_errors, "finished_at"),
            status=run_status,
            error=status.get("message") if status.get("status") == "failed" else None,
            request_summary={key: item for key, item in request.items() if key in REQUEST_FIELDS and
                             (item is None or type(item) in {bool, int, float} or isinstance(item, str) and len(item) <= 100)},
            model_version=None, availability="needs_rerun", summary={}, assessments=[], artifacts=[],
            _idempotency_key=request.get("idempotency_key"), _request_hash=request.get("_request_hash"))
        stamp = _stamp(folder / "result.json")
        value["_result_fingerprint"] = stamp
        value["_eligibility_revision"] = 8
        if stamp and stamp == previous.get("_result_fingerprint") and "_result_availability" in previous and previous.get("_eligibility_revision") == 8:
            for key in ("model_version", "availability", "summary", "schema_version", "mode", "scope"):
                if key in previous:
                    value[key] = previous[key]
            value["availability"] = previous["_result_availability"]
        elif stamp:
            try:
                result = _read(folder / "result.json")
                value.update({key: result.get(key) for key in ("model_version", "schema_version", "mode", "scope")})
                value.update(availability=self._eligibility(system, result), summary=self._result_summary(system, result))
            except (ValueError, OSError, TypeError, OverflowError, AttributeError):
                value.update(availability="corrupt", error="结果文件损坏或不可读")
        value["_result_availability"] = value["availability"]
        if metadata_errors:
            value.update(availability="corrupt", error="运行元数据格式无效：" + "、".join(metadata_errors))
            warning = f"运行 {system}/{ident} 元数据损坏，已隔离且保留原文件"
            if warning not in self.warnings:
                self.warnings.append(warning)
        if value["status"] == "completed" and not value["finished_at"]:
            value["finished_at"] = _file_time(folder / "result.json") if stamp else None
        prefix = {"medical": "/api/jobs", "road": "/api/road/jobs", "buildings": "/api/buildings/jobs"}[system]
        assessment_cache = {}
        for file in folder.glob("assessment-*.json"):
            if ASSESSMENT.fullmatch(file.name):
                try:
                    assessment_cache[file.stem] = _read(file)
                except (ValueError, OSError):
                    assessment_cache[file.stem] = None
        for file in sorted(folder.iterdir()):
            match = ASSESSMENT.fullmatch(file.name)
            output_names = {"result.json", "buildings.csv", "recovery.csv", "building-result.xlsx"} if system == "buildings" else {"result.json", "samples.csv"}
            is_artifact = file.name in output_names or re.fullmatch(r"assessment-[a-f0-9]{32}\.(json|html)", file.name)
            downloadable, reason = True, None
            assessment = assessment_cache.get(file.stem)
            if system in {"road", "buildings"}:
                label = "道路" if system == "road" else "建筑群"
                if value["availability"] != "current":
                    downloadable, reason = False, f"旧版或不可用{label}结果须重新运行后下载"
                elif file.name.startswith("assessment-") and (not assessment or
                        assessment.get("model_version") != VERSIONS[system] or
                        assessment.get("system") != system or assessment.get("mode") != "uncertain"):
                    downloadable, reason = False, f"旧版或缺少配套数据的{label}评估须重新评估后下载"
            if file.is_file() and is_artifact:
                value["artifacts"].append({"name": file.name, "url": f"{prefix}/{ident}/download/{file.name}" if downloadable else None,
                    "availability": "available" if downloadable else "needs_rerun", "reason": reason})
            if match and assessment is not None:
                stem = file.stem
                assessment_errors = []
                assessed_at = _timestamp(assessment.get("created_at"), _file_time(file), assessment_errors, "created_at")
                value["assessments"].append({"id": match[1], "created_at": assessed_at,
                    "criteria": assessment.get("criteria", {}), "model_version": assessment.get("model_version"),
                    "report_url": f"{prefix}/{ident}/download/{stem}.html" if downloadable and file.with_suffix(".html").is_file() else None,
                    "json_url": f"{prefix}/{ident}/download/{stem}.json" if downloadable else None,
                    "availability": "corrupt" if assessment_errors else "available" if downloadable else "needs_rerun",
                    "reason": "评估记录时间无效，已使用文件时间" if assessment_errors else reason})
        value["assessments"].sort(key=lambda a: (a["created_at"], a["id"]), reverse=True)
        return value

    def assert_assessable(self, system, ident):
        with self.lock:
            valid_id(ident)
            key = system + ":" + ident
            existing = self.runs.get(key, {})
            if existing.get("case_id"):
                self.require_writable(existing["case_id"], system)
            # Refresh here also detects an externally replaced/corrupt result.
            value = self.refresh_run(system, ident)
            if value.get("case_id"):
                self.require_writable(value["case_id"], system)
            if value["availability"] != "current" or value["status"] != "completed":
                raise CaseError("该结果为旧版、未完成或不可用，请重新运行当前不确定性分析", 409)
            return value

    def reconcile_interrupted(self):
        with self.lock:
            for run in list(self.runs.values()):
                if run["status"] not in ACTIVE:
                    continue
                file = self.stores[run["system"]] / run["id"] / "status.json"
                try:
                    status = _read(file)
                except (ValueError, OSError):
                    status = {"id": run["id"], "case_id": run.get("case_id")}
                status.update(status="failed", message="服务重启导致任务中断，请重新运行", finished_at=now())
                atomic_json(file, status)
                self.refresh_run(run["system"], run["id"])
