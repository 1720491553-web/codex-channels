"""Loopback-only Responses proxy. No client identity changes and no stream replay."""
from __future__ import annotations
import copy
import hmac
import http.client
import json
import ssl
import threading
import time
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from .catalog import catalog, connect, endpoint, etag, local_id
from .storage import Lease, atomic

RETRY = {408, 429, 500, 502, 503, 504}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailer", "transfer-encoding", "upgrade"}
PATHS = {"/v1/responses", "/v1/responses/compact", "/v1/responses/input_tokens"}
MAX_BODY = 64 * 1024 * 1024
DEFAULT_RETRY = dict(max_retries=3, base_delay_ms=500, max_delay_ms=30000, timeout_seconds=60)


class RouteError(Exception):
    def __init__(self, message, status=400):
        self.status, self.message = status, message


def replace_model(raw, new):
    text = raw.decode("utf-8")
    body = json.loads(text)
    if not isinstance(body, dict) or not isinstance(body.get("model"), str):
        raise RouteError("请先选择模型与渠道")
    decoder = json.JSONDecoder()
    def whitespace(i):
        while i < len(text) and text[i] in " \r\n\t":
            i += 1
        return i
    i, matches = whitespace(0) + 1, []
    while True:
        i = whitespace(i)
        if text[i] == "}":
            break
        key, end = decoder.raw_decode(text, i)
        i = whitespace(whitespace(end) + 1)
        _, end = decoder.raw_decode(text, i)
        if key == "model":
            matches.append((i, end))
        i = whitespace(end)
        if text[i] == "}":
            break
        i += 1
    if len(matches) != 1:
        raise RouteError("请求不可包含重复的 model 字段")
    start, end = matches[0]
    return (text[:start] + json.dumps(new, ensure_ascii=False) + text[end:]).encode(), body


def backoff(policy, attempt, retry_after=None):
    delay = policy["base_delay_ms"] / 1000 * 2 ** attempt
    if retry_after:
        try:
            value = retry_after.strip()
            delay = int(value) if value.isascii() and value.isdigit() else max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return min(max(0, delay), policy["max_delay_ms"] / 1000)


def retry_policy(value):
    result = DEFAULT_RETRY.copy()
    for key, upper in (("max_retries", 10), ("base_delay_ms", 300000), ("max_delay_ms", 300000), ("timeout_seconds", 3600)):
        n = value.get(key)
        if type(n) is int and 0 <= n <= upper and (key != "timeout_seconds" or n > 0):
            result[key] = n
    return result


