"""Deterministic observation extraction and replay for diagnosis reports."""

import re
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from typing import Callable, Iterable

POD = re.compile(r"\bpod(?:\s+|/)([a-z0-9][a-z0-9.-]*(?:/[a-z0-9][a-z0-9.-]*)?)", re.I)
NAMESPACE = re.compile(r"(?:\bnamespace|\bns|命名空间)(?:\s*[:=]\s*|\s+)([a-z0-9][a-z0-9.-]*)", re.I)
RESERVED = {"status", "current", "state", "is", "has", "may", "was", "phase", "in", "not",
            "crashloopbackoff", "imagepullbackoff", "errimagepull", "failedscheduling"}
CLAUSE = re.compile(r"[^,，;；。!?！？\r\n]+[!?！？]?")
QUESTION = re.compile(r"\b(?:is|are|does|did|has|have|could|can|should)\s+pod\b|是否|有没有|吗|么", re.I)
NEGATION = re.compile(
    r"(?:\b(?:no longer|no|not|never|without)\s+(?:(?:in|a|any|seeing|observed|showing)\s+){0,2}"
    r"|(?:没有(?:出现)?|未发现|未出现|不再出现|无|不处于|并非)\s*)$", re.I)
UNCERTAIN = re.compile(r"\b(?:may|might|maybe|possibly|suspected|unknown|uncertain)\b|可能|疑似|待确认|不确定", re.I)
HISTORICAL = re.compile(r"\b(?:previously|earlier|used to|yesterday|historical|was)\b|曾经|此前|之前|历史上|昨天", re.I)
CURRENT = re.compile(r"\b(?:now|current(?:ly)?|again)\b|现在|当前|再次|不再", re.I)
UNRESOLVED = re.compile(r"\b(?:check|investigate|whether|example|documentation|docs|mentions?)\b|示例|文档|关键词|检查|排查|核对", re.I)


def scope(kind: str = "unspecified", name: str | None = None, namespace: str | None = None) -> dict:
    return {"type": kind, "name": name, "namespace": namespace}


def subject_key(subject: dict) -> tuple:
    return subject["type"], subject["namespace"], subject["name"]


def explicit_subject(clause: str) -> tuple[dict | None, bool]:
    names = {match.group(1).lower() for match in POD.finditer(clause)
             if match.group(1).lower() not in RESERVED
             and not (match.group(1).lower() == "node"
                      and re.match(r"\s+(?:selector|affinity)\b", clause[match.end():], re.I))}
    if len(names) > 1:
        return None, True
    if not names:
        return None, False
    name = names.pop()
    namespaces = {match.group(1).lower() for match in NAMESPACE.finditer(clause)}
    if "/" in name:
        namespace, name = name.split("/", 1)
        namespaces.add(namespace)
    if len(namespaces) > 1:
        return None, True
    return scope("pod", name, next(iter(namespaces), None)), False


def resolve_subject(explicit: dict | None, ambiguous: bool, known: dict) -> tuple[dict, str]:
    if ambiguous:
        return scope("ambiguous"), "ambiguous"
    if explicit is not None:
        if explicit["namespace"] is not None:
            return explicit, "explicit"
        matches = [value for value in known.values() if value["name"] == explicit["name"]]
        if len(matches) > 1:
            return scope("ambiguous", explicit["name"]), "ambiguous"
        return (matches[0], "inherited_namespace") if matches else (explicit, "explicit")
    if len(known) == 1:
        return next(iter(known.values())), "inherited"
    if known:
        return scope("ambiguous"), "ambiguous"
    return scope(), "unspecified"


def classify(clause: str, match: re.Match, *, literal_detail: bool = False) -> tuple[str, str, bool]:
    current = bool(CURRENT.search(clause))
    # A fixed error phrase such as "manifest unknown" is distinct from a hedge outside it.
    context = clause if not literal_detail else clause[:match.start()] + " " + clause[match.end():]
    if clause.endswith(("?", "？")) or QUESTION.search(clause):
        return "UNCERTAIN", "question", current
    if UNCERTAIN.search(context):
        return "UNCERTAIN", "speculation", current
    if HISTORICAL.search(clause):
        return "UNCERTAIN", "historical", current
    if UNRESOLVED.search(clause):
        return "UNCERTAIN", "unresolved", current
    if NEGATION.search(clause[:match.start()]):
        return "NEGATED", "explicit_negation", current
    return "AFFIRMED", "reported_signal", current


