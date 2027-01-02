from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback
from pathlib import Path
from typing import List, Optional

from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer
from PySide6.QtGui import QAction, QFont, QIcon, QColor, QBrush, QTextCharFormat, QTextCursor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QSplitter, QToolBar, QToolButton, QLabel, QPushButton, QLineEdit, QComboBox, QTableWidget,
    QTableWidgetItem, QAbstractItemView, QHeaderView, QTextEdit, QScrollArea,
    QFrame, QFileDialog, QMessageBox, QStatusBar, QSizePolicy, QCheckBox,
    QSpinBox, QGroupBox, QFormLayout, QAbstractScrollArea, QSystemTrayIcon, QMenu,
)

import re
import engine as eng
import dialogs

# ─────────────── workers ───────────────



def _load_logo_icon(name: str, size: int = 16) -> QIcon:
    """从 assets.orb / icons 加载 logo，缩放到 size。"""
    try:
        raw = eng.load_icon_bytes(name, search_dirs=[
            str(Path(getattr(sys, "_MEIPASS", ""))),
            str(Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent),
            str(Path(__file__).resolve().parent),
            ".",
        ])
        if raw:
            pm = QPixmap()
            pm.loadFromData(raw)
            if not pm.isNull():
                return QIcon(pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    except Exception:
        pass
    # 回退：本地 icons
    for base in [
        Path(sys.executable).parent / "icons" if getattr(sys, "frozen", False) else None,
        Path(__file__).resolve().parent / "icons",
        Path("icons"),
    ]:
        if not base:
            continue
        p = base / name
        if p.is_file():
            return QIcon(str(p))
    return QIcon()


def _active_star_icon(size=16, running=False) -> QIcon:
    """选定=黄星(logo-connecting)，运行=红星(logo-connected)。"""
    name = "logo-connected.png" if running else "logo-connecting.png"
    ic = _load_logo_icon(name, size)
    if not ic.isNull():
        return ic
    # 回退绘制
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    col = QColor(220, 38, 38) if running else QColor(234, 179, 8)
    p.setBrush(QBrush(col))
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, size-2, size-2)
    import math
    cx = cy = (size-1)/2
    r_out, r_in = size*0.36, size*0.15
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i*36)
        r = r_out if i % 2 == 0 else r_in
        pts.append(QPointF(cx + r*math.cos(ang), cy + r*math.sin(ang)))
    path = QPainterPath()
    path.moveTo(pts[0])
    for pt in pts[1:]:
        path.lineTo(pt)
    path.closeSubpath()
    p.setBrush(QBrush(QColor(255, 255, 255)))
    p.drawPath(path)
    p.end()
    return QIcon(pm)


def _parse_lat(val):
    """把延迟转成 int；失败返回 None；超时返回 -1。"""
    if val is None or val == "" or val == -2:
        return None
    if val == -1 or val == "超时":
        return -1
    try:
        return int(float(val))
    except Exception:
        return None



class LatencyWorker(QThread):
    progress = Signal(int, int)
    one_done = Signal(int, int)  # row, ms
    finished_all = Signal()

    def __init__(self, nodes: list, parent=None):
        super().__init__(parent)
        self.nodes = nodes
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        total = len(self.nodes)
        for i, n in enumerate(self.nodes):
            if self._stop:
                break
            host = str(n.get("address") or "")
            try:
                port = int(n.get("port") or 443)
            except Exception:
                port = 443
            ms = eng.tcp_ping(host, port, 2.5) if host else -1
            n["latency"] = ms
            self.one_done.emit(i, ms)
            if i % 5 == 0 or i + 1 == total:
                self.progress.emit(i + 1, total)
        self.finished_all.emit()





class StartWorker(QThread):
    log = Signal(str, str)
    done = Signal(bool, str)

    def __init__(self, node: dict, socks: int, http: int, parent=None, tun: bool = False):
        super().__init__(parent)
        self.node = node
        self.socks = socks
        self.http = http
        self.tun = bool(tun)
        self.proc = None
        self.core_key = "xray"

    def run(self):
        try:
            try:
                eng.kill_all_cores()
            except Exception:
                pass
            import time as _t
            _t.sleep(0.05)
            key, exe = eng.pick_core_for_node(self.node)
            # TUN 优先 mihomo / sing-box（Xray Win 下 TUN 支持弱）
            if self.tun:
                for prefer in ("mihomo", "sing-box"):
                    p = eng.find_core_exe(prefer)
                    if p:
                        key, exe = prefer, p
                        break
                else:
                    self.log.emit("TUN 需要 mihomo 或 sing-box 核心，请放入 core 目录；本次以普通代理启动", "WARN")
                    self.tun = False
            self.core_key = key or "xray"
            self.core_path = exe or ""
            if not exe:
                # 回退 find
                exe = eng.find_core_exe("xray") or eng.find_core_exe("xray-core")
                self.core_key = "xray"
                self.core_path = exe or ""
            if not exe:
                msg = "未找到可用核心（xray / sing-box / mihomo），请放入 core 目录"
                try:
                    eng.write_log(msg, "ERROR")
                except Exception:
                    pass
                self.done.emit(False, msg)
                return

            core_dir = eng.get_core_dir()
            if self.core_key == "sing-box":
                cfg = eng.build_singbox_config(self.node, self.socks, self.http, tun=self.tun)
                cfg_path = core_dir / "singbox-config.json"
                cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                cmd = [exe, "run", "-c", str(cfg_path)]
            elif self.core_key == "mihomo":
                cfg = eng.build_mihomo_config(self.node, self.socks, self.http, tun=self.tun)
                cfg_path = core_dir / "mihomo-config.yaml"
                # 简易 YAML
                try:
                    import yaml  # type: ignore
                    cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
                except Exception:
                    # 无 pyyaml 时用 JSON 后缀仍可被部分版本读取；再退回写伪 YAML
                    lines = ["mixed-port: %d" % self.socks, "allow-lan: false", "mode: rule", "log-level: warning"]
                    cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    # 仍写 json 旁路
                    (core_dir / "mihomo-config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                    cfg_path = core_dir / "mihomo-config.json"
                cmd = [exe, "-f", str(cfg_path)]
            elif self.core_key == "hysteria":
                # hy2 简单客户端配置
                cfg = {
                    "server": f"{self.node.get('address')}:{self.node.get('port')}",
                    "auth": self.node.get("password") or self.node.get("auth") or "",
                    "tls": {"sni": self.node.get("sni") or self.node.get("host") or self.node.get("address"), "insecure": True},
                    "socks5": {"listen": f"127.0.0.1:{self.socks}"},
                    "http": {"listen": f"127.0.0.1:{self.http}"},
                }
                cfg_path = core_dir / "hy2-config.json"
                cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                cmd = [exe, "client", "-c", str(cfg_path)]
            else:
                cfg = eng.build_xray_config(self.node, self.socks, self.http, tun=self.tun)
                cfg_path = core_dir / "config.json"
                cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                cmd = [exe, "run", "-config", str(cfg_path)]

            self.log.emit(f"使用核心: {self.core_key} ({Path(exe).name})", "INFO")
            self.log.emit("配置已生成", "INFO")
            # 热切前先清掉残留核心，避免双进程抢端口/拖慢
            try:
                eng.kill_all_cores()
            except Exception:
                pass
            import time as _time
            _time.sleep(0.2)
            creation = 0x08000000  # CREATE_NO_WINDOW
            # 输出写入 logs/core.log，禁止用 PIPE（管道不读会堵死核心，导致热切后极慢）
            log_dir = Path(core_dir).parent / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            core_log = log_dir / "core.log"
            try:
                if core_log.is_file() and core_log.stat().st_size > 2 * 1024 * 1024:
                    core_log.write_text("", encoding="utf-8")
            except Exception:
                pass
            logf = open(core_log, "a", encoding="utf-8", errors="replace")
            try:
                from datetime import datetime as _dt
                logf.write(f"\n----- {_dt.now().strftime('%Y-%m-%d %H:%M:%S')} [{self.core_key}] start -----\n")
                logf.flush()
            except Exception:
                pass
            self.proc = __import__("subprocess").Popen(
                cmd, cwd=str(core_dir),
                stdout=logf,
                stderr=__import__("subprocess").STDOUT,
                creationflags=creation if __import__("sys").platform == "win32" else 0,
            )
            # 等待端口就绪（最多 1.5s），不要 communicate 堵管道
            _time.sleep(0.35)
            if self.proc.poll() is not None:
                try:
                    logf.flush()
                except Exception:
                    pass
                try:
                    tail = core_log.read_text(encoding="utf-8", errors="replace")[-1500:]
                except Exception:
                    tail = ""
                msg = (tail or "").strip() or f"{self.core_key} 启动失败，退出码 {self.proc.returncode}"
                try:
                    eng.write_core_log(msg, self.core_key)
                except Exception:
                    pass
                self.done.emit(False, msg)
                return
            self.done.emit(True, f"{self.core_key} 已启动")
            return
            # 以下保留兼容（不可达）
            msg = f"{self.core_key} 启动失败"
            try:
                eng.write_core_log(self.core_key, msg)
            except Exception:
                try:
                    eng.write_log(msg, "ERROR")
                except Exception:
                    pass
            self.done.emit(False, msg[:500])
        except Exception as e:
            self.done.emit(False, f"启动异常: {e}")




class IconAnimator:
    """托盘图标：未连接静态；连接中/已连接/TUN 星旋；警告 旋转+闪烁。"""
    STATES = ("disconnected", "connecting", "connected", "tun", "warning")
    ANIMATED = ("connecting", "connected", "tun", "warning")

    def __init__(self, icons_dir: Path, apply_cb):
        self.icons_dir = Path(icons_dir)
        self.apply_cb = apply_cb
        self.state = "disconnected"
        self._frames = []
        self._idx = 0
        self._static = {}
        self._timer = QTimer()
        self._timer.timeout.connect(self._tick)
        self._load_static()

    def _load_static(self):
        names = {
            "disconnected": ["logo-main.png", "orbit.ico"],
            "connecting": ["logo-connecting.png"],
            "connected": ["logo-connected.png"],
            "tun": ["logo-tun.png"],
            "warning": ["logo-warning.png"],
        }
        for st, cands in names.items():
            for n in cands:
                fp = self.icons_dir / n
                if fp.exists():
                    self._static[st] = QIcon(str(fp))
                    break

    def _load_frames(self, state: str):
        d = self.icons_dir / "anim" / state
        frames = []
        if d.is_dir():
            for p in sorted(d.glob("frame_*.png")):
                frames.append(QIcon(str(p)))
        self._frames = frames
        self._idx = 0

    def set_state(self, state: str):
        if state not in self.STATES:
            state = "disconnected"
        self._timer.stop()
        self.state = state
        if state in self.ANIMATED:
            self._load_frames(state)
            if self._frames:
                self.apply_cb(self._frames[0])
                # warning 稍快以体现闪烁
                self._timer.start(90 if state == "warning" else 110)
                return
        icon = self._static.get(state) or self._static.get("disconnected")
        if icon:
            self.apply_cb(icon)

    def _tick(self):
        if not self._frames:
            return
        self._idx = (self._idx + 1) % len(self._frames)
        self.apply_cb(self._frames[self._idx])

    def stop(self):
        self._timer.stop()






def _make_tool_icon(kind: str, size: int = 16, color="#3B82F6") -> QIcon:
    from PySide6.QtGui import QPainter, QPen, QBrush, QPainterPath, QPixmap, QFont, QColor
    from PySide6.QtCore import QPointF, QRectF
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    if kind in ('pencil', 'edit', 'pen'):
        pass
    pen = QPen(QColor(color))
    pen.setWidthF(1.7)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    s = float(size)
    if kind == "pencil":
        # 文档 + 笔（清晰可辨）
        pen.setWidthF(1.5)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        # 文档
        p.drawRoundedRect(int(s*0.16), int(s*0.12), int(s*0.48), int(s*0.70), 2, 2)
        p.drawLine(QPointF(s*0.26, s*0.30), QPointF(s*0.52, s*0.30))
        p.drawLine(QPointF(s*0.26, s*0.42), QPointF(s*0.52, s*0.42))
        p.drawLine(QPointF(s*0.26, s*0.54), QPointF(s*0.44, s*0.54))
        # 斜笔（笔尖左下）
        pen.setWidthF(2.0)
        p.setPen(pen)
        p.drawLine(QPointF(s*0.55, s*0.78), QPointF(s*0.86, s*0.32))
        tip = QPainterPath()
        tip.moveTo(s*0.48, s*0.88)
        tip.lineTo(s*0.60, s*0.72)
        tip.lineTo(s*0.54, s*0.68)
        tip.closeSubpath()
        p.setBrush(QBrush(QColor(color)))
        p.setPen(Qt.NoPen)
        p.drawPath(tip)

    elif kind == "plus":
        p.drawLine(QPointF(s*0.5, s*0.22), QPointF(s*0.5, s*0.78))
        p.drawLine(QPointF(s*0.22, s*0.5), QPointF(s*0.78, s*0.5))
    elif kind == "fit":
        # ↹ 风格：左右箭头 + 中间竖线
        p.drawLine(QPointF(s*0.12, s*0.5), QPointF(s*0.40, s*0.5))
        p.drawLine(QPointF(s*0.12, s*0.5), QPointF(s*0.22, s*0.38))
        p.drawLine(QPointF(s*0.12, s*0.5), QPointF(s*0.22, s*0.62))
        p.drawLine(QPointF(s*0.88, s*0.5), QPointF(s*0.60, s*0.5))
        p.drawLine(QPointF(s*0.88, s*0.5), QPointF(s*0.78, s*0.38))
        p.drawLine(QPointF(s*0.88, s*0.5), QPointF(s*0.78, s*0.62))
        p.drawLine(QPointF(s*0.50, s*0.28), QPointF(s*0.50, s*0.72))
    elif kind == "bolt":
        path = QPainterPath()
        path.moveTo(s*0.55, s*0.12)
        path.lineTo(s*0.28, s*0.52)
        path.lineTo(s*0.48, s*0.52)
        path.lineTo(s*0.42, s*0.88)
        path.lineTo(s*0.72, s*0.42)
        path.lineTo(s*0.52, s*0.42)
        path.closeSubpath()
        p.setBrush(QBrush(QColor(color)))
        p.setPen(Qt.NoPen)
        p.drawPath(path)
    elif kind == "gauge" or kind == "refresh":
        # 小仪表盘
        rect = QRectF(s*0.14, s*0.18, s*0.72, s*0.72)
        p.drawArc(rect, 20*16, 140*16)
        # 指针
        p.drawLine(QPointF(s*0.5, s*0.55), QPointF(s*0.72, s*0.32))
        p.setBrush(QBrush(QColor(color)))
        p.drawEllipse(QPointF(s*0.5, s*0.55), 1.8, 1.8)
    p.end()
    return QIcon(pm)



class ToggleSwitch(QCheckBox):
    """对标 v2rayN：短粗圆角开关，开=绿，关=灰"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setText("")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 22)

    def sizeHint(self):
        return QSize(40, 22)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor, QBrush, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if self.isChecked():
            track = QColor("#22C55E")  # v2rayN 绿
            knob = QColor("#FFFFFF")
        else:
            track = QColor("#D1D5DB")
            knob = QColor("#FFFFFF")
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(track))
        radius = h / 2
        p.drawRoundedRect(0, 0, w, h, radius, radius)
        margin = 2
        r = h - margin * 2
        x = (w - r - margin) if self.isChecked() else margin
        p.setBrush(QBrush(knob))
        p.setPen(QPen(QColor("#E5E7EB"), 1))
        p.drawEllipse(int(x), int(margin), int(r), int(r))
        p.end()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setChecked(not self.isChecked())
            self.toggled.emit(self.isChecked())
        super().mouseReleaseEvent(event)




def _active_star_icon(size=14):
    """红色圆形五角星（对齐 Orbit logo-connected 风格）"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor(220, 38, 38)))
    p.setPen(Qt.NoPen)
    p.drawEllipse(0, 0, size-1, size-1)
    # 白星
    from PySide6.QtCore import QPointF
    import math
    cx = cy = (size-1)/2
    r_out, r_in = size*0.38, size*0.16
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i*36)
        r = r_out if i % 2 == 0 else r_in
        pts.append(QPointF(cx + r*math.cos(ang), cy + r*math.sin(ang)))
    path = QPainterPath()
    path.moveTo(pts[0])
    for pt in pts[1:]:
        path.lineTo(pt)
    path.closeSubpath()
    p.setBrush(QBrush(QColor(255, 255, 255)))
    p.drawPath(path)
    p.end()
    return QIcon(pm)

def _parse_lat(val):
    """把延迟转成 int；失败返回 None。"""
    if val is None or val == "" or val == -2:
        return None
    if val == -1 or val == "超时":
        return -1
    try:
        return int(float(val))
    except Exception:
        return None

