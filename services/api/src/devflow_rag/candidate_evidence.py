"""Bounded rules for relating case observations to general troubleshooting clues."""

import re

from devflow_rag.observations import classify

# The match is a small allowlisted phrase, never the full input clause.
DETAILS = {
    "CrashLoopBackOff": (
        ("support", "终止记录显示 OOMKilled", r"\bOOMKilled\b"),
        ("support", "容器出现非零退出", r"\bexit(?:ed)?(?:\s+with)?\s+code\s*[:=]?\s*[1-9]\d*\b|退出码\s*[:：]?\s*[1-9]\d*"),
        ("counter", "现场记录显示容器未发生重启", r"\brestartCount\s*[:=]\s*0\b|重启次数\s*[:：=]\s*0\b"),
    ),
    "镜像拉取失败": (
        ("support", "拉取错误指向认证或授权", r"\b(?:unauthorized|authentication required|denied: requested access)\b"),
        ("support", "仓库报告镜像或标签不存在", r"\b(?:manifest unknown|manifest not found|name unknown)\b"),
        ("support", "拉取错误指向连接或 DNS", r"\b(?:i/o timeout|connection refused|no such host|dial tcp)\b"),
        ("support", "现场记录表明实际拉取失败", r"\bfailed to pull image\b|镜像拉取失败"),
        ("counter", "现场记录显示镜像已成功拉取", r"\bsuccessfully pulled image\b|镜像已成功拉取"),
    ),
    "FailedScheduling": (
        ("support", "调度事件记录了资源短缺", r"\binsufficient\s+(?:cpu|memory|resources)\b|\bnot enough (?:cpu|memory)\b|CPU不足|内存不足|资源不足"),
        ("counter", "现场记录显示资源短缺条件已解除", r"\b(?:sufficient|enough)\s+(?:cpu(?: and memory)?|memory|resources)\b|\bcpu (?:shortage (?:is )?resolved|is now sufficient)\b|(?:CPU|内存)不足(?:已|已经)解除|资源请求已满足|CPU和内存均充足"),
        ("alternative", "调度事件指出节点选择器或亲和性条件不匹配", r"\bdid(?: not|n't) match\s+(?:pod(?:'s)?\s+)?node\s+(?:selector|affinity)\b|节点选择器不匹配|节点亲和性不匹配"),
    ),
    "HTTP 502": (
        ("support", "网关记录了上游连接失败", r"\bupstream connection (?:failed|refused)\b|上游连接失败"),
        ("counter", "现场记录显示上游请求成功", r"\bupstream responded (?:with )?200\b|上游返回\s*200"),
    ),
}


VARIANTS = {
    "OOMKilled": ("oom_termination", "终止记录支持容器发生 OOM 终止。", "核对同一容器的内存限制与终止前用量。"),
    "拉取错误指向认证或授权": ("image_auth", "现场拉取错误指向仓库认证或授权。", "核对该 Pod 关联的镜像拉取凭据是否正确，不提交凭据内容。"),
    "仓库报告镜像或标签不存在": ("image_missing", "现场事件报告镜像或标签不存在。", "核对工作负载配置的仓库、镜像名称及标签。"),
    "拉取错误指向连接或 DNS": ("image_network", "现场拉取错误指向到镜像仓库的网络或 DNS。", "核对同一节点上的仓库 DNS 与连接错误。"),
}


def detail_pattern(symptom: str) -> str | None:
    return "|".join(f"(?:{pattern})" for _, _, pattern in DETAILS.get(symptom, ())) or None


def variant_for(detail: dict) -> tuple | None:
    observed = detail.get("source_text", "").casefold()
    if observed == "oomkilled":
        return VARIANTS["OOMKilled"]
    return VARIANTS.get(detail["description"])

ORDER = {"case_supported": 0, "background": 1, "competing": 2, "conflicted": 3, "contradicted": 4}


def extract_details(symptom: str, clause: str, offset: int) -> list[dict]:
    result = []
    for relation, description, pattern in DETAILS.get(symptom, ()):
        for match in re.finditer(pattern, clause, re.IGNORECASE):
            polarity, _, _ = classify(clause, match, literal_detail=True)
            # "not enough CPU" is itself a recognized positive shortage observation.
            if polarity != "AFFIRMED":
                continue
            terms = match.group().lower()
            resource = ("all" if "cpu" in terms and ("memory" in terms or "内存" in terms)
                        else "cpu" if "cpu" in terms else "memory" if "memory" in terms or "内存" in terms
                        else "all")
            variant = variant_for({"source_text": match.group(), "description": description})
            if variant:
                resource = variant[0]
            result.append({"relation": relation, "description": description, "source_text": match.group(),
                           "proposition": resource,
                           "start": offset + match.start(), "end": offset + match.end()})
    counters = [item for item in result if item["relation"] == "counter"]
    return [item for item in result if item["relation"] != "support" or not any(
        counter["start"] <= item["start"] and item["end"] <= counter["end"] for counter in counters
    )]


def assess(observed: list[dict]) -> tuple[str, list[dict]]:
    details = [{**detail, "observation_id": event["observation_id"], "turn_id": event["turn_id"],
                "line": event["source_span"]["line"]}
               for event in observed for detail in event.get("case_details", [])]
    support = {item.get("proposition", "all") for item in details if item["relation"] == "support"}
    counter = {item.get("proposition", "all") for item in details if item["relation"] == "counter"}
    if support and counter and (support & counter or "all" in support | counter):
        return "conflicted", details
    if support:
        return "case_supported", details
    if counter:
        return "contradicted", details
    if any(item["relation"] == "alternative" for item in details):
        return "competing", details
    return ("case_supported" if details else "background"), details
