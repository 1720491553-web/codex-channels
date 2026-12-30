"""Local-only Codex adapter. Started via stdio with Codex, not a system service."""
import argparse
import hmac
import http.client
import json
import os
from pathlib import Path
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit

from native import router_root,Registry, MANUAL as LOCAL, HOST, toml, read_json
from route import MAX_BODY,MAX_EVENT,ALLOWED,Observation,Stop,run


def local_config(home):
    cfg=toml(home)
    p=cfg["model_providers"][LOCAL]
    url=urlsplit(p["base_url"])
    token=p["experimental_bearer_token"]
    if url.hostname!=HOST or not url.port or len(token)<32 or url.scheme!="http":
        raise ValueError("本机入口配置错误")
    return url.port,token


def query(home,path="/health",timeout=3):
    port,secret=local_config(home)
    link=http.client.HTTPConnection(HOST,port,timeout=timeout)
    try:
        link.request("GET",path,headers={"Authorization":"Bearer "+secret})
        res=link.getresponse()
        if res.status!=200:
            raise ValueError("本机入口未就绪")
        return json.loads(res.read(4194304))
    finally:
        link.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="CodexChannels"
    sys_version=""

    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)
        self.started=False

    def answer(self,data,status=200,tag=None):
        if self.started:
            self.close_connection=True
            return
        self.started=True
        raw=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        if status>=400:
            self.send_header("x-models-etag",self.server.reg.tag)
        if tag:
            self.send_header("ETag",tag)
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(raw)

    def reject(self,message,status):
        self.answer({"error":{"message":message,"type":"local_route_error","code":"codex_channels"}},status)

    def permitted(self):
        auth=self.headers.get("authorization","")
        return (self.client_address[0]==HOST and self.headers.get("host")==f"{HOST}:{self.server.server_port}"
                and not self.headers.get("Origin") and
                hmac.compare_digest(auth.encode(),"Bearer ".encode()+self.server.secret.encode()))

    def do_GET(self):
        if not self.permitted():
            return self.reject("仅限本机 Codex",403)
        reg=self.server.reg
        path=urlsplit(self.path).path
        if path=="/health":
            return self.answer(dict(service=LOCAL,version=3,mode="manual",watcher=self.server.watcher.is_alive(),
                                    current=reg.active,providers=list(reg.rows),sync_error=self.server.problem))
        if path=="/status":
            return self.answer(reg.report)
        if path=="/v1/models":
            with reg.lock:
                catalog,tag=reg.catalog,reg.tag
            return self.answer(catalog,tag=tag)
        return self.reject("未知资源",404)

    def do_POST(self):
        if not self.permitted():
            return self.reject("仅限本机 Codex",403)
        if self.path not in ALLOWED or self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding","identity")!="identity":
            return self.reject("仅支持普通 JSON Responses 请求",400)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=MAX_BODY:
                raise Stop("请求长度无效或超过 64 MiB",413)
            raw=self.rfile.read(size)
            if len(raw)!=size:
                raise Stop("请求传输不完整")
            body=json.loads(raw)
            run(self.server.reg,self.path,dict(self.headers),body,self.relay)
        except Stop as exc:
            self.reject(exc.message,exc.status)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            self.reject("请求或渠道配置格式无效",400)
        except (OSError,http.client.HTTPException):
            self.reject("连接中断，已停止重发，请检查断点",400)
        except Exception as exc:
            self.server.problem=type(exc).__name__
            self.reject("本机路由异常，请检查状态",400)

    def relay(self,response,model,effort):
        content=response.getheader("Content-Type","application/json")
        if not content.lower().startswith(("application/json","text/event-stream")):
            raise Stop("上游未返回 Responses 数据")
        observation=Observation(model,effort)
        self.started=True
        self.send_response(200)
        self.send_header("x-models-etag",self.server.reg.tag)
        for k,v in response.getheaders():
            if k.lower() in ("content-type","x-request-id","openai-processing-ms","openai-version") or k.lower().startswith(("x-codex-","x-ratelimit-")):
                self.send_header(k,v)
        self.send_header("Connection","close")
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.close_connection=True
        if content.lower().startswith("text/event-stream"):
            while True:
                data=response.readline(MAX_EVENT+1)
                if not data or len(data)>MAX_EVENT:
                    break
                observation.observe(data)
                self.wfile.write(data)
                self.wfile.flush()
        else:
            data=response.read(MAX_BODY+1)
            if len(data)>MAX_BODY:
                raise Stop("上游响应过大")
            observation.observe(data)
            self.wfile.write(data)
        return observation.result()