class MainWindow(QMainWindow):
    """Orbit UI — 对标 v2rayN 布局（框架优先）"""

    def __init__(self):
        super().__init__()
        self._base = Path(__file__).resolve().parent
        self._icons_dir = self._base / "icons"
        ico = self._icons_dir / "orbit.ico"
        if ico.exists():
            self.setWindowIcon(QIcon(str(ico)))

        self.nodes: list = []
        self.current_node = None
        self.running = False
        self.proxy_proc = None
        self.socks_port, self.http_port = 10808, 10809
        self.lan_port = 10808
        self._groups: list = ["所有"]  # 分组名
        self._active_group = "所有"
        self._group_meta = {}

        self._build_ui()
        self._update_title()
        self.cmb_sysproxy.currentIndexChanged.connect(self._on_sysproxy_changed)
        # 托盘与状态恢复延后，加快首屏
        QTimer.singleShot(10, self._setup_tray_and_icons)
        QTimer.singleShot(30, self._apply_win_round)
        QTimer.singleShot(80, lambda: self.set_icon_state("disconnected"))
        QTimer.singleShot(50, lambda: self.set_icon_state("disconnected"))
        QTimer.singleShot(80, lambda: (self._load_state(), self._apply_status()))

    # ───────── 标题栏文案 ─────────

    def keyPressEvent(self, event):
        """对标 v2rayN：回车 = 正式选定并高亮，不启动代理。启动仅由「自动配置系统代理」或热键。"""
        from PySide6.QtCore import Qt as _Qt
        # Ctrl+C 复制节点分享链接
        if event.modifiers() & _Qt.ControlModifier and event.key() == _Qt.Key_C:
            if self.table.hasFocus() or self.table.selectedItems():
                self._copy_selected_nodes()
                return
        # Ctrl+V 粘贴节点 → 单节点 分组
        if event.modifiers() & _Qt.ControlModifier and event.key() == _Qt.Key_V:
            if self.table.hasFocus() or True:
                self._paste_nodes_from_clipboard()
                return
        if event.key() in (_Qt.Key_Return, _Qt.Key_Enter):
            node = getattr(self, "_preselect_node", None) or self._selected_node()
            if node:
                self._confirm_select_node(node)
            return
        if event.key() == _Qt.Key_Delete:
            try:
                rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
                vis = self._visible_nodes()
                to_del = {id(vis[r]) for r in rows if 0 <= r < len(vis)}
                if to_del:
                    self.nodes = [n for n in self.nodes if id(n) not in to_del]
                    self._refresh_table()
                    self._ui_log(f"已删除 {len(to_del)} 个节点")
            except Exception:
                pass
            return
        super().keyPressEvent(event)

    def _on_node_clicked(self, *args):
        """单击：仅预选（表格高亮），不正式选定、不启动。"""
        # 预选节点仅用于后续回车确认，这里不写入 current_node
        self._preselect_node = self._selected_node()

    def _resolve_full_node(self, node):
        """用节点列表中的完整字典，避免热切后丢字段。"""
        if not node or not isinstance(node, dict):
            return node
        try:
            key = eng.node_key(node)
            for n in (self.nodes or []):
                if eng.node_key(n) == key:
                    return n
        except Exception:
            pass
        try:
            addr = str(node.get("address") or "")
            port = str(node.get("port") or "")
            name = str(node.get("name") or "")
            for n in (self.nodes or []):
                if str(n.get("address") or "") == addr and str(n.get("port") or "") == port:
                    if not name or str(n.get("name") or "") == name:
                        return n
        except Exception:
            pass
        return node

    def _confirm_select_node(self, node: dict):


        """正式选定：记录当前节点、刷新「★」标记、更新底栏，不启动核心。"""
        if not node:
            return
        full = self._resolve_full_node(node)
        self.current_node = full
        self._preselect_node = full
        try:
            self._refresh_table()
        except Exception:
            pass
        try:
            name = str(full.get("name") or full.get("address") or "")
            self._ui_log(f"已正式选定节点: {name}")
            if hasattr(self, "lab_node"):
                self.lab_node.setText(f"当前节点: {name}")
            elif hasattr(self, "sb_node"):
                self.sb_node.setText(f"当前节点: {name}")
        except Exception:
            pass
        # 高亮并滚动到活动行
        try:
            key = eng.node_key(node)
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 0)
                if it and it.data(Qt.UserRole) == key:
                    self.table.selectRow(r)
                    self.table.scrollToItem(it)
                    break
        except Exception:
            pass
        name = node.get("name") or node.get("remarks") or node.get("address") or ""
        addr = node.get("address") or ""
        port = node.get("port") or ""
        proto = (node.get("protocol") or "").upper()
        try:
            self.sb_node.setText(f"[{proto}] {name}({addr}:{port})" if addr else f"当前节点: {name}")
        except Exception:
            pass
        try:
            lat = node.get("latency")
            lat_s = f"{lat} ms" if isinstance(lat, int) and lat >= 0 else "-"
            if hasattr(self, "lbl_latency"):
                self.lbl_latency.setText(f"当前延迟: {lat_s}")
            elif hasattr(self, "sb_latency"):
                self.sb_latency.setText(f"延迟: {lat_s}")
        except Exception:
            pass
        self._ui_log(f"已正式选定节点: {name}（★）")
        try:
            self._apply_status()
        except Exception:
            pass
        # 若下拉已是「自动配置系统代理」：立即启动/热切（对标 v2rayN）
        try:
            text = self.cmb_sysproxy.currentText() if hasattr(self, "cmb_sysproxy") else ""
            if "自动配置" in (text or "") or (text or "").strip() == "系统代理":
                self._ui_log("系统代理已是自动配置，正在启动/热切…")
                self._on_start()
        except Exception as e:
            self._ui_log(f"自动启动失败: {e}", "WARN")


    def showEvent(self, e):
        super().showEvent(e)
        try:
            import ctypes
            hwnd = int(self.winId())
            pref = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass

    def _update_title(self):
        ver = str(getattr(eng, "APP_VERSION", "") or "")
        admin = ""
        try:
            import ctypes
            if ctypes.windll.shell32.IsUserAnAdmin():
                admin = " · 管理员"
        except Exception:
            pass
        core_part = ""
        if getattr(self, "running", False):
            ck = getattr(self, "_running_core", "") or ""
            cv = getattr(self, "_running_core_ver", "") or ""
            if ck:
                core_part = f" · {ck}" + (f" {cv}" if cv else "")
        self.setWindowTitle(f"Orbit v{ver}{admin}{core_part}")



    def _is_admin(self) -> bool:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _core_ver_text(self) -> str:
        try:
            exe = eng.find_core_exe("xray") or eng.find_core_exe("xray-core")
            if not exe:
                return ""
            ver = ""
            try:
                import subprocess
                cf = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                r = subprocess.run(
                    [str(exe), "version"], capture_output=True, text=True, timeout=3,
                    creationflags=cf,
                )
                line = (r.stdout or r.stderr or "").splitlines()[0] if (r.stdout or r.stderr) else ""
                # Xray 26.12.22 (Xray ...
                m = re.search(r"Xray\s+([\d.]+)", line, re.I)
                if m:
                    ver = m.group(1)
            except Exception:
                pass
            return f" · Xray {ver}".rstrip() if ver else " · Xray"
        except Exception:
            return ""

    # ───────── 主布局 ─────────
    def _build_ui(self):
        self.setStyleSheet(
            "QMainWindow{background:#F3F4F6;border-radius:12px;}"
            "QDialog{border-radius:12px;}"
            "QPushButton{border-radius:10px;}"
            "QToolButton{border-radius:14px;}"
            "QLineEdit{border-radius:12px;}"
            "QComboBox{border-radius:10px;padding:4px 8px;}"
            "QComboBox QAbstractItemView{border-radius:8px;}"
            "QTableWidget{border:1px solid #E5E7EB;border-radius:10px;background:white;gridline-color:#E5E7EB;}"
            "QTextEdit{border-radius:10px;}"
            "QFrame{border-radius:10px;}"
            "QMenu{border-radius:10px;padding:4px;}"
            "QMenu::item{border-radius:6px;padding:6px 18px;}"
            "QHeaderView::section{background:#F9FAFB;padding:6px 8px;border:none;"
            "border-right:1px solid #E5E7EB;border-bottom:1px solid #E5E7EB;font-weight:600;color:#4B5563;}"
            "QStatusBar{border-radius:0px;}"
        )

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._build_menubar()
        root.addWidget(self._build_group_row())
        root.addWidget(self._build_table(), 1)
        root.addWidget(self._build_footer())

        self.resize(1080, 780)
        self.setMinimumSize(960, 680)
        self.setStyleSheet("QMainWindow{background:#F3F4F6;}""QPushButton{border-radius:8px;}""QLineEdit{border-radius:14px;}""QComboBox{border-radius:6px;}")

        # 启动/停止不在顶栏占位，走菜单与托盘（对标 v2rayN）
        self.btn_start = QPushButton(); self.btn_start.hide()
        self.btn_stop = QPushButton(); self.btn_stop.hide()
        self.btn_import = QPushButton(); self.btn_import.hide()
        self.btn_ping = QPushButton(); self.btn_ping.hide()

    def _build_menubar(self):
        mb = self.menuBar()
        mb.setNativeMenuBar(False)
        mb.setStyleSheet(
            "QMenuBar{background:#F3F4F6;border-bottom:1px solid #E5E7EB;padding:4px 6px;spacing:2px;}"
            "QMenuBar::item{padding:7px 12px;border-radius:6px;margin-right:2px;color:#374151;}"
            "QMenuBar::item:selected{background:#E5E7EB;}"
            "QMenu{background:#FFFFFF;border:1px solid #E5E7EB;border-radius:8px;padding:6px;}"
            "QMenu::item{padding:7px 36px 7px 16px;border-radius:4px;}"
            "QMenu::item:selected{background:#DBEAFE;color:#1E3A8A;}"
            "QMenu::separator{height:1px;background:#E5E7EB;margin:6px 10px;}"
        )

        m_cfg = mb.addMenu("☰  配置项")
        m_cfg.addAction("从剪贴板导入分享链接\tCtrl+V", self._on_paste_import)
        m_cfg.addAction("导入本地文件…\tCtrl+O", self._on_import_local)
        m_cfg.addAction("扫描屏幕上的二维码\tCtrl+S", lambda: self._ui_log("扫码功能后续接入", "WARN"))
        m_cfg.addAction("扫描图片中的二维码", lambda: self._ui_log("扫码功能后续接入", "WARN"))
        m_cfg.addSeparator()
        m_cfg.addAction("添加自定义配置", self._dlg_custom_config)
        m_cfg.addAction("添加策略组", self._dlg_policy)
        m_cfg.addAction("添加链式代理", self._dlg_chain)
        m_cfg.addAction("添加自定义出站", self._dlg_outbound)
        m_cfg.addSeparator()
        for proto in ("VMess", "VLESS", "Shadowsocks", "Trojan", "Hysteria2",
                      "WireGuard", "MASQUE", "SOCKS", "HTTP", "TUIC", "Anytls", "Naive"):
            m_cfg.addAction(f"添加 [{proto}]", lambda checked=False, p=proto: self._dlg_proto(p))
        # 导入：拖放文件到节点表；启停：底栏系统代理 / 托盘

        m_sub = mb.addMenu("⧉  订阅分组")
        m_sub.addAction("订阅分组设置", self._on_group_settings)
        m_sub.addSeparator()
        m_sub.addAction("更新全部订阅 (不通过代理)", lambda: self._on_update_subs(False, True))
        m_sub.addAction("更新全部订阅 (通过代理)", lambda: self._on_update_subs(True, True))
        m_sub.addAction("更新当前订阅 (不通过代理)", lambda: self._on_update_subs(False, False))
        m_sub.addAction("更新当前订阅 (通过代理)", lambda: self._on_update_subs(True, False))
        # URL 加载放在「+」与分组设置中

        m_set = mb.addMenu("⚙  设置")
        m_set.addAction("参数设置", self._show_settings_dialog)
        m_set.addAction("路由设置", lambda: self._ui_log("路由设置后续接入"))
        m_set.addAction("DNS 设置", lambda: self._ui_log("DNS 设置后续接入"))
        m_set.addAction("完整配置模板设置", lambda: self._ui_log("配置模板后续接入"))
        m_set.addAction("全局热键设置", lambda: self._ui_log("热键设置后续接入"))
        m_set.addSeparator()
        m_set.addAction("以管理员身份重启", self._restart_as_admin)
        m_set.addAction("解除 Win10 UWP 应用回环代理限制", lambda: self._ui_log("UWP 回环后续接入"))
        m_set.addAction("清除所有服务统计数据", lambda: self._ui_log("统计已清零（框架）"))
        m_set.addSeparator()
        m_set.addAction("备份和还原", lambda: self._ui_log("备份还原后续接入"))
        m_set.addAction("打开存储所在的位置", self._open_app_dir)

        m_help = mb.addMenu("❔ 帮助")
        m_help.addAction("检查更新", self._check_update)
        m_help.addSeparator()
        # 本仓库与内置核心
        m_help.addAction("Orbit 仓库", lambda: self._open_url("https://github.com/Cuarentas/Orbit"))
        m_help.addAction("Xray 官网", lambda: self._open_url("https://github.com/XTLS/Xray-core"))
        m_help.addAction("Sing-box 官网", lambda: self._open_url("https://github.com/SagerNet/sing-box"))
        m_help.addAction("Mihomo 官网", lambda: self._open_url("https://github.com/MetaCubeX/mihomo"))
        m_help.addAction("Hysteria2 官网", lambda: self._open_url("https://github.com/apernet/hysteria"))
        m_help.addSeparator()
        # 其他可选核心（需自行放入 core/）
        m_help.addAction("V2fly v5 官网", lambda: self._open_url("https://github.com/v2fly/v2ray-core"))
        m_help.addAction("Naiveproxy 官网", lambda: self._open_url("https://github.com/klzgrad/naiveproxy"))
        m_help.addAction("Tuic 官网", lambda: self._open_url("https://github.com/tuic-protocol/tuic"))
        m_help.addAction("Juicity 官网", lambda: self._open_url("https://github.com/juicity/juicity"))
        m_help.addAction("Brook 官网", lambda: self._open_url("https://github.com/txthinking/brook"))
        m_help.addAction("Overtls 官网", lambda: self._open_url("https://github.com/Shadowsocks-NET/overtls"))
        m_help.addAction("Shadowquic 官网", lambda: self._open_url("https://github.com/spongebob888/shadowquic"))
        m_help.addAction("Mieru 官网", lambda: self._open_url("https://github.com/enfein/mieru"))
        m_help.addSeparator()
        m_help.addAction("关于 Orbit", lambda: self._ui_log(f"Orbit v{eng.APP_VERSION} · 内置核心: xray / sing-box / mihomo / hysteria"))
        m_help.addAction("打开日志文件夹", self._open_log_dir)

        mb.addAction("⟳  重启服务").triggered.connect(self._on_restart_core)
        mb.addAction("✕  关闭").triggered.connect(self.close)

        m_more = mb.addMenu("⋮")
        for label in ("主题", "颜色", "字体大小", "语言（需重启）  简体中文"):
            m_more.addAction(label, lambda: self._ui_log("外观选项后续接入"))


    def _text_circle_btn(self, text: str, tip: str):
        b = QPushButton(text)
        b.setFixedSize(30, 30)
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFlat(True)
        b.setStyleSheet(
            "QPushButton{border-radius:15px;background:#DBEAFE;border:none;"
            "padding:0;margin:0;min-width:30px;max-width:30px;min-height:30px;max-height:30px;"
            "color:#1F2937;font-size:14px;font-weight:600;}"
            "QPushButton:hover{background:#BFDBFE;}"
            "QPushButton:pressed{background:#93C5FD;}"
        )
        return b

    def _circle_btn(self, kind: str, tip: str):

        b = QPushButton()
        b.setFixedSize(30, 30)
        b.setIcon(_make_tool_icon(kind, 15, "#1F2937"))
        b.setIconSize(QSize(15, 15))
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFlat(True)
        b.setStyleSheet(
            "QPushButton{border-radius:15px;background:#DBEAFE;border:none;"
            "padding:0;margin:0;min-width:30px;max-width:30px;min-height:30px;max-height:30px;}"
            "QPushButton:hover{background:#BFDBFE;}"
            "QPushButton:pressed{background:#93C5FD;}"
        )
        return b


    def _build_group_row(self) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background:#F3F4F6;border-bottom:1px solid #E5E7EB;")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        # 分组多排容器（订阅多时自动换行）
        self._grp_outer = QVBoxLayout()
        self._grp_outer.setSpacing(4)
        self._grp_outer.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self._grp_outer, 1)

        self.btn_edit_grp = self._circle_btn("pencil", "编辑订阅分组")
        self.btn_add_grp = self._circle_btn("plus", "添加订阅分组")
        self.btn_edit_grp.clicked.connect(self._on_group_settings)
        self.btn_add_grp.clicked.connect(self._on_add_grp_menu)
        lay.addWidget(self.btn_edit_grp)
        lay.addWidget(self.btn_add_grp)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("过滤器，按回车执行")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setFixedWidth(200)
        self.ed_search.setStyleSheet(
            "QLineEdit{padding:6px 12px;border:1px solid #D1D5DB;border-radius:16px;"
            "background:white;min-height:18px;}"
            "QLineEdit:focus{border:1px solid #3B82F6;}"
        )
        self.ed_search.returnPressed.connect(self._on_search)
        lay.addWidget(self.ed_search)

        self.btn_colfit = self._circle_btn("fit", "自动调整列宽")
        self.btn_latency = self._circle_btn("bolt", "测速：当前选中的单个节点")
        self.btn_speed = self._circle_btn("gauge", "测速：当前订阅分组全部节点（多线程）")
        self.btn_colfit.clicked.connect(self._autofit_columns)
        self.btn_latency.clicked.connect(self._on_ping_one)
        self.btn_speed.clicked.connect(self._on_ping_group)
        lay.addWidget(self.btn_colfit)
        lay.addWidget(self.btn_latency)
        lay.addWidget(self.btn_speed)

        self.ed_url = QLineEdit(); self.ed_url.hide()
        self.btn_load = QPushButton(); self.btn_load.hide()
        self._rebuild_group_chips()
        return w


    def _rebuild_group_chips(self):
        outer = getattr(self, "_grp_outer", None)
        if outer is None:
            return
        while outer.count():
            item = outer.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
            elif item.layout():
                lay = item.layout()
                while lay.count():
                    it2 = lay.takeAt(0)
                    if it2.widget():
                        it2.widget().deleteLater()
        row_lay = None
        count_in_row = 0
        max_per_row = 5
        for name in self._groups:
            if row_lay is None or count_in_row >= max_per_row:
                row_w = QWidget()
                row_w.setStyleSheet("background:transparent;")
                row_lay = QHBoxLayout(row_w)
                row_lay.setContentsMargins(0, 0, 0, 0)
                row_lay.setSpacing(4)
                outer.addWidget(row_w)
                count_in_row = 0
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setChecked(name == self._active_group)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            display = name
            if name.startswith("本地:"):
                display = name[3:] or name
            if len(display) > 14:
                display = display[:6] + "…" + display[-5:]
            btn.setText(display)
            btn.setToolTip(name)
            btn.setStyleSheet(
                "QPushButton{padding:4px 12px;border-radius:14px;border:1px solid #E5E7EB;"
                "background:#FFFFFF;color:#4B5563;font-size:12px;}"
                "QPushButton:checked{background:#DBEAFE;color:#1D4ED8;border-color:#93C5FD;}"
                "QPushButton:hover{background:#F9FAFB;}"
            )
            btn.setProperty("group_name", name)
            btn.clicked.connect(lambda checked=False, n=name: self._on_group_click(n))
            row_lay.addWidget(btn)
            count_in_row += 1
        if row_lay is not None:
            row_lay.addStretch(1)

    def _on_group_click(self, name: str):
        self._active_group = name
        self._rebuild_group_chips()
        self._refresh_table()

    def _build_table(self) -> QWidget:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.table = QTableWidget(0, 12)
        self.table.setColumnCount(14)
        self.table.setHorizontalHeaderLabels(
            ["#", "类型", "别名", "地址", "端口", "传输协议", "TLS", "订阅分组",
             "延迟(ms)", "速度(MB/s)", "今日上传", "今日下载", "总上传", "总下载"]
        )
        
        # 保证总上传/总下载列可见
        try:
            hdr = self.table.horizontalHeader()
            from PySide6.QtWidgets import QHeaderView
            hdr.setSectionResizeMode(QHeaderView.Interactive)
            # 总下载列吸收剩余宽度，消除右侧空白条
            hdr.setStretchLastSection(True)
            widths = [34, 58, 130, 100, 46, 56, 46, 68, 58, 88, 68, 68, 68, 68]
            for ci, w in enumerate(widths):
                self.table.setColumnWidth(ci, w)
            hdr.setMinimumSectionSize(36)
        except Exception:
            pass
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_context_menu)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(False)  # 避免盖住「活动」行底色
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setMinimumHeight(32)
        
        self.table.setShowGrid(True)
        self.table.setStyleSheet(
            "QTableWidget{border:none;background:#FFFFFF;alternate-background-color:#F9FAFB;gridline-color:#E5E7EB;}"
            "QHeaderView::section{background:#F9FAFB;padding:6px 8px;border:none;border-right:1px solid #E5E7EB;border-bottom:1px solid #E5E7EB;font-weight:600;color:#4B5563;}"
            "QTableWidget::item{border-bottom:1px solid #EEF0F3;}"
            "QTableWidget::item:selected{background:#93C5FD;color:#0F172A;}"
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionsMovable(True)
        hdr.setStretchLastSection(False)
        for i in range(self.table.columnCount()):
            hdr.setSectionResizeMode(i, QHeaderView.Interactive)
        # 初始合理宽度，之后用户可拖拽
        widths = [40, 70, 160, 170, 55, 70, 50, 100, 75, 80, 80, 80]
        for i, w in enumerate(widths):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setMinimumSectionSize(40)
        self.table.horizontalHeader().setDefaultSectionSize(90)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setSortingEnabled(False)  # 改用自定义排序，避免显示错乱
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self._sort_col = -1
        self._sort_asc = True
        self.table.doubleClicked.connect(self._on_node_dblclick)
        self.table.clicked.connect(self._on_node_clicked)
        log_panel = QWidget()
        _lp = QVBoxLayout(log_panel)
        _lp.setContentsMargins(0, 0, 0, 0)
        _lp.setSpacing(2)
        _bar = QHBoxLayout()
        _bar.setContentsMargins(8, 4, 8, 2)
        _bar.setSpacing(6)
        self.ed_log_filter = QLineEdit()
        self.ed_log_filter.setPlaceholderText("过滤器（支持正则）")
        self.ed_log_filter.setClearButtonEnabled(True)
        self.ed_log_filter.setFixedHeight(28)
        self.ed_log_filter.setFixedWidth(220)  # 与上方过滤器同量级，不对整行拉伸
        self.ed_log_filter.setStyleSheet(
            "QLineEdit{padding:6px 12px;border:1px solid #D1D5DB;border-radius:16px;"
            "background:white;min-height:18px;}"
            "QLineEdit:focus{border:1px solid #93C5FD;}"
        )
        self.ed_log_filter.textChanged.connect(lambda *_: self._apply_log_filter())
        # 对标 v2rayN：复制/清空用小图标
        btn_log_copy = QToolButton()
        btn_log_copy.setText("复制")
        btn_log_copy.setToolTip("复制日志")
        btn_log_copy.setFixedHeight(26)
        btn_log_copy.setFixedWidth(40)
        btn_log_copy.setStyleSheet(
            "QToolButton{border:1px solid #E5E7EB;border-radius:6px;padding:2px 4px;"
            "background:#fff;color:#374151;font-size:12px;min-width:36px;max-width:42px;}"
            "QToolButton:hover{background:#F3F4F6;}"
        )
        btn_log_copy.clicked.connect(self._copy_log)
        btn_log_clear = QToolButton()
        btn_log_clear.setText("清空")
        btn_log_clear.setToolTip("清空日志")
        btn_log_clear.setFixedHeight(26)
        btn_log_clear.setFixedWidth(40)
        btn_log_clear.setStyleSheet(
            "QToolButton{border:1px solid #E5E7EB;border-radius:6px;padding:2px 4px;"
            "background:#fff;color:#374151;font-size:12px;min-width:36px;max-width:42px;}"
            "QToolButton:hover{background:#F3F4F6;}"
        )
        btn_log_clear.clicked.connect(self._clear_log)
        lab_ar = QLabel("自动刷新")
        lab_ar.setStyleSheet("color:#6B7280;font-size:12px;")
        self.chk_log_autorefresh = ToggleSwitch()
        self.chk_log_autorefresh.setChecked(True)
        lab_as = QLabel("自动滚动到末尾")
        lab_as.setStyleSheet("color:#6B7280;font-size:12px;")
        self.chk_log_autoscroll = ToggleSwitch()
        self.chk_log_autoscroll.setChecked(True)
        try:
            self._setup_log_timers()
        except Exception:
            pass
        _bar.addWidget(self.ed_log_filter, 0)
        _bar.addWidget(btn_log_copy, 0)
        _bar.addWidget(btn_log_clear, 0)
        _bar.addStretch(1)
        _bar.addWidget(lab_ar, 0)
        _bar.addWidget(self.chk_log_autorefresh, 0)
        _bar.addWidget(lab_as, 0)
        _bar.addWidget(self.chk_log_autoscroll, 0)
        _lp.addLayout(_bar)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(100)
        self.log.setStyleSheet(
            "QTextEdit{font-family:Consolas,'Microsoft YaHei UI';font-size:12px;"
            "background:#FAFAFA;border:none;border-top:1px solid #E5E7EB;}"
        )
        _lp.addWidget(self.log, 1)
        self._log_lines = []
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(log_panel)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 1)
        split.setSizes([480, 100])
        split.setChildrenCollapsible(False)
        lay.addWidget(split)
        # 拖放导入
        self.table.setAcceptDrops(True)
        self.setAcceptDrops(True)
        try:
            self.table.viewport().setAcceptDrops(True)
            self.table.viewport().installEventFilter(self)
            self.installEventFilter(self)
        except Exception:
            pass
        return wrap

    def _build_footer(self) -> QWidget:
        """底栏对标 v2rayN：紧凑控件宽度 + 节点信息居中偏左"""
        foot = QWidget()
        foot.setStyleSheet("background:#F3F4F6;border-top:1px solid #E5E7EB;")
        grid = QHBoxLayout(foot)
        grid.setContentsMargins(10, 6, 10, 6)
        grid.setSpacing(10)

        left = QVBoxLayout(); left.setSpacing(1)
        self.sb_ports = QLabel("本　地:[mixed:10808]")
        self.sb_lan = QLabel("局域网:[mixed:10808]")
        for lb in (self.sb_ports, self.sb_lan):
            lb.setStyleSheet("color:#4B5563;font-size:12px;")
        left.addWidget(self.sb_ports)
        left.addWidget(self.sb_lan)
        grid.addLayout(left)

        # TUN 开关：文案 + 可点切换（样式接近 v2rayN 滑动开关）
        tun_wrap = QWidget()
        tun_l = QHBoxLayout(tun_wrap)
        tun_l.setContentsMargins(0, 0, 0, 0)
        tun_l.setSpacing(6)
        tun_lab = QLabel("启用 Tun")
        tun_lab.setStyleSheet("font-size:12px;color:#4B5563;")
        self.chk_tun = ToggleSwitch()
        self.chk_tun.toggled.connect(self._on_tun_toggled)
        tun_name = QLabel("TUN")
        tun_name.setStyleSheet("color:#374151;font-size:12px;")
        tun_l.setSpacing(4)
        tun_l.setContentsMargins(0, 0, 4, 0)
        tun_l.addWidget(tun_name, 0)
        tun_l.addWidget(self.chk_tun, 0)
        tun_l.addStretch(0)
        tun_wrap.setMinimumWidth(0)
        tun_wrap.setMaximumWidth(78)
        grid.addWidget(tun_wrap)

        sp = QVBoxLayout(); sp.setSpacing(1)
        sp_lab = QLabel("系统代理")
        sp_lab.setStyleSheet("font-size:11px;color:#6B7280;")
        sp.addWidget(sp_lab)
        self.cmb_sysproxy = QComboBox()
        self.cmb_sysproxy.addItems(["清除系统代理", "自动配置系统代理", "PAC 模式", "不改变系统代理"])
        self.cmb_sysproxy.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.cmb_sysproxy.setStyleSheet(
            "QComboBox{padding:2px 6px;border:1px solid #D1D5DB;border-radius:6px;background:#FFFFFF;}"
            "QComboBox QAbstractItemView{background:#FFFFFF;border:1px solid #D1D5DB;"
            "selection-background-color:#DBEAFE;selection-color:#1E3A8A;outline:0;}"
            "QComboBox QAbstractItemView::item{padding:6px 10px;min-height:22px;}"
        )
        # 按最长项收窄
        fm = self.cmb_sysproxy.fontMetrics()
        maxw = max(fm.horizontalAdvance(self.cmb_sysproxy.itemText(i)) for i in range(self.cmb_sysproxy.count()))
        self.cmb_sysproxy.setFixedWidth(maxw + 36)
        sp.addWidget(self.cmb_sysproxy)
        grid.addLayout(sp)

        rt = QVBoxLayout(); rt.setSpacing(1)
        rt_lab = QLabel("路由")
        rt_lab.setStyleSheet("font-size:11px;color:#6B7280;")
        rt.addWidget(rt_lab)
        self.cmb_route = QComboBox()
        self.cmb_route.addItems(["全局", "白名单", "黑名单", "绕过大陆(Whitelist)"])
        self.cmb_route.setCurrentIndex(3)
        self.cmb_route.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.cmb_route.setStyleSheet(
            "QComboBox{padding:2px 6px;border:1px solid #D1D5DB;border-radius:6px;background:#FFFFFF;}"
            "QComboBox QAbstractItemView{background:#FFFFFF;border:1px solid #D1D5DB;"
            "selection-background-color:#DBEAFE;selection-color:#1E3A8A;outline:0;}"
            "QComboBox QAbstractItemView::item{padding:6px 10px;min-height:22px;}"
        )
        fm2 = self.cmb_route.fontMetrics()
        maxw2 = max(fm2.horizontalAdvance(self.cmb_route.itemText(i)) for i in range(self.cmb_route.count()))
        self.cmb_route.setFixedWidth(maxw2 + 36)
        rt.addWidget(self.cmb_route)
        grid.addLayout(rt)

        # 节点信息：紧跟路由之后，不推到最右
        mid = QVBoxLayout(); mid.setSpacing(1)
        self.sb_node = QLabel("当前节点: 无")
        self.sb_node.setStyleSheet("font-size:12px;")
        self.sb_node.setMinimumWidth(180)
        self.sb_node.setMaximumWidth(360)
        self.lbl_status = QLabel("未运行")
        self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;font-size:12px;")
        mid.addWidget(self.sb_node)
        rowm = QHBoxLayout()
        self.sb_latency = QLabel("延迟: - | 真连: -")
        rowm.addWidget(self.sb_latency)
        rowm.addSpacing(8)
        rowm.addWidget(self.lbl_status)
        rowm.addStretch(1)
        mid.addLayout(rowm)
        grid.addLayout(mid, 1)

        traf = QVBoxLayout(); traf.setSpacing(1)
        self.sb_proxy_traf = QLabel("proxy : 0.0 B/s↑ | 0.0 B/s↓")
        self.sb_direct_traf = QLabel("direct : 0.0 B/s↑ | 0.0 B/s↓")
        self.sb_proxy_traf.setAlignment(Qt.AlignRight)
        self.sb_direct_traf.setAlignment(Qt.AlignRight)
        self.sb_proxy_traf.setStyleSheet("font-size:12px;")
        self.sb_direct_traf.setStyleSheet("font-size:12px;")
        traf.addWidget(self.sb_proxy_traf)
        traf.addWidget(self.sb_direct_traf)
        grid.addLayout(traf)

        self.sb_count = QLabel("节点: 0"); self.sb_count.hide()
        self.lbl_brand = QLabel(f"Orbit v{eng.APP_VERSION}"); self.lbl_brand.hide()
        self.sb_proxy = QLabel(""); self.sb_proxy.hide()
        self.chk_tray = QCheckBox("关闭到托盘"); self.chk_tray.setChecked(True); self.chk_tray.hide()
        self.chk_autostart = QCheckBox(); self.chk_autostart.hide()
        self.chk_autoconnect = QCheckBox(); self.chk_autoconnect.hide()
        self.chk_lan = QCheckBox(); self.chk_lan.hide()
        self.sp_socks = QSpinBox(); self.sp_socks.setRange(1024, 65535); self.sp_socks.setValue(10808); self.sp_socks.hide()
        self.sp_http = QSpinBox(); self.sp_http.setRange(1024, 65535); self.sp_http.setValue(10809); self.sp_http.hide()
        return foot

    def _prompt_load_url(self):
        from PySide6.QtWidgets import QInputDialog
        url, ok = QInputDialog.getText(self, "加载订阅", "订阅 URL 或节点链接：")
        if ok and url.strip():
            self.ed_url.setText(url.strip())
            self._on_load_url()

    # ───────── 托盘 ─────────
    def _setup_tray_and_icons(self):
        self.tray = QSystemTrayIcon(self)

        # 任务栏/托盘：只用带透明通道的 ico，避免白底
        ico_path = self._icons_dir / "orbit.ico"
        png_path = self._icons_dir / "orbit.png"
        app_icon = QIcon()
        if ico_path.exists():
            app_icon = QIcon(str(ico_path))
        elif png_path.exists():
            pm = QPixmap(str(png_path))
            if not pm.isNull():
                # 尽量保留 alpha
                app_icon = QIcon(pm)
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
            self.tray.setIcon(app_icon)
            QApplication.instance().setWindowIcon(app_icon)
        menu = QMenu()
        # 系统代理
        act_clear = menu.addAction("清除系统代理")
        act_clear.triggered.connect(lambda: self._tray_set_proxy(0))
        act_sys = menu.addAction("自动配置系统代理")
        act_sys.triggered.connect(lambda: self._tray_set_proxy(1))
        act_keep = menu.addAction("不改变系统代理")
        act_keep.triggered.connect(lambda: self._tray_set_proxy(3))
        act_pac = menu.addAction("Pac 模式")
        act_pac.triggered.connect(lambda: self._tray_set_proxy(2))
        menu.addSeparator()
        # 路由子菜单
        m_route = menu.addMenu("路由")
        for text in ("绕过大陆(Whitelist)", "黑名单(Blacklist)", "全局", "直连"):
            a = m_route.addAction(text)
            a.triggered.connect(lambda checked=False, t=text: self._tray_set_route(t))
        # 配置项（当前节点）
        m_cfg = menu.addMenu("配置项")
        m_cfg.addAction("显示主窗口", self.showNormal)
        m_cfg.addAction("当前节点信息", self._tray_show_node)
        menu.addSeparator()
        menu.addAction("从剪贴板导入分享链接", self._on_paste_import)
        menu.addAction("扫描屏幕上的二维码", lambda: self._ui_log("扫码后续接入", "WARN"))
        menu.addAction("更新全部订阅 (不通过代理)", lambda: self._on_update_subs(False, True))
        menu.addAction("更新全部订阅 (通过代理)", lambda: self._on_update_subs(True, True))
        menu.addSeparator()
        menu.addAction("复制终端代理命令至剪贴板", self._tray_copy_proxy_cmd)
        menu.addSeparator()
        menu.addAction("退出", self._quit_app)
        self.tray.setContextMenu(menu)
        self._tray_menu = menu
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self.icon_anim = IconAnimator(self._icons_dir, self._apply_tray_icon)
        self.icon_anim.set_state("disconnected")

    def _apply_tray_icon(self, icon: QIcon):
        self.tray.setIcon(icon)
        self.setWindowIcon(icon)

    
    def _apply_win_round(self):
        """控件圆角 + Win11 DWM（不裁切窗口区域）。"""
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = int(self.winId())
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref)
            )
        except Exception:
            pass
        try:
            extra = (
                "QPushButton,QToolButton{border-radius:10px;}"
                "QLineEdit,QComboBox,QSpinBox{border-radius:8px;padding:4px 8px;}"
                "QFrame,QGroupBox{border-radius:10px;}"
                "QTableWidget{border-radius:8px;border:1px solid #E5E7EB;}"
                "QHeaderView::section{border-radius:4px;padding:4px;background:#F1F5F9;}"
                "QTextEdit,QPlainTextEdit{border-radius:8px;}"
                "QMenu{border-radius:8px;padding:4px;}"
                "QMenu::item{border-radius:6px;padding:6px 18px;}"
                "QComboBox QAbstractItemView{border-radius:8px;background:#fff;}"
            )
            ss = self.styleSheet() or ""
            if "QMenu::item{border-radius" not in ss:
                self.setStyleSheet(ss + extra)
        except Exception:
            pass


    def resizeEvent(self, event):
        try:
            super().resizeEvent(event)
        except Exception:
            pass
        # 尺寸变化时重设圆角区域
        try:
            self._apply_win_round()
        except Exception:
            pass


    def set_icon_state(self, state: str):
        """状态图标：优先 assets.orb 内存解密，不落盘明文。"""
        self._icon_state = state or "disconnected"
        mapping = {
            "disconnected": "logo-main.png",
            "stopped": "logo-main.png",
            "connecting": "logo-connecting.png",
            "connected": "logo-connected.png",
            "running": "logo-connected.png",
            "tun": "logo-tun.png",
            "warning": "logo-warning.png",
        }
        name = mapping.get(self._icon_state, "logo-main.png")
        bases = []
        try:
            bases.append(Path(__file__).resolve().parent)
        except Exception:
            pass
        try:
            if getattr(sys, "frozen", False):
                bases.insert(0, Path(sys.executable).resolve().parent)
                bases.insert(0, Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)))
        except Exception:
            pass
        try:
            ic = eng.icon_from_name(name, bases)
            if ic and not ic.isNull():
                self.setWindowIcon(ic)
                if getattr(self, "tray", None):
                    self.tray.setIcon(ic)
                return
        except Exception:
            pass
        # 开发回退：icons/ 明文
        for b in bases:
            p = Path(b) / "icons" / name
            if p.exists():
                from PySide6.QtGui import QIcon
                ic = QIcon(str(p))
                self.setWindowIcon(ic)
                if getattr(self, "tray", None):
                    self.tray.setIcon(ic)
                return


    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.showNormal()
            self.raise_()
            self.activateWindow()


    
    def _tray_set_proxy(self, idx: int):
        """0清除 1自动 2PAC 3不改变 — 必须真正停代理并改图标"""
        mapping = {0: "清除", 1: "自动配置", 2: "PAC", 3: "不改变"}
        keyword = mapping.get(idx, "清除")
        self.cmb_sysproxy.blockSignals(True)
        for i in range(self.cmb_sysproxy.count()):
            if keyword in self.cmb_sysproxy.itemText(i):
                self.cmb_sysproxy.setCurrentIndex(i)
                break
        self.cmb_sysproxy.blockSignals(False)
        # 直接执行与下拉相同的逻辑
        self._on_sysproxy_changed(self.cmb_sysproxy.currentIndex())


    def _tray_set_route(self, text: str):
        for i in range(self.cmb_route.count()):
            if text in self.cmb_route.itemText(i) or self.cmb_route.itemText(i) in text:
                self.cmb_route.setCurrentIndex(i)
                break
        self._ui_log(f"路由: {self.cmb_route.currentText()}")

    def _tray_show_node(self):
        n = self.current_node or self._selected_node()
        if not n:
            self._ui_log("当前无节点")
            return
        self._ui_log(f"当前节点: [{n.get('protocol')}] {n.get('name')} {n.get('address')}:{n.get('port')}")

    def _tray_copy_proxy_cmd(self):
        from PySide6.QtWidgets import QApplication
        cmd = f'set http_proxy=http://127.0.0.1:{self.http_port}& set https_proxy=http://127.0.0.1:{self.http_port}'
        QApplication.clipboard().setText(cmd)
        self._ui_log("已复制终端代理命令")

    def _quit_app(self):
        try:
            if getattr(self, "chk_tun", None):
                try:
                    self.chk_tun.blockSignals(True)
                    self.chk_tun.setChecked(False)
                    self.chk_tun.blockSignals(False)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            self._on_stop()
        except Exception:
            pass
        try:
            eng.kill_all_cores()
        except Exception:
            pass
        try:
            eng.set_windows_proxy(False, getattr(self, "socks_port", 10808), getattr(self, "http_port", 10809))
        except Exception:
            pass
        QApplication.instance().quit()


    def _enable_elevated_drag_drop(self):
        try:
            import ctypes
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            hwnd = int(self.winId())
            WM_DROPFILES = 0x0233
            try:
                user32.ChangeWindowMessageFilterEx(hwnd, WM_DROPFILES, 1, None)
            except Exception:
                try:
                    user32.ChangeWindowMessageFilter(WM_DROPFILES, 1)
                except Exception:
                    pass
            shell32.DragAcceptFiles(hwnd, True)
        except Exception:
            pass

    def eventFilter(self, obj, event):
        try:
            from PySide6.QtCore import QEvent
            et = event.type()
            if et in (QEvent.DragEnter, QEvent.DragMove):
                md = event.mimeData()
                if md and (md.hasUrls() or md.hasText()):
                    event.acceptProposedAction()
                    return True
            if et == QEvent.Drop:
                self.dropEvent(event)
                return True
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event):
        md = event.mimeData()
        if md.hasUrls() or md.hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        md = event.mimeData()
        if md.hasUrls() or md.hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        from pathlib import Path as _P
        md = event.mimeData()
        paths = []
        if md.hasUrls():
            for url in md.urls():
                p = url.toLocalFile()
                if p:
                    paths.append(p)
        total = 0
        for path in paths:
            nodes = []
            try:
                nodes = eng.parse_local_file(path)
            except Exception as e1:
                try:
                    text = _P(path).read_text(encoding="utf-8", errors="ignore")
                    if hasattr(eng, "parse_nodes_any"):
                        nodes = eng.parse_nodes_any(text)
                    else:
                        nodes = eng.parse_share_links(text)
                except Exception as e2:
                    self._ui_log(f"导入失败 {path}: {e1} / {e2}", "ERROR")
                    continue
            if not nodes:
                self._ui_log(f"未解析到节点: {path}", "WARN")
                continue
            stem = _P(path).stem
            for n in nodes:
                if isinstance(n, dict) and not n.get("_group"):
                    n["_group"] = f"本地：{stem}"
            self._merge_nodes(nodes)
            total += len(nodes)
            self._ui_log(f"拖入导入 {_P(path).name}: {len(nodes)} 节点")
        if not paths and md.hasText():
            text = md.text() or ""
            try:
                nodes = eng.parse_nodes_any(text) if hasattr(eng, "parse_nodes_any") else eng.parse_share_links(text)
            except Exception as e:
                self._ui_log(f"拖入文本失败: {e}", "ERROR")
                nodes = []
            if nodes:
                for n in nodes:
                    if isinstance(n, dict):
                        n.setdefault("_group", "单节点")
                self._merge_nodes(nodes)
                total += len(nodes)
        if total:
            try:
                self._refresh_table()
            except Exception:
                pass
            try:
                self._rebuild_group_tabs()
            except Exception:
                pass
            try:
                self._save_state()
            except Exception:
                pass
            self._ui_log(f"拖入完成，当前共 {len(self.nodes)} 节点")
        event.acceptProposedAction()


    def closeEvent(self, event):
        if self.chk_tray.isChecked():
            event.ignore()
            self.hide()
            self.tray.showMessage("Orbit", "已最小化到托盘", QSystemTrayIcon.Information, 1200)
        else:
            self._quit_app()
            event.accept()

    # ───────── 日志 ─────────
    def _log_scroll_end(self):
        """自动滚动到末尾（真正滚到底）。"""
        try:
            sb = self.log.verticalScrollBar()
            sb.setValue(sb.maximum())
            # 再异步一次，避免 append 后高度未更新
            QTimer.singleShot(0, lambda: sb.setValue(sb.maximum()))
        except Exception:
            pass

    def _setup_log_timers(self):
        """自动刷新：定时把核心日志 tail 进运行日志。"""
        if getattr(self, "_log_timer", None):
            return
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(1000)
        self._log_timer.timeout.connect(self._on_log_timer)
        self._log_timer.start()
        self._core_log_pos = 0

    def _on_log_timer(self):
        """自动刷新：轻量重绘/滚动，不每秒读核心日志文件。"""
        try:
            if not getattr(self, "chk_log_autorefresh", None) or not self.chk_log_autorefresh.isChecked():
                return
            try:
                if (self.ed_log_filter.text() or "").strip():
                    self._apply_log_filter()
            except Exception:
                pass
            if getattr(self, "chk_log_autoscroll", None) is None or self.chk_log_autoscroll.isChecked():
                self._log_scroll_end()
        except Exception:
            pass


    def _ui_log(self, msg: str, level: str = "INFO"):
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        color = "#16A34A"
        lv = level.upper()
        if lv in ("ERROR", "ERR") or "失败" in msg or "错误" in msg:
            color, lv = "#DC2626", "ERROR"
        elif lv in ("WARN", "WARNING") or "警告" in msg or "未解析" in msg:
            color, lv = "#D97706", "WARN"
        html = f'<span style="color:{color}">[{ts}] {msg}</span>'
        if not hasattr(self, "_log_lines"):
            self._log_lines = []
        self._log_lines.append((lv, html))
        # 超过 2000 条截断
        if len(self._log_lines) > 2000:
            self._log_lines = self._log_lines[-1500:]
        kw = ""
        try:
            kw = (self.ed_log_filter.text() or "").strip().lower()
        except Exception:
            pass
        if not kw or kw in msg.lower() or kw in lv.lower():
            self.log.append(html)
        try:
            if getattr(self, "chk_log_autoscroll", None) is None or self.chk_log_autoscroll.isChecked():
                self._log_scroll_end()
        except Exception:
            pass
        try:
            eng.write_log(msg, lv)
        except Exception:
            pass

    def _log(self, msg, level="info"):
        self._ui_log(str(msg), "ERROR" if level in ("err", "error") else (
            "WARN" if level in ("warn", "warning") else "INFO"))

    def _copy_log(self):
        try:
            self.log.selectAll()
            self.log.copy()
            self.log.moveCursor(QTextCursor.End)
        except Exception:
            pass

    def _clear_log(self):
        try:
            self._log_lines = []
            self.log.clear()
        except Exception:
            pass

    def _apply_log_filter(self):
        try:
            kw = (getattr(self, "ed_log_filter", None).text() if getattr(self, "ed_log_filter", None) else "") or ""
            kw = kw.strip().lower()
            self.log.clear()
            for level, html in (getattr(self, "_log_lines", None) or []):
                if kw and kw not in str(html).lower():
                    continue
                self.log.append(html)
            if getattr(self, "chk_log_autoscroll", None) is None or self.chk_log_autoscroll.isChecked():
                self.log.moveCursor(QTextCursor.End)
        except Exception:
            pass

    def _open_url(self, url: str):
        try:
            import webbrowser
            webbrowser.open(url)
            self._ui_log(f"已打开: {url}")
        except Exception as e:
            self._ui_log(f"打开链接失败: {e}", "ERROR")

    def _check_update(self):
        """检查 GitHub Releases 是否有新版本（仅提示）。"""
        self._ui_log("正在检查更新…")
        try:
            import urllib.request, json
            req = urllib.request.Request(
                "https://api.github.com/repos/Cuarentas/Orbit/releases/latest",
                headers={"User-Agent": "Orbit-Client"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            tag = (data.get("tag_name") or "").lstrip("vV")
            cur = str(getattr(eng, "APP_VERSION", "") or "")
            if tag and cur and tag != cur:
                self._ui_log(f"发现新版本: v{tag}（当前 v{cur}）", "WARN")
                self._open_url(data.get("html_url") or "https://github.com/Cuarentas/Orbit/releases")
            else:
                self._ui_log(f"已是最新或无法比较（当前 v{cur}，远端 {tag or '未知'}）")
        except Exception as e:
            self._ui_log(f"检查更新失败: {e}", "WARN")
            self._open_url("https://github.com/Cuarentas/Orbit/releases")

    def _open_log_dir(self):
        d = eng.get_log_dir()
        try:
            os.startfile(str(d))
        except Exception:
            self._ui_log(f"日志目录: {d}")

    def _open_app_dir(self):
        try:
            os.startfile(str(self._base))
        except Exception:
            self._ui_log(str(self._base))

    # ───────── 状态 / 表 ─────────
    def _load_state(self):
        s = eng.load_settings()
        self.nodes = s.get("nodes") or []
        if not isinstance(self.nodes, list):
            self.nodes = []
        self.socks_port = int(s.get("socks_port") or 10808)
        self.http_port = int(s.get("http_port") or 10809)
        self.sp_socks.setValue(self.socks_port)
        self.sp_http.setValue(self.http_port)
        # 从节点收集分组
        groups = ["所有"]
        for n in self.nodes:
            g = str(n.get("_group") or n.get("group") or "").strip()
            if g and g not in groups:
                groups.append(g)
        self._groups = groups
        self._rebuild_group_chips()
        self._refresh_table()
        eng.get_log_dir()
        self._ui_log(f"已加载 {len(self.nodes)} 个节点")
        self._ui_log(f"日志目录: {eng.get_log_dir()}")

    def _save_state(self):
        eng.save_settings({
            "nodes": self.nodes,
            "socks_port": int(self.sp_socks.value()),
            "http_port": int(self.sp_http.value()),
        })

    def _apply_status(self):
        self.sb_ports.setText(f"本　地:[mixed:{self.socks_port}]")
        self.sb_lan.setText(f"局域网:[mixed:{self.lan_port}]")
        if self.running:
            self.lbl_status.setText("运行中")
            self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;")
        else:
            self.lbl_status.setText("未运行")
            self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
            try:
                self.set_icon_state("disconnected")
            except Exception:
                pass
        self._update_title()


    def _on_ping_one(self):
        """闪电：只测当前选中的一个节点"""
        node = self._selected_node()
        if not node:
            self._ui_log("请先选中一个节点再测速", "WARN")
            return
        self._run_ping([node], select_best=False)

    def _on_ping_group(self):
        """仪表盘：测当前分组全部节点（多线程）"""
        if not self.nodes:
            self._ui_log("没有节点可测速", "WARN")
            return
        if self._active_group == "所有":
            targets = list(self.nodes)
        else:
            targets = [n for n in self.nodes if str(n.get("_group") or n.get("group") or "") == self._active_group]
        if not targets:
            self._ui_log("当前分组没有节点", "WARN")
            return
        self._run_ping(targets, select_best=True)


    def _copy_selected_nodes(self):
        """Ctrl+C：复制选中节点为分享链接。"""
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        vis = self._visible_nodes()
        links = []
        for r in rows:
            if 0 <= r < len(vis):
                link = eng.node_to_share(vis[r])
                if link:
                    links.append(link)
        if not links:
            # 退回当前节点
            if self.current_node:
                link = eng.node_to_share(self.current_node)
                if link:
                    links.append(link)
        if not links:
            self._ui_log("没有可复制的节点链接", "WARN")
            return
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText("\n".join(links))
            self._ui_log(f"已复制 {len(links)} 条节点链接")
        except Exception as e:
            self._ui_log(f"复制失败: {e}", "ERROR")

    def _paste_nodes_from_clipboard(self):
        """Ctrl+V：粘贴分享链接/订阅文本，自动分到「单节点」组。"""
        try:
            from PySide6.QtWidgets import QApplication
            text = QApplication.clipboard().text() or ""
        except Exception:
            text = ""
        if not text.strip():
            self._ui_log("剪贴板为空", "WARN")
            return
        try:
            nodes = eng.parse_nodes_any(text)
        except Exception as e:
            self._ui_log(f"解析失败: {e}", "ERROR")
            return
        if not nodes:
            self._ui_log("剪贴板中未识别到节点", "WARN")
            return
        # 按行尽量保留原始链接
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for i, n in enumerate(nodes):
            n["_group"] = "单节点"
            n["group"] = "单节点"
            if i < len(lines) and ("://" in lines[i] or lines[i].startswith("ss://")):
                n["_raw"] = lines[i]
        self.nodes.extend(nodes)
        self._active_group = "单节点"
        try:
            self._rebuild_group_tabs()
        except Exception:
            pass
        try:
            self._save_state()
        except Exception:
            pass
        self._refresh_table()
        self._ui_log(f"已粘贴 {len(nodes)} 个节点 → 分组「单节点」")

    def _run_ping(self, targets: list, select_best: bool = True):
        """测速：进度写在节点「延迟」列，不刷运行日志。"""
        if not targets:
            return
        self._ui_log(f"开始测速: {len(targets)} 个节点")
        for b in (getattr(self, "btn_latency", None), getattr(self, "btn_speed", None)):
            if b is not None:
                try:
                    b.setEnabled(False)
                except Exception:
                    pass
        # 延迟列先显示「测速中...」
        keys = set()
        for n in targets:
            try:
                n["latency"] = -2
                keys.add(eng.node_key(n))
            except Exception:
                pass
        for n in self.nodes:
            if eng.node_key(n) in keys:
                n["latency"] = -2
        try:
            self._refresh_table()
        except Exception:
            pass

        outer = self
        class _W(QThread):
            progress = Signal(int, int)
            one_done = Signal(object)  # node dict with latency
            finished_ok = Signal(list)

            def __init__(self, nodes, single=False):
                super().__init__()
                self.nodes = nodes
                self.single = single

            def run(self):
                total = len(self.nodes)
                out = [None] * total
                done = 0

                def _one(idx_n):
                    idx, n = idx_n
                    try:
                        ms = eng.ping_node(n, timeout=3.0)
                    except Exception:
                        ms = -1
                    nn = dict(n)
                    nn["latency"] = ms
                    # 单节点 / 分组：测速（经本地代理端口或粗估）
                    if isinstance(ms, int) and ms >= 0:
                        try:
                            hp = 10809
                            try:
                                hp = int(getattr(outer, "http_port", None) or 10809)
                            except Exception:
                                pass
                            spd = eng.quick_speed_mbps(n, timeout=5.0, http_port=hp)
                            if spd is not None:
                                nn["speed"] = spd
                        except Exception:
                            pass
                    return idx, nn

                with ThreadPoolExecutor(max_workers=min(32, max(8, total))) as ex:
                    futs = [ex.submit(_one, (i, n)) for i, n in enumerate(self.nodes)]
                    for fut in as_completed(futs):
                        idx, nn = fut.result()
                        out[idx] = nn
                        done += 1
                        self.one_done.emit(nn)
                        self.progress.emit(done, total)
                self.finished_ok.emit([x for x in out if x is not None])

        self._ping_worker = _W(targets, single=(len(targets) == 1))

        def on_one(nn):
            try:
                k = eng.node_key(nn)
                for n in self.nodes:
                    if eng.node_key(n) == k:
                        n["latency"] = nn.get("latency")
                        if nn.get("speed") is not None:
                            n["speed"] = nn.get("speed")
                        break
                # 轻量刷新：只重绘延迟列也可，这里全表刷新保持简单
                self._refresh_table()
            except Exception:
                pass

        def on_prog(a, b):
            # 不写运行日志，避免刷屏
            pass

        def on_done(nodes):
            mp = {eng.node_key(n): n for n in nodes}
            for n in self.nodes:
                k = eng.node_key(n)
                if k in mp:
                    n["latency"] = mp[k].get("latency")
                    if mp[k].get("speed") is not None:
                        n["speed"] = mp[k].get("speed")
            try:
                self._save_state()
            except Exception:
                pass
            for b in (getattr(self, "btn_latency", None), getattr(self, "btn_speed", None)):
                if b is not None:
                    try:
                        b.setEnabled(True)
                    except Exception:
                        pass
            ok = sum(1 for n in nodes if isinstance(n.get("latency"), int) and n["latency"] >= 0)
            self._ui_log(f"测速完成: 成功 {ok}/{len(nodes)}")
            best = None
            for n in nodes:
                lat = n.get("latency")
                if isinstance(lat, int) and lat >= 0:
                    if best is None or lat < best.get("latency", 10**9):
                        best = n
            def _lat_key(x):
                lat = x.get("latency")
                if isinstance(lat, int) and lat >= 0:
                    return (0, lat)
                return (1, 10**9)
            try:
                # 当前分组内排序
                if self._active_group == "所有":
                    self.nodes.sort(key=_lat_key)
                else:
                    g = self._active_group
                    part = [n for n in self.nodes if str(n.get("_group") or n.get("group") or "") == g]
                    rest = [n for n in self.nodes if str(n.get("_group") or n.get("group") or "") != g]
                    part.sort(key=_lat_key)
                    self.nodes = part + rest
            except Exception:
                pass
            if select_best and best is not None and not self.running:
                self.current_node = best
                self._refresh_table()
                try:
                    name = best.get("name") or best.get("address") or ""
                    self._ui_log(f"最低延迟: {name}（{best.get('latency')}ms）")
                    if hasattr(self, "sb_node"):
                        self.sb_node.setText(f"当前节点: {name}")
                except Exception:
                    pass
            else:
                self._refresh_table()

        self._ping_worker.one_done.connect(on_one)
        self._ping_worker.progress.connect(on_prog)
        self._ping_worker.finished_ok.connect(on_done)
        self._ping_worker.start()


    def _select_node_in_table(self, node: dict):
        key = eng.node_key(node)
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.data(Qt.UserRole) == key:
                self.table.selectRow(r)
                self.table.scrollToItem(it)
                for c in range(self.table.columnCount()):
                    cell = self.table.item(r, c)
                    if cell:
                        cell.setBackground(QColor("#DBEAFE"))
                break



    def _on_header_clicked(self, col: int):
        """点击表头：按该列排序（延迟用数值，超时垫底）"""
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = True
        # 仅对当前可见组内节点排序
        def key_fn(n):
            if col == 1:
                return str(n.get("protocol") or "").lower()
            if col == 2:
                return str(n.get("name") or "").lower()
            if col == 3:
                return str(n.get("address") or "").lower()
            if col == 4:
                try: return int(n.get("port") or 0)
                except Exception: return 0
            if col == 5:
                return str(n.get("network") or n.get("transport") or "").lower()
            if col == 6:
                return str(n.get("tls") or "").lower()
            if col == 7:
                return str(n.get("_group") or n.get("group") or "").lower()
            if col == 8:
                lat = n.get("latency")
                if isinstance(lat, int) and lat >= 0:
                    return lat
                return 10**9
            if col == 9:
                return str(n.get("speed") or "")
            return str(n.get("name") or "")
        # 稳定排序：只重排 self.nodes 中当前组相关，或全体
        try:
            self.nodes.sort(key=key_fn, reverse=not self._sort_asc)
        except Exception:
            pass
        self._refresh_table()
        # 表头指示
        hdr = self.table.horizontalHeader()
        hdr.setSortIndicator(col, Qt.AscendingOrder if self._sort_asc else Qt.DescendingOrder)
        hdr.setSortIndicatorShown(True)

    def _fmt_traffic(self, v):
        try:
            if v in (None, "", "-"):
                return ""
            n = float(v)
            if n < 1024:
                return f"{int(n)} B"
            if n < 1024 ** 2:
                return f"{n/1024:.1f} KB"
            if n < 1024 ** 3:
                return f"{n/(1024**2):.1f} MB"
            return f"{n/(1024**3):.2f} GB"
        except Exception:
            return str(v) if v else ""

    def _mid_ellipsis(self, text: str, max_len: int = 28) -> str:
        s = str(text or "")
        if len(s) <= max_len:
            return s
        keep = max_len - 3
        left = keep // 2
        right = keep - left
        return s[:left] + "..." + s[-right:]

    
    def _is_active_node(self, n: dict) -> bool:
        """当前「活动」节点：以 current_node 为准（选定即标记；热切后跟新节点）。"""
        if not n or not self.current_node:
            return False
        try:
            if eng.node_key(n) == eng.node_key(self.current_node):
                return True
        except Exception:
            pass
        # 宽松兜底：同地址+端口+名称
        try:
            c = self.current_node
            return (
                str(n.get("address") or "") == str(c.get("address") or "")
                and str(n.get("port") or "") == str(c.get("port") or "")
                and str(n.get("name") or "") == str(c.get("name") or "")
            )
        except Exception:
            return False

    def _scroll_to_current(self):
        try:
            if not self.current_node:
                return
            key = eng.node_key(self.current_node)
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 0)
                if it and it.data(Qt.UserRole) == key:
                    self.table.selectRow(r)
                    self.table.scrollToItem(it)
                    break
        except Exception:
            pass

    def _purge_empty_nodes(self):
        # 必须有地址+协议/端口，避免「仅 ★ 名称」空白行
        cleaned = []
        for n in (self.nodes or []):
            if not isinstance(n, dict):
                continue
            addr = str(n.get("address") or "").strip()
            proto = str(n.get("protocol") or "").strip()
            port = str(n.get("port") or "").strip()
            if not addr:
                continue
            if not proto and not port:
                continue
            cleaned.append(n)
        self.nodes = cleaned

    def _refresh_table(self, filter_kw: str = None):
        try:
            self._purge_empty_nodes()
        except Exception:
            pass
        kw = (filter_kw if filter_kw is not None else self.ed_search.text()).strip().lower()
        self.table.setSortingEnabled(False)
        self.table.blockSignals(True)
        # 先收集完整行，再一次性写入，避免热切时出现半空行
        rows = []
        for n in self.nodes:
            if not isinstance(n, dict):
                continue
            if not str(n.get("address") or "").strip():
                continue
            if not str(n.get("protocol") or "").strip() and not str(n.get("port") or "").strip():
                continue
            g = str(n.get("_group") or n.get("group") or "")
            if getattr(self, "_active_group", "所有") != "所有" and g != self._active_group:
                continue
            blob = " ".join([
                str(n.get("protocol") or ""),
                str(n.get("name") or ""),
                str(n.get("address") or ""),
                g,
            ]).lower()
            if kw and kw not in blob:
                proto = str(n.get("protocol") or "").lower()
                alias = {"tr": "trojan", "vl": "vless", "vm": "vmess", "ss": "shadowsocks"}
                if alias.get(kw) != proto and kw != proto:
                    continue
            lat = n.get("latency")
            if lat == -2:
                lat_s = "测速中..."
            elif isinstance(lat, int) and lat >= 0:
                lat_s = str(lat)
            elif lat == -1:
                lat_s = "超时"
            else:
                lat_s = "-"
            tls = str(n.get("tls") or n.get("security") or "") or "-"
            is_active = self._is_active_node(n)
            is_running = bool(self.running and is_active)
            star = ""  # 活动标记改用红色圆形星图标
            vals = [
                "",  # 序号稍后写
                str(n.get("protocol") or "").upper(),
                star + str(n.get("name") or ""),
                self._mid_ellipsis(str(n.get("address") or ""), 36),
                str(n.get("port") or ""),
                str(n.get("network") or n.get("transport") or "-"),
                tls,
                self._mid_ellipsis(g or "-", 16),
                lat_s,
                (f'{n.get("speed")} MB/s' if n.get("speed") not in (None, "", "-") else "-"),
                self._fmt_traffic(n.get("up_today") or n.get("upload_today")),
                self._fmt_traffic(n.get("down_today") or n.get("download_today")),
                self._fmt_traffic(n.get("up_total") or n.get("upload_total")),
                self._fmt_traffic(n.get("down_total") or n.get("download_total")),
            ]
            rows.append((n, vals, is_active, is_running, lat, g))

        self.table.clearContents()
        self.table.setRowCount(len(rows))
        for row, (n, vals, is_active, is_running, lat, g) in enumerate(rows):
            if is_running:
                name_color = QColor("#EF4444")
                bg, fg = QColor("#1E40AF"), QColor("#F8FAFC")
            elif is_active:
                name_color = QColor("#EA580C")
                bg, fg = QColor("#BFDBFE"), QColor("#1E3A8A")
            else:
                name_color = bg = fg = None
            for col, v in enumerate(vals):
                item = QTableWidgetItem(str(v) if col != 0 else str(row + 1))
                item.setData(Qt.UserRole, eng.node_key(n))
                if col == 2 and is_active:
                    try:
                        item.setIcon(_active_star_icon(16, running=is_running))
                    except Exception:
                        pass
                if col == 3:
                    item.setToolTip(str(n.get("address") or ""))
                if col == 7:
                    item.setToolTip(g or "")
                if col == 8:
                    lat_n = _parse_lat(lat)
                    if isinstance(lat_n, int) and lat_n >= 0:
                        item.setData(Qt.UserRole + 1, lat_n)
                    else:
                        item.setData(Qt.UserRole + 1, 10**9)
                if is_active and bg is not None:
                    item.setBackground(bg)
                    item.setForeground(fg if col != 2 else (name_color or fg))
                    if col == 2:
                        f = item.font(); f.setBold(True); item.setFont(f)
                # 延迟颜色（最后上色，不依赖外层 lat_s）
                if col == 8:
                    lat_n = _parse_lat(lat)
                    if lat_n is None:
                        pass
                    elif lat_n == -1:
                        item.setForeground(QBrush(QColor(220, 38, 38)))  # 超时 红
                    elif lat_n < 500:
                        item.setForeground(QBrush(QColor(22, 163, 74)))   # <500 绿
                    elif lat_n < 1000:
                        item.setForeground(QBrush(QColor(202, 138, 4)))   # 500-999 黄
                    else:
                        item.setForeground(QBrush(QColor(220, 38, 38)))   # >=1000 红
                self.table.setItem(row, col, item)
        self.table.blockSignals(False)
        try:
            self.sb_count.setText(f"节点: {len(self.nodes)}（显示 {len(rows)}）")
        except Exception:
            pass
        try:
            self._scroll_to_current()
        except Exception:
            pass



    def _fit_table_cols(self):
        """压缩空白，总下载列贴齐右侧工具区。"""
        try:
            hdr = self.table.horizontalHeader()
            hdr.setStretchLastSection(False)
            # 合理默认宽
            widths = {
                0: 40, 1: 64, 2: 160, 3: 140, 4: 52, 5: 72, 6: 48, 7: 88,
                8: 72, 9: 80, 10: 72, 11: 72, 12: 72, 13: 72,
            }
            for c, w in widths.items():
                if c < self.table.columnCount():
                    self.table.setColumnWidth(c, w)
        except Exception:
            pass

    def _renumber_rows(self):
        """排序后序号始终按当前可见顺序 1..n"""
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is None:
                item = QTableWidgetItem()
                key = None
                # 尝试保留 UserRole
                self.table.setItem(row, 0, item)
            else:
                key = item.data(Qt.UserRole)
            # 用 proxy 映射：QTableWidget 排序会移动 items，row 即当前显示序
            item.setText(str(row + 1))
            item.setTextAlignment(Qt.AlignCenter)
            if key is not None:
                item.setData(Qt.UserRole, key)

    def _autofit_columns(self):
        self.table.resizeColumnsToContents()
        self._ui_log("已自动调整列宽")

    def _find_node_by_key(self, key: str):
        for n in self.nodes:
            if eng.node_key(n) == key:
                return n
        return None

    def _selected_node(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return self.current_node
        item = self.table.item(rows[0].row(), 0)
        if not item:
            return None
        return self._find_node_by_key(item.data(Qt.UserRole))

    # ───────── 业务动作 ─────────
    def _on_search(self):
        self._refresh_table(self.ed_search.text())
        self._ui_log(f"过滤「{self.ed_search.text().strip() or '*'}」")

    def _on_paste_import(self):
        clip = QApplication.clipboard().text() or ""
        if not clip.strip():
            self._ui_log("剪贴板为空", "WARN")
            return
        self.ed_url.setText(clip.strip())
        self._on_load_url()

    def _on_import_local(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入本地订阅/节点", "",
            "Supported (*.txt *.yaml *.yml *.json);;All (*.*)"
        )
        if not path:
            return
        try:
            nodes = eng.parse_local_file(path)
        except Exception as e:
            self._ui_log(f"导入失败: {e}", "ERROR")
            return
        if not nodes:
            self._ui_log("未解析到节点", "WARN")
            return
        self._merge_nodes(nodes)
        self._ui_log(f"导入完成，当前共 {len(self.nodes)} 节点")

    
    def _on_load_url(self):
        url = self.ed_url.text().strip()
        if not url:
            self._ui_log("请填写订阅 URL 或节点链接", "WARN")
            return
        self._ui_log("正在拉取…")
        try:
            if url.startswith("http://") or url.startswith("https://"):
                nodes = eng.fetch_subscription(url)
            else:
                nodes = eng.parse_share_links(url)
                for n in nodes:
                    n.setdefault("_group", "单节点")
                    n.setdefault("group", "单节点")
        except Exception as e:
            self._ui_log(f"加载失败: {e}", "ERROR")
            return
        if not nodes:
            self._ui_log("未解析到节点", "WARN")
            return
        new_g = None
        for n in nodes:
            new_g = str(n.get("_group") or n.get("group") or "") or new_g
        self._merge_nodes(nodes)
        if new_g:
            self._active_group = new_g
            self._rebuild_group_chips()
            self._refresh_table()
        self.ed_url.clear()
        self._ui_log(f"加载完成，当前共 {len(self.nodes)} 节点 → 分组「{new_g or '默认'}」")


    def _merge_nodes(self, nodes: list):
        exist = {eng.node_key(n) for n in self.nodes}
        for n in nodes:
            k = eng.node_key(n)
            if k not in exist:
                self.nodes.append(n)
                exist.add(k)
                g = str(n.get("_group") or n.get("group") or "").strip()
                if g and g not in self._groups:
                    self._groups.append(g)
        self._rebuild_group_chips()
        self._save_state()
        self._refresh_table()

    def _on_update_subs(self, via_proxy: bool, all_subs: bool):
        self._ui_log(f"更新订阅（{'全部' if all_subs else '当前'}，{'经代理' if via_proxy else '直连'}）— 框架占位，请用加载/导入")


    def _on_group_settings(self):
        """笔：编辑当前选中的订阅分组（对标 v2rayN）"""
        gname = self._active_group
        if not gname or gname == "所有":
            # 选第一个非「所有」
            others = [g for g in self._groups if g != "所有"]
            if not others:
                self._ui_log("请先添加或选中一个订阅分组", "WARN")
                return
            gname = others[0]
        self._open_group_dialog(edit_name=gname)

    def _on_add_grp_menu(self):
        """加号：添加全新订阅分组（对标 v2rayN）"""
        self._open_group_dialog(edit_name=None)

    def _open_group_dialog(self, edit_name: str = None):
        from PySide6.QtWidgets import (
            QDialog, QFormLayout, QDialogButtonBox, QSpinBox, QCheckBox, QLabel
        )
        dlg = QDialog(self)
        dlg.setWindowTitle("订阅分组设置")
        dlg.setMinimumWidth(480)
        dlg.setStyleSheet(
            "QDialog{background:#F5F5F5;}"
            "QLineEdit,QSpinBox,QComboBox,QTextEdit{border:1px solid #D1D5DB;border-radius:8px;padding:6px 10px;background:white;}"
            "QPushButton{border-radius:8px;padding:8px 18px;}"
        )
        form = QFormLayout(dlg)
        form.setSpacing(10)
        form.setContentsMargins(20, 16, 20, 16)

        ed_alias = QLineEdit()
        ed_alias.setPlaceholderText("分组别名")
        ed_url = QLineEdit()
        ed_url.setPlaceholderText("普通分组此处请留空")
        chk_upd = QCheckBox("启用更新")
        sp_interval = QSpinBox(); sp_interval.setRange(0, 10080); sp_interval.setValue(0)
        sp_interval.setPrefix("间隔(分钟) ")
        ed_filter = QLineEdit(); ed_filter.setPlaceholderText("普通分组此处请留空")
        ed_ua = QLineEdit(); ed_ua.setPlaceholderText("普通分组此处请留空")
        ed_remark = QLineEdit(); ed_remark.setPlaceholderText("备注备忘")
        sp_sort = QSpinBox(); sp_sort.setRange(0, 999); sp_sort.setValue(0)

        # 预填编辑
        meta = getattr(self, "_group_meta", {}).get(edit_name or "", {})
        if edit_name:
            ed_alias.setText(edit_name)
            ed_url.setText(meta.get("url", ""))
            chk_upd.setChecked(bool(meta.get("auto_update")))
            sp_interval.setValue(int(meta.get("interval") or 0))
            ed_filter.setText(meta.get("filter", ""))
            ed_ua.setText(meta.get("ua", ""))
            ed_remark.setText(meta.get("remark", ""))
            sp_sort.setValue(int(meta.get("sort") or 0))

        form.addRow("别名", ed_alias)
        form.addRow("可选地址 (Url)", ed_url)
        row_upd = QHBoxLayout()
        row_upd.addWidget(chk_upd)
        row_upd.addWidget(sp_interval)
        form.addRow("启用更新", row_upd)
        form.addRow("别名正则过滤", ed_filter)
        form.addRow("User Agent(可选)", ed_ua)
        form.addRow("排序", sp_sort)
        form.addRow("备注备忘", ed_remark)

        tips = QLabel("填写 URL 后点确定将拉取订阅并写入该分组；仅改别名则重命名分组。")
        tips.setWordWrap(True)
        tips.setStyleSheet("color:#6B7280;font-size:12px;")
        form.addRow(tips)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("确定")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.button(QDialogButtonBox.Ok).setStyleSheet("background:#3B82F6;color:white;border-radius:8px;")
        form.addRow(bb)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        if dlg.exec() != QDialog.Accepted:
            return

        alias = ed_alias.text().strip()
        if not alias:
            self._ui_log("别名不能为空", "WARN")
            return
        url = ed_url.text().strip()
        if not hasattr(self, "_group_meta"):
            self._group_meta = {}

        if edit_name and edit_name != alias:
            # 重命名分组：节点 _group 字段同步
            for n in self.nodes:
                if str(n.get("_group") or n.get("group") or "") == edit_name:
                    n["_group"] = alias
                    n["group"] = alias
            if edit_name in self._groups:
                self._groups = [("所有" if g == "所有" else (alias if g == edit_name else g)) for g in self._groups]
            meta_old = self._group_meta.pop(edit_name, {})
            self._group_meta[alias] = meta_old
            if self._active_group == edit_name:
                self._active_group = alias

        if alias not in self._groups:
            self._groups.append(alias)

        # 按 sort 数字重排分组（小在前）
        self._group_meta[alias] = {
            "url": url,
            "auto_update": chk_upd.isChecked(),
            "interval": sp_interval.value(),
            "filter": ed_filter.text().strip(),
            "ua": ed_ua.text().strip(),
            "remark": ed_remark.text().strip(),
            "sort": sp_sort.value(),
        }

        # 按 meta.sort 重排 self._groups（「所有」置顶）
        try:
            others = [g for g in self._groups if g != "所有"]
            others.sort(key=lambda g: int((self._group_meta.get(g) or {}).get("sort") or 0))
            self._groups = ["所有"] + (["收藏"] if "收藏" in others else []) + [g for g in others if g != "收藏"]
            self._rebuild_group_chips()
        except Exception:
            pass
        if url.startswith("http://") or url.startswith("https://"):
            self._ui_log(f"正在拉取订阅 → 分组「{alias}」…")
            try:
                nodes = eng.fetch_subscription(url, group_name=alias)
            except Exception as e:
                self._ui_log(f"加载失败: {e}", "ERROR")
                nodes = []
            if nodes:
                # 同组替换：先删该组旧节点再合并
                self.nodes = [n for n in self.nodes if str(n.get("_group") or n.get("group") or "") != alias]
                self._merge_nodes(nodes)
                self._active_group = alias
                self._ui_log(f"分组「{alias}」已更新，节点 {len(nodes)} 个")
            else:
                self._ui_log("未解析到节点", "WARN")
        else:
            self._rebuild_group_chips()
            self._save_state()
            self._refresh_table()
            self._ui_log(f"分组「{alias}」已保存")


    def _on_add_group(self):
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "添加分组", "分组名称：")
        if ok and name.strip() and name.strip() not in self._groups:
            self._groups.append(name.strip())
            self._rebuild_group_chips()
            self._ui_log(f"已添加分组: {name.strip()}")

    def _show_settings_dialog(self):
        from PySide6.QtWidgets import QDialog, QFormLayout, QDialogButtonBox, QVBoxLayout as QV
        dlg = QDialog(self)
        dlg.setWindowTitle("参数设置")
        dlg.resize(380, 280)
        lay = QV(dlg)
        form = QFormLayout()
        self.chk_tray.show()
        form.addRow(self.chk_tray)
        self.sp_socks.show(); self.sp_http.show()
        form.addRow("SOCKS 端口", self.sp_socks)
        form.addRow("HTTP 端口", self.sp_http)
        form.addRow(self.chk_tun)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(dlg.accept)
        lay.addWidget(bb)
        dlg.exec()
        self.socks_port = int(self.sp_socks.value())
        self.http_port = int(self.sp_http.value())
        self._apply_status()

    def _restart_as_admin(self):
        self._ui_log("请右键以管理员身份运行 Orbit（自动提权后续接入）", "WARN")

    
    def _on_sysproxy_changed(self, idx: int = 0):
        """0清除 1自动配置 2PAC 3不改变"""
        text = self.cmb_sysproxy.currentText()
        if "清除" in text:
            # 真正停止核心 + 清注册表 + 图标回到未连接
            try:
                if getattr(self, "proxy_proc", None) and self.proxy_proc.poll() is None:
                    self.proxy_proc.terminate()
                    try:
                        self.proxy_proc.wait(timeout=2)
                    except Exception:
                        try:
                            self.proxy_proc.kill()
                        except Exception:
                            pass
            except Exception:
                pass
            self.proxy_proc = None
            self.running = False
            try:
                (eng.reset_system_proxy_full() if hasattr(eng, "reset_system_proxy_full") else eng.set_windows_proxy(False, self.socks_port, self.http_port))
            except Exception as e:
                self._ui_log(f"清除代理失败: {e}", "WARN")
            try:
                self.lbl_status.setText("未运行")
                self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
            except Exception:
                pass
            try:
                self.set_icon_state("disconnected")
            except Exception:
                pass
            # 停止后恢复默认端口
            try:
                self.socks_port, self.http_port = 10808, 10809
                self.lan_port = 10808
                if hasattr(self, "sp_socks"):
                    self.sp_socks.blockSignals(True)
                    self.sp_socks.setValue(10808)
                    self.sp_socks.blockSignals(False)
                if hasattr(self, "sp_http"):
                    self.sp_http.blockSignals(True)
                    self.sp_http.setValue(10809)
                    self.sp_http.blockSignals(False)
            except Exception:
                pass
            try:
                self.set_icon_state("disconnected")
            except Exception:
                pass
            self._ui_log("已清除系统代理，代理已停止")
            self._apply_status()
        elif "自动配置" in text or text.strip() == "系统代理":
            # 对标 v2rayN：优先已回车正式选定的节点；否则用当前高亮并自动正式选定
            node = self.current_node or getattr(self, "_preselect_node", None) or self._selected_node()
            if node and node is not self.current_node:
                try:
                    self._confirm_select_node(node)
                except Exception:
                    self.current_node = node
            if not node:
                self._ui_log("请先单击节点并按回车正式选定，再开系统代理", "WARN")
                self.cmb_sysproxy.blockSignals(True)
                for i in range(self.cmb_sysproxy.count()):
                    if "清除" in self.cmb_sysproxy.itemText(i):
                        self.cmb_sysproxy.setCurrentIndex(i)
                        break
                self.cmb_sysproxy.blockSignals(False)
                return
            self.current_node = node
            if not self.running:
                self._on_start()
            else:
                try:
                    eng.set_windows_proxy(True, self.socks_port, getattr(self, "_proxy_http_port", None) or self.http_port)
                    self._ui_log(f"系统代理已设置 127.0.0.1:{self.http_port}")
                except Exception as e:
                    self._ui_log(f"设置系统代理失败: {e}", "ERROR")
        elif "PAC" in text:
            self._ui_log("PAC 模式：框架已选中（完整 PAC 文件后续版本）")
        else:
            # 不改变系统代理：不停核心，只不写注册表
            self._ui_log("不改变系统代理（核心若在运行则保持）")


    def _add_node_from_dialog(self, data: dict):
        if not data:
            return
        data.setdefault("group", self._active_group if self._active_group != "所有" else "单节点:手动")
        data.setdefault("latency", -1)
        data.setdefault("speed", "")
        # 去重：同协议+地址+端口+name
        key = (data.get("protocol"), data.get("address"), data.get("port"), data.get("name"))
        for n in self.nodes:
            if (n.get("protocol"), n.get("address"), n.get("port"), n.get("name")) == key:
                self._ui_log(f"节点已存在: {data.get('name')}", "WARN")
                return
        self.nodes.append(data)
        if data.get("group") and data["group"] not in self.groups:
            self.groups.append(data["group"])
            self._rebuild_group_chips()
        self._refresh_table()
        self._save_state()
        self._ui_log(f"已添加节点: {data.get('name')} [{data.get('protocol')}]")

    def _dlg_proto(self, proto: str):
        cls = dialogs.PROTO_DIALOGS.get(proto)
        if not cls:
            self._ui_log(f"未支持协议: {proto}", "WARN")
            return
        dlg = cls(self)
        dlg.saved.connect(self._add_node_from_dialog)
        dlg.exec()

    def _dlg_custom_config(self):
        dlg = dialogs.CustomConfigDialog(self)
        dlg.saved.connect(self._add_node_from_dialog)
        dlg.exec()

    def _dlg_policy(self):
        dlg = dialogs.PolicyGroupDialog(self, groups=list(self.groups or []))
        dlg.saved.connect(self._add_node_from_dialog)
        dlg.exec()

    def _dlg_chain(self):
        dlg = dialogs.ChainProxyDialog(self, nodes=list(self.nodes or []))
        dlg.saved.connect(self._add_node_from_dialog)
        dlg.exec()

    def _dlg_outbound(self):
        dlg = dialogs.CustomOutboundDialog(self)
        dlg.saved.connect(self._add_node_from_dialog)
        dlg.exec()


    def _on_restart_core(self):
        if self.running:
            self._on_stop()
            QTimer.singleShot(400, self._on_start)
        else:
            self._ui_log("当前未运行")

    
    
    def _toggle_favorite(self):
        n = self._selected_node()
        if not n:
            self._ui_log("请先选择节点", "WARN")
            return
        g = str(n.get("_group") or n.get("group") or "")
        if g == "收藏":
            n["_group"] = n.pop("_fav_from", None) or "单节点"
            self._ui_log(f"已取消收藏: {n.get('name')}")
        else:
            n["_fav_from"] = g
            n["_group"] = "收藏"
            self._ui_log(f"已收藏: {n.get('name')}")
        try:
            self._ensure_groups_from_nodes()
            self._rebuild_group_chips()
            self._refresh_table()
            self._save_state()
        except Exception as e:
            self._ui_log(f"收藏失败: {e}", "WARN")

    def _ensure_groups_from_nodes(self):
        names = []
        has_fav = False
        for n in (self.nodes or []):
            g = str(n.get("_group") or n.get("group") or "").strip()
            if not g or g == "所有":
                continue
            if g == "收藏":
                has_fav = True
                continue
            if g not in names:
                names.append(g)
        ordered = []
        for g in (self._groups or []):
            if g in ("所有", "收藏"):
                continue
            if g in names and g not in ordered:
                ordered.append(g)
        for g in names:
            if g not in ordered:
                ordered.append(g)
        # 「收藏」固定在「所有」后面
        self._groups = ["所有"] + (["收藏"] if has_fav else []) + ordered

    def _on_table_context_menu(self, pos):

        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setStyleSheet("QMenu{background:#fff;border:1px solid #E5E7EB;border-radius:8px;padding:4px;} QMenu::item{padding:6px 18px;border-radius:6px;} QMenu::item:selected{background:#EFF6FF;}")
        act_active = menu.addAction("设为活动\tEnter")
        act_edit = menu.addAction("编辑\tCtrl+D")
        act_fav = menu.addAction("收藏 / 取消收藏")
        menu.addSeparator()
        act_clone = menu.addAction("克隆所选")
        act_del = menu.addAction("移除所选 (多选)\tBack")
        act_dedup = menu.addAction("移除重复")
        act_bad = menu.addAction("按测试结果移除无效")
        menu.addSeparator()
        act_tcp = menu.addAction("测试延迟 Tcping (多选)")
        act_real = menu.addAction("测试真连接延迟 (多选)")
        act_speed = menu.addAction("测试速度 (多选)")
        act_sort = menu.addAction("按测试结果排序")
        menu.addSeparator()
        act_share = menu.addAction("分享 / 复制链接")
        act_export = menu.addAction("导出所选")
        act = menu.exec(self.table.viewport().mapToGlobal(pos))
        node = self._selected_node()
        if act == act_active and node:
            self._confirm_select_node(node)
            # 仅当已选「自动配置系统代理」时才真正启动（对标 v2rayN）
            try:
                if "自动配置" in self.cmb_sysproxy.currentText():
                    self._on_start()
            except Exception:
                pass
        elif act == act_edit and node:
            self._open_node_edit_dialog(node)
        elif act == act_fav and node:
            self._toggle_favorite()
        elif act == act_clone and node:
            import copy
            n2 = copy.deepcopy(node)
            n2["name"] = (n2.get("name") or "") + " (副本)"
            self.nodes.append(n2)
            self._refresh_table()
        elif act == act_del:
            rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
            vis = self._visible_nodes()
            to_del = {id(vis[r]) for r in rows if 0 <= r < len(vis)}
            self.nodes = [n for n in self.nodes if id(n) not in to_del]
            self._refresh_table()
            self._ui_log(f"已移除 {len(to_del)} 个节点")
        elif act == act_dedup:
            seen = set(); kept = []
            for n in self.nodes:
                key = (str(n.get("protocol")), str(n.get("address")), str(n.get("port")), str(n.get("uuid") or n.get("password") or ""))
                if key in seen:
                    continue
                seen.add(key); kept.append(n)
            removed = len(self.nodes) - len(kept)
            self.nodes = kept
            self._refresh_table()
            self._ui_log(f"移除重复 {removed} 个")
        elif act == act_bad:
            before = len(self.nodes)
            self.nodes = [n for n in self.nodes if int(n.get("latency") or -1) > 0]
            self._refresh_table()
            self._ui_log(f"移除无效 {before - len(self.nodes)} 个")
        elif act in (act_tcp, act_real):
            self._speedtest_selected_or_group()
        elif act == act_sort:
            self.nodes.sort(key=lambda n: int(n["latency"]) if isinstance(n.get("latency"), int) and n["latency"] >= 0 else 10**9)
            self._refresh_table()
        elif act == act_share and node:
            from PySide6.QtWidgets import QApplication
            link = node.get("raw") or node.get("share") or node.get("link") or ""
            if not link:
                link = f"{node.get('protocol')}://{node.get('address')}:{node.get('port')}"
            QApplication.clipboard().setText(str(link))
            self._ui_log("已复制节点链接")
        elif act == act_export:
            self._ui_log("导出：请用配置项 → 导出")

    def _on_node_dblclick(self, *args):
        """双击：预选 + 打开编辑；正式选定仍需回车。"""
        node = self._selected_node()
        if not node:
            return
        self._preselect_node = node
        self._open_node_edit_dialog(node)


    
    def _open_custom_profile_dialog(self, node: dict):
        """对标 v2rayN「添加/编辑自定义配置」"""
        from PySide6.QtWidgets import (
            QDialog, QFormLayout, QDialogButtonBox, QHBoxLayout, QComboBox, QFileDialog, QLabel
        )
        dlg = QDialog(self)
        dlg.setWindowTitle("自定义配置")
        dlg.resize(520, 280)
        dlg.setStyleSheet(
            "QDialog{background:#F8FAFC;border-radius:12px;}"
            "QLineEdit,QComboBox{border:1px solid #E5E7EB;border-radius:8px;padding:6px;background:#fff;}"
            "QPushButton{border-radius:8px;padding:6px 14px;}"
        )
        lay = QFormLayout(dlg)
        ed_name = QLineEdit(str(node.get("name") or node.get("remarks") or ""))
        ed_path = QLineEdit(str(node.get("config_path") or node.get("address") or ""))
        row = QHBoxLayout()
        row.addWidget(ed_path, 1)
        btn_browse = QPushButton("浏览")
        btn_edit = QPushButton("编辑")
        def _browse():
            p, _ = QFileDialog.getOpenFileName(dlg, "选择配置文件", "", "YAML (*.yaml *.yml);;All (*.*)")
            if p:
                ed_path.setText(p)
        def _edit_file():
            p = ed_path.text().strip()
            if p:
                import os
                try:
                    os.startfile(p)
                except Exception as e:
                    self._ui_log(f"打开文件失败: {e}", "ERROR")
        btn_browse.clicked.connect(_browse)
        btn_edit.clicked.connect(_edit_file)
        btn_browse.setStyleSheet("background:#3B82F6;color:white;")
        btn_edit.setStyleSheet("background:#3B82F6;color:white;")
        row.addWidget(btn_browse)
        row.addWidget(btn_edit)
        cmb_core = QComboBox()
        cores = ["mihomo", "xray", "sing-box", "hysteria", "hysteria2", "v2fly", "tuic"]
        try:
            avail = [k for k, _ in eng.list_available_cores()]
            cores = avail + [c for c in cores if c not in avail]
        except Exception:
            pass
        cmb_core.addItems(cores)
        cur = str(node.get("core") or "mihomo")
        if cur in cores:
            cmb_core.setCurrentText(cur)
        lay.addRow("别名 (remarks)", ed_name)
        lay.addRow("地址 (address)", row)
        lay.addRow("Core 类型", cmb_core)
        tip = QLabel("自定义配置将由所选核心整份运行（Clash 分流）。Socks/HTTP 端口由 Orbit 自动改写为当前本地端口。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6B7280;font-size:12px;")
        lay.addRow(tip)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("确定")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.button(QDialogButtonBox.Ok).setStyleSheet("background:#3B82F6;color:white;border-radius:8px;")
        lay.addRow(bb)
        def on_ok():
            node["name"] = ed_name.text().strip() or node.get("name")
            node["remarks"] = node["name"]
            path = ed_path.text().strip()
            node["config_path"] = path
            node["address"] = path
            node["core"] = cmb_core.currentText()
            node["is_profile"] = True
            node["protocol"] = "custom"
            dlg.accept()
            try:
                self._refresh_table()
            except Exception:
                pass
            self._ui_log(f"已保存自定义配置: {node.get('name')} / {node.get('core')}")
        bb.accepted.connect(on_ok)
        bb.rejected.connect(dlg.reject)
        dlg.exec()

    def _open_node_edit_dialog(self, node: dict):
        """简易节点信息/编辑窗（对齐 v2rayN 字段）"""
        if node.get("is_profile") or (node.get("protocol") or "").lower() == "custom":
            self._open_custom_profile_dialog(node)
            return
        from PySide6.QtWidgets import QDialog, QFormLayout, QDialogButtonBox, QTextEdit
        dlg = QDialog(self)
        dlg.setWindowTitle(str(node.get("protocol") or "节点").upper())
        dlg.resize(520, 560)
        dlg.setStyleSheet("QDialog{background:#F8FAFC;border-radius:12px;} QLineEdit,QComboBox,QTextEdit{border:1px solid #E5E7EB;border-radius:8px;padding:6px;background:#fff;}")
        lay = QFormLayout(dlg)
        fields = {}
        def add(key, label, val=""):
            ed = QLineEdit(str(val if val is not None else ""))
            lay.addRow(label, ed)
            fields[key] = ed
            return ed
        add("name", "别名 (remarks)", node.get("name") or node.get("remarks") or "")
        add("address", "地址 (address)", node.get("address") or "")
        add("port", "端口 (port)", node.get("port") or "")
        add("uuid", "用户 ID (id)", node.get("uuid") or node.get("id") or "")
        add("password", "密码/UUID", node.get("password") or "")
        add("network", "传输协议 (network)", node.get("network") or "tcp")
        add("path", "路径 (path)", node.get("path") or "")
        add("host", "Host", node.get("host") or "")
        add("tls", "TLS", node.get("tls") or "")
        add("sni", "SNI", node.get("sni") or "")
        add("fp", "Fingerprint", node.get("fp") or "")
        add("flow", "Flow", node.get("flow") or "")
        add("pbk", "Reality PublicKey", node.get("pbk") or "")
        add("sid", "ShortId", node.get("sid") or "")
        add("method", "加密/method", node.get("method") or node.get("scy") or "")
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("确定")
        btns.button(QDialogButtonBox.Cancel).setText("取消")
        lay.addRow(btns)
        def on_ok():
            for k, ed in fields.items():
                v = ed.text().strip()
                if k == "port":
                    try:
                        node[k] = int(v) if v else node.get(k)
                    except Exception:
                        pass
                else:
                    if v or k in node:
                        node[k] = v
            if fields["name"].text().strip():
                node["name"] = fields["name"].text().strip()
            self._refresh_table()
            self._ui_log(f"已更新节点: {node.get('name') or node.get('address')}")
            dlg.accept()
        btns.accepted.connect(on_ok)
        btns.rejected.connect(dlg.reject)
        # 生成 UUID 按钮
        gen = QPushButton("生成 UUID")
        def gen_uuid():
            import uuid
            fields["uuid"].setText(str(uuid.uuid4()))
        gen.clicked.connect(gen_uuid)
        lay.insertRow(4, "", gen)
        dlg.exec()




    def _on_tun_toggled(self, checked: bool):
        if getattr(self, "_tun_toggle_busy", False):
            return
        self._tun_toggle_busy = True
        QTimer.singleShot(1500, lambda: setattr(self, "_tun_toggle_busy", False))
        """开启/关闭 TUN。失败时不闪退，自动清理。"""
        try:
            if checked:
                has = eng.find_core_exe("mihomo") or eng.find_core_exe("sing-box")
                if not has:
                    self._ui_log("TUN 需要 core 中的 mihomo 或 sing-box", "ERROR")
                    self.chk_tun.blockSignals(True)
                    self.chk_tun.setChecked(False)
                    self.chk_tun.blockSignals(False)
                    return
                node = self.current_node or getattr(self, "_preselect_node", None) or self._selected_node()
                if not node:
                    self._ui_log("请先回车正式选定节点再开 TUN", "WARN")
                    self.chk_tun.blockSignals(True)
                    self.chk_tun.setChecked(False)
                    self.chk_tun.blockSignals(False)
                    return
                self.current_node = node
                                # TUN 需要管理员：未提权则自动重启提权
                try:
                    if not eng.is_admin():
                        self._ui_log("TUN 需要管理员权限，正在提权重启…", "WARN")
                        try:
                            # 保存当前节点，提权后自动恢复
                            self._save_state()
                            flag = Path(getattr(eng, "DATA_DIR", Path("data"))) / "pending_tun.flag"
                            flag.parent.mkdir(parents=True, exist_ok=True)
                            key = ""
                            try:
                                n = self.current_node or getattr(self, "_preselect_node", None)
                                if n:
                                    key = eng.node_key(n)
                            except Exception:
                                pass
                            flag.write_text(key or "1", encoding="utf-8")
                        except Exception:
                            pass
                        try:
                            self._on_stop()
                        except Exception:
                            pass
                        try:
                            self.hide()
                            if getattr(self, "tray", None):
                                self.tray.hide()
                            from PySide6.QtWidgets import QApplication
                            QApplication.processEvents()
                        except Exception:
                            pass
                        eng.ensure_admin(extra_args=["--resume-tun"])
                        # ensure_admin 成功会 os._exit；若返回说明提权失败
                        try:
                            self.show()
                            if getattr(self, "tray", None):
                                self.tray.show()
                        except Exception:
                            pass
                        return
                except Exception as e:
                    self._ui_log(f"提权检查失败: {e}", "WARN")
                # 已是管理员：异步开启，避免 UI 卡死
                QTimer.singleShot(50, self._tun_start_safe)
            else:
                self._ui_log("正在关闭 TUN，恢复常规模式…")
                try:
                    self._on_stop()
                except Exception as e:
                    self._ui_log(f"关闭 TUN: {e}", "WARN")
                try:
                    eng.kill_all_cores()
                except Exception:
                    pass
                try:
                    eng.reset_system_proxy_full()
                except Exception:
                    try:
                        (eng.reset_system_proxy_full() if hasattr(eng, "reset_system_proxy_full") else eng.set_windows_proxy(False, self.socks_port, self.http_port))
                    except Exception:
                        pass
                try:
                    self.set_icon_state("disconnected")
                except Exception:
                    pass
                # 回到常规模式：清除系统代理选项、恢复拖入
                try:
                    self.cmb_sysproxy.blockSignals(True)
                    # 找「清除系统代理」项
                    for i in range(self.cmb_sysproxy.count()):
                        if "清除" in self.cmb_sysproxy.itemText(i):
                            self.cmb_sysproxy.setCurrentIndex(i)
                            break
                    self.cmb_sysproxy.blockSignals(False)
                except Exception:
                    pass
                try:
                    self._enable_elevated_drag_drop()
                except Exception:
                    pass
                self.running = False
                try:
                    self._apply_status()
                    self._update_title()
                except Exception:
                    pass
                self._ui_log("TUN 已关闭，已恢复常规模式")
                # 若当前是管理员，自动重启为普通用户
                try:
                    need_drop = False
                    try:
                        need_drop = bool(eng.is_admin())
                    except Exception:
                        need_drop = "管理员" in (self.windowTitle() or "")
                    if need_drop:
                        self._ui_log("正在以普通权限重新启动…")
                        try:
                            self.hide()
                            if getattr(self, "tray", None):
                                self.tray.hide()
                        except Exception:
                            pass
                        try:
                            if getattr(self, "_local_server", None):
                                self._local_server.close()
                        except Exception:
                            pass
                        ok = eng.restart_as_user()
                        if ok is False:
                            self._ui_log("降权重启失败，请手动关闭后普通方式打开", "WARN")
                        return
                except Exception as e:
                    self._ui_log(f"降权重启失败（可手动重开）: {e}", "WARN")

        except Exception as e:
            self._ui_log(f"TUN 操作异常: {e}", "ERROR")
            try:
                self.chk_tun.blockSignals(True)
                self.chk_tun.setChecked(False)
                self.chk_tun.blockSignals(False)
            except Exception:
                pass
            try:
                eng.kill_all_cores()
                (eng.reset_system_proxy_full() if hasattr(eng, "reset_system_proxy_full") else eng.set_windows_proxy(False, self.socks_port, self.http_port))
            except Exception:
                pass

    def _prepare_ports(self):
        """热切时尽量快：先杀本进程，端口仍占用才全杀。"""
        import time as _t
        try:
            if self.proxy_proc is not None:
                try:
                    self.proxy_proc.terminate()
                except Exception:
                    pass
                try:
                    self.proxy_proc.kill()
                except Exception:
                    pass
                self.proxy_proc = None
        except Exception:
            pass
        _t.sleep(0.05)
        # 检测 10808/20808
        busy = False
        try:
            import socket
            for port in (10808, 10809, 20808, 20809):
                s = socket.socket(); s.settimeout(0.2)
                try:
                    if s.connect_ex(("127.0.0.1", port)) == 0:
                        busy = True
                except Exception:
                    pass
                finally:
                    try: s.close()
                    except Exception: pass
        except Exception:
            busy = True
        if busy:
            try:
                eng.kill_all_cores()
            except Exception:
                pass
            _t.sleep(0.12)

    def _maybe_resume_tun(self):
        """提权重启后自动恢复 TUN。"""
        try:
            import sys
            flag = Path(eng.DATA_DIR) / "pending_tun.flag" if hasattr(eng, "DATA_DIR") else Path("data") / "pending_tun.flag"
            key = ""
            try:
                if flag.exists():
                    key = (flag.read_text(encoding="utf-8") or "").strip()
            except Exception:
                key = ""
            need = ("--resume-tun" in sys.argv) or bool(key) or flag.exists()
            if not need:
                return
            if not eng.is_admin():
                return
            # 恢复节点
            try:
                if key and key != "1":
                    for n in self.nodes:
                        if eng.node_key(n) == key:
                            self.current_node = n
                            self._preselect_node = n
                            break
            except Exception:
                pass
            try:
                if flag.exists():
                    flag.unlink()
            except Exception:
                pass
            self._ui_log("管理员模式已就绪，自动恢复节点并开启 TUN…")
            try:
                self.chk_tun.blockSignals(True)
                self.chk_tun.setChecked(True)
                self.chk_tun.blockSignals(False)
            except Exception:
                pass
            try:
                self._refresh_table()
            except Exception:
                pass
            QTimer.singleShot(1000, lambda: self._tun_start_safe())
        except Exception as e:
            self._ui_log(f"恢复 TUN 失败: {e}", "WARN")

    def _tun_start_safe(self):
        try:
            if not self.current_node and not getattr(self, "_preselect_node", None):
                self._ui_log("请先回车正式选定节点再开 TUN", "WARN")
                try:
                    self.chk_tun.blockSignals(True)
                    self.chk_tun.setChecked(False)
                    self.chk_tun.blockSignals(False)
                except Exception:
                    pass
                return
            self._ui_log("正在开启 TUN…")
            try:
                (eng.reset_system_proxy_full() if hasattr(eng, "reset_system_proxy_full") else eng.set_windows_proxy(False, self.socks_port, self.http_port))
            except Exception:
                pass
            try:
                eng.kill_all_cores()
            except Exception:
                pass
            import time as _t
            _t.sleep(0.2)
            self.running = False
            self.proxy_proc = None
            self._on_start()
        except Exception as e:
            self._ui_log(f"TUN 启动失败: {e}", "ERROR")
            try:
                self.chk_tun.blockSignals(True)
                self.chk_tun.setChecked(False)
                self.chk_tun.blockSignals(False)
            except Exception:
                pass

    def _on_start(self):
        try:
            eng.begin_log_session()
        except Exception:
            pass
        node = self.current_node or getattr(self, "_preselect_node", None) or self._selected_node()
        if self.running:
            # 热切（对标 Mobility）：只停核心，不清除系统代理，不回切 10808
            self._ui_log("热切节点：重启核心…")
            try:
                self._prepare_ports()
            except Exception:
                pass
            try:
                if getattr(self, "proxy_proc", None) and self.proxy_proc.poll() is None:
                    self.proxy_proc.terminate()
                    try:
                        self.proxy_proc.wait(timeout=0.8)
                    except Exception:
                        try: self.proxy_proc.kill()
                        except Exception: pass
            except Exception:
                pass
            self.proxy_proc = None
            self.running = False
        if not node:
            self._ui_log("请先选择节点", "WARN")
            return
        self.current_node = node
        # 端口占用则自动切到 20808/20809
        try:
            sp, hp = eng.pick_ports((int(self.sp_socks.value()), int(self.sp_http.value())))
        except Exception:
            sp, hp = int(self.sp_socks.value()), int(self.sp_http.value())
        if (sp, hp) != (int(self.sp_socks.value()), int(self.sp_http.value())):
            self._ui_log(f"端口占用，改用 {sp}/{hp}", "WARN")
        self.socks_port, self.http_port = sp, hp
        self.sp_socks.setValue(sp)
        self.sp_http.setValue(hp)
        self.lan_port = sp
        self.sb_node.setText(f"当前节点: {node.get('name') or node.get('address')}")
        lat = node.get("latency")
        self.sb_latency.setText(f"延迟: {lat} ms | 真连: {lat} ms" if isinstance(lat, int) and lat >= 0 else "延迟: - | 真连: -")
        self._ui_log(f"使用节点: [{node.get('protocol')}] {node.get('name')}")
        self.set_icon_state("connecting")
        if getattr(self, "btn_start", None):
            try: self.btn_start.setEnabled(False)
            except Exception: pass
        
        # 自定义完整配置（Clash/mihomo 分流）
        if node.get("is_profile") or (node.get("protocol") or "").lower() == "custom":
            try:
                self._ui_log(f"启动自定义配置: {node.get('name')} 核心={node.get('core')}")
                ret = eng.start_custom_profile(node, self.socks_port, self.http_port)
                if len(ret) == 4:
                    proc, key, exe, proxy_port = ret
                else:
                    proc, key, exe = ret
                    proxy_port = self.socks_port
                self.proxy_proc = proc
                self.running = True
                self.current_node = node
                self._running_core = key
                self._running_core_ver = eng.get_core_version(exe) if exe else ""
                self._proxy_http_port = proxy_port  # mixed 端口
                try:
                    self.set_icon_state("connected")
                except Exception:
                    pass
                self._update_title()
                try:
                    self.lbl_status.setText("运行中")
                    self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;")
                except Exception:
                    pass
                # 系统代理必须指向 mixed-port（与 mihomo 监听一致）
                try:
                    if "自动配置" in (self.cmb_sysproxy.currentText() or ""):
                        r = eng.set_windows_proxy(True, proxy_port, proxy_port)
                        self._ui_log(f"系统代理: {r} → 127.0.0.1:{proxy_port}")
                        try:
                            self.lbl_local_port.setText(f"本  地:[mixed:{proxy_port}]")
                            self.lbl_lan_port.setText(f"局域网:[mixed:{proxy_port}]")
                        except Exception:
                            pass
                except Exception as e:
                    self._ui_log(f"系统代理失败: {e}", "ERROR")
                self._ui_log(f"自定义配置已启动 ({key})")
                try: self.set_icon_state("connected")
                except Exception: pass
                try:
                    if "自动配置" in (self.cmb_sysproxy.currentText() or ""):
                        def _px():
                            r = eng.set_windows_proxy(True, self.socks_port, getattr(self, "_proxy_http_port", None) or self.http_port)
                            self._ui_log(f"系统代理: {r} → 127.0.0.1:{self.http_port}")
                        QTimer.singleShot(400, _px)
                except Exception:
                    pass
                self._apply_status()
            except Exception as e:
                self._ui_log(f"自定义配置启动失败: {e}", "ERROR")
                self.running = False
            return

        self._start_worker = StartWorker(node, self.socks_port, self.http_port, tun=bool(getattr(self, "chk_tun", None) and self.chk_tun.isChecked()))
        self._start_worker.log.connect(lambda t, lv: self._log(t, lv))
        self._start_worker.done.connect(self._on_start_done)
        self._start_worker.start()

    def _on_start_done(self, ok: bool, msg: str):
        if getattr(self, "btn_start", None):
            try: self.btn_start.setEnabled(True)
            except Exception: pass
        if ok:
            self.running = True
            self.proxy_proc = getattr(self._start_worker, "proc", None)
            # 热切后活动标记必须跟到新节点
            try:
                wn = getattr(self._start_worker, "node", None)
                if wn:
                    full = self._resolve_full_node(wn)
                    self.current_node = full
                    self._preselect_node = full
            except Exception:
                pass
            try:
                self._refresh_table()
                self._scroll_to_current()
            except Exception:
                pass
            try: self.set_icon_state("connected")
            except Exception: pass
            try:
                self._refresh_table()
                # 滚动到活动行并选中
                key = eng.node_key(self.current_node) if self.current_node else ""
                if key:
                    for r in range(self.table.rowCount()):
                        it = self.table.item(r, 0)
                        if it and it.data(Qt.UserRole) == key:
                            self.table.selectRow(r)
                            self.table.scrollToItem(it)
                            break
            except Exception:
                pass
            try:
                self.lbl_local_port.setText(f"本  地:[socks:{self.socks_port}]")
                self.lbl_lan_port.setText(f"局域网:[http:{self.http_port}]")
            except Exception:
                pass
            # 热切后确保系统代理仍指向当前端口（TUN 模式不设系统代理）
            try:
                tun_on = bool(getattr(self, "chk_tun", None) and self.chk_tun.isChecked())
                if tun_on:
                    (eng.reset_system_proxy_full() if hasattr(eng, "reset_system_proxy_full") else eng.set_windows_proxy(False, self.socks_port, self.http_port))
                    self._ui_log("TUN 模式：不设置系统代理")
                    try:
                        self.set_icon_state("tun")
                    except Exception:
                        pass
                elif "自动配置" in (self.cmb_sysproxy.currentText() or ""):
                    def _set_px():
                        r = eng.set_windows_proxy(True, self.socks_port, getattr(self, "_proxy_http_port", None) or self.http_port)
                        self._ui_log(f"系统代理: {r} → 127.0.0.1:{self.http_port}")
                    QTimer.singleShot(300, _set_px)
            except Exception:
                pass
            try:
                self._running_core = getattr(self._start_worker, "core_key", "") or "xray"
                exe = getattr(self._start_worker, "core_path", "") or ""
                self._running_core_ver = eng.get_core_version(exe) if exe else ""
            except Exception:
                self._running_core = getattr(self, "_running_core", "xray") or "xray"
                self._running_core_ver = ""
            self.lbl_status.setText("运行中")
            self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;")
            self._update_title()
            self._apply_status()
            if self.chk_tun.isChecked():
                self.set_icon_state("tun")
            else:
                self.set_icon_state("connected")
            # 按系统代理下拉应用
            # 双击启动后同步下拉为「自动配置系统代理」并写入注册表
            self.cmb_sysproxy.blockSignals(True)
            for i in range(self.cmb_sysproxy.count()):
                if "自动配置" in self.cmb_sysproxy.itemText(i):
                    self.cmb_sysproxy.setCurrentIndex(i)
                    break
            self.cmb_sysproxy.blockSignals(False)
            try:
                r = eng.set_windows_proxy(True, self.socks_port, getattr(self, "_proxy_http_port", None) or self.http_port)
                self._ui_log(f"系统代理: {r}")
            except Exception as e:
                self._ui_log(f"系统代理设置失败: {e}", "ERROR")
            self._ui_log(msg)
        else:
            self.set_icon_state("warning")
            self._ui_log(msg, "ERROR")
            self._ui_log("请打开 logs/ 查看 core-*.log", "ERROR")

    def _on_stop(self):
        try:
            eng.end_log_session()
        except Exception:
            pass
        try:
            if getattr(self, "proxy_proc", None) and self.proxy_proc.poll() is None:
                self.proxy_proc.terminate()
                try:
                    self.proxy_proc.wait(timeout=1.5)
                except Exception:
                    try:
                        self.proxy_proc.kill()
                    except Exception:
                        pass
        except Exception as e:
            self._ui_log(f"停止进程异常: {e}", "WARN")
        try:
            eng.kill_all_cores()
        except Exception:
            pass
        self.proxy_proc = None
        self.running = False
        self._running_core = ""
        self._running_core_ver = ""
        try:
            self._refresh_table()
        except Exception:
            pass
        try:
            self.set_icon_state("disconnected")
        except Exception:
            pass
        try:
            self._update_title()
        except Exception:
            pass
        try:
            (eng.reset_system_proxy_full() if hasattr(eng, "reset_system_proxy_full") else eng.set_windows_proxy(False, self.socks_port, self.http_port))
        except Exception as e:
            self._ui_log(f"还原系统代理异常: {e}", "WARN")
        # 规则：仅停止后恢复 10808/10809；运行中换节点不回切
        try:
            self.socks_port, self.http_port = 10808, 10809
            self.lan_port = 10808
            if hasattr(self, "sp_socks"):
                self.sp_socks.blockSignals(True)
                self.sp_socks.setValue(10808)
                self.sp_socks.blockSignals(False)
            if hasattr(self, "sp_http"):
                self.sp_http.blockSignals(True)
                self.sp_http.setValue(10809)
                self.sp_http.blockSignals(False)
            # 刷新底部端口显示
            if hasattr(self, "lbl_local_port"):
                self.lbl_local_port.setText(f"本  地:[mixed:10808]")
            if hasattr(self, "lbl_lan_port"):
                self.lbl_lan_port.setText("局域网:[mixed:10808]")
        except Exception:
            pass
        try:
            self.lbl_status.setText("未运行")
            self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
        except Exception:
            pass
        try:
            self.set_icon_state("disconnected")
        except Exception:
            pass
        try:
            self.cmb_sysproxy.blockSignals(True)
            for i in range(self.cmb_sysproxy.count()):
                if "清除" in self.cmb_sysproxy.itemText(i):
                    self.cmb_sysproxy.setCurrentIndex(i)
                    break
            self.cmb_sysproxy.blockSignals(False)
        except Exception:
            pass
        self._ui_log("代理已停止，端口恢复 10808/10809，系统代理已清除")
        self._apply_status()


def _ensure_single_instance() -> bool:
    """已有实例则提示并退出。返回 True 表示可继续启动。"""
    # Windows 互斥，跨权限更稳
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "Global\\OrbitProxySingleInstance_v040")
        err = kernel32.GetLastError()
        import sys as _sys, time as _time
        resume = ("--resume-tun" in getattr(_sys, "argv", [])) or ("--drop-admin" in getattr(_sys, "argv", []))
        if err == 183 and resume:
            # 提权重启：等待旧进程释放互斥
            for _ in range(30):
                try:
                    kernel32.CloseHandle(handle)
                except Exception:
                    pass
                _time.sleep(0.1)
                handle = kernel32.CreateMutexW(None, False, "Global\\OrbitProxySingleInstance_v040")
                err = kernel32.GetLastError()
                if err != 183:
                    break
        # ERROR_ALREADY_EXISTS = 183
        if err == 183 and not resume:
            try:
                from PySide6.QtWidgets import QMessageBox
                box = QMessageBox(None)
                box.setWindowTitle("Orbit")
                box.setText("Orbit 已在运行，不能重复打开。")
                box.setStandardButtons(QMessageBox.Ok)
                try:
                    box.button(QMessageBox.Ok).setText("确定")
                except Exception:
                    pass
                box.exec()
            except Exception:
                pass
            try:
                socket = QLocalSocket()
                socket.connectToServer("OrbitSingleInstance_v1")
                if socket.waitForConnected(300):
                    socket.write(b"ACTIVATE")
                    socket.flush()
                    socket.waitForBytesWritten(200)
                    socket.disconnectFromServer()
            except Exception:
                pass
            return False
        # resume 时即使互斥仍忙也继续（旧进程即将退出）
        app = QApplication.instance()
        if app is not None:
            app._orbit_mutex = handle
    except Exception:
        pass

    server_name = "OrbitSingleInstance_v1"
    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if socket.waitForConnected(250):
        try:
            socket.write(b"ACTIVATE")
            socket.flush()
            socket.waitForBytesWritten(200)
        except Exception:
            pass
        socket.disconnectFromServer()
        try:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(None, "Orbit", "Orbit 已在运行，不能重复打开。")
        except Exception:
            pass
        return False

    server = QLocalServer()
    try:
        QLocalServer.removeServer(server_name)
    except Exception:
        pass
    if not server.listen(server_name):
        # 仍允许：mutex 已挡住多数重复
        return True
    app = QApplication.instance()
    if app is not None:
        app._orbit_local_server = server

        def _on_new():
            try:
                conn = server.nextPendingConnection()
                if conn:
                    conn.waitForReadyRead(200)
                    for w in QApplication.topLevelWidgets():
                        if w.__class__.__name__ == "MainWindow":
                            w.showNormal()
                            w.raise_()
                            w.activateWindow()
                            break
            except Exception:
                pass

        server.newConnection.connect(_on_new)
    return True



