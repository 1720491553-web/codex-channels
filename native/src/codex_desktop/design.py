"""Shared native visual language for the three desktop applications."""
from __future__ import annotations
import math
import os
from pathlib import Path
from PySide6.QtCore import QSize, Qt, QTimer, QRectF, QByteArray, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath,
    QPixmap, QPen, QLinearGradient, QBrush, QPalette)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
    QScrollArea, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QGraphicsOpacityEffect, QLineEdit, QDialog, QSizePolicy, QLayout, QButtonGroup, QComboBox)

ASSETS = Path(__file__).parent / "assets"
ACCENT = "#5045d5"
INK = "#20243a"
ICONS = {
    "route": "M6 8V6m0 12v-5c0-2 1-3 3-3h6c2 0 3-1 3-3V5M3 5a3 3 0 1 0 6 0a3 3 0 1 0 -6 0M15 5a3 3 0 1 0 6 0a3 3 0 1 0 -6 0M3 19a3 3 0 1 0 6 0a3 3 0 1 0 -6 0",
    "layers": "M2 7 12 2 22 7 12 12Z M2 12 12 17 22 12 M2 17 12 22 22 17",
    "activity": "M2 13h5l3-9 4 16 3-10 2 3h3",
    "phone": "M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2M10 5h4M11 19h2",
    "link": "M9 15l6-6M14 6l2-2a4 4 0 0 1 6 6l-4 4q-3 3-6 0M10 18l-2 2a4 4 0 0 1-6-6l4-4q3-3 6 0",
    "settings": "M3 6h9m4 0h5M3 18h3m4 0h11M3 12h12m4 0h2M11 6a2 2 0 1 0 4 0a2 2 0 1 0-4 0M15 12a2 2 0 1 0 4 0a2 2 0 1 0-4 0M6 18a2 2 0 1 0 4 0a2 2 0 1 0-4 0",
    "info": "M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0M12 11v6m0-10v.2",
    "add": "M12 5v14M5 12h14", "back": "M10 6 4 12l6 6M4 12h16",
    "arrow": "M6 12h12M13 6l6 6-6 6", "next": "M9 6l6 6-6 6",
    "refresh": "M20 7v5h-5M4 17v-5h5M20 11A8 8 0 0 0 5 8M4 13a8 8 0 0 0 15 3",
    "edit": "M4 16 16 4l4 4-12 12-5 1zM13 7l4 4M14 20h7",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    "play": "M6 4 20 12 6 20Z", "stop": "M5 5h14v14H5Z",
    "shield": "M12 2 3 6v5q0 7 9 11 9-4 9-11V6ZM8 12l3 3 5-6",
    "lab": "M9 3h6M10 3v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8",
    "check": "M4 12l5 5 11-11", "close": "M6 6l12 12M6 18 18 6",
    "clock": "M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0M12 6v6l4 2",
    "copy": "M8 8h13v13H8z M16 5V3H3v13h2",
    "qr": "M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h3v3h4v4M14 20h2M21 14v1",
    "cloud": "M6 18h12a4 4 0 0 0 0-8 6 6 0 0 0-12-1 4.5 4.5 0 0 0 0 9Z",
    "key": "M13 6a5 5 0 1 1 2 7l-8 8H3v-4l8-8q0-2 2-3ZM17 7v.5",
    "box": "M3 7 12 2 21 7v10l-9 5-9-5ZM3 7l9 5 9-5M12 12v10M7 5l9 5",
    "power": "M12 2v10M6 5a9 9 0 1 0 12 0",
    "signal": "M4 20v-3m5 3v-7m6 7V9m5 11V4",
    "lock": "M5 10h14v11H5ZM8 10V7a4 4 0 1 1 8 0v3M12 14v3",
    "search": "M3 10a7 7 0 1 0 14 0a7 7 0 1 0-14 0M15 15l6 6",
    "monitor": "M2 4h20v13H2ZM12 17v4M8 21h8",
    "undo": "M8 4 3 9l5 5M3 9h12a5 5 0 0 1 0 10H9",
    "eye": "M2 12q10-15 20 0-10 15-20 0zM9 12a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
    "wifi": "M3 8q9-8 18 0M6 12q6-6 12 0M9 16q3-3 6 0M12 20v.1",
    "list": "M9 5h12M9 12h12M9 19h12M3 5h1M3 12h1M3 19h1",
}

def glyph(key, color=ACCENT, size=18):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{ICONS[key]}" stroke="{color}" stroke-width="1.8" fill="none" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(size*3, size*3)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(3)
    return pixmap

