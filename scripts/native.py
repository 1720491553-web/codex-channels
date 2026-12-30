"""Read the current Codex provider set. Persist only public model facts and local decisions."""
from __future__ import annotations
import copy
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import threading
import time
import tomllib
from urllib.parse import urlsplit

import channels
from collections import Counter
from discovery import endpoint, Failed, MAX_BYTES
from policy import Invalid, check, model_id, levels, positive

LOCAL = "codex_channels"
TTL = 300
MANUAL = "codex_picker"
HOST = "127.0.0.1"


def router_root(home):
    standard=home/"channel-router"
    alternate=home/"skills"/"codex-channels"/".local"/"channel-router"
    if alternate.is_dir():
        return alternate/"manual"
    return standard


def commit_config(temp,path,raw):
    if path.read_bytes()!=raw:
        raise ValueError("配置已变动")
    try:
        os.replace(temp,path)
    except PermissionError:
        if os.name!="nt":
            raise
        # When the parent disallows rename, lock the file during the checked update.
        import msvcrt
        content=temp.read_bytes()
        with path.open("r+b",buffering=0) as f:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,max(len(raw),len(content))+1)
            if f.read()!=raw:
                raise ValueError("配置已变动")
            def update(data):
                f.seek(0)
                if f.write(data)!=len(data):
                    raise OSError("配置写入不完整")
                f.truncate()
                os.fsync(f.fileno())
            try:
                update(content)
            except BaseException:
                update(raw)
                raise
        temp.unlink(missing_ok=True)


def read_json(path, default=None):
    try:
        return channels.read(path, default)
    except (ValueError, FileNotFoundError):
        if default is None:
            raise
        return default


def toml(home):
    return tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def safe_name(value, fallback):
    if not isinstance(value, str):
        return fallback
    return value if re.fullmatch(r"[\w .\-()（）]{1,45}", value) else fallback


