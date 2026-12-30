"""Install only a new local provider, its stdio companion and a generated catalog. Reversible."""
from pathlib import Path
import argparse
import json
import os
import re
import secrets
import copy
import socket
import sys
import tomllib
from native import router_root,commit_config,LOCAL, MANUAL, Registry, HOST, providers, read_json, put
from policy import check


def quote(value):
    return json.dumps(str(value), ensure_ascii=False)


def replace_main(text,key,value):
    lines=text.splitlines(keepends=True)
    for i,line in enumerate(lines):
        if line.lstrip().startswith("["):
            break
        match=re.fullmatch(r'(\s*'+re.escape(key)+r'''\s*=\s*)(?:'[^']*'|"(?:[^"\\]|\\.)*")([ \t]*(?:#.*)?)(\r?\n)?''',line)
        if match:
            lines[i]=match[1]+quote(value)+match[2]+(match[3] or "")
            return "".join(lines)
    raise ValueError("缺少可安全更新的根字段 "+key)


def available():
    with socket.socket() as s:
        s.bind((HOST,0))
        return s.getsockname()[1]


def remove_block(text,version):
    marker="codex-channels v"+str(version)
    result,n=re.subn(r"(?ms)^# BEGIN "+marker+r"\r?\n.*?^# END "+marker+r"[ \t]*(?:\r?\n|\Z)","",text,count=1)
    check(n==1,"没有找到完整的插件配置段，保留原文件")
    return result


def remove_root(text,key):
    lines=text.splitlines(keepends=True)
    for i,line in enumerate(lines):
        if line.lstrip().startswith("["):
            break
        if re.match(r"^\s*"+key+r"\s*=",line):
            del lines[i]
            return "".join(lines)
    raise ValueError("没有找到根设置 "+key)


def without_plugin(cfg,name):
    other=copy.deepcopy(cfg)
    for key in ("model","model_catalog_json","model_provider"):
        other.pop(key,None)
    for group in ("model_providers","mcp_servers"):
        other.get(group,{}).pop(name,None)
        if not other.get(group):
            other.pop(group,None)
    return other


def commit(home,root,raw,text):
    temp=root/("pending-"+secrets.token_hex(5)+".toml")
    try:
        temp.write_bytes((b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"")+text.encode("utf8"))
        commit_config(temp,home/"config.toml",raw)
    finally:
        temp.unlink(missing_ok=True)


