"""Explicit offline mode, available in development and packaged applications."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .catalog import EFFORTS


class MockCredentials:
    def __init__(self):
        self.values = {}

    def get(self, channel):
        return self.values.get(channel, 'OFFLINE-MOCK-KEY')

    def set(self, channel, value):
        self.values[channel] = value


    def delete(self, channel):
        self.values.pop(channel, None)


class MockRuntime:
    def __init__(self, store):
        self.store = store
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'data':[{'id':'gpt-6.3-astra'}]}).encode())

            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                sequence = store.get('mock_faults', [])
                code = sequence.pop(0) if sequence else 200
                store.set('mock_faults', sequence)
                if code=="partial":
                    self.send_response(200)
                    self.send_header("Content-Type","text/event-stream")
                    self.send_header("Content-Length","4096")
                    self.end_headers()
                    self.wfile.write(b"data: partial\n\n")
                    return
                self.send_response(code)
                self.send_header('Content-Type', 'text/event-stream')
                if code == 429:
                    self.send_header('Retry-After', '1')
                self.end_headers()
                if code == 200:
                    data = json.loads(raw)
                    self.wfile.write(('data: '+json.dumps({'type':'response.completed','response':{'status':'completed','model':data['model'],'reasoning':data.get('reasoning',{}),'output':[]}})+'\n\n').encode())
        self.server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}/v1'
        channels=[]
        for cid, name in [('offline-alpha','模拟渠道 A'),('offline-beta','模拟渠道 B')]:
            channels.append(dict(id=cid,name=name,base_url=f'http://127.0.0.1:{self.server.server_port}/v1',enabled=True,
                status='离线目录',models=[dict(id='gpt-6.3-astra',alias='GPT 6.3 Astra',efforts=EFFORTS)]))
        channels[0]['models'].extend([
            dict(id='gpt-6.1-sol',alias='GPT 6.1 Sol',efforts=EFFORTS[:-1]),
            dict(id='gpt-5.5',alias='GPT 5.5',efforts=EFFORTS[:4])])
        store.set('channels',channels)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
