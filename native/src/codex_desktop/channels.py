"""Channel selection, scoped edits, simulation and gateway diagnostics."""
import copy
import http.client
import json
import secrets
import uuid
from pathlib import Path
from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, Signal, Slot, QTimer
from PySide6.QtWidgets import (QWidget, QComboBox, QSpinBox, QCheckBox, QLineEdit, QHeaderView,
    QDialog, QButtonGroup,  QSizePolicy)
from .design import (confirm, Editor, Banner, Page, Notice, button, label, symbol, col, row, field, frame,
                     heading, table, fill, separator, named)
from .catalog import EFFORTS, KNOWN, local_id, endpoint, refresh, valid_id
from .configuration import ConfigManager
from .gateway import Gateway, DEFAULT_RETRY
from .storage import Lease

LEVELS = dict(zip(EFFORTS, ["低","中","高","超高","极高","超强","持续"]))
EVENTS = dict(success="转发成功",retry="等待重试",error="请求失败",exhausted="重试耗尽",interrupted="连接中断")


class JobResult(QObject):
    completed = Signal(object,object)


class Job(QRunnable):
    def __init__(self, action, callback):
        super().__init__()
        self.action, self.signal = action, JobResult()
        self.signal.completed.connect(callback,Qt.QueuedConnection)

    @staticmethod
    def reason(exc):
        if isinstance(exc,FileNotFoundError) and "codex-rejected-cas.pem" in str(exc):
            return "应用证书文件缺失，请重新安装或更新"
        return ("连接超时" if isinstance(exc,TimeoutError) else
            str(exc) if isinstance(exc, RuntimeError) or type(exc) is ValueError else
            "响应格式错误" if isinstance(exc,ValueError) else "连接失败或凭据不可用")

    def run(self):
        try:
            self.signal.completed.emit(self.action(),None)
        except Exception as exc:
            self.signal.completed.emit(None,self.reason(exc))


class ChannelEditor(Editor):
    def __init__(self,current,offline,parent):
        super().__init__("编辑渠道" if current else "添加渠道",
            "仅允许本机回环地址，模拟密钥只存于内存。" if offline else
            "API Key 只保存在系统安全凭据库，切换服务地址时需重新输入。",parent)
        self.current=current or {}
        self.offline=offline
        self.name=QLineEdit(self.current.get("name",""))
        self.name.setPlaceholderText("给渠道起一个便于识别的名称")
        self.name.setMaxLength(48)
        self.url=QLineEdit(self.current.get("base_url",""))
        self.url.setPlaceholderText("http://127.0.0.1:端口/v1" if offline else "https://api.example.com/v1")
        self.key=QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("留空保留当前密钥" if current else "输入 API Key")
        self.enabled=QCheckBox("启用此渠道")
        self.enabled.setChecked(self.current.get("enabled",True))
        for desc,item in [("渠道名称",self.name),("服务地址  ·  Base URL",self.url),("API Key",self.key)]:
            self.body.addLayout(field(desc,item))
        self.body.addWidget(self.enabled)
        self.controls("保存渠道")

    def accept(self):
        try:
            address=self.url.text().strip().rstrip("/")
            endpoint(address,self.offline)
            if not self.name.text().strip(): raise ValueError("请输入渠道名称。")
            key=self.key.text().strip()
            if not self.offline and not key and self.current.get("base_url")!=address:
                raise ValueError("请为此地址输入 API Key。")
            if any(ord(c)<33 or ord(c)>126 for c in key): raise ValueError("密钥不能包含空格或控制字符。")
            super().accept()
        except ValueError as exc: self.warn(str(exc))