def providers(config):
    result, denied = {}, {}
    for index, (cid, row) in enumerate(config.get("model_providers", {}).items()):
        if cid in (LOCAL, MANUAL):
            continue
        try:
            check("__via__" not in cid and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", cid), "渠道 ID 无效")
            check(isinstance(row, dict) and row.get("enabled", True) is True, "已禁用")
            check(row.get("wire_api", "responses") == "responses", "接口不兼容")
            check(not row.get("requires_openai_auth") and not any(row.get(k) for k in
                 ("auth", "experimental_bearer_token", "http_headers", "env_http_headers", "query_params")),
                 "需要单独核实鉴权或附加参数")
            base = row["base_url"].rstrip("/")
            u = endpoint(base)
            check(u.hostname not in ("localhost", HOST) and not u.hostname.startswith("127."), "忽略本机入口")
            ref = row["env_key"]
            check(isinstance(ref, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,120}", ref)
                  and re.search(r"(?:KEY|TOKEN)(?:_?\d+)?$", ref, re.I), "需要专用密钥变量")
            catalog = row.get("model_catalog_url", base + "/models")
            v = endpoint(catalog)
            check((u.hostname, u.port or 443) == (v.hostname, v.port or 443), "目录必须与渠道同源")
            result[cid] = dict(id=cid, name=safe_name(row.get("name"), cid), base_url=base, env=ref,
                               path=v.path, priority=1000 - index)
        except (Invalid, TypeError, KeyError, AttributeError, ValueError) as exc:
            denied[safe_name(cid, "无效 ID")] = str(exc) if isinstance(exc, Invalid) else "配置不完整"
    return result, denied


def shared_host_guard(rows, bindings):
    """A newly edited URL must not silently receive the old host's key."""
    valid, rejected = {}, {}
    for cid, row in rows.items():
        origin = urlsplit(row["base_url"]).netloc.lower()
        var = row["env"].upper()
        if bindings.get(var, origin) != origin:
            rejected[cid] = "密钥引用的域名发生变化，需专用变量"
            continue
        bindings[var] = origin
        valid[cid] = row
    return valid, rejected


def credential(c):
    key = c["env"]
    value = os.environ.get(key)
    if os.name == "nt" and not value:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
                v, kind = winreg.QueryValueEx(reg, key)
                if kind == winreg.REG_SZ:
                    value = v
        except OSError:
            pass
    if not value or not re.fullmatch(r"[!-~]+", value):
        raise Failed("missing_key")
    return value


def conn(c, timeout=12):
    u = endpoint(c["base_url"])
    return http.client.HTTPSConnection(u.hostname, u.port, timeout=timeout)


def model_facts(raw):
    data = json.loads(raw)
    rows = data.get("models", data.get("data")) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise Failed("invalid_models")
    if len(rows)>5000 or data.get("has_more") is True:
        raise Failed("incomplete_models")
    facts = {}
    for row in rows:
        if isinstance(row,str):
            row={"id":row}
        if not isinstance(row,dict):
            raise Failed("invalid_models")
        key = row.get("slug") or row.get("id")
        if not model_id(key):
            raise Failed("invalid_model_id")
        if row.get("supported_in_api") is False or row.get("visibility") in ("hidden", "none", "hide") or row.get("enabled") is False:
            continue
        supported = row.get("supported_reasoning_levels", row.get("reasoning_levels", []))
        supported = [r.get("effort") if isinstance(r, dict) else r for r in supported] if isinstance(supported, list) else []
        window = row.get("context_window")
        modes = row.get("input_modalities")
        facts[key] = {
            "levels": supported if levels(supported) else [],
            "window": window if positive(window) else None,
            "lite": row.get("use_responses_lite") is True,
            "persistent": row.get("supports_persistent") is True or "persistent" in supported,
            "inputs": [x for x in modes if x in ("text","image","audio","file","video")] if isinstance(modes,list) else [],
            "tools": row.get("supports_tools") is True or row.get("tool_mode") in ("code_mode_only", "default"),
            "tool_mode": row.get("tool_mode") if row.get("tool_mode") in ("code_mode_only","default") else None,
        }
    return facts


def discover(c, version):
    connection = conn(c)
    try:
        auth = credential(c)
        query = "?client_version=" + version if re.fullmatch(r"[0-9.]+", version) else ""
        connection.request("GET", c["path"] + query, headers={"Authorization":"Bearer " + auth, "Accept":"application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise Failed(str(response.status))
        buf = response.read(MAX_BYTES + 1)
        if len(buf) > MAX_BYTES:
            raise Failed("oversize")
        return model_facts(buf)
    finally:
        connection.close()


def identity(c):
    return digest(json.dumps([c["id"], c["base_url"], c["path"], c["env"]]))


def clock():
    return int(time.time())


def alive(t, ttl=TTL):
    return isinstance(t, (int, float)) and 0 <= clock()-t < ttl


def put(path, obj):
    if not path.exists() or read_json(path, {}) != obj:
        channels.write(path, obj)


def template_map(home, root):
    candidates = sorted(home.glob("bundled-models-*.json"), key=lambda f:f.stat().st_mtime, reverse=True)
    default = candidates[0] if candidates else home/"codex-models.json"
    templates = {}
    for source in [default, root/"base-models.json"]:
        for item in read_json(source, {}).get("models", []):
            key = item.get("slug")
            if model_id(key):
                templates[key] = item
    return templates


class Registry:
    """The TOML provider list is authoritative, including when empty."""
    def __init__(self, home):
        self.home = Path(home)
        self.root = router_root(self.home)
        self.lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self.settings = read_json(self.root/"settings.json", {})
        self.version = self.settings.get("version","0.180.0")
        self.templates = template_map(self.home, self.root)
        self.state = read_json(self.root/"registry.json", {"entries":{}, "bindings":{}, "sessions":{}, "events":[]})
        self.entries = self.state["entries"]
        self.rows = {}
        self.skipped = {}
        self.report = {}
        self.pending = set()
        self.reload()

    def reload(self):
        with self.lock:
            config = toml(self.home)
            self.settings=read_json(self.root/"settings.json",self.settings)
            rows, self.skipped = providers(config)
            rows, extra = shared_host_guard(rows, self.state["bindings"])
            self.skipped.update(extra)
            self.rows = rows
            self.default = config.get("model")
            self.active = config.get("model_provider")==MANUAL
            for cid in list(self.entries):
                if cid not in rows or identity(rows[cid]) != self.entries[cid].get("identity"):
                    del self.entries[cid]
            for cid,c in rows.items():
                self.entries.setdefault(cid,dict(identity=identity(c), facts={}, tests={}, errors={}, at=0, ok=False))

    def event(self, cid, model, kind, **meta):
        with self.lock:
            log = self.state["events"]
            log.append(dict(at=clock(), channel=cid, model=model, action=kind, **meta))
            del log[:-120]
            self.save()

    def save(self):
        put(self.root/"registry.json", self.state)

    def refresh(self, only=None, force=False, fetch=None):
        """Network I/O never holds the request lock. Recheck provider identity on completion."""
        self.reload()
        with self.lock:
            ids = list(self.rows)
        for cid in ids:
            with self.lock:
                if cid not in self.rows or only and cid != only or cid in self.pending:
                    continue
                c = self.rows[cid].copy()
                entry = self.entries[cid]
                gap = TTL if entry["ok"] else 90
                if entry.get("error")=="missing_key":
                    try:
                        credential(c)
                        gap=0
                    except Failed:
                        pass
                if not force and alive(entry["at"],gap):
                    continue
                self.pending.add(cid)
            try:
                try:
                    facts, error = (fetch or discover)(c, self.version), None
                except Failed as exc:
                    facts, error = None, str(exc)
                except ssl.SSLError:
                    facts, error = None, "tls"
                except (OSError, http.client.HTTPException):
                    facts, error = None, "network"
                except (ValueError, TypeError, AttributeError, RecursionError):
                    facts, error = None, "invalid_models"
                self.reload()
                with self.lock:
                    if cid not in self.entries or self.entries[cid] is not entry:
                        continue
                    if facts is not None:
                        entry["last_success"]=clock()
                        for key in ("tests", "errors"):
                            entry[key] = {k:v for k,v in entry[key].items() if k in facts and
                                          facts[k] == entry["facts"].get(k)}
                        entry["facts"] = facts
                    entry.update(ok=error is None, error=error, at=clock())
            finally:
                with self.lock:
                    self.pending.discard(cid)
        self.reload()
        return self.publish()

    def resolve(self, slug):
        """Use only exact picker values issued for the current provider set."""
        with self.lock:
            if not isinstance(slug,str) or "__via__" not in slug:
                return None
            model, cid = slug.rsplit("__via__",1)
            if cid not in self.rows or model not in self.entries[cid]["facts"]:
                return None
            if not model_id(model) or public_key(model,cid)!=slug:
                return None
            return self.rows[cid].copy(), model

    def publish(self):
        with self.lock:
            names = Counter(c["name"].casefold() for c in self.rows.values())
            options = []
            labels = Counter()
            for cid,c in self.rows.items():
                entry=self.entries[cid]
                label=c["name"]
                if names[label.casefold()]>1:
                    label+=f" ({cid})"
                for model, facts in entry["facts"].items():
                    template=self.templates.get(model)
                    title=pretty(model,template)
                    labels[(cid,title.casefold())]+=1
                    options.append((cid,model,facts,title,label,template))
            options.sort(key=lambda x:((x[5] or {}).get("priority",100000),x[3].casefold(),x[1],x[4].casefold(),x[0]))
            native,summary=[],[]
            for rank,(cid,model,facts,title,label,template) in enumerate(options,1):
                entry=self.entries[cid]
                if labels[(cid,title.casefold())]>1:
                    title+=f" ({model})"
                if template:
                    item=copy.deepcopy(template)
                else:
                    item=generic(self.templates, facts)
                name=title+" · "+label
                key=public_key(model,cid)
                note="目录暂未更新，沿用上次结果。" if not entry["ok"] else ""
                item.update(slug=key, display_name=name,
                            description=f"{label} · {model}。仅使用此渠道。"+note,
                            priority=rank, visibility="list", supported_in_api=True,
                            use_responses_lite=False,upgrade=None, availability_nux=None)
                native.append(item)
                summary.append(dict(slug=key, model=model, provider=cid, name=label,display_name=name,
                                    stale=not entry["ok"],known_template=bool(template),
                                    last_error=entry.get("errors",{}).get(model,{}).get("code")))
            self.report=dict(mode="manual",default=self.default,active=self.active,
                providers=[dict(id=k,name=self.rows[k]["name"],ok=e["ok"],error=e.get("error"),checked=e["at"],
                     last_success=e.get("last_success"),count=len(e["facts"])) for k,e in self.entries.items()],
                skipped=self.skipped,models=summary)
            self.save()
            put(self.root/"status.json", self.report)
            # Include metadata as well as IDs in the version advertised to the client.
            self.catalog={"models":native}
            self.tag=digest(json.dumps(self.catalog,sort_keys=True,ensure_ascii=False))
            put(self.root/"models.json",self.catalog)
            return self.report

    def record(self,c,model,code):
        with self.lock:
            self.reload()
            cid=c["id"]
            entry=self.entries.get(cid)
            if not entry or entry["identity"]!=identity(c) or model not in entry["facts"]:
                return
            if code=="success":
                entry["errors"].pop(model,None)
            else:
                entry["errors"][model]=dict(code=code,at=clock())
            self.event(cid,model,code)
            self.publish()


def public_key(model,cid):
    return model+"__via__"+cid


def pretty(model,template):
    title=(template or {}).get("display_name") or model
    if re.fullmatch(r"gpt-[0-9]+(?:[.][0-9]+)?-[a-zA-Z]+",model):
        _,number,suffix=model.split("-")
        title="GPT "+number+" "+suffix.capitalize()
    return title


def generic(templates,facts):
    # Only local instructions are trusted. Never import upstream prompts or tool definitions.
    base=next((m for m in templates.values() if m.get("tool_mode")=="default"),None)
    item=copy.deepcopy(base or next(iter(templates.values()),{}))
    item.update(input_modalities=[i for i in facts.get("inputs",[]) if i in ("text","image")] or ["text"],
                additional_speed_tiers=[],service_tiers=[],experimental_supported_tools=[],
                supports_search_tool=False,supports_image_detail_original=False,
                context_window=facts.get("window") or 8192,max_context_window=facts.get("window") or 8192,
                supports_experimental_context=False)
    valid=("none","minimal","low","medium","high","xhigh","max","ultra","persistent")
    levels=[e for e in facts.get("levels",[]) if e in valid and e not in ("none","minimal")]
    if not levels:
        item["default_reasoning_level"]=None
        item["supported_reasoning_levels"]=[]
    else:
        item["default_reasoning_level"]=levels[0]
        item["supported_reasoning_levels"]=[dict(effort=e,description=e) for e in levels]
    return item


def refresh_mcp_env(home):
    """Only rewrite our env_vars line, never rely on a whole-file reserialization."""
    cfg=home/"config.toml"
    raw=cfg.read_bytes()
    text=raw.decode("utf-8-sig")
    data=tomllib.loads(text)
    mcp=data.get("mcp_servers",{}).get(MANUAL)
    if not mcp:
        return False
    allowed,_=providers(data)
    required=sorted({c["env"] for c in allowed.values()})
    if mcp.get("env_vars")==required:
        return False
    section=re.search(r"(?ms)^\[mcp_servers\.codex_picker\][ \t]*\r?\n(.*?)(?=^\[|\Z)",text)
    if not section:
        return False
    part,n=re.subn(r'(?m)^([ \t]*env_vars[ \t]*=[ \t]*)\[[^]\r\n]*\]',
                   lambda m:m[1]+json.dumps(required),section[1],count=1)
    if n!=1:
        return False
    updated=text[:section.start(1)]+part+text[section.end(1):]
    mcp["env_vars"]=required
    if data!=tomllib.loads(updated):
        return False
    pending=router_root(home)/"pending-env.toml"
    pending.write_bytes((b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"")+updated.encode("utf8"))
    try:
        if cfg.read_bytes()!=raw:
            return False
        commit_config(pending,cfg,raw)
        return True
    finally:
        pending.unlink(missing_ok=True)
