"""Deterministic, evidence-led questions for the interactive diagnosis session."""

from typing import NotRequired, TypedDict
from uuid import UUID, uuid5

from devflow_rag import observations


class NextCheck(TypedDict):
    check_id: str
    subject: dict
    symptom: str
    candidate_id: str | None
    question: str
    action: str
    expected_input: str
    outcomes: list[str]
    candidate_impact: str
    evidence_numbers: list[int]
    priority: int
    priority_reason: str
    status: str
    historical_reference: NotRequired[dict]


TEMPLATES = {
    "conflict": ("同一主体的报告存在冲突，哪条记录反映当前状态？",
                 "核对两条现场记录的对象、时间及原文，提交最新一条。"),
    "termination": ("同一容器上一次终止的 Reason 和 Exit Code 是什么？",
                    "查看容器上一次终止状态，粘贴脱敏的 Reason、Exit Code 或相关事件。"),
    "memory": ("OOM 终止前的用量和该容器的内存限制分别是多少？",
               "对照同一容器的内存限制及终止前观测，核对时间窗口。"),
    "previous_logs": ("上一次终止前记录的第一个明确错误是什么？",
                      "提交同一容器上一次终止前的脱敏日志，保留时间。"),
    "scheduling": ("该 Pod 的最新 FailedScheduling 事件具体写了什么？",
                   "核对同一 Pod 的调度事件，保留资源、节点筛选或污点容忍条件。"),
    "capacity": ("同一 Pod 当前仍有该资源短缺，还是条件已解除？",
                 "对照当前调度事件与资源请求，提交同一主体的最新记录。"),
    "selector": ("同一 Pod 的节点选择条件现在匹配吗？",
                 "核对选择器、亲和性条件和节点标签，只提交关联结果。"),
    "image": ("镜像拉取失败事件中最具体的错误是什么？",
              "提交仓库、镜像名称和标签以及脱敏报错，保留认证、找不到镜像或连接错误关键词。"),
    "auth": ("同一 Pod 的镜像拉取凭据是否已验证？",
             "核对工作负载所关联的凭据和仓库权限，省略任何凭据内容。"),
    "image_missing": ("仓库中实际存在工作负载配置的镜像及标签吗？",
                      "比对仓库、镜像名称与标签，提交核对结果。"),
    "image_network": ("同一节点对镜像仓库的 DNS 或连接结果是什么？",
                      "核对脱敏的访问错误与时间。"),
    "gateway": ("同一请求的上游响应状态或错误是什么？",
                "对照网关和上游的脱敏日志，保留请求时间及错误码。"),
    "general": ("能补充当前组件状态、具体错误码或最近一条故障事件吗？",
                "粘贴简短、已脱敏的现场记录。"),
}


def plan(session_id: UUID, report: dict, handled: set[str]) -> NextCheck | None:
    candidates: list[NextCheck] = []
    assessments = report.get("candidate_assessments", [])

    def add(template: str, subject: dict, symptom: str, matched: list[dict],
            priority: int, reason: str) -> None:
        check_id = str(uuid5(session_id, f"{observations.subject_key(subject)}:{symptom}:{template}"))
        if check_id in handled:
            return
        question, action = TEMPLATES[template]
        refs = sorted({candidate["evidence_number"] for candidate in matched if candidate.get("evidence_number")})
        candidates.append({"check_id": check_id, "subject": subject, "symptom": symptom,
                           "candidate_id": matched[0]["candidate_id"] if matched else None,
                           "question": question, "action": action, "expected_input": "observation_or_output",
                           "outcomes": ["支持", "反证", "尚不确定", "无法取得"],
                           "candidate_impact": "由同一主体的新观察重新评估；未取得信息时保持未知。",
                           "evidence_numbers": refs, "priority": priority, "priority_reason": reason,
                           "status": "OPEN"})

    states = report.get("observation_states", [])
    for state in states:
        if state["status"] not in {"ACTIVE", "CONFLICTED"}:
            continue
        subject, symptom = state["subject"], state["predicate"]
        scoped = [c for c in assessments if c["symptom"] == symptom
                  and any(s["subject"] == subject for s in c["supports"])]
        if state["status"] == "CONFLICTED" or any(c["status"] == "conflicted" for c in scoped):
            add("conflict", subject, symptom, scoped, 0, "先解决同一主体和命题的证据冲突")
            continue
        live = [c for c in scoped if c["status"] == "case_supported"]
        if scoped and all(c["status"] == "contradicted" for c in scoped):
            continue
        key = {"CrashLoopBackOff": "termination", "镜像拉取失败": "image",
               "FailedScheduling": "scheduling", "HTTP 502": "gateway"}.get(symptom, "general")
        if live:
            focused = {"oom_termination": "memory", "image_auth": "auth", "image_missing": "image_missing",
                       "image_network": "image_network", "node_selector": "selector",
                       "FailedScheduling": "capacity", "CrashLoopBackOff": "previous_logs"}
            for candidate in live:
                if specific := focused.get(candidate["candidate_id"]):
                    priority = 3 if candidate["candidate_id"] == "CrashLoopBackOff" else 2
                    add(specific, subject, symptom, [candidate], priority,
                        "沿现场直接支持的候选核查尚缺条件")
            if any(c["candidate_id"] in focused for c in live):
                continue
        add(key, subject, symptom, [c for c in scoped if c["status"] != "contradicted"], 1 if key in {"image", "scheduling"} else 3,
            "用一条现场记录区分尚未解决的候选" if key in {"image", "scheduling"} else "补充可直接确认的必要现场信息")
    if not states:
        add("general", observations.scope(), "", [], 4, "缺少能定位故障的具体信号")
    return min(candidates, key=lambda c: (c["priority"], not c["evidence_numbers"], c["check_id"]), default=None)


def validate_subject(text: str, expected: dict) -> None:
    if expected["type"] != "pod":
        return
    namespace = expected["namespace"]
    for match in observations.CLAUSE.finditer(text):
        submitted, ambiguous = observations.explicit_subject(match.group())
        qualifier = observations.NAMESPACE.search(match.group())
        if ambiguous or (submitted and (submitted["name"] != expected["name"] or
                                        (namespace is not None and submitted["namespace"] not in (None, namespace)))) or (
            qualifier and namespace is not None and qualifier.group(1).lower() != namespace
        ):
            raise ValueError("补充信息的 Pod 或命名空间与核查项不一致")