class ModelEditor(Editor):
    def __init__(self,model,parent):
        super().__init__("编辑模型" if model else "添加模型","上游 ID 用于转发。显示名称和思考档位保存在本机。", parent)
        model=model or {}
        self.mid=QLineEdit(model.get("id",""))
        self.mid.setPlaceholderText("例如 gpt-6.3-astra")
        self.alias=QLineEdit(model.get("alias",""))
        self.alias.setMaxLength(80)
        self.alias.setPlaceholderText("留空使用上游 ID")
        self.body.addLayout(field("上游模型 ID",self.mid))
        self.body.addLayout(field("显示名称",self.alias))
        self.body.addWidget(label("支持的思考强度","field"))
        self.checks={}
        boxes=row()
        for effort in EFFORTS:
            box=button(LEVELS[effort],style="segment",hint=effort)
            box.setCheckable(True)
            box.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
            boxes.addWidget(box)
            self.checks[effort]=box
        self.body.addLayout(boxes)
        self.set_levels(model.get("efforts") or KNOWN.get(model.get('id'),EFFORTS[:3]))
        self.mid.textEdited.connect(lambda text: self.set_levels(KNOWN.get(text.strip(),EFFORTS[:3])))
        self.controls("保存模型")

    def set_levels(self,levels):
        for k,v in self.checks.items(): v.setChecked(k in levels)

    def accept(self):
        self.value=dict(id=self.mid.text().strip(),alias=self.alias.text().strip() or self.mid.text().strip(),
                        efforts=[k for k,v in self.checks.items() if v.isChecked()],source="manual")
        if not valid_id(self.value["id"]): return self.warn("上游模型 ID 无效，请去掉渠道后缀。")
        if not self.value["efforts"]: return self.warn("请至少选择一个思考档位。")
        super().accept()


