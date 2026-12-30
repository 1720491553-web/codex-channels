"""Single-machine Responses routing. No request bodies, client IDs or upstream headers are persisted."""
import http.client
import json
import re
import ssl
import time
from urllib.parse import urlsplit
from native import Failed, conn, credential


MAX_BODY=64*1024*1024
MAX_EVENT=16*1024*1024

TRANSPORT=(OSError,http.client.HTTPException)
ALLOWED=("/v1/responses","/v1/responses/compact","/v1/responses/input_tokens")
FORWARD={"user-agent","originator","accept","content-type","accept-language","openai-beta",
         "session-id","thread-id","conversation-id","x-client-request-id","x-request-id",
         "x-openai-internal-codex-responses-lite"}


class Stop(Exception):
    def __init__(self,message,status=400):
        self.message=message
        self.status=status


def choose(reg,body,headers=None):
    if not isinstance(body,dict):
        raise Stop("无效请求")
    selected=reg.resolve(body.get("model"))
    if not selected:
        raise Stop("请在模型列表重新选择“模型 · 渠道”。未指定渠道或该选项已下架。")
    channel,model=selected
    reasoning=body.get("reasoning") or {}
    if not isinstance(reasoning,dict):
        raise Stop("推理参数无效")
    effort=reasoning.get("effort",body.get("reasoning_effort")) or "default"
    if not isinstance(effort,str) or not re.fullmatch("[a-z0-9_-]{1,32}",effort):
        raise Stop("推理等级无效")
    return channel, model, effort


def headers_for(incoming,c):
    result={k:v for k,v in incoming.items() if k.lower() in FORWARD or k.lower().startswith("x-codex-")}
    result["Authorization"]="Bearer "+credential(c)
    result["Accept-Encoding"]="identity"
    if "content-type" not in result:
        result["Content-Type"]="application/json"
    return result


def send(c,path,headers,body,model):
    data=body if body["model"]==model else {**body,"model":model}
    payload=json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
    connection=conn(c,timeout=15)
    try:
        targets=headers_for(headers,c)
        try:
            connection.connect()
        except ssl.SSLError:
            raise Failed("tls") from None
        except TRANSPORT:
            raise Failed("network") from None
        if connection.sock:
            connection.sock.settimeout(3600)
        connection.request("POST",urlsplit(c["base_url"]).path.rstrip("/")+path[3:],payload,targets)
        return connection,connection.getresponse()
    except BaseException:
        connection.close()
        raise


def run(reg,path,headers,body,reply,transport=send,sleep=time.sleep):
    """One explicit selection, one attempt. Never choose another provider."""
    if path not in ALLOWED:
        raise Stop("不支持该端点",404)
    if isinstance(body,dict) and body.get("background"):
        raise Stop("不支持异步任务")
    with reg.lock:
        reg.reload()
        c,model,effort=choose(reg,body,headers)
        if not reg.active:
            raise Stop("手选渠道已停用。")
        entry=reg.entries[c["id"]]
        if not entry.get("ok") and entry.get("error") in ("401","403","tls","missing_key"):
            raise Stop("渠道鉴权或证书异常，请先更新该渠道目录。")
    connection=None
    try:
        connection,response=transport(c,path,{k.lower():v for k,v in headers.items()},body,model)
        if response.status!=200:
            code=str(response.status)
            reg.record(c,model,code)
            if code in ("404","410"):
                reg.refresh(only=c["id"],force=True)
            raise Stop(f"{c['name']} 的 {model} 返回 {code}，未切换渠道。请手动选择其他选项或重试。")
        outcome=reply(response,model,effort)
        code=("success" if outcome.get("matched") else "unverified") if outcome.get("complete") else "interrupted"
        reg.record(c,model,code)
    except Failed:
        reg.record(c,model,"connection_failed")
        raise Stop(f"{c['name']} 无法连接或缺少凭据，未切换渠道。") from None
    except TRANSPORT:
        reg.record(c,model,"uncertain")
        raise Stop(f"{c['name']} 请求中断，未重发，未切换渠道。") from None
    finally:
        if connection:
            connection.close()


class Observation:
    def __init__(self,model,effort):
        self.model=model
        self.effort=effort
        self.complete=False
        self.matched=False
        self.tool=False
        self.delta=False

    def observe(self,chunk):
        try:
            if chunk.startswith(b"data:"):
                chunk=chunk[5:].strip()
            if not chunk.startswith(b"{"):
                return
            event=json.loads(chunk)
            kind=event.get("type")
            if kind=="response.function_call_arguments.delta":
                self.delta=True
            if kind=="response.completed" or event.get("object")=="response":
                result=event.get("response",event)
                self.complete=result.get("status")=="completed"
                actual=(result.get("reasoning") or {}).get("effort")
                self.matched=result.get("model")==self.model and (self.effort=="default" or actual==self.effort)
                self.tool=self.delta and any(x.get("type")=="function_call" for x in result.get("output",[]))
        except (ValueError,TypeError,AttributeError,RecursionError):
            return

    def result(self):
        return dict(complete=self.complete,matched=self.matched,tool_stream=self.tool)