def extract(text: str, patterns: Iterable[tuple[str, str, bool]], history: list[dict],
            turn_id: int, created_at: datetime, case_id: str | None = None, *,
            case_details: Callable[[str, str, int], list[dict]] | None = None,
            followup: tuple[str, str, dict] | None = None) -> list[dict]:
    patterns = tuple(patterns)
    clauses = [(match, *explicit_subject(match.group())) for match in CLAUSE.finditer(text)]
    has_ambiguous_clause = any(ambiguous for _, _, ambiguous in clauses)
    line_breaks = [match.end() for match in re.finditer(r"\r\n|[\r\n]", text)]
    known = {subject_key(item["subject"]): item["subject"] for item in history
             if item["subject"]["type"] == "pod"}
    for _, subject, _ in clauses:
        if subject and subject["namespace"] is not None:
            key = subject_key(subject)
            known[key] = subject
    for _, subject, _ in clauses:
        if subject and not any(value["name"] == subject["name"] for value in known.values()):
            known[subject_key(subject)] = subject

    observations = []
    for clause, explicit, ambiguous in clauses:
        for predicate, pattern, is_pod in patterns:
            matches = list(re.finditer(pattern, clause.group(), re.I))
            is_followup = followup is not None and followup[0] == predicate
            detail_only = not matches and is_followup
            if detail_only:
                match = re.search(followup[1], clause.group(), re.I)
                matches = [match] if match else []
            for match in matches:
                unresolved_scope = ambiguous or (explicit is None and has_ambiguous_clause)
                hint = (followup[2] if is_followup and explicit is None and not unresolved_scope
                        and followup[2]["type"] == "pod" else explicit)
                subject, resolution = resolve_subject(hint, unresolved_scope, known) if is_pod else (scope(), "unspecified")
                # A namespace without a pod can constrain a unique inherited target.
                namespace_match = NAMESPACE.search(clause.group())
                if is_pod and namespace_match and subject["namespace"] != namespace_match.group(1).lower():
                    subject, resolution = scope("ambiguous", subject["name"]), "ambiguous"
                polarity, reason, current = classify(clause.group(), match, literal_detail=detail_only)
                if detail_only and polarity == "NEGATED":
                    polarity, reason = "UNCERTAIN", "unresolved_detail_negation"
                if resolution == "ambiguous":
                    polarity, reason = "UNCERTAIN", "ambiguous_subject"
                start, end = clause.start() + match.start(), clause.start() + match.end()
                observations.append({
                    "case_id": case_id, "turn_id": turn_id, "subject": subject, "predicate": predicate,
                    "polarity": polarity, "reason": reason, "resolution": resolution, "explicit_current": current,
                    "source_text": match.group(),
                    "source_span": {"start": start, "end": end, "line": bisect_right(line_breaks, start) + 1},
                    "created_at": created_at.isoformat(),
                    **({"case_details": case_details(predicate, clause.group(), clause.start())}
                       if case_details and polarity == "AFFIRMED" else {}),
                })
    observations.sort(key=lambda item: item["source_span"]["start"])
    for index, item in enumerate(observations, 1):
        item["observation_id"] = f"{turn_id}:{index}"
    return observations


def reduce(history: list[dict], current_turn: int) -> tuple[list[dict], list[dict], list[dict]]:
    groups = defaultdict(list)
    for item in history:
        groups[(item["turn_id"], subject_key(item["subject"]), item["predicate"])].append(item)
    states = {}
    changes = []
    pending = []
    for (turn, subject, predicate), items in sorted(groups.items(), key=lambda group: group[0][0]):
        key = subject, predicate
        previous = states.get(key)
        definite = [item for item in items if item["polarity"] != "UNCERTAIN"]
        if turn == current_turn:
            pending.extend(item for item in items if item["polarity"] == "UNCERTAIN")
        if not definite:
            continue
        polarities = {item["polarity"] for item in definite}
        latest_explicit = [item for item in definite if item["explicit_current"]]
        # The documented "current state" line resolves an earlier plain statement.
        if (len(polarities) > 1 and definite[-1]["explicit_current"]
                and len({item["polarity"] for item in latest_explicit}) == 1):
            definite = latest_explicit
            polarities = {item["polarity"] for item in definite}
        status = ("CONFLICTED" if len(polarities) > 1 else
                  "ACTIVE" if definite[-1]["polarity"] == "AFFIRMED" else "INACTIVE")
        effective = definite[-1]
        state = {"subject": effective["subject"], "predicate": predicate, "status": status,
                 "turn_id": turn, "line": effective["source_span"]["line"],
                 "observation_ids": [item["observation_id"] for item in definite]}
        states[key] = state
        before = previous["status"] if previous else None
        if turn == current_turn and status != before:
            changes.append({**state, "from_status": before})
    return list(states.values()), changes, pending
