"""Model facts only. Never consume upstream instructions or tool definitions."""
import copy
import hashlib
import http.client
import json
import re
from urllib.parse import urlsplit

EFFORTS = ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"]
KNOWN = {"gpt-6.3-astra": EFFORTS, "gpt-6.1-sol": EFFORTS[:-1]}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/+\-]{0,159}\Z")


def valid_id(value):
    return isinstance(value, str) and bool(ID.fullmatch(value)) and "__via__" not in value


def local_id(channel, model):
    return model + "__via__" + channel


def endpoint(url, allow_mock=False):
    value = urlsplit(url)
    local = value.hostname in ("127.0.0.1", "localhost", "::1")
    if not value.hostname or value.username or value.password or value.query or value.fragment:
        raise ValueError("Base URL 不可包含账户、查询参数或片段")
    if allow_mock and value.hostname not in ("127.0.0.1","::1"):
        raise ValueError("离线模式只允许回环 IP 地址")
    if value.port == 0 or any(ch.isspace() for ch in url):
        raise ValueError("服务地址无效")
    if value.scheme != "https" and not (allow_mock and local and value.scheme == "http"):
        raise ValueError("渠道需要 HTTPS；本地 mock 可使用回环 HTTP 地址")
    return value


def connect(url, timeout, allow_mock=False):
    u = endpoint(url, allow_mock)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.hostname, u.port, timeout=timeout)


def refresh(channel, key, allow_mock=False):
    u = endpoint(channel["base_url"], allow_mock)
    connection = connect(channel["base_url"], 15, allow_mock)
    try:
        connection.request("GET", u.path.rstrip("/") + "/models", headers={"Authorization": "Bearer " + key})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"模型目录返回 HTTP {response.status}")
        raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("模型目录超过 4 MiB")
        value = json.loads(raw)
        rows = value.get("data", value.get("models"))
        if not isinstance(rows, list)  or len(rows) > 5000 or value.get("has_more"):
            raise ValueError("模型目录不完整")
        result = []
        seen = set()
        for item in rows:
            item = {"id": item} if isinstance(item, str) else item
            mid = item.get("id", item.get("slug"))
            if not valid_id(mid):
                raise ValueError("上游模型 ID 无效或包含本地渠道标记")
            if mid in seen:
                raise ValueError("上游目录中存在重复模型，已保留上次目录")
            seen.add(mid)
            if item.get("supported_in_api") is False or item.get("enabled") is False:
                continue
            levels = item.get("supported_reasoning_levels", item.get("reasoning_levels", []))
            levels = [x.get("effort") if isinstance(x, dict) else x for x in levels] if isinstance(levels, list) else []
            prior = next((x for x in channel.get("models", []) if x["id"] == mid), {})
            if prior.get("source") == "manual":
                result.append(prior)
                continue
            result.append({"id": mid, "alias": prior.get("alias", mid),
                           "efforts": [x for x in EFFORTS if x in levels] or KNOWN.get(mid) or prior.get("efforts") or EFFORTS[:3],
                           "source": "template" if mid in KNOWN else "upstream" if any(x in EFFORTS for x in levels) else "fallback"})
        result.extend(m for m in channel.get("models", []) if m.get("source") == "manual" and m["id"] not in seen)
        return result
    finally:
        connection.close()


def model_info(channel, model):
    mid = model["id"]
    efforts = model.get("efforts") or KNOWN.get(model.get("alias", mid)) or KNOWN.get(mid) or EFFORTS[:3]
    efforts = [x for x in EFFORTS if x in efforts] or EFFORTS[:3]
    return dict(slug=local_id(channel["id"], mid), display_name=model.get("alias", mid) + " · " + channel["name"],
                description=channel["name"] + " / " + mid, default_reasoning_level=efforts[0],
                supported_reasoning_levels=[dict(effort=x, description=x) for x in efforts],
                shell_type="shell_command", visibility="list", supported_in_api=True, priority=0,
                additional_speed_tiers=[], service_tiers=[], availability_nux=None, upgrade=None,
                model_messages=None, include_skills_usage_instructions=True, include_plugin_usage_instructions=False,
                include_apps_usage_instructions=False, default_reasoning_summary="none", support_verbosity=False,
                default_verbosity=None, apply_patch_tool_type="freeform", web_search_tool_type="text",
                truncation_policy=dict(mode="tokens", limit=10000), supports_image_detail_original=False,
                context_window=272000, max_context_window=272000, effective_context_window_percent=95,
                experimental_supported_tools=[], input_modalities=["text", "image"], supports_search_tool=False,
                supports_experimental_context=False, use_responses_lite=False, supports_reasoning_effort_updates=True,
                node_repl_auto_review_required=False, node_repl_disabled=False, tool_mode="default",
                multi_agent_version=None, multi_agent_reasoning_effort=None, base_instructions="You are a coding assistant.")


def catalog(channels):
    return {"models": [model_info(c, m) for c in channels if c.get("enabled", True) for m in c.get("models", [])]}


def etag(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
