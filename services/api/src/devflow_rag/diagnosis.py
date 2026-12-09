"""Deterministic symptom extraction and read-only document lookup."""

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import HTTPException

from devflow_rag import candidate_evidence, knowledge, observations
from devflow_rag.core.config import get_settings


@dataclass(frozen=True)
class Rule:
    symptom: str
    pattern: str
    product: str | None
    query: str
    evidence_pattern: str
    hypothesis: str
    next_check: str


RULES = (
    Rule("CrashLoopBackOff", r"\bCrashLoopBackOff\b", "Kubernetes",
         "Kubernetes CrashLoopBackOff container repeatedly crashes restart backoff previous logs",
         r"\bCrashLoopBackOff\b.*\b(?:crash|restart)\w*\b|\b(?:crash|restart)\w*\b.*\bCrashLoopBackOff\b",
         "容器可能在启动后反复退出。", "查看容器上一次退出原因和对应日志，确认是否有重复退出。"),
    Rule("镜像拉取失败", r"\b(?:ImagePullBackOff|ErrImagePull)\b", "Kubernetes",
         "Kubernetes Pod Waiting failure to pull image image name registry",
         r"\bpull\w*[^.\n]{0,80}\bimage\b|\bimage\b[^.\n]{0,80}\bpull\w*\b",
         "容器可能因镜像拉取失败而未启动。", "核对事件中的失败详情、镜像名称和标签。"),
    Rule("FailedScheduling", r"\bFailedScheduling\b", "Kubernetes",
         "Kubernetes Pod Pending scheduling insufficient resources scheduler events",
         r"\binsufficient resources\b",
         "可用节点资源不足是一个可能的调度障碍。", "核对调度事件和 Pod 资源请求，确认是否有节点满足调度条件。"),
    Rule("HTTP 502", r"\b(?:HTTP(?:/\d(?:\.\d)?)?\s+502|502\s+Bad\s+Gateway)\b", None,
         "HTTP 502 Bad Gateway reverse proxy upstream connection failure",
         r"\b502\b[^.\n]{0,80}\b(?:upstream|Bad Gateway)\b",
         "应核实网关与上游服务之间的请求链路。", "对照同一请求的网关和上游日志，确认 502 由哪一层返回。"),
)

def diagnose(base_id: int, observation: str) -> dict:
    with knowledge.SessionLocal() as session:
        if session.get(knowledge.KnowledgeBase, base_id) is None:
            raise HTTPException(404, "知识库不存在")

    return report_for_observations(base_id, observation, [], 1, datetime.now(timezone.utc))


def extract_observations(text: str, history: list[dict], turn_id: int,
                         created_at: datetime, case_id: str | None = None, *, check: dict | None = None) -> list[dict]:
    patterns = [(rule.symptom, rule.pattern, rule.product == "Kubernetes") for rule in RULES]
    detail = candidate_evidence.detail_pattern(check["symptom"]) if check else None
    followup = (check["symptom"], detail, check["subject"]) if detail else None
    return observations.extract(text, patterns, history, turn_id, created_at, case_id,
                                case_details=candidate_evidence.extract_details, followup=followup)


def active_signals(states: list[dict], case_id: str | None) -> list[dict]:
    signals = []
    for state in states:
        if state["status"] != "ACTIVE":
            continue
        signal = {"symptom": state["predicate"], "line": state["line"]}
        if case_id is not None:
            signal["observed_in"] = state["turn_id"]
        signals.append(signal)
    return signals


def report_for_observations(base_id: int, text: str, history: list[dict], turn_id: int,
                            created_at: datetime, case_id: str | None = None) -> dict:
    current = extract_observations(text, history, turn_id, created_at, case_id)
    reduced = observations.reduce([*history, *current], turn_id)
    report = report_for_signals(base_id, active_signals(reduced[0], case_id))
    return assess_observations(report, current, history, *reduced)