def apply_style(app):
    app.setStyle("Fusion")
    fonts = QFontDatabase
    if os.name == 'nt' and not fonts.hasFamily("Microsoft YaHei UI"):
        for name in ['msyh.ttc','msyhbd.ttc','segoeui.ttf','seguisb.ttf','segoeuib.ttf','consola.ttf']:
            fonts.addApplicationFont(str(Path(os.environ.get('WINDIR','C:/Windows')) / 'Fonts' / name))
    families = [name for name in ("Segoe UI","Microsoft YaHei UI","PingFang SC","Noto Sans CJK SC","Noto Sans SC","WenQuanYi Micro Hei") if fonts.hasFamily(name)]
    if families:
        font = QFont()
        font.setFamilies(families)
        font.setPixelSize(14)
        app.setFont(font)
    pal = QPalette()
    for role, color in (("Window","#fafbfe"),("Base","#ffffff"),("WindowText",INK),("ButtonText",INK),
                       ("Button","#f5f5fa"),("Text",INK),("Highlight",ACCENT),("HighlightedText","#ffffff"),
                       ("PlaceholderText","#8991a5"),("ToolTipBase","#192038"),("ToolTipText","#ffffff")):
        pal.setColor(getattr(QPalette,role), QColor(color))
    app.setPalette(pal)
    app.setStyleSheet((ASSETS/"desktop.qss").read_text(encoding='utf8').replace("$ASSETS",ASSETS.as_posix()))

def named(widget, name):
    widget.setObjectName(name)
    return widget

def label(text="", style="body", wrap=False):
    w = named(QLabel(text), style)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    if style in {"badge","count","online","offline","amber"}:
        w.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
    return w

def symbol(key, color=ACCENT, size=18):
    w = label()
    w.setPixmap(glyph(key,color,size))
    w.setFixedSize(size,size)
    return w

def button(text, icon=None, style="normal", callback=None, hint=""):
    w = named(QPushButton(text), style)
    w.setCursor(Qt.PointingHandCursor)
    if icon:
        color = {"primary":"white","danger":"#c1394c","quiet":"#616a80","normal":"#464f69","nav":"#657089"}.get(style,ACCENT)
        w.setIcon(QIcon(glyph(icon,color,17)))
        w.setIconSize(QSize(17,17))
        if not text:
            w.setFixedWidth(34)
            w.setStyleSheet("padding-left: 0px; padding-right: 0px;")
    if callback is not None:
        w.clicked.connect(callback)
    if hint:
        w.setToolTip(hint)
        w.setAccessibleName(hint)
    return w

def arrange(layout, *items, margin=0, gap=10):
    layout.setSpacing(gap)
    if isinstance(margin,int): margin=(margin,)*4
    layout.setContentsMargins(*margin)
    for x in items:
        if x is None: layout.addStretch()
        elif isinstance(x,int): layout.addSpacing(x)
        elif isinstance(x,QLayout): layout.addLayout(x)
        elif isinstance(x,tuple): layout.addWidget(*x)
        else: layout.addWidget(x)
    return layout

def row(*items, **kwargs):
    return arrange(QHBoxLayout(),*items,**kwargs)

def col(*items, **kwargs):
    return arrange(QVBoxLayout(),*items,**kwargs)

def frame(*items, style="card", margin=20, gap=12, horizontal=False):
    w = named(QFrame(),style)
    w.setLayout((row if horizontal else col)(*items,margin=margin,gap=gap))
    return w

def field(text,w):
    return col(label(text,"field"), w, gap=7)

def separator():
    line = named(QFrame(),"separator")
    line.setFixedHeight(1)
    return line

