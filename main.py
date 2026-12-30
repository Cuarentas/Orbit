# -*- coding: utf-8 -*-
"""
Orbit v0.1.0 — PySide6 UI（可整体缩放，避免 CustomTkinter 黑屏/裁切）
业务逻辑见 engine.py；旧版 CTk 界面已停止维护。
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QThread, Signal, QSize, QTimer
from PySide6.QtGui import QAction, QFont, QIcon, QColor, QTextCharFormat, QTextCursor, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QSplitter, QToolBar, QToolButton, QLabel, QPushButton, QLineEdit, QComboBox, QTableWidget,
    QTableWidgetItem, QAbstractItemView, QHeaderView, QTextEdit, QScrollArea,
    QFrame, QFileDialog, QMessageBox, QStatusBar, QSizePolicy, QCheckBox,
    QSpinBox, QGroupBox, QFormLayout, QAbstractScrollArea, QSystemTrayIcon, QMenu,
)

import engine as eng

# ─────────────── workers ───────────────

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

    def __init__(self, node: dict, socks: int, http: int, parent=None):
        super().__init__(parent)
        self.node = node
        self.socks = socks
        self.http = http
        self.proc = None

    def run(self):
        try:
            exe = eng.find_core_exe("xray") or eng.find_core_exe("xray-core")
            if not exe:
                msg = "未找到 core/xray.exe，请将 Xray 放入 core 目录"
                try:
                    eng.write_log(msg, "ERROR")
                except Exception:
                    pass
                self.done.emit(False, msg)
                return
            cfg = eng.build_xray_config(self.node, self.socks, self.http)
            cfg_path = eng.get_core_dir() / "config.json"
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            self.log.emit("配置已生成", "info")
            import subprocess, time
            self.proc = subprocess.Popen(
                [str(exe), "run", "-c", str(cfg_path)],
                cwd=str(eng.get_core_dir()),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            time.sleep(0.7)
            if self.proc.poll() is not None:
                out, _ = self.proc.communicate(timeout=3)
                text = (out or b"").decode("utf-8", errors="replace")
                try:
                    eng.write_core_log("xray", text)
                    eng.write_log("Xray 启动失败，详见 logs/core-*.log", "ERROR")
                except Exception:
                    pass
                lines = [ln for ln in text.strip().splitlines() if ln.strip()]
                tail = " | ".join(lines[-3:]) if lines else "进程已退出"
                self.done.emit(False, f"Xray 启动失败: {tail}")
                return
            try:
                if hasattr(eng, "set_windows_proxy"):
                    msg = eng.set_windows_proxy(True, self.socks, self.http)
                    self.log.emit("系统代理：" + str(msg), "info")
                elif hasattr(eng, "set_system_proxy"):
                    eng.set_system_proxy(self.socks, self.http)
                    self.log.emit("系统代理已设置", "info")
            except Exception as e:
                self.log.emit(f"系统代理设置异常: {e}", "warn")
            self.done.emit(True, "代理已启动")
        except Exception as e:
            try:
                eng.write_log(f"启动异常: {e}", "ERROR")
            except Exception:
                pass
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



class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._base = Path(__file__).resolve().parent
        self._icons_dir = self._base / "icons"
        ico = self._icons_dir / "orbit.ico"
        if ico.exists():
            self.setWindowIcon(QIcon(str(ico)))
        self.setWindowTitle(f"Orbit  v{eng.APP_VERSION}")
        self.resize(980, 780)
        self.setMinimumSize(860, 640)

        self.nodes: List[dict] = []
        self.current_node: Optional[dict] = None
        self.running = False
        self.proxy_proc = None
        self.socks_port, self.http_port = 10808, 10809
        self._latency_worker: Optional[LatencyWorker] = None

        self._build_ui()
        self._setup_tray_and_icons()
        self._load_state()
        QTimer.singleShot(100, self._apply_status)

    # —— layout: everything in stretchable layouts / scroll areas ——
    def _build_ui(self):
        """v2rayN 风格布局：顶栏菜单 | 分组+工具 | 节点表 | 底栏状态"""
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ===== 顶栏工具条（仿 v2rayN） =====
        bar = QToolBar()
        bar.setMovable(False)
        bar.setIconSize(QSize(18, 18))
        bar.setStyleSheet(
            "QToolBar{background:#F5F6F8;border-bottom:1px solid #E5E7EB;spacing:4px;padding:4px 8px;}"
            "QToolButton{padding:6px 10px;border-radius:6px;}"
            "QToolButton:hover{background:#E8EAED;}"
        )
        self.addToolBar(bar)
        self.act_config = bar.addAction("☰  配置项")
        self.act_subs = bar.addAction("⧉  订阅分组")
        self.act_settings = bar.addAction("⚙  设置")
        self.act_help = bar.addAction("?  帮助")
        bar.addSeparator()
        self.act_restart = bar.addAction("↻  重启服务")
        self.act_import = bar.addAction("导入")
        self.act_ping = bar.addAction("测速")
        bar.addSeparator()
        self.btn_start = QPushButton("▶  启动")
        self.btn_stop = QPushButton("■  停止")
        self.btn_start.setStyleSheet("QPushButton{background:#3B82F6;color:white;border:none;padding:6px 14px;border-radius:6px;font-weight:600;}")
        self.btn_stop.setStyleSheet("QPushButton{background:#EF4444;color:white;border:none;padding:6px 14px;border-radius:6px;font-weight:600;}")
        bar.addWidget(self.btn_start)
        bar.addWidget(self.btn_stop)

        # ===== 第二行：分组 chips + 搜索 + 模式 =====
        row2w = QWidget()
        row2w.setStyleSheet("background:#FAFBFC;border-bottom:1px solid #E5E7EB;")
        row2 = QHBoxLayout(row2w)
        row2.setContentsMargins(12, 8, 12, 8)
        row2.setSpacing(8)
        self.btn_grp_all = QPushButton("所有")
        self.btn_grp_all.setCheckable(True)
        self.btn_grp_all.setChecked(True)
        self.btn_grp_all.setStyleSheet(
            "QPushButton{padding:4px 12px;border-radius:12px;border:1px solid #D1D5DB;background:white;}"
            "QPushButton:checked{background:#3B82F6;color:white;border-color:#3B82F6;}"
        )
        row2.addWidget(self.btn_grp_all)
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("过滤器，按回车执行")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setMinimumWidth(180)
        self.ed_search.setStyleSheet("QLineEdit{padding:6px 10px;border:1px solid #D1D5DB;border-radius:8px;background:white;}")
        row2.addWidget(self.ed_search, 1)
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("订阅 URL 或节点链接")
        self.ed_url.setClearButtonEnabled(True)
        self.ed_url.setStyleSheet("QLineEdit{padding:6px 10px;border:1px solid #D1D5DB;border-radius:8px;background:white;}")
        row2.addWidget(self.ed_url, 2)
        self.btn_load = QPushButton("加载")
        self.btn_load.setStyleSheet("QPushButton{padding:6px 14px;border-radius:8px;border:1px solid #D1D5DB;background:white;}")
        row2.addWidget(self.btn_load)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems(["规则模式", "全局模式", "直连模式"])
        self.cmb_mode.setStyleSheet("QComboBox{padding:5px 8px;border-radius:8px;border:1px solid #D1D5DB;}")
        row2.addWidget(QLabel("路由"))
        row2.addWidget(self.cmb_mode)
        root.addWidget(row2w)

        # ===== 主区域：节点表（占满）+ 可选日志折叠 =====
        split = QSplitter(Qt.Vertical)
        # table
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            ["#", "类型", "别名", "地址", "端口", "传输", "分组", "延迟(ms)", "速度"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setStyleSheet(
            "QTableWidget{border:none;background:#FFFFFF;alternate-background-color:#F8FAFC;gridline-color:transparent;}"
            "QHeaderView::section{background:#F1F5F9;padding:8px 6px;border:none;border-bottom:1px solid #E2E8F0;font-weight:600;}"
            "QTableWidget::item:selected{background:#3B82F6;color:white;}"
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(7, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(8, QHeaderView.ResizeToContents)
        self.table.setSortingEnabled(True)
        split.addWidget(self.table)

        # log panel
        log_wrap = QWidget()
        log_l = QVBoxLayout(log_wrap)
        log_l.setContentsMargins(8, 4, 8, 4)
        log_top = QHBoxLayout()
        log_top.addWidget(QLabel("运行日志"))
        log_top.addStretch(1)
        self.btn_copy_log = QPushButton("复制")
        self.btn_clear_log = QPushButton("清空")
        self.btn_open_logs = QPushButton("打开日志文件夹")
        for b in (self.btn_copy_log, self.btn_clear_log, self.btn_open_logs):
            b.setStyleSheet("QPushButton{padding:3px 10px;border:1px solid #D1D5DB;border-radius:6px;background:white;}")
            log_top.addWidget(b)
        log_l.addLayout(log_top)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setStyleSheet("QTextEdit{font-family:Consolas,'Microsoft YaHei UI';background:#FAFAFA;border:1px solid #E5E7EB;border-radius:6px;}")
        self.log.setMinimumHeight(100)
        log_l.addWidget(self.log)
        split.addWidget(log_wrap)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)

        # ===== 底栏状态（仿 v2rayN） =====
        foot = QWidget()
        foot.setStyleSheet("background:#F5F6F8;border-top:1px solid #E5E7EB;")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(12, 6, 12, 6)
        self.sb_ports = QLabel("本地: socks:10808 / http:10809")
        self.sb_proxy = QLabel("系统代理: 未设置")
        self.sb_node = QLabel("当前节点: 无")
        self.sb_count = QLabel("节点: 0")
        self.lbl_status = QLabel("未运行")
        self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
        self.lbl_brand = QLabel(f"Orbit v{eng.APP_VERSION}")
        self.lbl_node = self.sb_node  # alias for old code
        for w in (self.lbl_brand, self.lbl_status, self.sb_ports, self.sb_proxy, self.sb_node):
            fl.addWidget(w)
            fl.addSpacing(10)
        fl.addStretch(1)
        fl.addWidget(self.sb_count)
        root.addWidget(foot)

        # 右侧设置区（精简进对话框，主界面不再挤一堆 checkbox）
        # 保留隐藏控件以兼容旧逻辑
        self.chk_tray = QCheckBox("关闭到托盘"); self.chk_tray.setChecked(True); self.chk_tray.hide()
        self.chk_autostart = QCheckBox("开机自启"); self.chk_autostart.hide()
        self.chk_autoconnect = QCheckBox("启动自动连接"); self.chk_autoconnect.hide()
        self.chk_lan = QCheckBox("允许局域网"); self.chk_lan.hide()
        self.chk_tun = QCheckBox("TUN 模式"); self.chk_tun.hide()
        self.sp_socks = QSpinBox(); self.sp_socks.setRange(1024, 65535); self.sp_socks.setValue(10808); self.sp_socks.hide()
        self.sp_http = QSpinBox(); self.sp_http.setRange(1024, 65535); self.sp_http.setValue(10809); self.sp_http.hide()

        # 信号
        self.btn_start.clicked.connect(self._on_start)
        self.btn_stop.clicked.connect(self._on_stop)
        self.act_import.triggered.connect(self._on_import_local)
        self.act_ping.triggered.connect(self._on_ping)
        self.btn_load.clicked.connect(self._on_load_url)
        self.ed_search.returnPressed.connect(self._on_search)
        self.btn_copy_log.clicked.connect(self._copy_log)
        self.btn_clear_log.clicked.connect(self.log.clear)
        self.btn_open_logs.clicked.connect(self._open_log_dir)
        self.table.doubleClicked.connect(lambda *_: self._on_start())
        self.act_settings.triggered.connect(self._show_settings_dialog)
        self.act_help.triggered.connect(lambda: self._ui_log("Orbit v%s — 日志目录: logs/" % eng.APP_VERSION))
        self.act_restart.triggered.connect(self._on_restart_core)

    def _section_title(self, text: str) -> QLabel:
        lb = QLabel(f"<b>{text}</b>")
        return lb

    # —— helpers ——
    def _log(self, msg, level="info"):
        self._ui_log(str(msg), "ERROR" if level in ("err", "error") else ("WARN" if level in ("warn", "warning") else "INFO"))


    def _on_restart_core(self):
        if self.running:
            self._on_stop()
            QTimer.singleShot(500, self._on_start)
        else:
            self._ui_log("当前未运行")



    def _ui_log(self, msg: str, level: str = "INFO"):
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        color = "#16A34A"
        lv = level.upper()
        if lv in ("ERROR", "ERR") or "失败" in msg or "错误" in msg:
            color, lv = "#DC2626", "ERROR"
        elif lv in ("WARN", "WARNING") or "警告" in msg:
            color, lv = "#D97706", "WARN"
        self.log.append(f'<span style="color:{color}">[{ts}] {msg}</span>')
        try:
            eng.write_log(msg, lv)
        except Exception:
            pass

    def _copy_log(self):
        self.log.selectAll()
        self.log.copy()
        self._ui_log("日志已复制")

    def _open_log_dir(self):
        d = eng.get_log_dir()
        try:
            os.startfile(str(d))
        except Exception:
            self._ui_log(f"日志目录: {d}")

    def _show_settings_dialog(self):
        from PySide6.QtWidgets import QDialog, QFormLayout, QDialogButtonBox, QVBoxLayout as QV
        dlg = QDialog(self)
        dlg.setWindowTitle("设置")
        dlg.resize(380, 300)
        lay = QV(dlg)
        form = QFormLayout()
        for w in (self.chk_tray, self.chk_autostart, self.chk_autoconnect, self.chk_lan, self.chk_tun):
            w.show()
            form.addRow(w)
        self.sp_socks.show(); self.sp_http.show()
        form.addRow("SOCKS 端口", self.sp_socks)
        form.addRow("HTTP 端口", self.sp_http)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        bb.accepted.connect(dlg.accept)
        lay.addWidget(bb)
        dlg.exec()
        self.socks_port = int(self.sp_socks.value())
        self.http_port = int(self.sp_http.value())

    def _setup_tray_and_icons(self):
        self.tray = QSystemTrayIcon(self)
        ico = self._icons_dir / "orbit.ico"
        if ico.exists():
            self.tray.setIcon(QIcon(str(ico)))
        menu = QMenu()
        menu.addAction("显示主窗口", self.showNormal)
        menu.addAction("启动", self._on_start)
        menu.addAction("停止", self._on_stop)
        menu.addSeparator()
        menu.addAction("退出", self._quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self.icon_anim = IconAnimator(self._icons_dir, self._apply_tray_icon)
        self.icon_anim.set_state("disconnected")

    def _apply_tray_icon(self, icon: QIcon):
        self.tray.setIcon(icon)
        self.setWindowIcon(icon)

    def set_icon_state(self, state: str):
        if getattr(self, "icon_anim", None):
            self.icon_anim.set_state(state)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _quit_app(self):
        try:
            self._on_stop()
        except Exception:
            pass
        QApplication.instance().quit()

    def closeEvent(self, event):
        if self.chk_tray.isChecked():
            event.ignore()
            self.hide()
            self.tray.showMessage("Orbit", "已最小化到托盘", QSystemTrayIcon.Information, 1500)
        else:
            self._quit_app()
            event.accept()

    def _load_state(self):
        s = eng.load_settings()
        self.nodes = s.get("nodes") or []
        if not isinstance(self.nodes, list):
            self.nodes = []
        self.socks_port = int(s.get("socks_port") or 10808)
        self.http_port = int(s.get("http_port") or 10809)
        self.sp_socks.setValue(self.socks_port)
        self.sp_http.setValue(self.http_port)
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
        self.sb_ports.setText(f"本地: socks:{self.socks_port} / http:{self.http_port}")
        if self.running:
            self.lbl_status.setText("运行中")
            self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;")
        else:
            self.lbl_status.setText("未运行")
            self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")

    def _refresh_table(self, filter_kw: str = None):
        kw = (filter_kw if filter_kw is not None else self.ed_search.text()).strip().lower()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        shown = 0
        for n in self.nodes:
            if not isinstance(n, dict):
                continue
            blob = " ".join([
                str(n.get("protocol") or ""),
                str(n.get("name") or ""),
                str(n.get("address") or ""),
                str(n.get("_group") or n.get("group") or ""),
            ]).lower()
            if kw and kw not in blob:
                proto = str(n.get("protocol") or "").lower()
                alias = {"tr": "trojan", "vl": "vless", "vm": "vmess", "ss": "shadowsocks"}
                if alias.get(kw) != proto and kw != proto:
                    continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            lat = n.get("latency")
            if isinstance(lat, int) and lat >= 0:
                lat_s = str(lat)
            elif lat == -1:
                lat_s = "超时"
            else:
                lat_s = "-"
            vals = [
                str(shown + 1),
                str(n.get("protocol") or "").upper(),
                str(n.get("name") or ""),
                str(n.get("address") or ""),
                str(n.get("port") or ""),
                str(n.get("network") or "-"),
                str(n.get("_group") or n.get("group") or ""),
                lat_s,
                "-",
            ]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if col == 7 and isinstance(lat, int) and 0 <= lat < 200:
                    item.setForeground(QColor("#16A34A"))
                elif col == 7 and lat == -1:
                    item.setForeground(QColor("#DC2626"))
                self.table.setItem(row, col, item)
            self.table.item(row, 0).setData(Qt.UserRole, eng.node_key(n))
            shown += 1
        self.table.setSortingEnabled(True)
        self.sb_count.setText(f"节点: {len(self.nodes)}（显示 {shown}）")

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

    def _on_search(self):
        self._refresh_table(self.ed_search.text())
        self._ui_log(f"搜索「{self.ed_search.text().strip() or '*'}」")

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
        exist = {eng.node_key(n) for n in self.nodes}
        add = 0
        for n in nodes:
            k = eng.node_key(n)
            if k not in exist:
                self.nodes.append(n)
                exist.add(k)
                add += 1
        self._save_state()
        self._refresh_table()
        self._ui_log(f"导入完成: +{add}（共 {len(self.nodes)}）")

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
        except Exception as e:
            self._ui_log(f"加载失败: {e}", "ERROR")
            self.ed_url.clear()
            return
        if not nodes:
            self._ui_log("未解析到节点", "WARN")
            return
        exist = {eng.node_key(n) for n in self.nodes}
        add = 0
        for n in nodes:
            k = eng.node_key(n)
            if k not in exist:
                self.nodes.append(n)
                exist.add(k)
                add += 1
        self._save_state()
        self._refresh_table()
        self.ed_url.clear()
        self._ui_log(f"加载完成: +{add}（共 {len(self.nodes)}）")

    def _on_ping(self):
        if not self.nodes:
            self._ui_log("没有节点可测速", "WARN")
            return
        keys = []
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it:
                keys.append(it.data(Qt.UserRole))
        targets = [n for n in self.nodes if eng.node_key(n) in set(keys)] or list(self.nodes)
        self._ui_log(f"开始测速: {len(targets)} 个节点")
        self.act_ping.setEnabled(False)

        class _W(QThread):
            progress = Signal(int, int)
            finished_ok = Signal(list)
            def __init__(self, nodes):
                super().__init__()
                self.nodes = nodes
            def run(self):
                out = []
                total = len(self.nodes)
                for i, n in enumerate(self.nodes):
                    try:
                        ms = eng.ping_node(n, timeout=3.0)
                    except Exception:
                        ms = -1
                    nn = dict(n)
                    nn["latency"] = ms
                    out.append(nn)
                    if (i + 1) % 10 == 0 or i + 1 == total:
                        self.progress.emit(i + 1, total)
                self.finished_ok.emit(out)

        self._ping_worker = _W(targets)
        def on_prog(a, b):
            self._ui_log(f"测速进度 {a}/{b}")
        def on_done(nodes):
            mp = {eng.node_key(n): n.get("latency") for n in nodes}
            for n in self.nodes:
                k = eng.node_key(n)
                if k in mp:
                    n["latency"] = mp[k]
            self._save_state()
            self._refresh_table()
            self.act_ping.setEnabled(True)
            ok = sum(1 for n in nodes if isinstance(n.get("latency"), int) and n["latency"] >= 0)
            self._ui_log(f"测速完成: 成功 {ok}/{len(nodes)}")
            best = None
            for n in nodes:
                lat = n.get("latency")
                if isinstance(lat, int) and lat >= 0:
                    if best is None or lat < best.get("latency", 10**9):
                        best = n
            if best:
                self.current_node = self._find_node_by_key(eng.node_key(best)) or best
                self.sb_node.setText(f"当前节点: {best.get('name') or best.get('address')}")
                self._ui_log(f"最低延迟: {best.get('name')} ({best.get('latency')}ms)")
        self._ping_worker.progress.connect(on_prog)
        self._ping_worker.finished_ok.connect(on_done)
        self._ping_worker.start()

    def _on_start(self):
        if self.running:
            self._ui_log("已在运行中")
            return
        node = self._selected_node()
        if not node:
            self._ui_log("请先选择节点", "WARN")
            return
        self.current_node = node
        self.socks_port = int(self.sp_socks.value())
        self.http_port = int(self.sp_http.value())
        self.sb_node.setText(f"当前节点: {node.get('name') or node.get('address')}")
        self._ui_log(f"使用节点: [{node.get('protocol')}] {node.get('name')}")
        self.set_icon_state("connecting")
        self.btn_start.setEnabled(False)
        self._start_worker = StartWorker(node, self.socks_port, self.http_port)
        self._start_worker.log.connect(lambda t, lv: self._log(t, lv))
        self._start_worker.done.connect(self._on_start_done)
        self._start_worker.start()

    def _on_start_done(self, ok: bool, msg: str):
        self.btn_start.setEnabled(True)
        if ok:
            self.running = True
            self.proxy_proc = getattr(self._start_worker, "proc", None)
            self.lbl_status.setText("运行中")
            self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;")
            self.sb_proxy.setText("系统代理: 已设置")
            self.sb_ports.setText(f"本地: socks:{self.socks_port} / http:{self.http_port}")
            self.setWindowTitle(f"Orbit ● 运行中 v{eng.APP_VERSION}")
            if self.chk_tun.isChecked():
                self.set_icon_state("tun")
            else:
                self.set_icon_state("connected")
            self._ui_log(msg)
        else:
            self.set_icon_state("warning")
            self._ui_log(msg, "ERROR")
            self._ui_log("请打开 logs/ 查看 core-*.log 获取内核详细错误", "ERROR")

    def _on_stop(self):
        try:
            if getattr(self, "proxy_proc", None) and self.proxy_proc.poll() is None:
                self.proxy_proc.terminate()
                try:
                    self.proxy_proc.wait(timeout=2)
                except Exception:
                    self.proxy_proc.kill()
        except Exception as e:
            self._ui_log(f"停止进程异常: {e}", "WARN")
        self.proxy_proc = None
        self.running = False
        try:
            if hasattr(eng, "set_windows_proxy"):
                eng.set_windows_proxy(False, self.socks_port, self.http_port)
        except Exception as e:
            self._ui_log(f"还原系统代理异常: {e}", "WARN")
        self.lbl_status.setText("未运行")
        self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
        self.sb_proxy.setText("系统代理: 未设置")
        self.setWindowTitle(f"Orbit v{eng.APP_VERSION}")
        self.set_icon_state("disconnected")
        self._ui_log("代理已停止")


def main():
    # High-DPI: Qt handles scaling properly
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Orbit")
    app.setStyle("Fusion")
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