class ChannelsPanel(QObject):
    def __init__(self, shell, store, credentials, runtime=None):
        super().__init__(shell)
        self.shell,self.store,self.credentials,self.runtime=shell,store,credentials,runtime
        self.manager=ConfigManager(store)
        self.closed=False
        self.jobs={}
        self.channels=store.get("channels",[])
        self.selected=None
        self.busy=set()
        token=credentials.get("_gateway")
        if not token:
            token=secrets.token_urlsafe(36)
            credentials.set("_gateway",token)
        self.gateway=Gateway(store,credentials,token,allow_mock=bool(runtime))
        self.message=shell.message
        self.port=QSpinBox()
        self.port.setRange(1024,65535)
        self.port.setValue(store.get("gateway_port",17861))
        self.start=button("启动网关","play","primary",self.start_gateway)
        self.stop=button("停止网关","stop","normal",self.stop_gateway)
        self.status=label("本地网关","heading")
        self.location=label("","quiet")
        self.state=label("未启动","offline")
        self.route=QComboBox()
        self.route.setMinimumContentsLength(16)
        self.route.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.route.setPlaceholderText("选择渠道与模型")
        self.route.setMinimumWidth(218)
        self.effort=QComboBox()
        self.effort.setMinimumWidth(138)
        self.effort.setPlaceholderText("思考强度")
        self.apply=button("应用到 Codex","check","primary",self.apply_config)
        self.selection_note=label("","small",True)
        self.route.currentIndexChanged.connect(self.select_route)
        self.effort.currentIndexChanged.connect(self.show_selection)
        self.list=table(["渠道名称","状态","模型数"])
        self.list.horizontalHeader().setSectionResizeMode(2,QHeaderView.Fixed)
        self.list.setColumnWidth(2,72)
        self.list.setMinimumHeight(155)
        self.list.itemSelectionChanged.connect(self.select_channel)
        self.list.cellDoubleClicked.connect(lambda *_:self.edit_channel())
        self.count=label("0","count")
        self.edit=button("编辑","edit","quiet",self.edit_channel)
        self.remove=button("","trash","danger",self.remove_channel,"删除选中的渠道")
        self.sync=button("刷新模型","refresh","link",self.sync_models)
        self.add_model=button("","add","quiet",lambda:self.edit_model(True),"添加模型")
        self.edit_btn=button("","edit","quiet",lambda:self.edit_model(False),"编辑模型和档位")
        self.del_model=button("","trash","danger",self.remove_model,"移除模型")
        self.models=table(["模型","档位"])
        self.models.horizontalHeader().setSectionResizeMode(1,QHeaderView.Fixed)
        self.models.setColumnWidth(1,78)
        self.models.setMinimumHeight(155)
        self.models.itemSelectionChanged.connect(self.model_changed)
        self.models.cellDoubleClicked.connect(lambda *_:self.edit_model(False))
        self.avail=label("选择渠道后查看可用档位","small",True)
        self.selected_title=label("模型目录","subtitle")
        self.model_count=label("0","count")
        self.empty=label("尚未添加渠道，请先添加服务地址和密钥。","muted",True)
        self.model_empty=label("此渠道还没有模型。可刷新目录或手动添加。","muted",True)
        self.choose=button("选用","arrow","link",self.choose_model)
        self.current=label("","small",True)
        self.catalog_page=Page(
            heading("渠道与模型","指定请求发往的渠道、模型和思考强度。",button("添加渠道","add","primary",lambda:self.edit_channel(True))),
            Banner(frame(symbol("route",size=24),style="card",margin=11),
                col(row(self.status,self.state,None),self.location,gap=5),None,self.start,self.stop),
            frame(row(label("默认路由","subtitle"),None,button("回退配置","undo","quiet",self.rollback)),
                row((self.route,3),(self.effort,1),self.apply),self.selection_note,margin=(20,14,20,16),gap=9),
            row((frame(row(label("渠道列表","subtitle"),self.count,None,self.edit,self.remove,gap=5),
                        self.empty,(self.list,1),self.current,margin=(17,14,17,15),gap=10),1),
                (frame(row(self.selected_title,self.model_count,None,self.sync,self.add_model,gap=5),
                        self.model_empty,(self.models,1),row((self.avail,1),self.edit_btn,self.del_model,self.choose,gap=3),
                        margin=(17,14,17,15),gap=10),1),gap=16),
            stretch=False)
        self.catalog_page.content.setStretch(3,1)
        self.catalog_page.responsive=[(self.catalog_page.content.itemAt(3).layout(),855),
            (self.catalog_page.content.itemAt(2).widget().layout().itemAt(1).layout(),658)]
        shell.add_page("channels","渠道与模型","layers",self.catalog_page)
        self.events=table(["时间","渠道","模型","档位","事件","详情"])
        self.events.setMinimumHeight(224)
        self.events.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeToContents)
        self.events.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeToContents)
        self.events.horizontalHeader().setSectionResizeMode(5,QHeaderView.ResizeToContents)
        self.log_empty=label("还没有请求。网关收到请求后，转发与重试记录会显示在这里。","muted",True)
        self.last_route=label("","quiet",True)
        self.log_count=label("0","count")
        activity=[heading("网关日志","保留最近 1,000 条事件，界面显示最新 100 条。"),
                  frame(row(symbol("activity"),label("最近路由","subtitle"),None),self.last_route)]
        if runtime:
            self.fault=QComboBox()
            for caption,faults in [("502 → 429 → 成功",[502,429]),("连续 503，直到耗尽",[503]*11),("401，不重试",[401]),("首字节后中断",["partial"]),("正常响应",[])]:
                self.fault.addItem(caption,faults)
            self.run_mock=button("发起测试","play","primary",self.simulate)
            activity.append(frame(row(symbol("lab"),label("离线测试","subtitle"),None,self.fault,self.run_mock),
                label("使用首页选择的路由与思考强度，请求只发送到内置模拟服务。","muted",True)))
        activity.append(frame(row(label("请求记录","subtitle"),self.log_count,None),self.log_empty,(self.events,1)))
        self.log_page=Page(*activity,stretch=False)
        self.log_page.content.setStretch(len(activity)-1,1)
        shell.add_page("activity","网关日志","activity",self.log_page)
        self.options={}
        settings=store.get("retry",DEFAULT_RETRY)
        lines=[]
        for key,name,unit,limit in [("max_retries","最多重试"," 次",10),("timeout_seconds","上游超时"," 秒",3600),
                ("base_delay_ms","初始等待"," 毫秒",300000),("max_delay_ms","最长等待"," 毫秒",300000)]:
            box=QSpinBox()
            box.setRange(int(key=="timeout_seconds"),limit)
            box.setValue(settings.get(key,DEFAULT_RETRY[key]))
            box.setSuffix(unit)
            self.options[key]=box
            lines.append(field(name,box))
        self.settings_page=Page(heading("网关设置","只管理本机回环网关和本程序写入的 Codex 配置。"),
            frame(row(symbol("settings"),label("本地服务","subtitle"),None),
                field("监听端口  ·  127.0.0.1",self.port),
                label("修改端口前请停止网关。重启后需重新应用到 Codex。","small",True)),
            frame(row(symbol("refresh"),label("同渠道重试","subtitle"),None),row(*lines[:2]),row(*lines[2:]),
                label("仅在开始输出前重试。429 优先采用 Retry-After，等待时间受上限约束。渠道、模型和思考强度始终保持不变。","muted",True)),
            row(button("回退 Codex 配置","undo","quiet",self.rollback),None,button("保存设置","check","primary",self.save_retry)))
        shell.add_page("settings","网关设置","settings",self.settings_page)
        self.reload_lists()
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(900)
        self.port.valueChanged.connect(self.tick)
        self.tick()

    def job(self,action,callback):
        key=uuid.uuid4().hex
        def done(value,error):
            self.jobs.pop(key,None)
            if not self.closed: callback(value,error)
        job=Job(action,done)
        self.jobs[key]=job.signal
        QThreadPool.globalInstance().start(job)

    def channel(self):
        return next((c for c in self.channels if c["id"]==self.selected),None)

    def persist(self):
        self.store.set("channels",self.channels)
        self.gateway.write_catalog()
        self.reload_lists()

    def reload_lists(self):
        previous=self.route.currentData() or (self.store.get("selection") or {}).get("model")
        self.route.blockSignals(True)
        self.route.clear()
        rows=[]
        for c in self.channels:
            active=c.get("enabled",True)
            rows.append((c["name"],"已停用" if not active else "刷新中" if c["id"] in self.busy else c.get("status","待同步"),len(c["models"])))
            if active:
                for m in c["models"]:
                    self.route.addItem(m.get("alias") or m["id"] + "",local_id(c["id"],m["id"]))
                    idx=self.route.count()-1
                    self.route.setItemText(idx,self.route.itemText(idx)+"   ·   "+c["name"])
                    self.route.setItemData(idx,m["id"]+" · "+c["name"],Qt.ToolTipRole)
        self.route.setCurrentIndex(self.route.findData(previous) if previous else (0 if self.route.count() else -1))
        self.route.blockSignals(False)
        self.select_route()
        self.count.setText(str(len(rows)))
        self.list.blockSignals(True)
        fill(self.list,rows)
        self.empty.setVisible(not rows)
        if rows:
            index=next((i for i,c in enumerate(self.channels) if c["id"]==self.selected),0)
            self.list.selectRow(index)
        self.list.blockSignals(False)
        self.select_channel()

    def select_channel(self):
        index=self.list.currentRow()
        c=self.channels[index] if 0<=index<len(self.channels) else None
        self.selected=c["id"] if c else None
        self.edit.setEnabled(bool(c) and self.selected not in self.busy)
        self.remove.setEnabled(bool(c) and self.selected not in self.busy)
        self.sync.setEnabled(bool(c) and c.get("enabled",True) and self.selected not in self.busy)
        self.sync.setText("刷新中…" if self.selected in self.busy else "刷新模型")
        self.add_model.setEnabled(bool(c) and self.selected not in self.busy)
        models=c["models"] if c else []
        self.current.setText((c.get("detail") or c["base_url"]) if c else "密钥由系统安全凭据库保管")
        self.model_count.setText(str(len(models)))
        self.model_empty.setVisible(not models)
        self.models.blockSignals(True)
        fill(self.models,[(m.get("alias",m["id"]),str(len(m["efforts"]))+" 档") for m in models])
        if models:
            for i,m in enumerate(models):
                self.models.item(i,0).setToolTip(m["id"])
                self.models.item(i,1).setToolTip(" / ".join(m["efforts"]))
            if self.models.currentRow()<0: self.models.selectRow(0)
        self.models.blockSignals(False)
        self.model_changed()

    def model_changed(self):
        c=self.channel()
        index=self.models.currentRow()
        m=c["models"][index] if c and 0<=index<len(c["models"]) else None
        self.edit_btn.setEnabled(bool(m) and self.selected not in self.busy)
        self.del_model.setEnabled(self.edit_btn.isEnabled())
        self.choose.setEnabled(bool(m) and c.get("enabled",True))
        self.avail.setText(" · ".join(LEVELS.get(e,e) for e in m["efforts"]) if m else "等待选择模型")

    def edit_channel(self,new=False):
        original=None if new else self.channel()
        d=ChannelEditor(original,bool(self.runtime),self.shell)
        if self.runtime and not original:
            d.url.setText(self.runtime.url)
        if d.exec()!=QDialog.Accepted:return
        name=d.name.text().strip()
        if any(x["name"].casefold()==name.casefold() and x is not original for x in self.channels):
            return self.message.setText("渠道名称已使用，请输入不同的名称。")
        channel=copy.deepcopy(original) if original else dict(id=uuid.uuid4().hex[:12],models=[])
        address=d.url.text().strip().rstrip("/")
        if original and original["base_url"]!=address:
            channel.update(models=[],status="待同步",detail="")
            channel["id"]=uuid.uuid4().hex[:12]
        channel.update(name=name,base_url=address,enabled=d.enabled.isChecked())
        if d.key.text().strip():
            try:self.credentials.set(channel["id"],d.key.text().strip())
            except Exception:return self.message.setText("密钥保存失败，请检查系统凭据库。未修改渠道。")
        if original:self.channels[self.channels.index(original)]=channel
        else:self.channels.append(channel)
        self.selected=channel["id"]
        self.persist()
        self.message.setText("已保存渠道。模拟密钥仅在此次运行中有效。" if self.runtime else "渠道已保存，密钥保存在系统凭据库。")
        if channel["enabled"] and not channel["models"]:self.sync_models()

    def remove_channel(self):
        c=self.channel()
        if not c or not confirm(self.shell,"删除渠道","删除该渠道和模型目录？已保存的系统凭据将一并移除。"):return
        try:
            self.credentials.delete(c["id"])
        except Exception:return self.message.setText("密钥移除失败，请检查凭据库。")
        self.channels.remove(c)
        self.persist()

    def sync_models(self):
        c=self.channel()
        if not c or self.selected in self.busy or not c.get('enabled',True):return
        snapshot,cid=copy.deepcopy(c),self.selected
        self.busy.add(cid)
        self.reload_lists()
        def done(result,error):
            self.busy.discard(cid)
            current=next((x for x in self.channels if x["id"]==cid),None)
            if current!=snapshot:
                self.reload_lists()
                return
            if error:
                current.update(status="同步失败",detail=error+"，已保留此前的模型目录。")
                self.message.setText("同步失败 · "+current["detail"])
            else:
                current.update(models=result,status="已同步",detail="")
                self.message.setText(f"已更新 {current['name']} 的 {len(result)} 个模型。")
            self.persist()
        self.job(lambda:refresh(snapshot,self.credentials.get(cid),bool(self.runtime)),done)

    def edit_model(self,new):
        c=self.channel()
        i=self.models.currentRow()
        if not c or (not new and not 0<=i<len(c["models"])):return
        current=None if new else c["models"][i]
        d=ModelEditor(current,self.shell)
        if d.exec()!=QDialog.Accepted:return
        if any(x["id"]==d.value["id"] and x is not current for x in c["models"]):
            return self.message.setText("此渠道已经有同名模型。")
        if new:
            c["models"].append(d.value)
            i=len(c["models"])-1
        else:c["models"][i]=d.value
        self.persist()
        self.models.selectRow(i)

    def remove_model(self):
        c=self.channel()
        i=self.models.currentRow()
        if c and 0<=i<len(c["models"]) and confirm(self.shell,"移除模型","从本地目录移除此模型？下次同步可能会重新出现。"):
            del c["models"][i]
            self.persist()

    def choose_model(self):
        c=self.channel()
        i=self.models.currentRow()
        if c and 0<=i<len(c["models"]):
            self.route.setCurrentIndex(self.route.findData(local_id(c["id"],c["models"][i]["id"])))
            self.route.setFocus()

    def select_route(self):
        previous=self.effort.currentData() or (self.store.get("selection") or {}).get("effort")
        self.effort.blockSignals(True)
        self.effort.clear()
        slug=self.route.currentData()
        for c in self.channels:
            for m in c["models"]:
                if local_id(c["id"],m["id"])==slug:
                    for level in m["efforts"]:
                        self.effort.addItem(f"{LEVELS.get(level,level)}   ·   {level}",level)
        if previous:
            self.effort.setCurrentIndex(self.effort.findData(previous))
        if self.effort.currentIndex()<0 and self.effort.count() and not previous:self.effort.setCurrentIndex(0)
        self.effort.blockSignals(False)
        self.show_selection()

    def show_selection(self):
        ready=bool(self.route.currentData() and self.effort.currentData())
        self.apply.setEnabled(ready)
        if not self.route.currentData(): text="请先选择一个启用的渠道和模型。"
        elif not ready: text="原档位不可用，请手动选择新的思考强度。"
        else:
            fields=(self.store.get("config_transaction") or {}).get('fields',{})
            active=fields.get("model")==self.route.currentData() and fields.get("model_reasoning_effort")==self.effort.currentData()
            text=("已应用到独立测试配置" if self.runtime else "已应用到 Codex") if active else ("仅写入独立测试配置" if self.runtime else "应用前将备份配置")
            text+="   ·   上游 ID  "+self.route.currentData().split("__via__")[0]+"   ·   "+str(self.effort.count())+" 档思考强度"
        self.selection_note.setText(text)

    def start_gateway(self):
        try:
            port=self.gateway.start(0 if self.runtime else self.port.value())
            self.port.setValue(port)
            self.store.set("gateway_port",port)
            self.tick()
        except Exception as exc:self.message.setText(str(exc))

    def stop_gateway(self):
        self.gateway.stop()
        self.tick()

    def apply_config(self):
        if not self.apply.isEnabled():return
        if not self.runtime and not confirm(self.shell,"应用 Codex 配置",
            "将备份 config.toml，添加本机提供商，并更新默认模型、模型目录和思考强度。重新打开 Codex 后生效。"):return
        if not self.gateway.server:self.start_gateway()
        if not self.gateway.server:return
        try:
            selection=dict(model=self.route.currentData(),effort=self.effort.currentData())
            backup=self.manager.apply(self.port.value(),self.gateway.token,**selection)
            self.store.set("selection",selection)
            self.show_selection()
            self.message.setText(("测试配置已更新。" if self.runtime else "已应用，重新打开 Codex 后生效。")+"备份位置  "+str(backup))
        except Exception as exc:self.message.setText(str(exc))

    def rollback(self):
        if not self.runtime and not confirm(self.shell,"回退配置","恢复应用前的默认路由并移除本程序的提供商？外部修改将保留。"):return
        try:
            changed=self.manager.rollback()
            self.message.setText("已回退本程序管理的配置。" if changed else "没有待回退的配置。")
            if changed:self.store.set("selection",None)
            self.show_selection()
        except Exception as exc:self.message.setText(str(exc))

    def save_retry(self):
        values={k:w.value() for k,w in self.options.items()}
        if values["base_delay_ms"]>values["max_delay_ms"]:
            return self.message.setText("初始等待不能超过最长等待。")
        self.store.set("retry",values)
        self.store.set("gateway_port",self.port.value())
        self.message.setText("已保存网关与重试设置。")

    def simulate(self):
        if not self.runtime or not self.apply.isEnabled():return self.message.setText("请先选择渠道、模型和思考档位。")
        if not self.gateway.server:self.start_gateway()
        if not self.gateway.server:return
        faults=self.fault.currentData()
        payload=json.dumps({"model":self.route.currentData(),"reasoning":{"effort":self.effort.currentData()},"stream":True,"input":"offline"})
        port=self.gateway.server.server_port
        self.run_mock.setEnabled(False)
        self.store.set("mock_faults",faults)
        def request():
            conn=http.client.HTTPConnection("127.0.0.1",port,timeout=3600)
            try:
                conn.request("POST","/v1/responses",payload,{"Authorization":"Bearer "+self.gateway.token,"Content-Type":"application/json"})
                response=conn.getresponse()
                data=response.read()
                if response.status!=200: raise RuntimeError(json.loads(data)["error"]["message"])
                if b"response.completed" not in data: raise RuntimeError("输出开始后连接中断，未重放请求。")
                return "模拟请求已完成。"
            finally:conn.close()
        def done(value,error):
            self.run_mock.setEnabled(True)
            self.message.setText(("模拟请求失败 · "+error) if error else value)
            self.tick()
        self.job(request,done)

    def tick(self):
        up=bool(self.gateway.server)
        self.start.setVisible(not up)
        self.stop.setVisible(up)
        self.port.setEnabled(not up and not self.runtime)
        self.state.setText("●  运行中" if up else "未启动")
        name="online" if up else "offline"
        if self.state.objectName()!=name:
            self.state.setObjectName(name)
            self.state.style().unpolish(self.state)
            self.state.style().polish(self.state)
        self.location.setText(("127.0.0.1:"+str(self.port.value()) if up or not self.runtime else "自动分配本机端口")+"   ·   "+str(sum(c.get("enabled",True) for c in self.channels))+" 个启用渠道")
        self.last_route.setText(self.gateway.current if up else "网关已停止")
        records=self.store.events()
        names={c["id"]:c["name"] for c in self.channels}
        fill(self.events,[(at[11:],names.get(cid,cid),model,effort,EVENTS.get(event,event),details) for at,cid,model,effort,event,details in records])
        self.log_count.setText(str(len(records)))
        self.log_empty.setVisible(not records)
        self.shell.status("channels",up)

    def close(self):
        self.closed=True
        self.timer.stop()
        self.gateway.stop()