class Gateway:
    def __init__(self, store, credentials, token, allow_mock=False, sleep=time.sleep):
        self.store, self.credentials, self.token = store, credentials, token
        self.allow_mock, self.sleep = allow_mock, sleep
        self.server = self.thread = self.lease = None
        self.current = "空闲"

    def start(self, port=17861):
        if self.server:
            return self.server.server_port
        self.lease = Lease(self.store.root, "gateway")
        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError:
            self.lease.close()
            self.lease = None
            raise RuntimeError(f"本地端口 {port} 已占用，请停止占用程序或更换端口后重新应用配置。") from None
        self.server.daemon_threads = True
        self.server.gateway = self
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.08,), daemon=True)
        self.thread.start()
        self.write_catalog()
        return self.server.server_port

    def write_catalog(self):
        value = catalog(self.store.get("channels", []))
        atomic(self.store.root / "models.json", json.dumps(value, ensure_ascii=False).encode())
        return value

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)
            self.server = None
        if self.lease:
            self.lease.close()
            self.lease = None

    def select(self, slug):
        matches = [(c, m) for c in self.store.get("channels", []) if c.get("enabled", True)
                   for m in c.get("models", []) if local_id(c["id"], m["id"]) == slug]
        if len(matches) != 1:
            raise RouteError("该模型或渠道不存在、已停用或已下架，请重新选择。")
        return copy.deepcopy(matches[0])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CodexGateway"
    sys_version = ""

    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(30)
        self.committed = False

    @property
    def gateway(self):
        return self.server.gateway

    def authorized(self):
        return self.client_address[0] == "127.0.0.1" and not self.headers.get("Origin") and hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), ("Bearer " + self.gateway.token).encode())

    def answer(self, status, data):
        if self.committed:
            self.close_connection = True
            return
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.committed = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def handle_one_request(self):
        self.committed = False
        return super().handle_one_request()

    def do_GET(self):
        if not self.authorized():
            return self.answer(403, {"error": {"message": "本地网关认证失败"}})
        if urlsplit(self.path).path != "/v1/models":
            return self.answer(404, {"error": {"message": "未知端点"}})
        value = self.gateway.write_catalog()
        self.answer(200, value)

    def do_POST(self):
        try:
            if not self.authorized():
                raise RouteError("本地网关认证失败", 403)
            if self.path not in PATHS or self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding", "identity") != "identity":
                raise RouteError("不支持该请求端点或编码")
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not 0 < int(lengths[0]) <= MAX_BODY:
                raise RouteError("请求长度无效", 413)
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise RouteError("请求传输中断")
            body = json.loads(raw)
            if not isinstance(body, dict) or body.get("background"):
                raise RouteError("不支持异步请求")
            channel, model = self.gateway.select(body.get("model"))
            payload, body = replace_model(raw, model["id"])
            reasoning = body.get("reasoning") or {}
            if not isinstance(reasoning, dict):
                raise RouteError("推理参数无效")
            effort = reasoning.get("effort", body.get("reasoning_effort", "default"))
            if not isinstance(effort, str) or len(effort) > 32:
                raise RouteError("推理档位无效")
            self.proxy(channel, model, body["model"], effort, payload)
        except RouteError as exc:
            self.close_connection = True
            self.answer(exc.status, {"error": {"type": "gateway_error", "message": exc.message}})
        except (ValueError, KeyError, TypeError, UnicodeError):
            self.answer(400, {"error": {"message": "请求数据或渠道配置无效"}})
        except (OSError, http.client.HTTPException):
            self.close_connection = True
        except Exception:
            self.answer(500, {"error": {"message": "本地网关内部错误，请检查状态"}})

    def proxy(self, channel, model, slug, effort, payload):
        g = self.gateway
        policy = retry_policy(g.store.get("retry", {}))
        for attempt in range(policy["max_retries"] + 1):
            fresh, _ = g.select(slug)
            if fresh["base_url"] != channel["base_url"]:
                raise RouteError("渠道地址已变化，本次请求已停止")
            key = g.credentials.get(channel["id"])
            if not key:
                raise RouteError("系统凭据库中没有该渠道的 API Key", 401)
            connection = response = None
            retry, after, code = False, None, "unknown"
            try:
                try:
                    u = endpoint(channel["base_url"], g.allow_mock)
                    connection = connect(channel["base_url"], policy["timeout_seconds"], g.allow_mock)
                    route = u.path.rstrip("/") + self.path[3:]
                    connection.putrequest("POST", route, skip_host=True, skip_accept_encoding=True)
                    blocked = HOP | {"authorization", "host", "content-length"} | {x.strip().lower() for x in self.headers.get("Connection", "").split(",")}
                    for k, v in self.headers.raw_items():
                        if k.lower() not in blocked:
                            connection.putheader(k, v)
                    connection.putheader("Host", u.netloc)
                    connection.putheader("Authorization", "Bearer " + key)
                    connection.putheader("Content-Length", str(len(payload)))
                    connection.endheaders(payload)
                    response = connection.getresponse()
                    code = str(response.status)
                    if response.status == 200:
                        first = response.read(1)
                        if not first:
                            raise ConnectionResetError()
                    else:
                        retry = response.status in RETRY
                        after = response.getheader("Retry-After") if response.status == 429 else None
                except ssl.SSLError:
                    code, retry = "TLS 证书验证失败", False
                except (OSError, http.client.HTTPException) as exc:
                    code = "timeout" if isinstance(exc, TimeoutError) else "connection_interrupted"
                    retry = True
                else:
                    if response.status == 200:
                        g.current = channel["name"] + " / " + model["id"] + " / " + effort
                        # Commit once. Nothing after this point may enter a retry path.
                        self.committed = True
                        self.send_response_only(response.status, response.reason)
                        blocked = HOP | {"content-length"} | {x.strip().lower() for x in response.getheader("Connection", "").split(",")}
                        for k, v in response.getheaders():
                            if k.lower() not in blocked:
                                self.send_header(k, v)
                        self.send_header("Connection", "close")
                        self.end_headers()
                        self.close_connection = True
                        try:
                            self.wfile.write(first)
                            self.wfile.flush()
                            while True:
                                data = response.read1(65536)
                                if not data:
                                    break
                                self.wfile.write(data)
                                self.wfile.flush()
                            if response.length not in (None, 0):
                                raise ConnectionResetError()
                        except (OSError, http.client.HTTPException):
                            g.store.event(channel["id"], model["id"], effort, "interrupted", "输出已开始；连接中断；未重放")
                            return
                        g.store.event(channel["id"], model["id"], effort, "success", "转发完成")
                        return
            finally:
                if response is not None:
                    response.close()
                if connection is not None:
                    connection.close()
            if not retry or attempt == policy["max_retries"]:
                message = f"{channel['name']} / {model['id']} / {effort}：{code}；"
                message += f"同渠道重试已耗尽（{attempt} 次），未切换渠道、模型或档位" if retry else "该错误不可重试"
                g.store.event(channel["id"], model["id"], effort, "exhausted" if retry else "error", code)
                raise RouteError(message, 502 if retry else response.status if response is not None else 502)
            delay = backoff(policy, attempt, after)
            g.current = f"{channel['name']} / {model['id']} / {effort} · 重试 {attempt + 1}，等待 {delay:.2f}s"
            g.store.event(channel["id"], model["id"], effort, "retry", f"{code}; attempt={attempt + 1}; delay={delay:.3f}s")
            g.sleep(delay)