def scroll(widget):
    area = named(QScrollArea(),"scroll")
    area.setFrameShape(QFrame.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    return area

def heading(title, subtitle, *actions):
    captions=col(label(title,"title"),label(subtitle,"muted",True),gap=5)
    line=row(captions,*actions)
    line.setStretch(0,1)
    return line

class Banner(QFrame):
    """Vector art, drawn in logical pixels at the current display scale."""
    def __init__(self, *items, remote=False):
        super().__init__()
        self.remote=remote
        self.setLayout(row(*items,margin=(23,16,22,16),gap=14))
        self.setMinimumHeight(92)

    def paintEvent(self, event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r=QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
        shape=QPainterPath()
        shape.addRoundedRect(r,16,16)
        p.setClipPath(shape)
        g=QLinearGradient(0,0,r.width(),r.height())
        for pos,color in [(0,'#eeedff'),(.48,'#f1f2ff'),(1,'#e0edff' if not self.remote else '#d8f4f5')]:
            g.setColorAt(pos,QColor(color))
        p.fillPath(shape,g)
        width,height=r.width(),r.height()
        for i in range(21):
            f=i/21
            path=QPainterPath()
            path.moveTo(width*.35,height*(1.23+f*.65))
            path.cubicTo(width*.57,height*(.61+f*.4),width*.53,height*(-.33+f*1.2),width*.76,height*(.57+f*.63))
            path.cubicTo(width*.91,height*(1.04+f*.36),width*.87,height*(.37+f*.23),width*1.10,height*(-.15+f*.8))
            pen=QPen(QColor(73,116 if self.remote else 94,221,30+int(13*math.sin(f*3.14))),1.1)
            p.setPen(pen)
            p.drawPath(path)
        p.end()

def table(headers):
    result = QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.setSelectionBehavior(QAbstractItemView.SelectRows)
    result.setSelectionMode(QAbstractItemView.SingleSelection)
    result.setEditTriggers(QAbstractItemView.NoEditTriggers)
    result.setShowGrid(False)
    result.verticalHeader().hide()
    result.verticalHeader().setDefaultSectionSize(46)
    result.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    result.horizontalHeader().setDefaultAlignment(Qt.AlignLeft|Qt.AlignVCenter)
    result.horizontalHeader().setHighlightSections(False)
    result.horizontalHeader().setFixedHeight(36)
    result.setFocusPolicy(Qt.StrongFocus)
    result.setWordWrap(False)
    result.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    result.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    return result

def fill(target, rows):
    rows = [tuple(str(x) for x in r) for r in rows]
    if getattr(target,"original",None)==rows:
        return
    current=target.currentRow()
    key = target.item(current,0).text() if current>=0 and target.item(current,0) else None
    previous = target.blockSignals(True)
    target.setUpdatesEnabled(False)
    target.original=rows
    target.setRowCount(len(rows))
    target.clearSelection()
    target.setCurrentCell(-1,-1)
    for i, rowdata in enumerate(rows):
        for j, value in enumerate(rowdata):
            item=QTableWidgetItem(value)
            item.setToolTip(value)
            target.setItem(i,j,item)
        if rowdata[0]==key:target.selectRow(i)
    target.setUpdatesEnabled(True)
    target.blockSignals(previous)

def fade(widget):
    if os.environ.get("CODEX_SUITE_REDUCED_MOTION")=="1": return
    effect=QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    anim=QPropertyAnimation(effect,b"opacity",widget)
    anim.setDuration(155)
    anim.setStartValue(.42)
    anim.setEndValue(1.)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    def done():
        if widget.graphicsEffect() is effect: widget.setGraphicsEffect(None)
        anim.deleteLater()
    anim.finished.connect(done)
    anim.start()

class Notice(QLabel):
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setWordWrap(True)
        self.setObjectName("notice")
        self.hide()
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def setText(self,text):
        super().setText(text)
        error=any(x in text for x in ("失败","错误","无法","超时","异常","无效","未找到","已占用","不匹配","已变化","请先","不可"))
        self.setObjectName("warning" if error else "notice")
        self.style().unpolish(self)
        self.style().polish(self)
        self.setVisible(bool(text))
        self.timer.start(18000 if error else 8500)

class Page(QWidget):
    def __init__(self,*items,stretch=True):
        super().__init__()
        self.content=col(*items,margin=(32,28,32,26),gap=18)
        self.content.setSizeConstraint(QLayout.SetMinimumSize)
        if stretch: self.content.addStretch()
        self.setLayout(self.content)

    def adapt(self,width):
        compact=width<855
        pad=16 if compact else 32
        self.content.setContentsMargins(pad,18 if compact else 28,pad,24)
        for layout,limit in getattr(self,"responsive",[]):
            layout.setDirection(QHBoxLayout.TopToBottom if width<limit else QHBoxLayout.LeftToRight)

class Editor(QDialog):
    def __init__(self,title,detail,parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(490)
        self.body=col(label(title,"heading"),label(detail,"muted",True),6,gap=10,margin=24)
        self.setLayout(self.body)
        self.error=label("","error",True)
        self.error.hide()

    def controls(self,accept="保存",extra=None):
        self.body.addWidget(self.error)
        self.save=button(accept,None,"primary",self.accept)
        self.save.setDefault(True)
        self.body.addSpacing(8)
        self.body.addLayout(row(*([extra] if extra else []),None,button("取消",callback=self.reject),self.save))

    def warn(self,text):
        self.error.setText(text)
        self.error.show()

class Confirmation(QDialog):
    """Explicit verb and safe keyboard default for changes outside the app."""
    def __init__(self,parent,title,detail):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setFixedWidth(478)
        destructive=title in ("删除渠道","移除模型","撤销配对")
        self.setStyleSheet("QDialog {background:white;}")
        self.action=button(title,None,"destructive" if destructive else "primary",self.accept)
        self.action.setAutoDefault(False)
        back=button("取消",callback=self.reject)
        back.setDefault(True)
        back.setFocus()
        icon=symbol("shield","#C54150" if destructive else ACCENT,24)
        self.setLayout(col(row(frame(icon,style="well" if destructive else "soft",margin=11),
            label(title,"heading"),None,gap=14),label(detail,"field",True),
            3,row(None,back,self.action),margin=26,gap=18))


def confirm(parent,title,detail):
    return Confirmation(parent,title,detail).exec()==QDialog.Accepted
