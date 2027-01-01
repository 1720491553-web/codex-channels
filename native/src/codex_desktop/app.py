"""Native process shell shared by Codex 渠道管理、Codex 远程 and Codex 工作台."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import shutil
import sys
from PySide6.QtCore import Qt, QSize, QTimer, QProcess, QThreadPool
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QStackedWidget, QButtonGroup,
    QMessageBox, QSystemTrayIcon, QMenu, QTextBrowser, QVBoxLayout, QFrame, QSizePolicy)
from . import __version__
from .design import (ASSETS, ACCENT, Banner, Page, Notice, apply_style, button, fade, fill, frame, glyph, heading,
                     label, row, col, scroll, separator, symbol, table)
from .storage import Store, Credentials, Lease, data_root, OwnershipError
from .configuration import ConfigManager

NAMES={"channels":"Codex 渠道管理","remote":"Codex 远程","workbench":"Codex 工作台"}
VERSIONS={"channels":__version__,"remote":"2.0.0","workbench":"1.0.0"}


class Window(QMainWindow):
    def __init__(self, product, store, credentials=None, runtime=None):
        super().__init__()
        self.product,self.store,self.runtime=product,store,runtime
        self.mock=os.getenv("CODEX_SUITE_MOCK")=="1"
        self.panels=[]
        self.pages={}
        self.links={}
        self.indicators={}
        self.quitting=False
        self.setWindowTitle(NAMES[product]+(" · 离线模拟" if self.mock else ""))
        self.setWindowIcon(QIcon(str(ASSETS/"app.png")))
        self.resize(1192,808)
        self.setMinimumSize(780,555)
        self.message=Notice()
        self.stack=QStackedWidget()
        self.nav=QButtonGroup(self)
        self.nav.setExclusive(True)
        logo=label()
        logo.setPixmap(QPixmap(str(ASSETS/"app.png")).scaled(38,38,Qt.KeepAspectRatio,Qt.SmoothTransformation))
        self.side=col(row(4,logo,label(NAMES[product],"brand"),None,gap=7),18,margin=(15,24,15,17),gap=5)
        self.side.setAlignment(Qt.AlignTop)
        sidebar=QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(212)
        sidebar.setLayout(self.side)
        sidebar.setMinimumHeight(686 if product=="workbench" else 540)
        self.side_scroll=scroll(sidebar)
        self.side_scroll.setFixedWidth(212)
        sidebar.setMinimumWidth(198)
        sidebar.setMaximumWidth(212)
        self.side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        view=QWidget()
        view.setLayout(row(self.side_scroll,(frame((self.stack,1),frame(self.message,style="plain",margin=(32,0,32,12)),
                    style="plain",margin=0,gap=0),1),gap=0))
        self.setCentralWidget(view)
        self.leases=[]
        for key in ("channels","remote"):
            if product not in (key,"workbench"):continue
            self.side.addWidget(label("模型服务" if key=="channels" else "远程访问","group"))
            self.side.addSpacing(3)
            try:
                self.leases.append(Lease(store.root,"edit-"+key))
                if key=="channels":
                    from .channels import ChannelsPanel
                    self.panels.append(ChannelsPanel(self,store,credentials if credentials is not None else Credentials(),runtime))
                else:
                    from codex_remote.panel import RemotePanel
                    self.panels.append(RemotePanel(self,store))
            except Exception as exc:
                reason=str(exc) if isinstance(exc,(OwnershipError,RuntimeError)) else "无法载入组件，请检查安装文件与系统凭据库。"
                self.add_page(key,NAMES[key],"info",Page(heading(NAMES[key],"当前不可用"),
                  frame(label(reason,"error",True),label("请退出正在使用此功能的程序，再重新打开此窗口。","muted",True))))
                if os.environ.get("CODEX_SUITE_QA"):raise
            self.side.addSpacing(17)
        self.side.addStretch()
        self.indicator_layout=col(gap=8)
        for key in ("channels","remote"):
            if product in (key,"workbench"):
                indicator=label("","small")
                self.indicators[key]=indicator
                self.indicator_layout.addWidget(indicator)
                self.status(key,False)
        self.side.addWidget(frame(self.indicator_layout,style="well",margin=13))
        self.side.addSpacing(7)
        if self.mock:
            self.side.addWidget(frame(row(symbol("lab",size=16),label("离线模拟","accent"),None),
                label("测试数据与真实配置隔离","small",True),style="soft",margin=12,gap=5))
        else:
            self.side.addWidget(button("  打开离线模拟","lab","nav",self.open_mock))
        self.side.addSpacing(3)
        self.add_page("about","关于与许可","info",self.about())
        self.switch(next(iter(self.pages)),False)
        self.tray=QSystemTrayIcon(self.windowIcon(),self)
        self.menu=QMenu(self)
        self.menu.addAction("显示窗口",self.restore)
        self.menu.addAction("退出",self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.setToolTip(self.windowTitle())
        self.tray.activated.connect(lambda reason:self.restore() if reason==QSystemTrayIcon.Trigger else None)
        if QSystemTrayIcon.isSystemTrayAvailable() and not self.mock:self.tray.show()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if not hasattr(self,"stack"):return
        width=event.size().width()
        for i in range(self.stack.count()):
            page=self.stack.widget(i).widget()
            if hasattr(page,"adapt"):page.adapt(width-212)

    def status(self,key,running,detail=None):
        indicator=self.indicators.get(key)
        if indicator:
            caption="本地网关" if key=="channels" else "远程服务"
            indicator.setText("●   "+caption+"    "+(detail or ("运行中" if running else "未启动")))
            indicator.setStyleSheet("color:"+("#0b8063" if running else "#747e95")+";")

    def add_page(self,key,name,icon,page):
        wrapper=scroll(page)
        self.pages[key]=self.stack.addWidget(wrapper)
        b=button("  "+name,icon,"nav",lambda:self.switch(key))
        b.setIconSize(QSize(19,19))
        b.setCheckable(True)
        self.nav.addButton(b)
        self.links[key]=(b,icon)
        self.side.addWidget(b)

    def switch(self,key,animate=True):
        if key not in self.pages:return
        for item,(b,icon) in self.links.items():
            b.setChecked(item==key)
            b.setIcon(QIcon(glyph(icon,ACCENT if item==key else "#647089",19)))
        if self.stack.currentIndex()==self.pages[key]:return
        self.stack.setCurrentIndex(self.pages[key])
        if animate:fade(self.stack.currentWidget())

    def about(self):
        notices=[NAMES[self.product]+"   "+VERSIONS[self.product]+"\nCopyright (c) 2026 1720491553-web"]
        roots=[ASSETS]
        if hasattr(sys,"_MEIPASS"):roots.append(Path(sys._MEIPASS)/"distribution-licenses")
        if self.product!="channels":
            import codex_remote
            roots.append(Path(codex_remote.__file__).parent/"assets")
            if hasattr(sys,"_MEIPASS"):roots.append(Path(sys._MEIPASS)/"remote-runtime/licenses")
        for asset_dir in roots:
            for path in sorted(asset_dir.glob("*.txt")):
                value=path.read_text(encoding="utf8",errors="replace")
                if value not in notices:notices.append(value)
        text=QTextBrowser()
        text.setOpenExternalLinks(False)
        text.setPlainText("\n\n".join(notices[:1]+sorted(notices[1:],key=lambda v:0 if v.lstrip().startswith("MIT") else 1)))
        text.setMinimumHeight(240)
        return Page(heading("关于与许可","作者  1720491553-web   ·   第三方独立应用"),
            Banner(col(label(NAMES[self.product],"heading"),label("版本  "+VERSIONS[self.product],"muted")),None),
            frame(label("许可与第三方声明","subtitle"),(text,1)),stretch=False)

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def open_mock(self):
        if getattr(sys,"frozen",False):
            args=["--mock"]
        else:
            module={"channels":"codex_desktop.app","remote":"codex_remote.app","workbench":"codex_workbench.app"}[self.product]
            args=["-m",module,"--mock"]
        if not QProcess.startDetached(sys.executable,args)[0]:self.message.setText("离线模拟启动失败。")

    def quit(self):
        self.quitting=True
        self.close()

    def closeEvent(self,event):
        running=any(getattr(p,"gateway",None) and p.gateway.server or getattr(p,"process",None) for p in self.panels)
        if running and not self.quitting and self.tray.isVisible():
            self.hide()
            event.ignore()
            return
        self.tray.hide()
        for panel in self.panels:panel.close()
        for lease in self.leases:lease.close()
        event.accept()


def main(product="channels"):
    parser=argparse.ArgumentParser(prog=NAMES[product])
    parser.add_argument("--rollback",action="store_true")
    parser.add_argument("--smoke-screenshot")
    parser.add_argument("--page",default=None)
    parser.add_argument("--mock",action="store_true")
    args=parser.parse_args()
    mock=args.mock or bool(args.smoke_screenshot)
    if mock:
        import tempfile
        isolated=tempfile.TemporaryDirectory(prefix="codex-suite-mock-")
        os.environ.update(CODEX_SUITE_DATA=isolated.name,CODEX_HOME=str(Path(isolated.name)/"codex"),CODEX_SUITE_MOCK="1")
    else:os.environ.pop("CODEX_SUITE_MOCK",None)
    store=Store()
    if args.rollback:
        if product=="remote":return 0
        try:
            ownership=Lease(store.root,"edit-channels")
            ConfigManager(store).rollback()
            ownership.close()
            return 0
        except Exception:return 1
        finally:store.close()
    app=QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(NAMES[product])
    app.setOrganizationName("1720491553-web")
    apply_style(app)
    runtime=lease=None
    try:
        lease=Lease(store.root,"ui-"+product)
        credentials=None
        if mock:
            from .mock_runtime import MockRuntime,MockCredentials
            credentials=MockCredentials()
            if product!="remote":runtime=MockRuntime(store)
        window=Window(product,store,credentials,runtime)
        if args.page:window.switch(args.page,False)
        window.show()
        if mock:
            for panel in window.panels:
                if hasattr(panel,"gateway"):panel.start_gateway()
                if hasattr(panel,"start_service"):panel.start_service()
        if args.smoke_screenshot:
            def capture():
                window.grab().save(args.smoke_screenshot)
                window.quit()
            QTimer.singleShot(2400,capture)
        return app.exec()
    except Exception as exc:
        if args.smoke_screenshot or os.environ.get("CODEX_SUITE_QA"):raise
        QMessageBox.critical(None,NAMES[product],str(exc))
        return 1
    finally:
        if runtime:runtime.close()
        QThreadPool.globalInstance().waitForDone(17000)
        if lease:lease.close()
        store.close()
        if mock:isolated.cleanup()


if __name__=="__main__":
    raise SystemExit(main())