def assess_observations(report: dict, current: list[dict], history: list[dict], states: list[dict],
                        changes: list[dict], pending: list[dict]) -> dict:
    active = [state for state in states if state["status"] == "ACTIVE"]
    events = {item["observation_id"]: item for item in [*history, *current]}
    assessments = []
    for hypothesis in report["hypotheses"]:
        for state in active:
            if state["predicate"] != hypothesis["symptom"]:
                continue
            ids = state["observation_ids"]
            status, details = candidate_evidence.assess([events[item] for item in ids])
            scope_key = observations.subject_key(state["subject"])
            prior = [event for event in history if event["predicate"] == state["predicate"]
                     and observations.subject_key(event["subject"]) == scope_key
                     and event["turn_id"] < state["turn_id"] and event.get("case_details")]
            _, historical = candidate_evidence.assess(
                [event for event in prior if event["turn_id"] == prior[-1]["turn_id"]]
            ) if prior else ("background", [])
            support = [{"subject": state["subject"], "observation_ids": ids}]
            assessments.append({**hypothesis, "status": status, "case_evidence": details,
                                "historical_case_evidence": historical, "candidate_id": hypothesis["symptom"],
                                "supports": support})
            variants = {}
            for detail in details:
                if variant := candidate_evidence.variant_for(detail):
                    variants.setdefault(variant, []).append(detail)
            for (identifier, text, next_check), matched in variants.items():
                assessments.append({"symptom": state["predicate"], "status": (
                    "conflicted" if status == "conflicted" else "case_supported"),
                    "candidate_id": identifier, "evidence_number": None, "text": text, "next_check": next_check,
                    "case_evidence": matched, "historical_case_evidence": [], "supports": support})
            selector = [detail for detail in details if detail["relation"] == "alternative"]
            if state["predicate"] == "FailedScheduling" and selector:
                assessments.append({"symptom": state["predicate"], "status": "case_supported",
                                    "candidate_id": "node_selector", "evidence_number": None,
                                    "text": "现场事件指出节点选择器或亲和性条件不匹配。",
                                    "next_check": "核对 Pod 的选择器、亲和性条件与节点标签。",
                                    "case_evidence": selector, "historical_case_evidence": [], "supports": support})
    assessments.sort(key=lambda item: (candidate_evidence.ORDER[item["status"]],
                                       item["candidate_id"] in {"CrashLoopBackOff", "镜像拉取失败"}))
    visible = {}
    for item in assessments:
        if item["status"] not in {"case_supported", "background"}:
            continue
        if item["candidate_id"] in visible:
            visible[item["candidate_id"]]["supports"].extend(item["supports"])
        else:
            visible[item["candidate_id"]] = {**item, "supports": list(item["supports"])}
    report["hypotheses"] = list(visible.values())
    report["status"] = "hypotheses_found" if visible else "insufficient_evidence"
    limited = {item["symptom"] for item in assessments if item["candidate_id"] not in visible}
    report["follow_up"].extend({"symptom": rule.symptom,
                                "request": "请核对同一主体的原始事件与时间，确认实际生效的故障条件。"}
                               for rule in RULES if rule.symptom in limited)
    return {**report, "candidate_assessments": assessments, "observation_schema": 2,
            "observations": current, "observation_states": states,
            "observation_changes": changes, "pending_observations": pending}


def supporting_hits(rule: Rule, hits: list[dict]) -> list[dict]:
    return [hit for hit in hits if hit["score"] >= get_settings().min_similarity
            and re.search(rule.evidence_pattern, hit["excerpt"], re.IGNORECASE | re.DOTALL)]


def report_for_signals(base_id: int, signals: list[dict], *, retrieved: dict[str, list[dict]] | None = None) -> dict:
    hypotheses = []
    evidence = []
    symptoms = {item["symptom"] for item in signals}
    for rule in RULES:
        if rule.symptom not in symptoms:
            continue
        hits = (knowledge.search(base_id, rule.query, limit=10, product=rule.product)
                if retrieved is None else retrieved.get(rule.symptom, []))
        supporting = supporting_hits(rule, hits)
        if supporting:
            number = len(evidence) + 1
            evidence.append({**supporting[0], "number": number, "evidence_type": "general_background"})
            hypotheses.append({"symptom": rule.symptom, "text": rule.hypothesis,
                               "next_check": rule.next_check, "evidence_number": number})

    supported = {item["symptom"] for item in hypotheses}
    missing = symptoms - supported
    follow_up = [
        {"symptom": rule.symptom, "request": rule.next_check}
        for rule in RULES if rule.symptom in missing
    ]
    if not signals:
        follow_up.append({"symptom": None, "request": "请补充实际出现的错误码、组件状态或相关事件。"})
    return {"status": "hypotheses_found" if hypotheses else "insufficient_evidence",
            "observed_signals": signals, "hypotheses": hypotheses, "evidence": evidence,
            "without_evidence": list(dict.fromkeys(signal["symptom"] for signal in signals if signal["symptom"] in missing)),
            "follow_up": follow_up}