def main():
    import os
    # 高 DPI
    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setApplicationName("Orbit")
    app.setStyleSheet("""
        QMainWindow, QDialog, QMessageBox { background: #F3F4F6; }
        QToolBar { background: #F8FAFC; border: none; spacing: 6px; padding: 4px 8px; }
        QToolButton { border-radius: 14px; padding: 4px 10px; }
        QPushButton { border-radius: 10px; padding: 4px 12px; }
        QLineEdit, QComboBox, QSpinBox { border-radius: 10px; padding: 4px 8px; border: 1px solid #E5E7EB; background: #fff; }
        QTableWidget { border-radius: 10px; border: 1px solid #E5E7EB; background: #fff; gridline-color: #EEF2F7; }
        QHeaderView::section { border: none; border-right: 1px solid #E5E7EB; border-bottom: 1px solid #E5E7EB; padding: 4px; background: #F8FAFC; }
        QScrollArea { border: none; border-radius: 10px; }
        QTextEdit { border-radius: 10px; border: 1px solid #E5E7EB; background: #0B1220; color: #E5E7EB; }
        QMenu { border-radius: 10px; background: #fff; border: 1px solid #E5E7EB; padding: 4px; }
        QMenu::item { border-radius: 6px; padding: 6px 16px; }
        QMenu::item:selected { background: #EFF6FF; }
        QStatusBar { background: #F8FAFC; }
    """)
    app.setOrganizationName("Cuarentas")
    try:
        app.setQuitOnLastWindowClosed(False)  # 托盘常驻
    except Exception:
        pass

    # 启动日志（便于排查「打不开」）
    log_dir = Path(sys.executable).resolve().parent / "logs" if getattr(sys, "frozen", False) else Path(__file__).resolve().parent / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        pass
    except Exception:
        boot = None

    try:
        if not _ensure_single_instance():
            return 0
        import atexit
        atexit.register(lambda: eng.kill_all_cores())
        atexit.register(lambda: eng.set_windows_proxy(False, 10808, 10809))
        win = MainWindow()
        win.show()
        try:
            QTimer.singleShot(600, win._maybe_resume_tun)
        except Exception:
            pass
        try:
            win._enable_elevated_drag_drop()
        except Exception:
            pass
        if False:  # boot.log 已取消
            try:
                boot.write_text("MainWindow shown\n", encoding="utf-8")
            except Exception:
                pass
        return app.exec()
    except Exception:
        err = traceback.format_exc()
        try:
            if False:  # boot.log 已取消
                boot.write_text("CRASH:\n" + err, encoding="utf-8")
            else:
                Path("orbit_crash.log").write_text(err, encoding="utf-8")
        except Exception:
            pass
        try:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(None)
            box.setIcon(QMessageBox.Critical)
            box.setWindowTitle("Orbit 启动失败")
            box.setText(err[-1500:])
            box.setStandardButtons(QMessageBox.Ok)
            box.button(QMessageBox.Ok).setText("确定")
            box.exec()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    # 默认不提权（否则管理员窗口无法接收资源管理器拖入）
    # TUN 开启时再按需提权
    sys.exit(main())
