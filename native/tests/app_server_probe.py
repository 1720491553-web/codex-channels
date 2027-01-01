"""Offline acceptance: official process -> gateway -> loopback Responses mock."""
import json, os, threading, tempfile, subprocess, sys
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from codex_desktop.gateway import Gateway, Handler
from codex_desktop.mock_runtime import MockCredentials
from codex_desktop.catalog import EFFORTS
from codex_desktop.storage import Store
from codex_desktop.configuration import ConfigManager
requested=sys.argv[1] if len(sys.argv)>1 else "high"
assert requested in EFFORTS
received=[]
incoming=[]
proxy=Handler.proxy
def capture(self, channel, model, slug, effort, payload):
    incoming.append((slug,effort,self.headers.get("user-agent"),self.headers.get("originator"),self.headers.get("session-id")))
    return proxy(self,channel,model,slug,effort,payload)
Handler.proxy=capture
class Upstream(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.headers.get("Authorization")=="Bearer OFFLINE-MOCK-KEY"
        received.append((body.get("model"),body.get("reasoning",{}).get("effort"),self.headers.get('user-agent'),self.headers.get('originator'),self.headers.get('session-id')))
        if len(received)==1:
            self.send_response(502)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        def emit(kind,**detail):
            self.wfile.write(('event: '+kind+'\ndata: '+json.dumps(dict(type=kind,**detail))+'\n\n').encode())
            self.wfile.flush()
        emit("response.created",response={"id":"resp_1","status":"in_progress","output":[]})
        item={"type":"message","id":"msg_1","role":"assistant","content":[{"type":"output_text","text":"LOCAL_MOCK_OK","annotations":[]}],"status":"completed"}
        emit("response.output_item.added",output_index=0,item={**item,'status':'in_progress','content':[]})
        emit("response.output_text.delta",item_id="msg_1",content_index=0,output_index=0,delta="LOCAL_MOCK_OK")
        emit("response.output_item.done",output_index=0,item=item)
        emit("response.completed",response={"id":"resp_1","status":"completed","output":[item],"usage":{"input_tokens":2,"output_tokens":2,"total_tokens":4}})
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    home=root/'codex'
    cwd=root/'workspace'
    cwd.mkdir()
    st=Store(root/'suite')
    mock=ThreadingHTTPServer(('127.0.0.1',0),Upstream)
    threading.Thread(target=mock.serve_forever,daemon=True).start()
    route='gpt-6.3-astra__via__offline-alpha'
    st.set('channels',[dict(id=cid,name=cid,enabled=True,base_url='http://127.0.0.1:'+str(mock.server_port)+'/v1',models=[dict(id='gpt-6.3-astra',alias='GPT 6.3 Astra',efforts=EFFORTS)]) for cid in ['offline-alpha','offline-beta']])
    gw=Gateway(st,MockCredentials(),'local-test-token',True)
    port=gw.start(0)
    cfg=ConfigManager(st,home)
    cfg.apply(port,gw.token,route,requested)
    env={k:v for k,v in os.environ.items() if 'KEY' not in k and 'TOKEN' not in k and not k.startswith(('CODEX_','OPENAI_'))}
    env.update(CODEX_HOME=str(home),CODEX_DISABLE_ANALYTICS='1',HTTPS_PROXY='http://127.0.0.1:1',HTTP_PROXY='http://127.0.0.1:1', NO_PROXY='localhost,127.0.0.1')
    cli=subprocess.Popen(['codex','app-server','--listen','stdio://'],cwd=cwd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    timer=threading.Timer(35,cli.kill)
    timer.start()
    def send(method,params,n=None):
        cli.stdin.write(json.dumps({'method':method,'params':params,**({'id':n} if n else {})})+'\n')
        cli.stdin.flush()
        if n:
            for line in cli.stdout:
                v=json.loads(line)
                if v.get('id')==n:
                    if 'error' in v:raise RuntimeError(str(v['error'])[:160])
                    return v['result']
            raise RuntimeError('app-server closed')
    try:
        init=send('initialize',{'clientInfo':{'name':'codex_remote','title':'Codex 远程','version':'2.0.0'},'capabilities':{}},1)
        send('initialized',{})
        print(init['userAgent'])
        models=send('model/list',{'includeHidden':True},2)['data']
        assert len(models)==2
        for model in models:
            assert [v['reasoningEffort'] for v in model['supportedReasoningEfforts']]==EFFORTS
        print('2 x 7 model levels OK')
        thread=send('thread/start',{'model':route,'modelProvider':'codex_suite','cwd':str(cwd),'approvalPolicy':'never','sandbox':'read-only','ephemeral':True},3)
        assert thread['modelProvider']=='codex_suite' and thread['model']==route
        send('turn/start',{'threadId':thread['thread']['id'],'input':[{'type':'text','text':'local test','text_elements':[]}],'model':route,'effort':requested},4)
        ok=False
        for line in cli.stdout:
            evt=json.loads(line)
            if evt.get('method')=='turn/completed':
                turn=evt['params']['turn']
                ok=turn['status']=='completed'
                if not ok: print(str(turn.get('error'))[:150])
                break
        print('attempts',len(received),'gateway events',[row[4] for row in st.events()])
        assert ok and len(received)==2
        assert received[0]==received[1]
        mid,effort,ua,origin,session=received[0]
        assert thread['reasoningEffort']==requested
        assert len(incoming)==1 and incoming[0][0]==route
        print("choice",requested,"official client",incoming[0][1],"mock",mid,effort,"session present",bool(session))
        assert mid=='gpt-6.3-astra'
        assert incoming[0][1:]==received[0][1:] and session
        if effort!=requested:print("NOTE: official wire representation differs from selected mode")
        assert ua==init["userAgent"] and origin=='codex_remote'
    finally:
        timer.cancel()
        if cli.poll() is None:cli.kill()
        cli.wait()
        gw.stop()
        mock.shutdown()
        mock.server_close()
        cfg.rollback()
        st.close()