def configure(home,script=None,port=None,version="0.180.0",fetch=None):
    home=Path(home).resolve()
    raw=(home/"config.toml").read_bytes()
    text=raw.decode("utf-8-sig")
    cfg=tomllib.loads(text)
    check(MANUAL not in cfg.get("model_providers",{}) and MANUAL not in cfg.get("mcp_servers",{}),
          "已安装手选服务，请查看状态")
    check(cfg.get("model_provider") in cfg.get("model_providers",{}),"需已有自定义渠道")
    check(cfg.get("features",{}).get("api_key_model_discovery") is not False,"需开启 API 模型发现")
    root=router_root(home)
    root.mkdir(parents=True,exist_ok=True)
    backup=root/"before-manual.toml"
    check(not backup.exists(),"已有手选备份，拒绝覆盖")
    upgrade=cfg.get("model_provider")==LOCAL
    if upgrade:
        text=remove_block(text,2)
        previous=Path(cfg["model_catalog_json"]).parent
        direct=tomllib.loads((previous/"before-routing.toml").read_text(encoding="utf-8-sig"))
        original=previous/"base-models.json"
        old_state=read_json(previous/"registry.json",{})
    else:
        direct=cfg
        original=Path(cfg["model_catalog_json"])
        old_state={}
    catalog=read_json(original)
    check(isinstance(catalog.get("models"),list) and bool(catalog["models"]),"原目录无效")
    put(root/"base-models.json",catalog)
    put(root/"settings.json",dict(mode="manual",version=version,original_catalog=direct["model_catalog_json"],
                                  original_provider=direct["model_provider"],original_model=direct.get("model"),daily_limit=0))
    reg=Registry(home)
    if old_state:
        reg.state["bindings"].update(old_state.get("bindings",{}))
        reg.reload()
        for cid,entry in reg.entries.items():
            old=old_state.get("entries",{}).get(cid,{})
            if old.get("identity")==entry["identity"]:
                entry["facts"]=old.get("facts",{})
                entry["last_success"]=old.get("at")
    result=reg.refresh(force=True,fetch=fetch)
    current=cfg.get("model")
    same=[x for x in result["models"] if x["model"]==current]
    chosen=next((x["slug"] for x in same if x["provider"]==cfg["model_provider"]),None)
    if not chosen and len(same)==1:
        chosen=same[0]["slug"]
    if not chosen:
        chosen="select-model-and-provider"
    port=port or available()
    script=Path(script or Path(__file__).with_name("bridge.py")).resolve()
    check(script.is_file(),"找不到本机适配器")
    local=f"http://{HOST}:{port}/v1"
    ending="\r\n" if "\r\n" in text else "\n"
    lines=[
        "# BEGIN codex-channels v3", "[model_providers.codex_picker]",
        'name = "手动选择渠道"', "base_url = "+quote(local),
        "model_catalog_url = "+quote(local+"/models"), 'wire_api = "responses"',
        "experimental_bearer_token = "+quote(secrets.token_urlsafe(36)),
        "supports_websockets = false","request_max_retries = 0","stream_max_retries = 0",
        "stream_idle_timeout_ms = 3600000", "",
        "[mcp_servers.codex_picker]","command = "+quote(Path(sys.executable).resolve()),
        "args = "+json.dumps(["-B","-E","-s",str(script),"mcp","--home",str(home)],ensure_ascii=False),
        "env_vars = "+json.dumps(sorted({r["env"] for r in reg.rows.values()})),
        "startup_timeout_sec = 20","required = true",
        "# END codex-channels v3", ""]
    text=replace_main(text,"model_provider",MANUAL)
    text=replace_main(text,"model",chosen)
    text=remove_root(text,"model_catalog_json")
    text+=ending+ending.join(lines)
    new=tomllib.loads(text)
    check(without_plugin(cfg,LOCAL if upgrade else MANUAL)==without_plugin(new,MANUAL),
          "检测到无关配置变化，已取消")
    with backup.open("xb") as f:
        f.write(raw)
    try:
        commit(home,root,raw,text)
    except BaseException:
        backup.rename(root/("unapplied-"+secrets.token_hex(4)+".toml"))
        raise
    reg.reload()
    reg.publish()
    return port


def rollback(home):
    home=Path(home).resolve()
    root=router_root(home)
    settings=read_json(root/"settings.json")
    raw=(home/"config.toml").read_bytes()
    text=raw.decode("utf-8-sig")
    cfg=tomllib.loads(text)
    if MANUAL not in cfg.get("model_providers",{}):
        return
    text=remove_block(text,3)
    options=[k for k in cfg["model_providers"] if k not in (LOCAL,MANUAL)]
    check(options,"没有可用直连渠道，保留设置")
    selected=cfg.get("model","")
    model,separator,cid=selected.rpartition("__via__")
    if cfg.get("model_provider")==MANUAL:
        default=settings["original_provider"]
        if default not in options:
            default=cid if cid in options else options[0]
        text=replace_main(text,"model_provider",default)
        if separator or selected=="select-model-and-provider":
            text=replace_main(text,"model",settings["original_model"] or model)
    if "model_catalog_json" not in cfg:
        text="model_catalog_json = "+quote(settings["original_catalog"])+"\n"+text
    check(without_plugin(tomllib.loads(text),MANUAL)==without_plugin(cfg,MANUAL),"存在其他修改，保留设置")
    commit(home,root,raw,text)
    (root/"before-manual.toml").rename(root/("previous-"+secrets.token_hex(4)+".toml"))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("enable","rollback"))
    parser.add_argument("--home",type=Path,default=Path(os.getenv("CODEX_HOME") or Path.home()/".codex"))
    args=parser.parse_args()
    if args.action=="enable":
        configure(args.home)
        print("已安装手选服务。请重新加载 Codex。")
    else:
        rollback(args.home)
        print("已恢复直连，已保留渠道增删。")
