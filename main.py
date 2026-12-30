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

        self._build_ui()
        self._setup_tray_and_icons()
        self._load_state()
        self._update_title()
        QTimer.singleShot(80, self._apply_status)

    # ───────── 标题栏文案 ─────────
    def _update_title(self):
        admin = " · 以管理员身份运行" if self._is_admin() else ""
        core = self._core_ver_text()
        self.setWindowTitle(f"Orbit v{eng.APP_VERSION}{admin}{core}")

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
            # 轻量：不阻塞启动，标题只标核心名
            return " · Xray"
        except Exception:
            return ""

    # ───────── 主布局 ─────────
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._build_menubar()
        root.addWidget(self._build_toolbar_row())
        root.addWidget(self._build_group_row())
        root.addWidget(self._build_table(), 1)
        root.addWidget(self._build_footer())

        self.resize(1100, 720)
        self.setMinimumSize(900, 560)

    def _build_menubar(self):
        """第一排：配置项 | 订阅分组 | 设置 | 帮助 | 重启服务 | 关闭 | ⋯"""
        mb = self.menuBar()
        mb.setStyleSheet(
            "QMenuBar{background:#F5F6F8;border-bottom:1px solid #E5E7EB;padding:2px 4px;}"
            "QMenuBar::item{padding:6px 12px;border-radius:4px;}"
            "QMenuBar::item:selected{background:#E8EAED;}"
            "QMenu{background:white;border:1px solid #E5E7EB;padding:4px;}"
            "QMenu::item{padding:6px 28px 6px 16px;}"
            "QMenu::item:selected{background:#EEF2FF;color:#1E3A8A;}"
            "QMenu::separator{height:1px;background:#E5E7EB;margin:4px 8px;}"
        )

        # 配置项
        m_cfg = mb.addMenu("☰  配置项")
        m_cfg.addAction("从剪贴板导入分享链接\tCtrl+V", self._on_paste_import)
        m_cfg.addAction("扫描屏幕上的二维码\tCtrl+S", lambda: self._ui_log("扫码功能后续接入", "WARN"))
        m_cfg.addAction("扫描图片中的二维码", lambda: self._ui_log("扫码功能后续接入", "WARN"))
        m_cfg.addSeparator()
        m_cfg.addAction("添加自定义配置", lambda: self._ui_log("自定义配置后续接入"))
        m_cfg.addAction("添加策略组", lambda: self._ui_log("策略组后续接入"))
        m_cfg.addAction("添加链式代理", lambda: self._ui_log("链式代理后续接入"))
        m_cfg.addAction("添加自定义出站", lambda: self._ui_log("自定义出站后续接入"))
        m_cfg.addSeparator()
        for proto in ("VMess", "VLESS", "Shadowsocks", "Trojan", "Hysteria2",
                      "WireGuard", "MASQUE", "SOCKS", "HTTP", "TUIC", "Anytls"):
            m_cfg.addAction(f"添加 [{proto}]", lambda p=proto: self._ui_log(f"添加 {p} 节点编辑器后续接入"))

        # 订阅分组
        m_sub = mb.addMenu("⧉  订阅分组")
        m_sub.addAction("订阅分组设置", self._on_group_settings)
        m_sub.addSeparator()
        m_sub.addAction("更新全部订阅 (不通过代理)", lambda: self._on_update_subs(False, True))
        m_sub.addAction("更新全部订阅 (通过代理)", lambda: self._on_update_subs(True, True))
        m_sub.addAction("更新当前订阅 (不通过代理)", lambda: self._on_update_subs(False, False))
        m_sub.addAction("更新当前订阅 (通过代理)", lambda: self._on_update_subs(True, False))

        # 设置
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

        # 帮助
        m_help = mb.addMenu("?  帮助")
        m_help.addAction("关于 Orbit", lambda: self._ui_log(f"Orbit v{eng.APP_VERSION}"))
        m_help.addAction("打开日志文件夹", self._open_log_dir)

        # 重启服务
        act_re = mb.addAction("↻  重启服务")
        act_re.triggered.connect(self._on_restart_core)

        # 关闭
        act_close = mb.addAction("−  关闭")
        act_close.triggered.connect(self.close)

        # ⋯ 主题/颜色/字体/语言
        m_more = mb.addMenu("⋮")
        self._act_theme = m_more.addAction("主题")
        self._act_color = m_more.addAction("颜色")
        self._act_font = m_more.addAction("字体大小")
        self._act_lang = m_more.addAction("语言（需重启）  简体中文")
        for a in (self._act_theme, self._act_color, self._act_font, self._act_lang):
            a.triggered.connect(lambda: self._ui_log("外观选项后续接入"))

    def _build_toolbar_row(self) -> QWidget:
        """启动/停止 + 导入测速快捷（顶栏右侧风格）"""
        w = QWidget()
        w.setStyleSheet("background:#F5F6F8;border-bottom:1px solid #E5E7EB;")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.addStretch(1)
        self.btn_import = QPushButton("导入")
        self.btn_ping = QPushButton("测速")
        self.btn_start = QPushButton("▶  启动")
        self.btn_stop = QPushButton("■  停止")
        self.btn_start.setStyleSheet(
            "QPushButton{background:#3B82F6;color:white;border:none;padding:6px 16px;"
            "border-radius:8px;font-weight:600;}"
            "QPushButton:hover{background:#2563EB;}"
        )
        self.btn_stop.setStyleSheet(
            "QPushButton{background:#EF4444;color:white;border:none;padding:6px 16px;"
            "border-radius:8px;font-weight:600;}"
            "QPushButton:hover{background:#DC2626;}"
        )
        for b in (self.btn_import, self.btn_ping):
            b.setStyleSheet(
                "QPushButton{padding:6px 12px;border:1px solid #D1D5DB;border-radius:8px;background:white;}"
                "QPushButton:hover{background:#F3F4F6;}"
            )
        lay.addWidget(self.btn_import)
        lay.addWidget(self.btn_ping)
        lay.addWidget(self.btn_start)
        lay.addWidget(self.btn_stop)
        self.btn_import.clicked.connect(self._on_import_local)
        self.btn_ping.clicked.connect(self._on_ping)
        self.btn_start.clicked.connect(self._on_start)
        self.btn_stop.clicked.connect(self._on_stop)
        return w

    def _build_group_row(self) -> QWidget:
        """第二排：分组 chips + 编辑 + + + 过滤器 + 列宽/测速按钮"""
        w = QWidget()
        w.setStyleSheet("background:#FAFBFC;border-bottom:1px solid #E5E7EB;")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        self._grp_bar = QHBoxLayout()
        self._grp_bar.setSpacing(6)
        lay.addLayout(self._grp_bar)
        self._rebuild_group_chips()

        self.btn_edit_grp = QPushButton("✎")
        self.btn_add_grp = QPushButton("＋")
        for b in (self.btn_edit_grp, self.btn_add_grp):
            b.setFixedSize(32, 32)
            b.setStyleSheet(
                "QPushButton{border-radius:16px;background:#3B82F6;color:white;font-weight:700;border:none;}"
                "QPushButton:hover{background:#2563EB;}"
            )
        self.btn_edit_grp.setToolTip("编辑订阅分组")
        self.btn_add_grp.setToolTip("添加订阅分组")
        self.btn_edit_grp.clicked.connect(self._on_group_settings)
        self.btn_add_grp.clicked.connect(self._on_add_group)
        lay.addWidget(self.btn_edit_grp)
        lay.addWidget(self.btn_add_grp)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("过滤器，按回车执行")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.setMinimumWidth(160)
        self.ed_search.setStyleSheet(
            "QLineEdit{padding:6px 12px;border:1px solid #D1D5DB;border-radius:8px;background:white;}"
        )
        self.ed_search.returnPressed.connect(self._on_search)
        lay.addWidget(self.ed_search, 1)

        # 右侧三个圆钮：列宽 / 真延迟 / 测速
        self.btn_colfit = QPushButton("⇔")
        self.btn_latency = QPushButton("⚡")
        self.btn_speed = QPushButton("↻")
        tips = ("自动调整列宽", "一键测速真连接延迟", "一键多线程测速延迟和速度 (Ctrl+E)")
        for b, t in zip((self.btn_colfit, self.btn_latency, self.btn_speed), tips):
            b.setFixedSize(34, 34)
            b.setToolTip(t)
            b.setStyleSheet(
                "QPushButton{border-radius:17px;background:#3B82F6;color:white;border:none;font-size:14px;}"
                "QPushButton:hover{background:#2563EB;}"
            )
        self.btn_colfit.clicked.connect(self._autofit_columns)
        self.btn_latency.clicked.connect(self._on_ping)
        self.btn_speed.clicked.connect(self._on_ping)
        lay.addWidget(self.btn_colfit)
        lay.addWidget(self.btn_latency)
        lay.addWidget(self.btn_speed)

        # 订阅 URL（次要，放右）
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("订阅 URL 或节点链接")
        self.ed_url.setClearButtonEnabled(True)
        self.ed_url.setMaximumWidth(220)
        self.ed_url.setStyleSheet(
            "QLineEdit{padding:6px 10px;border:1px solid #D1D5DB;border-radius:8px;background:white;}"
        )
        self.btn_load = QPushButton("加载")
        self.btn_load.setStyleSheet(
            "QPushButton{padding:6px 12px;border:1px solid #D1D5DB;border-radius:8px;background:white;}"
        )
        self.btn_load.clicked.connect(self._on_load_url)
        lay.addWidget(self.ed_url)
        lay.addWidget(self.btn_load)
        return w

    def _rebuild_group_chips(self):
        while self._grp_bar.count():
            item = self._grp_bar.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for name in self._groups:
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setChecked(name == self._active_group)
            btn.setStyleSheet(
                "QPushButton{padding:4px 14px;border-radius:14px;border:1px solid #D1D5DB;background:white;}"
                "QPushButton:checked{background:#3B82F6;color:white;border-color:#3B82F6;}"
            )
            btn.clicked.connect(lambda checked, n=name: self._on_group_click(n))
            self._grp_bar.addWidget(btn)

    def _on_group_click(self, name: str):
        self._active_group = name
        self._rebuild_group_chips()
        self._refresh_table()

    def _build_table(self) -> QWidget:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            ["#", "类型", "别名", "地址", "端口", "传输协议", "TLS", "订阅分组", "延迟(ms)", "速度(MB/s)"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setStyleSheet(
            "QTableWidget{border:none;background:#FFFFFF;alternate-background-color:#F8FAFC;}"
            "QHeaderView::section{background:#F1F5F9;padding:8px 6px;border:none;"
            "border-bottom:1px solid #E2E8F0;font-weight:600;}"
            "QTableWidget::item:selected{background:#3B82F6;color:white;}"
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        for i in (4, 5, 6, 7, 8, 9):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.setSortingEnabled(True)
        self.table.doubleClicked.connect(lambda *_: self._on_start())
        lay.addWidget(self.table)

        # 日志（可拖高度，默认矮一点）
        log_bar = QHBoxLayout()
        log_bar.addWidget(QLabel("运行日志"))
        log_bar.addStretch(1)
        self.btn_copy_log = QPushButton("复制")
        self.btn_clear_log = QPushButton("清空")
        self.btn_open_logs = QPushButton("打开日志文件夹")
        for b in (self.btn_copy_log, self.btn_clear_log, self.btn_open_logs):
            b.setStyleSheet("QPushButton{padding:3px 10px;border:1px solid #D1D5DB;border-radius:6px;background:white;}")
            log_bar.addWidget(b)
        self.btn_copy_log.clicked.connect(self._copy_log)
        self.btn_clear_log.clicked.connect(lambda: self.log.clear())
        self.btn_open_logs.clicked.connect(self._open_log_dir)
        lay.addLayout(log_bar)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(120)
        self.log.setStyleSheet(
            "QTextEdit{font-family:Consolas,'Microsoft YaHei UI';background:#FAFAFA;"
            "border:1px solid #E5E7EB;border-radius:6px;}"
        )
        lay.addWidget(self.log)
        return wrap

    def _build_footer(self) -> QWidget:
        """底部两行：端口/TUN/系统代理/路由/节点/流量"""
        foot = QWidget()
        foot.setStyleSheet("background:#F5F6F8;border-top:1px solid #E5E7EB;")
        v = QVBoxLayout(foot)
        v.setContentsMargins(10, 6, 10, 6)
        v.setSpacing(4)

        row1 = QHBoxLayout()
        self.sb_ports = QLabel("本地: socks:10808 / http:10809")
        self.sb_lan = QLabel("局域网: 10808")
        self.chk_tun = QCheckBox("启用 TUN")
        self.cmb_sysproxy = QComboBox()
        self.cmb_sysproxy.addItems(["清除系统代理", "自动配置系统代理", "PAC 模式", "不改变系统代理"])
        self.cmb_route = QComboBox()
        self.cmb_route.addItems(["全局", "白名单", "黑名单", "绕过大陆 (Whitelist)"])
        for w in (self.sb_ports, self.sb_lan, self.chk_tun):
            row1.addWidget(w)
            row1.addSpacing(8)
        row1.addWidget(QLabel("系统代理"))
        row1.addWidget(self.cmb_sysproxy)
        row1.addSpacing(8)
        row1.addWidget(QLabel("路由"))
        row1.addWidget(self.cmb_route)
        row1.addStretch(1)
        v.addLayout(row1)

        row2 = QHBoxLayout()
        self.lbl_status = QLabel("未运行")
        self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
        self.sb_node = QLabel("当前节点: 无")
        self.sb_latency = QLabel("延迟: -")
        self.sb_proxy_traf = QLabel("proxy: 0 B/s↑ | 0 B/s↓")
        self.sb_direct_traf = QLabel("direct: 0 B/s↑ | 0 B/s↓")
        self.sb_count = QLabel("节点: 0")
        self.lbl_brand = QLabel(f"Orbit v{eng.APP_VERSION}")
        for w in (self.lbl_brand, self.lbl_status, self.sb_node, self.sb_latency,
                  self.sb_proxy_traf, self.sb_direct_traf):
            row2.addWidget(w)
            row2.addSpacing(10)
        row2.addStretch(1)
        row2.addWidget(self.sb_count)
        v.addLayout(row2)

        # 兼容旧逻辑的隐藏控件
        self.chk_tray = QCheckBox("关闭到托盘"); self.chk_tray.setChecked(True); self.chk_tray.hide()
        self.chk_autostart = QCheckBox(); self.chk_autostart.hide()
        self.chk_autoconnect = QCheckBox(); self.chk_autoconnect.hide()
        self.chk_lan = QCheckBox(); self.chk_lan.hide()
        self.sp_socks = QSpinBox(); self.sp_socks.setRange(1024, 65535); self.sp_socks.setValue(10808); self.sp_socks.hide()
        self.sp_http = QSpinBox(); self.sp_http.setRange(1024, 65535); self.sp_http.setValue(10809); self.sp_http.hide()
        self.sb_proxy = QLabel("")  # alias
        self.sb_proxy.hide()
        return foot

    # ───────── 托盘 ─────────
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
            self.tray.showMessage("Orbit", "已最小化到托盘", QSystemTrayIcon.Information, 1200)
        else:
            self._quit_app()
            event.accept()

    # ───────── 日志 ─────────
    def _ui_log(self, msg: str, level: str = "INFO"):
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        color = "#16A34A"
        lv = level.upper()
        if lv in ("ERROR", "ERR") or "失败" in msg or "错误" in msg:
            color, lv = "#DC2626", "ERROR"
        elif lv in ("WARN", "WARNING") or "警告" in msg or "未解析" in msg:
            color, lv = "#D97706", "WARN"
        self.log.append(f'<span style="color:{color}">[{ts}] {msg}</span>')
        try:
            eng.write_log(msg, lv)
        except Exception:
            pass

    def _log(self, msg, level="info"):
        self._ui_log(str(msg), "ERROR" if level in ("err", "error") else (
            "WARN" if level in ("warn", "warning") else "INFO"))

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
        self.sb_ports.setText(f"本地: socks:{self.socks_port} / http:{self.http_port}")
        self.sb_lan.setText(f"局域网: {self.lan_port}")
        if self.running:
            self.lbl_status.setText("运行中")
            self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;")
        else:
            self.lbl_status.setText("未运行")
            self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;")
        self._update_title()

    def _refresh_table(self, filter_kw: str = None):
        kw = (filter_kw if filter_kw is not None else self.ed_search.text()).strip().lower()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        shown = 0
        for n in self.nodes:
            if not isinstance(n, dict):
                continue
            g = str(n.get("_group") or n.get("group") or "")
            if self._active_group != "所有" and g != self._active_group:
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
            row = self.table.rowCount()
            self.table.insertRow(row)
            lat = n.get("latency")
            if isinstance(lat, int) and lat >= 0:
                lat_s = str(lat)
            elif lat == -1:
                lat_s = "超时"
            else:
                lat_s = "-"
            tls = str(n.get("tls") or n.get("security") or "")
            if not tls and str(n.get("protocol") or "").lower() in ("vless", "trojan", "vmess"):
                tls = "-"
            vals = [
                str(shown + 1),
                str(n.get("protocol") or "").upper(),
                str(n.get("name") or ""),
                str(n.get("address") or ""),
                str(n.get("port") or ""),
                str(n.get("network") or n.get("transport") or "-"),
                tls or "-",
                g or "-",
                lat_s,
                str(n.get("speed") or "-"),
            ]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if col == 8 and isinstance(lat, int) and 0 <= lat < 200:
                    item.setForeground(QColor("#16A34A"))
                elif col == 8 and lat == -1:
                    item.setForeground(QColor("#DC2626"))
                self.table.setItem(row, col, item)
            self.table.item(row, 0).setData(Qt.UserRole, eng.node_key(n))
            shown += 1
        self.table.setSortingEnabled(True)
        self.sb_count.setText(f"节点: {len(self.nodes)}（显示 {shown}）")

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
        except Exception as e:
            self._ui_log(f"加载失败: {e}", "ERROR")
            return
        if not nodes:
            self._ui_log("未解析到节点", "WARN")
            return
        self._merge_nodes(nodes)
        self.ed_url.clear()
        self._ui_log(f"加载完成，当前共 {len(self.nodes)} 节点")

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
        self._ui_log("订阅分组设置后续完善；当前可用第二排分组标签切换")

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

    def _on_restart_core(self):
        if self.running:
            self._on_stop()
            QTimer.singleShot(400, self._on_start)
        else:
            self._ui_log("当前未运行")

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
        self.btn_ping.setEnabled(False)
        self.btn_latency.setEnabled(False)
        self.btn_speed.setEnabled(False)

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
            self.btn_ping.setEnabled(True)
            self.btn_latency.setEnabled(True)
            self.btn_speed.setEnabled(True)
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
                self.sb_latency.setText(f"延迟: {best.get('latency')} ms")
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
        lat = node.get("latency")
        self.sb_latency.setText(f"延迟: {lat} ms" if isinstance(lat, int) and lat >= 0 else "延迟: -")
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
            self._apply_status()
            if self.chk_tun.isChecked():
                self.set_icon_state("tun")
            else:
                self.set_icon_state("connected")
            self._ui_log(msg)
        else:
            self.set_icon_state("warning")
            self._ui_log(msg, "ERROR")
            self._ui_log("请打开 logs/ 查看 core-*.log", "ERROR")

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
        self.set_icon_state("disconnected")
        self._apply_status()
        self._ui_log("代理已停止")


def main():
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