class Adapter(ThreadingHTTPServer):
    allow_reuse_address=False
    daemon_threads=True

    def __init__(self,home):
        port,self.secret=local_config(home)
        self.problem=None
        self.done=threading.Event()
        self.reg=Registry(home)
        super().__init__((HOST,port),Handler)
        self.reg.publish()
        self.watcher=threading.Thread(target=self.monitor,daemon=True)
        self.watcher.start()

    def handle_error(self,*args):
        self.problem="client_disconnected"

    def monitor(self):
        prev=None
        then=0
        while not self.done.is_set():
            try:
                home=self.reg.home
                files=[home/"config.toml",self.reg.root/"settings.json",self.reg.root/"refresh.flag"]
                stamp=tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in files)
                if stamp!=prev or time.monotonic()-then>15:
                    if toml(home).get("model_provider")!=LOCAL:
                        self.reg.reload()
                        self.done.wait(3)
                        continue
                    self.reg.reload()
                    self.reg.publish()
                    self.reg.refresh(force=bool(stamp[-1] and (not prev or prev[-1]!=stamp[-1])))
                    from native import refresh_mcp_env
                    refresh_mcp_env(home)
                    if stamp[-1]:
                        files[-1].unlink(missing_ok=True)
                    prev=stamp
                    then=time.monotonic()
                    self.problem=None
            except Exception as error:
                self.problem=type(error).__name__
            self.done.wait(3)

    def server_close(self):
        self.done.set()
        super().server_close()


def own(home):
    try:
        adapter=Adapter(home)
    except OSError:
        if query(home).get("service")!=LOCAL:
            raise RuntimeError("本地端口被占用")
        return None
    threading.Thread(target=adapter.serve_forever,daemon=True).start()
    return adapter


def mcp(home):
    end=threading.Event()
    owned=[own(home)]
    def recover():
        while not end.wait(1):
            if owned[0] is None:
                try:
                    if query(home).get("service")==LOCAL:
                        continue
                except Exception:
                    pass
                try:
                    owned[0]=own(home)
                except Exception:
                    pass
    threading.Thread(target=recover,daemon=True).start()
    try:
        for raw in sys.stdin.buffer:
            try:
                msg=json.loads(raw)
                if "id" not in msg:
                    continue
                method=msg.get("method")
                params=msg.get("params",{})
                response={"jsonrpc":"2.0","id":msg["id"]}
                if method=="initialize":
                    result={"protocolVersion":params.get("protocolVersion","2025-06-18"),
                            "capabilities":{"tools":{}},"serverInfo":{"name":LOCAL,"version":"3.0.0"}}
                elif method=="tools/list":
                    result={"tools":[{"name":"channel_status","description":"查看手选渠道及当前可选模型、目录同步状态。",
                         "inputSchema":{"type":"object","properties":{},"additionalProperties":False},
                         "annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False}}]}
                elif method=="tools/call" and params.get("name")=="channel_status":
                    result={"content":[{"type":"text","text":json.dumps(query(home,"/status"),ensure_ascii=False)}]}
                elif method in ("resources/list","resources/templates/list","prompts/list","ping"):
                    result={"resources/list":{"resources":[]},"resources/templates/list":{"resourceTemplates":[]},
                            "prompts/list":{"prompts":[]},"ping":{}}[method]
                else:
                    result=None
                    response["error"]={"code":-32601,"message":"Unknown method"}
                if result is not None:
                    response["result"]=result
            except Exception:
                response={"jsonrpc":"2.0","id":None,"error":{"code":-32603,"message":"Local status unavailable"}}
            print(json.dumps(response),flush=True)
    finally:
        end.set()
        if owned[0]:
            owned[0].shutdown()
            owned[0].server_close()


def main():
    p=argparse.ArgumentParser()
    p.add_argument("command",choices=("mcp","serve","status","health","refresh","offline","sync"))
    p.add_argument("--home",type=Path,default=Path(os.getenv("CODEX_HOME") or Path.home()/".codex"))
    a=p.parse_args()
    home=a.home.resolve()
    if a.command=="mcp":
        return mcp(home)
    if a.command=="serve":
        with Adapter(home) as adapter:
            return adapter.serve_forever()
    if a.command=="offline":
        result=read_json(router_root(home)/"status.json",{})
    elif a.command=="refresh":
        query(home)
        (router_root(home)/"refresh.flag").touch()
        result={"queued":True}
    elif a.command=="sync":
        try:
            query(home)
        except (OSError,ValueError,KeyError):
            result=Registry(home).refresh(force=True)
        else:
            raise ValueError("运行时请使用 refresh")
    else:
        result=query(home,"/"+a.command)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf8")
    try:
        main()
    except Exception as error:
        if sys.stderr:
            print("本地服务未启动或配置无效",type(error).__name__,file=sys.stderr)
        sys.exit(1)
