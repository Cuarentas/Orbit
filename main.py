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
    QSplitter, QToolBar, QLabel, QPushButton, QLineEdit, QComboBox, QTableWidget,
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
    log = Signal(str, str)  # text, level info/warn/err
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
                self.done.emit(False, "未找到 core/xray.exe，请将 Xray 放入 core 目录")
                return
            cfg = eng.build_xray_config(self.node, self.socks, self.http)
            cfg_path = eng.get_core_dir() / "config.json"
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            self.log.emit("配置已生成", "info")
            import subprocess
            self.proc = subprocess.Popen(
                [str(exe), "run", "-c", str(cfg_path)],
                cwd=str(eng.get_core_dir()),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            import time
            time.sleep(0.6)
            if self.proc.poll() is not None:
                self.done.emit(False, "Xray 启动失败（进程已退出）")
                return
            msg = eng.set_windows_proxy(True, self.socks, self.http)
            self.log.emit("系统代理：" + msg, "info")
            self.done.emit(True, "代理已启动")
        except Exception as e:
            self.done.emit(False, str(e))






# ─────────────── 托盘图标：龙凤太极（工作中动态 / 警告红闪） ───────────────

class IconAnimator:
    """
    disconnected：静态
    connecting / connected / tun：动画帧循环（软件在工作时保持动态，一眼可辨）
    warning：红色闪烁动画
    """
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
        if not d.is_dir():
            return []
        return [QIcon(str(f)) for f in sorted(d.glob("frame_*.png"))]

    def set_state(self, state: str):
        if state not in self.STATES:
            state = "disconnected"
        self.state = state
        self._timer.stop()
        self._idx = 0
        if state in self.ANIMATED:
            self._frames = self._load_frames(state)
            if self._frames:
                self.apply_cb(self._frames[0])
                # 连接中较快；已连接/TUN 太极慢转；警告更快闪烁
                intervals = {"connecting": 100, "connected": 120, "tun": 110, "warning": 90}
                self._timer.setInterval(intervals.get(state, 120))
                self._timer.start()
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
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 6)
        root.setSpacing(8)

        # Top bar
        top = QHBoxLayout()
        self.lbl_brand = QLabel(f"<b style='color:#2563EB;font-size:16px'>Orbit</b>  "
                               f"<span style='color:gray'>v{eng.APP_VERSION}</span>")
        self.lbl_status = QLabel("未运行")
        self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;font-size:14px")
        self.lbl_node = QLabel("节点: 无")
        self.lbl_node.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        top.addWidget(self.lbl_brand)
        top.addSpacing(12)
        top.addWidget(self.lbl_status)
        top.addSpacing(12)
        top.addWidget(self.lbl_node, 1)
        root.addLayout(top)

        # Search + URL row
        row1 = QHBoxLayout()
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("🔍 搜索节点（回车过滤）")
        self.ed_search.returnPressed.connect(self.apply_search)
        self.btn_clear_search = QPushButton("×")
        self.btn_clear_search.setFixedWidth(28)
        self.btn_clear_search.clicked.connect(self.clear_search)
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("🔗 订阅 URL 或节点链接")
        self.btn_clear_url = QPushButton("×")
        self.btn_clear_url.setFixedWidth(28)
        self.btn_clear_url.clicked.connect(lambda: self.ed_url.clear())
        self.btn_load = QPushButton("加载")
        self.btn_load.clicked.connect(self.load_subscription)
        row1.addWidget(self.ed_search, 2)
        row1.addWidget(self.btn_clear_search)
        row1.addWidget(self.ed_url, 3)
        row1.addWidget(self.btn_clear_url)
        row1.addWidget(self.btn_load)
        root.addLayout(row1)

        # Action buttons
        row2 = QHBoxLayout()
        self.btn_import = QPushButton("导入本地")
        self.btn_import.clicked.connect(self.import_local)
        self.btn_test = QPushButton("测速")
        self.btn_test.clicked.connect(self.run_latency_test)
        self.btn_start = QPushButton("▶ 启动")
        self.btn_start.clicked.connect(self.start_proxy)
        self.btn_stop = QPushButton("■ 停止")
        self.btn_stop.clicked.connect(self.stop_proxy)
        for b in (self.btn_import, self.btn_test, self.btn_start, self.btn_stop):
            b.setMinimumHeight(32)
            row2.addWidget(b)
        row2.addStretch(1)
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItems(["规则模式", "全局模式", "直连"])
        row2.addWidget(QLabel("模式"))
        row2.addWidget(self.cmb_mode)
        root.addLayout(row2)

        # Middle: table | settings (scroll)
        mid = QSplitter(Qt.Horizontal)
        mid.setChildrenCollapsible(False)

        left = QWidget()
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["类型", "别名", "地址", "端口", "传输", "分组", "延迟", "流量"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
        self.table.doubleClicked.connect(self._on_row_double)
        self.table.itemSelectionChanged.connect(self._on_sel_change)
        left_l.addWidget(self.table)
        mid.addWidget(left)

        # Settings in scroll area — never cropped when window shrinks
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(200)
        scroll.setFrameShape(QFrame.NoFrame)
        panel = QWidget()
        form = QVBoxLayout(panel)
        form.setAlignment(Qt.AlignTop)
        form.addWidget(self._section_title("设置"))
        self.chk_tray = QCheckBox("关闭到托盘")
        self.chk_autostart = QCheckBox("开机自启")
        self.chk_autoconnect = QCheckBox("启动自动连接")
        self.chk_lan = QCheckBox("允许局域网")
        self.chk_tun = QCheckBox("TUN 模式（后续接入）")
        for c in (self.chk_tray, self.chk_autostart, self.chk_autoconnect, self.chk_lan, self.chk_tun):
            form.addWidget(c)
        form.addWidget(self._section_title("端口"))
        port_row = QHBoxLayout()
        self.sp_socks = QSpinBox(); self.sp_socks.setRange(1024, 65535); self.sp_socks.setValue(10808)
        self.sp_http = QSpinBox(); self.sp_http.setRange(1024, 65535); self.sp_http.setValue(10809)
        port_row.addWidget(QLabel("SOCKS")); port_row.addWidget(self.sp_socks)
        port_row.addWidget(QLabel("HTTP")); port_row.addWidget(self.sp_http)
        form.addLayout(port_row)
        form.addWidget(QLabel("提示：窗口可任意缩放，控件随布局伸缩，不会被裁切。"))
        form.addStretch(1)
        scroll.setWidget(panel)
        mid.addWidget(scroll)
        mid.setStretchFactor(0, 5)
        mid.setStretchFactor(1, 2)
        root.addWidget(mid, 1)

        # Log
        log_hdr = QHBoxLayout()
        log_hdr.addWidget(QLabel("运行日志"))
        log_hdr.addStretch(1)
        btn_copy = QPushButton("复制")
        btn_copy.clicked.connect(self.copy_log)
        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(lambda: self.log_view.clear())
        log_hdr.addWidget(btn_copy)
        log_hdr.addWidget(btn_clear)
        root.addLayout(log_hdr)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(120)
        self.log_view.setMaximumHeight(220)
        self.log_view.setFont(QFont("Consolas", 10))
        root.addWidget(self.log_view)

        # Status bar
        sb = QStatusBar()
        self.setStatusBar(sb)
        self.sb_ports = QLabel("本地: socks:10808 / http:10809")
        self.sb_conn = QLabel("连接: 未运行")
        self.sb_count = QLabel("节点数: 0")
        sb.addWidget(self.sb_ports)
        sb.addWidget(self.sb_conn)
        sb.addPermanentWidget(self.sb_count)

        self._log("Orbit Qt UI 已启动（v%s）— 界面可整体缩放" % eng.APP_VERSION, "info")
        self._log("旧版 CustomTkinter 已迁移；功能将按阶段回填。", "info")

    def _section_title(self, text: str) -> QLabel:
        lb = QLabel(f"<b>{text}</b>")
        return lb

    # —— helpers ——
    def _log(self, msg: str, level: str = "info"):
        color = {"info": "#16A34A", "warn": "#DC2626", "err": "#DC2626"}.get(level, "#16A34A")
        self.log_view.append(f'<span style="color:{color}">{msg}</span>')

    def copy_log(self):
        self.log_view.selectAll()
        self.log_view.copy()
        c = self.log_view.textCursor()
        c.clearSelection()
        self.log_view.setTextCursor(c)

    def _load_state(self):
        st = eng.load_settings()
        self.nodes = list(st.get("nodes") or [])
        self.chk_tray.setChecked(bool(st.get("close_to_tray")))
        self.chk_lan.setChecked(bool(st.get("allow_lan")))
        try:
            self.sp_socks.setValue(int(st.get("socks_port") or 10808))
            self.sp_http.setValue(int(st.get("http_port") or 10809))
        except Exception:
            pass
        self.refresh_table()

    def _save_state(self):
        eng.save_settings({
            "nodes": self.nodes,
            "close_to_tray": self.chk_tray.isChecked(),
            "allow_lan": self.chk_lan.isChecked(),
            "socks_port": self.sp_socks.value(),
            "http_port": self.sp_http.value(),
            "ui": "pyside6",
            "version": eng.APP_VERSION,
        })

    def refresh_table(self, filter_kw: str = ""):
        kw = (filter_kw or "").strip().lower()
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
                # protocol short aliases
                proto = str(n.get("protocol") or "").lower()
                alias = {"tr": "trojan", "vl": "vless", "vm": "vmess", "ss": "shadowsocks"}
                if alias.get(kw) != proto and kw != proto:
                    continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            lat = n.get("latency")
            if isinstance(lat, int) and lat >= 0:
                lat_s = f"{lat} ms"
            elif lat == -1:
                lat_s = "超时"
            else:
                lat_s = "-"
            vals = [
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
                if col == 6 and isinstance(lat, int) and 0 <= lat < 100:
                    item.setForeground(QColor("#16A34A"))
                elif col == 6 and lat == -1:
                    item.setForeground(QColor("#DC2626"))
                self.table.setItem(row, col, item)
            # store index into self.nodes
            self.table.item(row, 0).setData(Qt.UserRole, eng.node_key(n))
            shown += 1
        self.table.setSortingEnabled(True)
        self.sb_count.setText(f"节点数: {len(self.nodes)}（显示 {shown}）")

    def _find_node_by_key(self, key: str) -> Optional[dict]:
        for n in self.nodes:
            if eng.node_key(n) == key:
                return n
        return None

    def _selected_nodes(self) -> List[dict]:
        keys = []
        for idx in self.table.selectionModel().selectedRows():
            it = self.table.item(idx.row(), 0)
            if it:
                keys.append(it.data(Qt.UserRole))
        out = []
        for k in keys:
            n = self._find_node_by_key(k)
            if n:
                out.append(n)
        return out

    def _on_sel_change(self):
        nodes = self._selected_nodes()
        if nodes:
            self.current_node = nodes[0]
            self.lbl_node.setText(f"节点: {nodes[0].get('name') or ''}")

    def _on_row_double(self):
        self.start_proxy()

    def apply_search(self):
        self.refresh_table(self.ed_search.text())
        self._log(f"操作：搜索「{self.ed_search.text().strip()}」", "info")

    def clear_search(self):
        self.ed_search.clear()
        self.refresh_table()
        self._log("操作：已清除搜索过滤", "info")

    def load_subscription(self):
        text = self.ed_url.text().strip()
        if not text:
            self._log("请输入订阅 URL 或节点链接", "warn")
            return
        try:
            if text.startswith("http://") or text.startswith("https://"):
                import urllib.request
                req = urllib.request.Request(text, headers={"User-Agent": "Orbit/0.32"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    body = resp.read().decode("utf-8", errors="ignore")
            else:
                body = text
            nodes = eng.parse_nodes_any(body)
            if not nodes:
                self._log("未能解析到节点", "warn")
                return
            gname = eng.normalize_group_name("在线订阅", local=False)
            for n in nodes:
                n["_group"] = gname
                n["group"] = gname
            self.nodes.extend(nodes)
            self._save_state()
            self.refresh_table()
            self.ed_url.clear()
            self._log(f"订阅解析完成，新增 {len(nodes)} 个节点", "info")
        except Exception as e:
            self._log(f"加载失败：{e}", "err")
            self.ed_url.clear()

    def import_local(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "导入本地节点（可多选）",
            "",
            "节点/订阅 (*.txt *.yaml *.yml *.json);;All (*.*)",
        )
        if not paths:
            return
        total = 0
        for path in paths:
            try:
                raw = Path(path).read_text(encoding="utf-8", errors="ignore")
            except Exception as e:
                self._log(f"读取失败 {path}: {e}", "err")
                continue
            nodes = eng.parse_nodes_any(raw)
            if not nodes:
                self._log(f"未能解析：{Path(path).name}", "warn")
                continue
            gname = eng.normalize_group_name(Path(path).stem[:24], local=True)
            for n in nodes:
                n["_group"] = gname
                n["group"] = gname
                n["from_local"] = True
            self.nodes.extend(nodes)
            total += len(nodes)
            self._log(f"文件「{Path(path).name}」→ {len(nodes)} 个节点（{gname}）", "info")
        self._save_state()
        self.refresh_table()
        self._log(f"本地导入完成，共 {total} 个节点", "info")

    def run_latency_test(self):
        if not self.nodes:
            self._log("无节点可测", "warn")
            return
        if self._latency_worker and self._latency_worker.isRunning():
            self._log("测速进行中…", "warn")
            return
        self._log(f"开始测速：{len(self.nodes)} 个节点", "info")
        self._latency_worker = LatencyWorker(self.nodes)
        self._latency_worker.progress.connect(
            lambda c, t: self._log(f"进度 {c}/{t} …", "info") if c % 10 == 0 or c == t else None
        )
        self._latency_worker.finished_all.connect(self._on_latency_done)
        self._latency_worker.start()

    def _on_latency_done(self):
        ok = sum(1 for n in self.nodes if isinstance(n.get("latency"), int) and n["latency"] >= 0)
        self._log(f"测速完成：成功 {ok}/{len(self.nodes)}", "info")
        # pick best
        best = None
        best_ms = 10 ** 9
        for n in self.nodes:
            lat = n.get("latency")
            if isinstance(lat, int) and 0 <= lat < best_ms:
                best_ms = lat
                best = n
        if best:
            self.current_node = best
            self.lbl_node.setText(f"节点: {best.get('name')} ({best_ms}ms)")
            self._log(f"已选择最低延迟：{best.get('name')} ({best_ms}ms)", "info")
        self.refresh_table(self.ed_search.text())
        self._save_state()

    def start_proxy(self):
        if self.running:
            self._log("代理已在运行中", "warn")
            return
        node = self.current_node
        if not node:
            sel = self._selected_nodes()
            node = sel[0] if sel else None
        if not node:
            self._log("请先选择节点", "warn")
            return
        self.current_node = node
        sp, hp = eng.pick_ports((self.sp_socks.value(), self.sp_http.value()))
        self.socks_port, self.http_port = sp, hp
        if (sp, hp) != (self.sp_socks.value(), self.sp_http.value()):
            self._log(f"警告：端口占用，改用 {sp}/{hp}", "warn")
            self.sp_socks.setValue(sp)
            self.sp_http.setValue(hp)
        self._log(f"使用节点：[{node.get('protocol')}] {node.get('name')}", "info")
        self.btn_start.setEnabled(False)
        self.set_icon_state("connecting")
        self._start_worker = StartWorker(node, sp, hp)
        self._start_worker.log.connect(lambda m, lv: self._log(m, lv))
        self._start_worker.done.connect(self._on_start_done)
        # keep proc reference via worker
        self._start_worker.start()

    def _on_start_done(self, ok: bool, msg: str):
        self.btn_start.setEnabled(True)
        if ok:
            self.running = True
            self.proxy_proc = getattr(self._start_worker, "proc", None)
            self.lbl_status.setText("运行中")
            self.lbl_status.setStyleSheet("color:#16A34A;font-weight:bold;font-size:14px")
            self.sb_conn.setText("连接: 运行中 · 系统代理")
            self.sb_ports.setText(f"本地: socks:{self.socks_port} / http:{self.http_port}")
            self.setWindowTitle(f"Orbit  ● 运行中  v{eng.APP_VERSION}")
            # TUN 勾选时用 TUN 动态/静态图标，否则已连接动态帧
            if getattr(self, "chk_tun", None) is not None and self.chk_tun.isChecked():
                self.set_icon_state("tun")
            else:
                self.set_icon_state("connected")
            self._log(msg, "info")
        else:
            self.set_icon_state("warning")
            self._log(msg, "err")
            QTimer.singleShot(2500, lambda: self.set_icon_state("disconnected") if not self.running else None)

    def stop_proxy(self):
        try:
            if self.proxy_proc and self.proxy_proc.poll() is None:
                self.proxy_proc.terminate()
                try:
                    self.proxy_proc.wait(timeout=2)
                except Exception:
                    self.proxy_proc.kill()
        except Exception:
            pass
        self.proxy_proc = None
        self.running = False
        eng.set_windows_proxy(False)
        self.lbl_status.setText("未运行")
        self.lbl_status.setStyleSheet("color:#DC2626;font-weight:bold;font-size:14px")
        self.sb_conn.setText("连接: 未运行")
        self.setWindowTitle(f"Orbit  v{eng.APP_VERSION}")
        self.set_icon_state("disconnected")
        self._log("代理已停止，系统代理已还原", "info")


    def _setup_tray_and_icons(self):
        """系统托盘 + 动态/静态图标状态机。"""
        self.tray = QSystemTrayIcon(self)
        menu = QMenu()
        act_show = QAction("显示主窗口", self)
        act_show.triggered.connect(self._tray_show)
        act_start = QAction("启动代理", self)
        act_start.triggered.connect(self.start_proxy)
        act_stop = QAction("停止代理", self)
        act_stop.triggered.connect(self.stop_proxy)
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(self._tray_quit)
        menu.addAction(act_show)
        menu.addSeparator()
        menu.addAction(act_start)
        menu.addAction(act_stop)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.icon_anim = IconAnimator(self._icons_dir, self._apply_icon)
        self.icon_anim.set_state("disconnected")
        self.tray.show()
        self.tray.setToolTip("Orbit — 未连接")

    def _apply_icon(self, icon: QIcon):
        self.setWindowIcon(icon)
        if hasattr(self, "tray") and self.tray is not None:
            self.tray.setIcon(icon)

    def set_icon_state(self, state: str):
        """disconnected | connecting | connected | tun | warning"""
        if hasattr(self, "icon_anim"):
            self.icon_anim.set_state(state)
        tips = {
            "disconnected": "Orbit — 未连接",
            "connecting": "Orbit — 连接中…",
            "connected": "Orbit — 已连接",
            "tun": "Orbit — TUN 模式",
            "warning": "Orbit — 警告",
        }
        if hasattr(self, "tray") and self.tray is not None:
            self.tray.setToolTip(tips.get(state, "Orbit"))

    def _tray_show(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_quit(self):
        try:
            self.stop_proxy()
        except Exception:
            pass
        self._save_state()
        if hasattr(self, "icon_anim"):
            self.icon_anim.stop()
        if hasattr(self, "tray"):
            self.tray.hide()
        QApplication.instance().quit()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._tray_show()

    def _apply_status(self):
        self.sb_ports.setText(f"本地: socks:{self.sp_socks.value()} / http:{self.sp_http.value()}")

    def closeEvent(self, event):
        # 勾选「关闭到托盘」且在运行：最小化到托盘，不退出
        if self.chk_tray.isChecked():
            event.ignore()
            self.hide()
            if hasattr(self, "tray"):
                self.tray.showMessage("Orbit", "已最小化到托盘", QSystemTrayIcon.MessageIcon.Information, 1500)
            return
        try:
            self.stop_proxy()
        except Exception:
            pass
        if hasattr(self, "icon_anim"):
            self.icon_anim.stop()
        if hasattr(self, "tray"):
            self.tray.hide()
        self._save_state()
        event.accept()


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
