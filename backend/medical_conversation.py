"""Persistent, case-bound conversation tasks over an explicit medical tool allowlist."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time
import uuid

from .case_service import CaseError, atomic_json, now, valid_id
from .medical_model_client import MedicalModelClient
from .medical_common import validate_criteria


ACTIVE = {"queued", "running"}
LIMITS = {"teams": (1, 50), "samples": (1, 2000), "seed": (0, 2147483647),
          "control_days": (2, 1000), "workers": (0, 32)}
CONFIG_KEYS = set(LIMITS) | {"mode", "strategy", "idr_unit", "method_confirmed", "accept_legacy_mapping"}
CRITERIA_KEYS = {"count", "lossTarget", "recoveryTarget", "targetGrade", "rl", "rt", "matrix"}
VERSION_KEYS = ("dataset_id", "model_version", "input_hashes")
PLAN_KEYS = {"action", "teams", "config", "criteria", "generate_report", "question", "reply", "unknown_parameters"}
POLL_SECONDS = .25
RUN_TIMEOUT_SECONDS = 4 * 60 * 60


def _json_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _config(value):
    if not isinstance(value, dict) or set(value) - CONFIG_KEYS:
        raise CaseError("计算参数包含不支持的字段，请使用当前医疗模型参数")
    for key, bounds in LIMITS.items():
        if key in value and (type(value[key]) is not int or not bounds[0] <= value[key] <= bounds[1]):
            raise CaseError(f"{key} 须为 {bounds[0]} 至 {bounds[1]} 的整数")
    for key, expected in {"mode": "uncertain", "strategy": "importance", "idr_unit": "ratio"}.items():
        if key in value and value[key] != expected:
            raise CaseError("请求的计算方法不在当前模型支持范围内")
    for key in ("method_confirmed", "accept_legacy_mapping"):
        if key in value and type(value[key]) is not bool:
            raise CaseError(f"{key} 必须为布尔值")
    return deepcopy(value)


def _criteria(value):
    if not isinstance(value, dict) or set(value) - CRITERIA_KEYS:
        raise CaseError("评价规则包含不支持的字段")
    def numeric(item, depth=0):
        if isinstance(item, list):
            return depth < 2 and len(item) <= 6 and all(numeric(x, depth + 1) for x in item)
        return type(item) in {int, float} and math.isfinite(item)
    if not all(numeric(item) for item in value.values()):
        raise CaseError("评价规则必须为有限数值和数值数组")
    try:
        if len(json.dumps(value, allow_nan=False)) > 12000:
            raise ValueError()
    except (TypeError, ValueError):
        raise CaseError("评价规则必须为有限数值结构") from None
    return deepcopy(value)


def _engineering_question(message):
    if re.search(r"EDP|楼层响应|楼层工程需求|换.*地震|另.*地震|地震.*换|PGA|烈度|震级|阻尼|预算|加固|临时医疗|优化|遗传|贪心", message, re.I):
        return "此请求涉及地震输入、工程参数或当前对话尚未支持的模型变更。请先在相应模块准备并核实数据；楼层 EDP 不能由猜测或地区 PGA 替代。请明确仍需执行的现有案例计算。"
    return None


def _local_plan(message, context, history):
    """An intentionally small grammar, advertised as local rather than model reasoning."""
    question = _engineering_question(message)
    if question:
        return {"action": "clarify", "question": question}
    text = message.strip()
    if re.fullmatch(r"(?:请|帮我)?(?:检查|解释|查看|说明)(?:一下)?(?:当前|已有)?(?:配置|参数|数据|结果|案例|方法|模型)(?:情况)?[。？！!?]?", text):
        return {"action": "inspect"}
    teams = []
    comparison = re.search(r"(?:比较|对比)\s*((?:\d+\s*(?:[、,，/]|和|与|及)?\s*)+)(?:支|组)?(?:修复)?队伍", text)
    if comparison:
        teams = [int(x) for x in re.findall(r"\d+", comparison.group(1))]
        text = text.replace(comparison.group(0), "")
    else:
        team = re.search(r"(?:(?:修复)?队伍(?:数量|数)?(?:改为|改成|设为|为|是)?\s*(\d+)\s*(?:支|组)?|(?:再)?(?:改为|改成|设为|用)?\s*(\d+)\s*(?:支|组)(?:(?:修复)?队伍)?)", text)
        if team:
            teams = [int(team.group(1) or team.group(2))]
            text = text.replace(team.group(0), "")
    config = {}
    for key, label in (("samples", "样本(?:数|数量)?"), ("seed", "(?:随机)?种子"),
                       ("control_days", "(?:曲线)?控制期"), ("workers", "(?:并行)?进程数")):
        match = re.search(label + r"(?:改为|改成|设为|为|是|=|：|:)?\s*(\d+)\s*(?:个|天)?", text)
        if match:
            config[key] = int(match.group(1))
            text = text.replace(match.group(0), "")
    report = bool(re.search(r"报告", text))
    assess = bool(re.search(r"评价|评估", text))
    run = bool(teams or config or re.search(r"运行|计算|重算", text))
    residual = re.sub(r"按当前模型运行|确认当前(?:模型|计算口径)|按当前(?:规则|参数|配置)|本次结果|其他条件不变|其余不变|其他不变|生成|学术|报告|评价|评估|并|请|帮我|一下|继续|重新|运行|计算|重算|当前|再|进行|[\s，,。；;！!?？]", "", text)
    if residual or not (run or report or assess):
        return {"action": "clarify", "question": "当前为本地受限指令模式。请明确使用现有配置运行、比较3/5/8支队伍，或为当前运行生成评价报告；未识别的参数需要补充说明。"}
    return {"action": "compare" if len(teams) > 1 else "run" if run else "report" if report else "assess",
            "teams": teams, "config": config, "generate_report": report}


def _plan(value, message):
    if not isinstance(value, dict) or set(value) - PLAN_KEYS:
        raise CaseError("模型规划包含未支持的操作或字段，请重新描述任务")
    if value.get("action") not in {"inspect", "run", "compare", "assess", "report", "clarify"}:
        raise CaseError("无法确定安全的工具操作，请明确任务")
    result = deepcopy(value)
    teams = result.get("teams", [])
    if not isinstance(teams, list) or len(teams) > 5:
        raise CaseError("一次最多比较5组修复队伍配置")
    for team in teams:
        _config({"teams": team})
    if len(set(teams)) != len(teams):
        raise CaseError("队伍比较包含重复配置，请明确需要比较的队伍数")
    result["config"] = _config(result.get("config", {}))
    if "method_confirmed" in result["config"]:
        raise CaseError("模型不能代替用户确认计算口径")
    result["criteria"] = _criteria(result.get("criteria", {}))
    if "generate_report" in result and type(result["generate_report"]) is not bool:
        raise CaseError("报告选项须为布尔值")
    for field in ("question", "reply"):
        if field in result and (not isinstance(result[field], str) or len(result[field]) > 4000):
            raise CaseError("模型说明格式无效")
    if result.get("unknown_parameters"):
        result.update(action="clarify", question="请求中有尚未支持或未识别的参数，请先明确这些参数后再执行。")
    if result["action"] in {"run", "compare", "assess", "report"}:
        question = _engineering_question(message)
        if question:
            result.update(action="clarify", question=question)
        # A model may understand free phrasing but may not silently discard numeric requirements.
        requested = {float(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?|(?<=[\u4e00-\u9fff])\d+(?:\.\d+)?", message)}
        represented = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", json.dumps(
            [teams, result["config"], result["criteria"]]))}
        if requested - represented:
            result.update(action="clarify", question="有数值参数未被完整识别，请明确各数值对应队伍数、样本数、种子、控制期或评价规则。")
    result["teams"] = teams
    return result


class MedicalConversationService:
    def __init__(self, root, cases, actions, planner=None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.cases = cases
        self.actions = actions
        self.planner = planner if planner is not None else MedicalModelClient()
        self.lock = threading.RLock()
        self._recover()

    def capabilities(self):
        configured = bool(getattr(self.planner, "api_key", False))
        return {"enabled": True, "model_configured": configured,
                "model": getattr(self.planner, "model", None),
                "mode": "llm" if configured else "local_limited", "version": "medical-agent-v1"}

    def _recover(self):
        # A process restart must not silently resubmit a possibly completed model run.
        for path in self.root.glob("*/session.json"):
            try:
                session = json.loads(path.read_text(encoding="utf-8"))
                ident = session.get("active_task_id")
                if ident:
                    task = self.get_task(ident)
                    if task["status"] in ACTIVE:
                        task.update(status="interrupted", message="服务已重启；既有运行记录已保留，请查看关联运行后继续。", updated_at=now())
                        atomic_json(self._task_path(task), task)
                        session["messages"].append({"role": "assistant", "content": task["message"], "task_id": ident})
                    session["active_task_id"] = None
                    atomic_json(path, session)
            except (OSError, ValueError, KeyError):
                continue

    def _session_path(self, ident):
        return self.root / valid_id(ident) / "session.json"

    def _task_path(self, task):
        return self.root / valid_id(task["session_id"]) / "tasks" / (valid_id(task["id"]) + ".json")

    def create_session(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"case_id", "run_id"}:
            raise CaseError("会话参数无效")
        case_id = valid_id(payload.get("case_id"))
        case = self.cases.get(case_id)
        if case.get("system") != "medical":
            raise CaseError("本会话仅支持医疗案例")
        context = (self.actions["context"](case_id, payload["run_id"]) if "run_id" in payload
                   else self.actions["context"](case_id))
        session = {"id": uuid.uuid4().hex, "case_id": case_id, "context": context,
                   "created_at": now(), "updated_at": now(), "messages": [], "tasks": [],
                   "requests": {}, "active_task_id": None}
        atomic_json(self._session_path(session["id"]), session)
        return deepcopy(session)

    def get_session(self, ident):
        with self.lock:
            path = self._session_path(ident)
            if not path.is_file():
                raise CaseError("会话不存在", 404)
            return json.loads(path.read_text(encoding="utf-8"))

    def get_task(self, ident):
        valid_id(ident)
        with self.lock:
            found = list(self.root.glob(f"*/tasks/{ident}.json"))
            if not found:
                raise CaseError("任务不存在", 404)
            return json.loads(found[0].read_text(encoding="utf-8"))

    def send_message(self, session_id, payload):
        if not isinstance(payload, dict) or set(payload) - {"message", "request_id", "context"}:
            raise CaseError("消息参数无效；案例绑定不可在消息中更改")
        message = payload.get("message")
        request_id = payload.get("request_id")
        if not isinstance(message, str) or not message.strip() or len(message) > 4000:
            raise CaseError("消息须为1至4000字文本")
        if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
            raise CaseError("请提供有效 request_id")
        supplied = payload.get("context", {})
        if not isinstance(supplied, dict) or set(supplied) - {"run_id", "config", "criteria", "context_version", *VERSION_KEYS}:
            raise CaseError("消息上下文参数无效")
        with self.lock:
            session = self.get_session(session_id)
            digest = _json_hash(payload)
            previous = session["requests"].get(request_id)
            if previous:
                if previous["hash"] != digest:
                    raise CaseError("相同 request_id 已用于不同消息", 409)
                return self.get_task(previous["task_id"])
            if session.get("active_task_id"):
                raise CaseError("当前会话任务仍在运行，请等待完成后继续", 409)
            selected = supplied["run_id"] if "run_id" in supplied else session["context"].get("run_id")
            current = self.actions["context"](session["case_id"], selected)
            for key in VERSION_KEYS:
                if current.get(key) != session["context"].get(key):
                    raise CaseError("案例数据或模型版本已变更，请为当前版本建立新会话；历史已保留", 409)
            for key in (*VERSION_KEYS, "context_version"):
                if key in supplied and supplied[key] != current.get(key):
                    raise CaseError("消息引用的上下文版本已过期，请刷新后重试", 409)
            execution = deepcopy(current)
            execution["config"] = {**session["context"].get("config", {}), **current.get("config", {})}
            same_settings = current.get("context_version") == session["context"].get("context_version")
            if same_settings and session["context"].get("conversation_config"):
                execution["config"].update(session["context"]["conversation_config"])
            execution["config"].update(_config(supplied.get("config", {})))
            execution["criteria"] = deepcopy(current.get("criteria", {}))
            if same_settings:
                execution["criteria"].update(session["context"].get("conversation_criteria", {}))
            execution["criteria"].update(_criteria(supplied.get("criteria", {})))
            ident = uuid.uuid4().hex
            task = {"id": ident, "task_id": ident, "session_id": session_id, "case_id": session["case_id"],
                    "status": "queued", "mode": "pending", "message": "正在理解任务并核对当前案例。",
                    "steps": [], "run_ids": [], "assessment_ids": [], "report": None,
                    "summary": {}, "question": None, "created_at": now(), "updated_at": now(),
                    "context": execution, "expected_context": current}
            if session.get("pending_plan") and re.fullmatch(r"(?:请)?(?:按当前模型运行|确认当前(?:模型|计算口径))[。！!]?", message.strip()):
                task["resume_plan"] = deepcopy(session["pending_plan"])
            atomic_json(self._task_path(task), task)
            session["messages"].append({"role": "user", "content": message.strip(), "task_id": ident})
            session["tasks"].append(ident)
            session["requests"][request_id] = {"hash": digest, "task_id": ident}
            session.update(active_task_id=ident, updated_at=now())
            atomic_json(self._session_path(session_id), session)
            threading.Thread(target=self._execute, args=(task, message.strip(), session["messages"][:-1]),
                             daemon=True, name="medical-agent-" + ident[:8]).start()
            return deepcopy(task)

    def _save(self, task):
        task["updated_at"] = now()
        with self.lock:
            atomic_json(self._task_path(task), task)

    def _step(self, task, tool, status, **details):
        task["steps"].append({"tool": tool, "status": status, "at": now(), **details})
        self._save(task)

    def _check_current(self, task):
        current = self.actions["context"](task["case_id"], task["expected_context"].get("run_id"))
        if current.get("read_only") or self.cases.get(task["case_id"]).get("status") == "archived":
            raise CaseError("该案例已归档；请先取消归档或复制案例后执行任务")
        for key in (*VERSION_KEYS, "context_version"):
            if current.get(key) != task["expected_context"].get(key):
                raise CaseError("执行期间案例数据、参数或版本已变更，请刷新并建立新任务")

    def _wait_run(self, task, run_id):
        deadline = time.monotonic() + RUN_TIMEOUT_SECONDS
        last = None
        while time.monotonic() < deadline:
            status = self.actions["status"](run_id)
            state = status.get("status")
            if state == "completed":
                self._step(task, "run", "completed", run_id=run_id)
                return
            if state in {"failed", "cancelled", "interrupted"}:
                raise RuntimeError("calculation failed")
            if state not in {"queued", "running", "pending"}:
                raise RuntimeError("invalid calculation status")
            if state != last:
                task["message"] = "工程计算正在运行，完成后将继续评价及报告步骤。"
                self._save(task)
                last = state
            time.sleep(POLL_SECONDS)
        raise TimeoutError("calculation timeout")

    def _execute(self, task, message, history):
        try:
            task["status"] = "running"
            self._save(task)
            try:
                planner = self.planner.plan if hasattr(self.planner, "plan") else self.planner
                raw = planner(message, deepcopy(task["context"]), deepcopy(history))
                task["mode"] = "llm"
            except Exception:
                task["mode"] = "local_limited"
                raw = _local_plan(message, task["context"], history)
                self._step(task, "planner", "limited", message="模型服务不可用，已启用本地受限指令。")
            plan = task.get("resume_plan") or _plan(raw, message)
            task["plan"] = plan
            self._step(task, "planner", "completed", action=plan["action"])
            if plan["action"] == "clarify":
                raise CaseError(plan.get("question") or "请补充需要执行的任务和参数")
            if plan["action"] == "inspect":
                task["summary"] = {key: deepcopy(task["context"].get(key)) for key in
                                   ("model_version", "config", "criteria", "result_summary", "run_id", "assessment_id")}
                config = task["context"].get("config", {})
                items = [f"修复队伍 {config['teams']} 支" if "teams" in config else "队伍数未设置",
                         f"样本 {config['samples']} 个" if "samples" in config else "样本数未设置",
                         f"随机种子 {config['seed']}" if "seed" in config else "随机种子未设置"]
                if "control_days" in config:
                    items.append(f"曲线控制期 {config['control_days']} 天")
                confirmation = "已确认" if config.get("method_confirmed") is True else "尚未确认，运行前需确认"
                task.update(status="completed", message="当前配置：" + "，".join(items) +
                            "。计算口径" + confirmation + "。模型使用同情景楼层 EDP 抽样，按重要度安排结构修复；仅计结构维修工期。")
                return
            self._check_current(task)
            config = {**task["context"].get("config", {}), **plan["config"]}
            criteria = {**task["context"].get("criteria", {}), **plan["criteria"]}
            try:
                validate_criteria(criteria)
            except ValueError as error:
                raise CaseError(str(error)) from None
            if re.search(r"按当前模型运行|确认当前(?:模型|计算口径)", message):
                config["method_confirmed"] = True
                task["assumptions"] = ["用户确认沿用当前模型：同情景 EDP、原简化功能、重要度修复和仅结构维修工期。"]
            if plan["action"] in {"run", "compare"}:
                if config.get("method_confirmed") is not True:
                    task["confirmation_required"] = True
                    raise CaseError("请先确认恢复期计算口径，可在界面勾选确认，或明确回复‘按当前模型运行’。")
                teams = plan["teams"] or [config.get("teams", 3)]
                if plan["action"] == "compare" and len(teams) < 2:
                    raise CaseError("请提供至少两组队伍数用于比较")
                for index, team in enumerate(teams):
                    self._check_current(task)
                    run_config = {**config, "teams": team}
                    _config({key: item for key, item in run_config.items() if key in CONFIG_KEYS})
                    result = self.actions["run"](task["case_id"], run_config,
                        f"medical-agent-{task['id']}-{index}", deepcopy(task["expected_context"]))
                    run_id = result.get("id") if isinstance(result, dict) else result
                    valid_id(run_id)
                    task["run_ids"].append(run_id)
                    task["context"]["config"] = run_config
                    self._step(task, "run", "running", run_id=run_id, teams=team)
                    self._wait_run(task, run_id)
                task["context"]["conversation_config"] = deepcopy(task["context"]["config"])
            else:
                run_id = task["context"].get("run_id")
                if not run_id:
                    raise CaseError("请先选择一个已完成运行，或要求按当前模型运行后再评价")
                if self.actions["status"](run_id).get("status") != "completed":
                    raise CaseError("选定运行尚未完成，请等待完成后再评价或生成报告")
                task["run_ids"] = [run_id]
            evaluations = []
            for run_id in task["run_ids"]:
                self._check_current(task)
                evaluation = self.actions["assess"](task["case_id"], run_id, deepcopy(criteria))
                if not isinstance(evaluation, dict) or not evaluation.get("id"):
                    raise RuntimeError("invalid assessment result")
                if evaluation.get("run_id", run_id) != run_id:
                    raise RuntimeError("assessment run mismatch")
                task["assessment_ids"].append(evaluation["id"])
                evaluations.append(evaluation)
                self._step(task, "assess", "completed", run_id=run_id, assessment_id=evaluation["id"])
            if plan["action"] == "report" or plan.get("generate_report"):
                self._check_current(task)
                report = self.actions["report"](task["case_id"], task["run_ids"], task["assessment_ids"])
                if not isinstance(report, dict) or report.get("status") not in {"completed", "complete"}:
                    raise RuntimeError("report incomplete")
                task["report"] = report
                self._step(task, "report", "completed", report_id=report.get("id"))
            task["summary"] = {"evaluations": evaluations, "comparison_count": len(task["run_ids"])}
            task["context"].update(run_id=task["run_ids"][-1], assessment_id=task["assessment_ids"][-1], criteria=criteria)
            task["context"]["conversation_criteria"] = deepcopy(criteria)
            task.update(status="completed", message=f"已完成 {len(task['run_ids'])} 组运行的韧性评价。" +
                        ("学术报告已生成，数据与评价版本已固定。" if task["report"] else "计算和评价记录已保存。"))
        except CaseError as error:
            task.update(status="needs_input", question=str(error), message=str(error))
        except TimeoutError:
            task.update(status="interrupted", message="等待计算超过时限；已提交运行仍被保留，请在运行历史查看状态后继续。")
        except Exception:
            task.update(status="failed", message="工具执行未完成。已产生的运行和评价记录已保留，请检查平台运行状态后重新提交。")
        finally:
            if task.get("mode") == "local_limited":
                task["message"] = "本地受限指令模式：" + task["message"]
            with self.lock:
                self._save(task)
                session = self.get_session(task["session_id"])
                session["messages"].append({"role": "assistant", "content": task["message"], "task_id": task["id"]})
                session.update(active_task_id=None, updated_at=now())
                if task.get("confirmation_required"):
                    session["pending_plan"] = deepcopy(task["plan"])
                else:
                    session.pop("pending_plan", None)
                if task["status"] == "completed":
                    session["context"] = deepcopy(task["context"])
                atomic_json(self._session_path(session["id"]), session)
