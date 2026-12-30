# -*- coding: utf-8 -*-
"""配置项对话框：对标 v2rayN 添加节点 / 策略组 / 链式 / 自定义配置"""
from __future__ import annotations

import uuid
from typing import Optional, Dict, Any, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QSpinBox, QCheckBox, QTextEdit, QTabWidget,
    QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox,
    QFileDialog, QGroupBox, QScrollArea, QFrame, QSizePolicy,
)


def _line(placeholder="") -> QLineEdit:
    e = QLineEdit()
    if placeholder:
        e.setPlaceholderText(placeholder)
    return e


def _combo(items, current=0) -> QComboBox:
    c = QComboBox()
    c.addItems(items)
    if 0 <= current < len(items):
        c.setCurrentIndex(current)
    return c


def _btn_row(ok_cb, cancel_cb) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addStretch(1)
    b_ok = QPushButton("确定")
    b_ok.setStyleSheet("QPushButton{background:#3B82F6;color:white;padding:6px 22px;border-radius:4px;}")
    b_ok.clicked.connect(ok_cb)
    b_cancel = QPushButton("取消")
    b_cancel.setStyleSheet("QPushButton{background:#3B82F6;color:white;padding:6px 22px;border-radius:4px;}")
    b_cancel.clicked.connect(cancel_cb)
    row.addWidget(b_ok)
    row.addWidget(b_cancel)
    return row


class BaseNodeDialog(QDialog):
    """通用节点编辑对话框"""
    saved = Signal(dict)

    def __init__(self, title: str, parent=None, node: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 520)
        self.node = dict(node or {})
        self.setStyleSheet(
            "QDialog{background:#F3F4F6;}"
            "QLineEdit,QComboBox,QSpinBox,QTextEdit{background:white;border:none;"
            "border-bottom:1px solid #93C5FD;padding:4px;}"
            "QLabel{color:#1E3A8A;}"
        )
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(16, 12, 16, 12)
        title_l = QLabel("配置项")
        title_l.setStyleSheet("font-weight:600;color:#1E40AF;")
        self.root.addWidget(title_l)
        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignLeft)
        self.form.setSpacing(10)
        self.root.addLayout(self.form)
        self._build_fields()
        self.root.addStretch(1)
        self.root.addLayout(_btn_row(self._on_ok, self.reject))
        self._load_node()

    def _build_fields(self):
        pass

    def _load_node(self):
        pass

    def _collect(self) -> Optional[dict]:
        return None

    def _on_ok(self):
        data = self._collect()
        if not data:
            return
        self.saved.emit(data)
        self.accept()


class VMessDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("VMess", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_id = _line()
        btn_gen = QPushButton("生成")
        btn_gen.setStyleSheet("QPushButton{background:#3B82F6;color:white;padding:4px 12px;border-radius:4px;}")
        btn_gen.clicked.connect(lambda: self.ed_id.setText(str(uuid.uuid4())))
        id_row = QHBoxLayout(); id_row.addWidget(self.ed_id, 1); id_row.addWidget(btn_gen)
        id_w = QWidget(); id_w.setLayout(id_row)
        self.sp_aid = QSpinBox(); self.sp_aid.setRange(0, 65535); self.sp_aid.setValue(0)
        self.cmb_sec = _combo(["auto", "aes-128-gcm", "chacha20-poly1305", "none", "zero"])
        self.chk_mux = QCheckBox("开启 Mux 多路复用")
        self.cmb_net = _combo(["ws", "tcp", "grpc", "h2", "quic", "httpupgrade", "xhttp", "raw"], 0)
        self.ed_path = _line("/")
        self.ed_host = _line()
        self.cmb_tls = _combo(["", "tls", "reality"], 1)
        self.ed_sni = _line()
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("用户 ID (id)", id_w)
        self.form.addRow("额外 ID (alterId)", self.sp_aid)
        self.form.addRow("加密方式 (security)", self.cmb_sec)
        self.form.addRow("", self.chk_mux)
        self.form.addRow(QLabel("底层传输方式 (transport)"))
        self.form.addRow("传输协议 (network)", self.cmb_net)
        self.form.addRow("路径 (path)", self.ed_path)
        self.form.addRow("Host", self.ed_host)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)
        self.form.addRow("SNI", self.ed_sni)

    def _load_node(self):
        n = self.node
        if not n:
            return
        self.ed_name.setText(n.get("name") or n.get("remarks") or "")
        self.ed_addr.setText(n.get("address") or n.get("add") or "")
        try:
            self.sp_port.setValue(int(n.get("port") or 443))
        except Exception:
            pass
        self.ed_id.setText(n.get("uuid") or n.get("id") or "")
        try:
            self.sp_aid.setValue(int(n.get("alterId") or n.get("aid") or 0))
        except Exception:
            pass
        sec = n.get("security") or n.get("scy") or "auto"
        i = self.cmb_sec.findText(sec)
        if i >= 0:
            self.cmb_sec.setCurrentIndex(i)
        net = n.get("network") or n.get("net") or "ws"
        i = self.cmb_net.findText(net)
        if i >= 0:
            self.cmb_net.setCurrentIndex(i)
        self.ed_path.setText(n.get("path") or "/")
        self.ed_host.setText(n.get("host") or "")
        tls = n.get("tls") or ""
        i = self.cmb_tls.findText(tls)
        if i >= 0:
            self.cmb_tls.setCurrentIndex(i)
        self.ed_sni.setText(n.get("sni") or n.get("host") or "")

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_id.text().strip():
            QMessageBox.warning(self, "提示", "地址与用户 ID 不能为空")
            return None
        return {
            "protocol": "vmess",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "uuid": self.ed_id.text().strip(),
            "alterId": self.sp_aid.value(),
            "security": self.cmb_sec.currentText(),
            "network": self.cmb_net.currentText(),
            "path": self.ed_path.text().strip() or "/",
            "host": self.ed_host.text().strip(),
            "tls": self.cmb_tls.currentText(),
            "sni": self.ed_sni.text().strip(),
            "mux": self.chk_mux.isChecked(),
        }


class VLESSDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("VLESS", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_id = _line()
        btn_gen = QPushButton("生成")
        btn_gen.setStyleSheet("QPushButton{background:#3B82F6;color:white;padding:4px 12px;border-radius:4px;}")
        btn_gen.clicked.connect(lambda: self.ed_id.setText(str(uuid.uuid4())))
        id_row = QHBoxLayout(); id_row.addWidget(self.ed_id, 1); id_row.addWidget(btn_gen)
        id_w = QWidget(); id_w.setLayout(id_row)
        self.cmb_flow = _combo(["", "xtls-rprx-vision", "xtls-rprx-vision-udp443"])
        self.cmb_enc = _combo(["none", "zero"])
        self.chk_mux = QCheckBox("开启 Mux 多路复用")
        self.cmb_net = _combo(["ws", "tcp", "grpc", "h2", "raw", "xhttp"], 0)
        self.ed_path = _line("/")
        self.ed_host = _line()
        self.cmb_tls = _combo(["", "tls", "reality"], 1)
        self.ed_sni = _line()
        self.ed_pbk = _line()
        self.ed_sid = _line()
        self.ed_fp = _line("chrome")
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("用户 ID (id)", id_w)
        self.form.addRow("流控 (flow)", self.cmb_flow)
        self.form.addRow("加密方式 (encryption)", self.cmb_enc)
        self.form.addRow("", self.chk_mux)
        self.form.addRow(QLabel("底层传输方式 (transport)"))
        self.form.addRow("传输协议 (network)", self.cmb_net)
        self.form.addRow("路径 (path)", self.ed_path)
        self.form.addRow("Host", self.ed_host)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)
        self.form.addRow("SNI", self.ed_sni)
        self.form.addRow("PublicKey (reality)", self.ed_pbk)
        self.form.addRow("ShortId (reality)", self.ed_sid)
        self.form.addRow("Fingerprint", self.ed_fp)

    def _load_node(self):
        n = self.node
        if not n:
            return
        self.ed_name.setText(n.get("name") or "")
        self.ed_addr.setText(n.get("address") or "")
        try:
            self.sp_port.setValue(int(n.get("port") or 443))
        except Exception:
            pass
        self.ed_id.setText(n.get("uuid") or n.get("id") or "")
        flow = n.get("flow") or ""
        i = self.cmb_flow.findText(flow)
        if i >= 0:
            self.cmb_flow.setCurrentIndex(i)
        net = n.get("network") or n.get("net") or "ws"
        i = self.cmb_net.findText(net)
        if i >= 0:
            self.cmb_net.setCurrentIndex(i)
        self.ed_path.setText(n.get("path") or "/")
        self.ed_host.setText(n.get("host") or "")
        tls = n.get("tls") or ""
        i = self.cmb_tls.findText(tls)
        if i >= 0:
            self.cmb_tls.setCurrentIndex(i)
        self.ed_sni.setText(n.get("sni") or "")
        self.ed_pbk.setText(n.get("pbk") or n.get("publicKey") or "")
        self.ed_sid.setText(n.get("sid") or n.get("shortId") or "")
        self.ed_fp.setText(n.get("fp") or n.get("fingerprint") or "chrome")

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_id.text().strip():
            QMessageBox.warning(self, "提示", "地址与用户 ID 不能为空")
            return None
        return {
            "protocol": "vless",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "uuid": self.ed_id.text().strip(),
            "flow": self.cmb_flow.currentText(),
            "encryption": self.cmb_enc.currentText(),
            "network": self.cmb_net.currentText(),
            "path": self.ed_path.text().strip() or "/",
            "host": self.ed_host.text().strip(),
            "tls": self.cmb_tls.currentText(),
            "sni": self.ed_sni.text().strip(),
            "pbk": self.ed_pbk.text().strip(),
            "sid": self.ed_sid.text().strip(),
            "fp": self.ed_fp.text().strip(),
            "mux": self.chk_mux.isChecked(),
        }


class TrojanDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("Trojan", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_pass = _line()
        self.cmb_flow = _combo(["", "xtls-rprx-vision"])
        self.chk_mux = QCheckBox("开启 Mux 多路复用")
        self.cmb_net = _combo(["tcp", "ws", "grpc", "raw"], 0)
        self.ed_path = _line()
        self.ed_host = _line()
        self.cmb_tls = _combo(["tls", ""], 0)
        self.ed_sni = _line()
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("密码 (password)", self.ed_pass)
        self.form.addRow("流控 (flow)", self.cmb_flow)
        self.form.addRow("", self.chk_mux)
        self.form.addRow(QLabel("底层传输方式 (transport)"))
        self.form.addRow("传输协议 (network)", self.cmb_net)
        self.form.addRow("路径 (path)", self.ed_path)
        self.form.addRow("Host", self.ed_host)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)
        self.form.addRow("SNI", self.ed_sni)

    def _load_node(self):
        n = self.node
        if not n:
            return
        self.ed_name.setText(n.get("name") or "")
        self.ed_addr.setText(n.get("address") or "")
        try:
            self.sp_port.setValue(int(n.get("port") or 443))
        except Exception:
            pass
        self.ed_pass.setText(n.get("password") or "")
        net = n.get("network") or "tcp"
        i = self.cmb_net.findText(net)
        if i >= 0:
            self.cmb_net.setCurrentIndex(i)
        self.ed_sni.setText(n.get("sni") or n.get("host") or "")

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_pass.text().strip():
            QMessageBox.warning(self, "提示", "地址与密码不能为空")
            return None
        return {
            "protocol": "trojan",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "password": self.ed_pass.text().strip(),
            "flow": self.cmb_flow.currentText(),
            "network": self.cmb_net.currentText(),
            "path": self.ed_path.text().strip(),
            "host": self.ed_host.text().strip(),
            "tls": self.cmb_tls.currentText() or "tls",
            "sni": self.ed_sni.text().strip(),
            "mux": self.chk_mux.isChecked(),
        }


class ShadowsocksDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("Shadowsocks", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(8388)
        self.ed_pass = _line()
        self.cmb_method = _combo([
            "aes-128-gcm", "aes-256-gcm", "chacha20-ietf-poly1305",
            "2022-blake3-aes-128-gcm", "2022-blake3-aes-256-gcm", "none",
        ])
        self.chk_uot = QCheckBox("UDP over TCP")
        self.chk_mux = QCheckBox("开启 Mux 多路复用")
        self.cmb_net = _combo(["tcp", "ws", "raw"], 0)
        self.cmb_tls = _combo(["", "tls"], 0)
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("密码 (password)", self.ed_pass)
        self.form.addRow("加密方式 (encryption)", self.cmb_method)
        self.form.addRow("", self.chk_uot)
        self.form.addRow("", self.chk_mux)
        self.form.addRow("传输协议 (network)", self.cmb_net)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)

    def _load_node(self):
        n = self.node
        if not n:
            return
        self.ed_name.setText(n.get("name") or "")
        self.ed_addr.setText(n.get("address") or "")
        try:
            self.sp_port.setValue(int(n.get("port") or 8388))
        except Exception:
            pass
        self.ed_pass.setText(n.get("password") or "")
        m = n.get("method") or n.get("security") or "aes-128-gcm"
        i = self.cmb_method.findText(m)
        if i >= 0:
            self.cmb_method.setCurrentIndex(i)

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_pass.text().strip():
            QMessageBox.warning(self, "提示", "地址与密码不能为空")
            return None
        return {
            "protocol": "ss",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "password": self.ed_pass.text().strip(),
            "method": self.cmb_method.currentText(),
            "network": self.cmb_net.currentText(),
            "tls": self.cmb_tls.currentText(),
            "uot": self.chk_uot.isChecked(),
            "mux": self.chk_mux.isChecked(),
        }


class Hysteria2Dialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("Hysteria2", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_pass = _line()
        self.ed_ports = _line("1000-2000,3000,4000")
        self.ed_up = _line(); self.ed_down = _line()
        self.cmb_tls = _combo(["tls", ""], 0)
        self.ed_sni = _line()
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("密码 (password)", self.ed_pass)
        self.form.addRow("跳跃端口范围", self.ed_ports)
        bw = QHBoxLayout(); bw.addWidget(self.ed_up); bw.addWidget(QLabel("Up")); bw.addWidget(self.ed_down); bw.addWidget(QLabel("Down"))
        w = QWidget(); w.setLayout(bw)
        self.form.addRow("最大带宽", w)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)
        self.form.addRow("SNI", self.ed_sni)

    def _load_node(self):
        n = self.node
        if not n:
            return
        self.ed_name.setText(n.get("name") or "")
        self.ed_addr.setText(n.get("address") or "")
        try:
            self.sp_port.setValue(int(n.get("port") or 443))
        except Exception:
            pass
        self.ed_pass.setText(n.get("password") or "")
        self.ed_sni.setText(n.get("sni") or "")

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_pass.text().strip():
            QMessageBox.warning(self, "提示", "地址与密码不能为空")
            return None
        return {
            "protocol": "hysteria2",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "password": self.ed_pass.text().strip(),
            "ports": self.ed_ports.text().strip(),
            "up": self.ed_up.text().strip(),
            "down": self.ed_down.text().strip(),
            "tls": self.cmb_tls.currentText() or "tls",
            "sni": self.ed_sni.text().strip(),
        }


class SocksDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("SOCKS", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(1080)
        self.ed_user = _line()
        self.ed_pass = _line()
        self.cmb_net = _combo(["tcp", "raw"], 0)
        self.cmb_tls = _combo(["", "tls"], 0)
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("用户名 (可选)", self.ed_user)
        self.form.addRow("密码 (可选)", self.ed_pass)
        self.form.addRow("传输协议 (network)", self.cmb_net)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)

    def _load_node(self):
        n = self.node
        if not n:
            return
        self.ed_name.setText(n.get("name") or "")
        self.ed_addr.setText(n.get("address") or "")
        try:
            self.sp_port.setValue(int(n.get("port") or 1080))
        except Exception:
            pass
        self.ed_user.setText(n.get("user") or n.get("username") or "")
        self.ed_pass.setText(n.get("password") or "")

    def _collect(self):
        if not self.ed_addr.text().strip():
            QMessageBox.warning(self, "提示", "地址不能为空")
            return None
        return {
            "protocol": "socks",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "user": self.ed_user.text().strip(),
            "password": self.ed_pass.text().strip(),
            "network": self.cmb_net.currentText(),
            "tls": self.cmb_tls.currentText(),
        }


class HttpDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("HTTP", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(8080)
        self.ed_user = _line()
        self.ed_pass = _line()
        self.ed_headers = QTextEdit(); self.ed_headers.setPlaceholderText("Header: Value")
        self.ed_headers.setMaximumHeight(80)
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("用户名 (可选)", self.ed_user)
        self.form.addRow("密码 (可选)", self.ed_pass)
        self.form.addRow("HTTP 请求头", self.ed_headers)

    def _collect(self):
        if not self.ed_addr.text().strip():
            QMessageBox.warning(self, "提示", "地址不能为空")
            return None
        return {
            "protocol": "http",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "user": self.ed_user.text().strip(),
            "password": self.ed_pass.text().strip(),
            "headers": self.ed_headers.toPlainText().strip(),
        }


class TuicDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("TUIC", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_uuid = _line()
        self.ed_pass = _line()
        self.cmb_cc = _combo(["", "cubic", "bbr", "new_reno"])
        self.cmb_tls = _combo(["tls", ""], 0)
        self.ed_sni = _line()
        self.form.addRow("别名 (remarks)", self.ed_name)
        self.form.addRow("地址 (address)", self.ed_addr)
        self.form.addRow("端口 (port)", self.sp_port)
        self.form.addRow("用户 ID (id)", self.ed_uuid)
        self.form.addRow("密码 (password)", self.ed_pass)
        self.form.addRow("拥塞控制算法", self.cmb_cc)
        self.form.addRow("传输层安全 (TLS)", self.cmb_tls)
        self.form.addRow("SNI", self.ed_sni)

    def _collect(self):
        if not self.ed_addr.text().strip():
            QMessageBox.warning(self, "提示", "地址不能为空")
            return None
        return {
            "protocol": "tuic",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "uuid": self.ed_uuid.text().strip(),
            "password": self.ed_pass.text().strip(),
            "congestion": self.cmb_cc.currentText(),
            "tls": self.cmb_tls.currentText() or "tls",
            "sni": self.ed_sni.text().strip(),
        }


class WireGuardDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("WireGuard", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(51820)
        self.ed_priv = _line()
        self.ed_pub = _line()
        self.ed_psk = _line()
        self.ed_reserved = _line("0,0,0")
        self.ed_local = _line("ipv4, ipv6")
        self.ed_mtu = _line("1280")
        self.ed_dns = _line("1.1.1.1, 2606:4700:4700::1111")
        for label, w in [
            ("别名 (remarks)", self.ed_name), ("地址 (address)", self.ed_addr),
            ("端口 (port)", self.sp_port), ("PrivateKey", self.ed_priv),
            ("PublicKey", self.ed_pub), ("PreSharedKey", self.ed_psk),
            ("Reserved", self.ed_reserved), ("Address (IPv4,IPv6)", self.ed_local),
            ("MTU", self.ed_mtu), ("DNS", self.ed_dns),
        ]:
            self.form.addRow(label, w)

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_priv.text().strip():
            QMessageBox.warning(self, "提示", "地址与 PrivateKey 不能为空")
            return None
        return {
            "protocol": "wireguard",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "privateKey": self.ed_priv.text().strip(),
            "publicKey": self.ed_pub.text().strip(),
            "preSharedKey": self.ed_psk.text().strip(),
            "reserved": self.ed_reserved.text().strip(),
            "localAddress": self.ed_local.text().strip(),
            "mtu": self.ed_mtu.text().strip(),
            "dns": self.ed_dns.text().strip(),
        }


class MasqueDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("MASQUE", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_user = _line()
        self.ed_pass = _line()
        self.ed_path = _line()
        self.ed_headers = QTextEdit(); self.ed_headers.setPlaceholderText("Header: Value")
        self.ed_headers.setMaximumHeight(70)
        self.cmb_tls = _combo(["tls", ""], 0)
        for label, w in [
            ("别名 (remarks)", self.ed_name), ("地址 (address)", self.ed_addr),
            ("端口 (port)", self.sp_port), ("用户名", self.ed_user),
            ("密码 (password)", self.ed_pass), ("路径 (path)", self.ed_path),
            ("HTTP 请求头", self.ed_headers), ("传输层安全 (TLS)", self.cmb_tls),
        ]:
            self.form.addRow(label, w)

    def _collect(self):
        if not self.ed_addr.text().strip():
            QMessageBox.warning(self, "提示", "地址不能为空")
            return None
        return {
            "protocol": "masque",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "user": self.ed_user.text().strip(),
            "password": self.ed_pass.text().strip(),
            "path": self.ed_path.text().strip(),
            "headers": self.ed_headers.toPlainText().strip(),
            "tls": self.cmb_tls.currentText() or "tls",
        }


class AnytlsDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("Anytls", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_pass = _line()
        self.cmb_tls = _combo(["tls", ""], 0)
        self.ed_sni = _line()
        for label, w in [
            ("别名 (remarks)", self.ed_name), ("地址 (address)", self.ed_addr),
            ("端口 (port)", self.sp_port), ("密码 (password)", self.ed_pass),
            ("传输层安全 (TLS)", self.cmb_tls), ("SNI", self.ed_sni),
        ]:
            self.form.addRow(label, w)

    def _collect(self):
        if not self.ed_addr.text().strip() or not self.ed_pass.text().strip():
            QMessageBox.warning(self, "提示", "地址与密码不能为空")
            return None
        return {
            "protocol": "anytls",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "password": self.ed_pass.text().strip(),
            "tls": self.cmb_tls.currentText() or "tls",
            "sni": self.ed_sni.text().strip(),
        }


class NaiveDialog(BaseNodeDialog):
    def __init__(self, parent=None, node=None):
        super().__init__("Naive", parent, node)

    def _build_fields(self):
        self.ed_name = _line()
        self.ed_addr = _line()
        self.sp_port = QSpinBox(); self.sp_port.setRange(1, 65535); self.sp_port.setValue(443)
        self.ed_user = _line()
        self.ed_pass = _line()
        self.chk_quic = QCheckBox("QUIC")
        self.cmb_cc = _combo(["", "bbr", "cubic"])
        self.cmb_tls = _combo(["tls", ""], 0)
        for label, w in [
            ("别名 (remarks)", self.ed_name), ("地址 (address)", self.ed_addr),
            ("端口 (port)", self.sp_port), ("用户名", self.ed_user),
            ("密码 (password)", self.ed_pass), ("", self.chk_quic),
            ("拥塞控制", self.cmb_cc), ("传输层安全 (TLS)", self.cmb_tls),
        ]:
            self.form.addRow(label, w)

    def _collect(self):
        if not self.ed_addr.text().strip():
            QMessageBox.warning(self, "提示", "地址不能为空")
            return None
        return {
            "protocol": "naive",
            "name": self.ed_name.text().strip() or self.ed_addr.text().strip(),
            "address": self.ed_addr.text().strip(),
            "port": self.sp_port.value(),
            "user": self.ed_user.text().strip(),
            "password": self.ed_pass.text().strip(),
            "quic": self.chk_quic.isChecked(),
            "congestion": self.cmb_cc.currentText(),
            "tls": self.cmb_tls.currentText() or "tls",
        }


class CustomConfigDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("添加自定义配置")
        self.resize(520, 360)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_name = _line()
        self.ed_addr = _line()
        self.cmb_core = _combo(["Xray", "sing-box", "mihomo"])
        self.chk_log = QCheckBox("显示日志")
        self.chk_log.setChecked(True)
        self.chk_close = QCheckBox("当有异常断流时请关闭")
        self.ed_socks = _line()
        form.addRow("别名 (remarks)", self.ed_name)
        addr_row = QHBoxLayout()
        addr_row.addWidget(self.ed_addr, 1)
        b1 = QPushButton("浏览"); b2 = QPushButton("编辑")
        for b in (b1, b2):
            b.setStyleSheet("QPushButton{background:#3B82F6;color:white;padding:4px 12px;border-radius:4px;}")
        b1.clicked.connect(self._browse)
        addr_row.addWidget(b1); addr_row.addWidget(b2)
        w = QWidget(); w.setLayout(addr_row)
        form.addRow("地址 (address)", w)
        form.addRow("Core 类型", self.cmb_core)
        form.addRow("", self.chk_log)
        form.addRow("", self.chk_close)
        form.addRow("Socks 端口", self.ed_socks)
        tip = QLabel("*自定义配置的 Socks 端口值，可不设置；当设置此值后，将使用 Xray/sing-box (Tun) 额外启动一个前置 Socks 服务。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6B7280;font-size:11px;")
        lay.addLayout(form)
        lay.addWidget(tip)
        lay.addLayout(_btn_row(self._ok, self.reject))

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择配置文件", "", "JSON (*.json);;All (*.*)")
        if path:
            self.ed_addr.setText(path)

    def _ok(self):
        if not self.ed_name.text().strip() and not self.ed_addr.text().strip():
            QMessageBox.warning(self, "提示", "请填写别名或配置路径")
            return
        self.saved.emit({
            "protocol": "custom",
            "name": self.ed_name.text().strip() or "自定义配置",
            "address": self.ed_addr.text().strip(),
            "core": self.cmb_core.currentText(),
            "socksPort": self.ed_socks.text().strip(),
            "showLog": self.chk_log.isChecked(),
        })
        self.accept()


class PolicyGroupDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, parent=None, groups: Optional[List[str]] = None):
        super().__init__(parent)
        self.setWindowTitle("策略组")
        self.resize(640, 420)
        self.groups = groups or []
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_name = _line()
        self.cmb_core = _combo(["Xray", "sing-box", "mihomo"])
        self.cmb_type = _combo(["最低延迟", "随机", "故障转移", "负载均衡"])
        form.addRow("别名 (remarks)", self.ed_name)
        form.addRow("Core 类型", self.cmb_core)
        form.addRow("策略组类型", self.cmb_type)
        lay.addLayout(form)
        tabs = QTabWidget()
        w1 = QWidget(); f1 = QFormLayout(w1)
        self.cmb_sub = _combo(self.groups or ["(无订阅)"])
        self.ed_filter = _line()
        f1.addRow("订阅分组", self.cmb_sub)
        f1.addRow("别名正则过滤", self.ed_filter)
        tabs.addTab(w1, "子配置项一，从订阅分组中自动添加")
        tabs.addTab(QLabel("从自建中选择添加（后续完善）"), "子配置项二，从自建中选择添加")
        tabs.addTab(QLabel("预览（后续完善）"), "子配置项预览")
        lay.addWidget(tabs)
        lay.addLayout(_btn_row(self._ok, self.reject))

    def _ok(self):
        if not self.ed_name.text().strip():
            QMessageBox.warning(self, "提示", "请填写别名")
            return
        self.saved.emit({
            "protocol": "policy",
            "name": self.ed_name.text().strip(),
            "core": self.cmb_core.currentText(),
            "type": self.cmb_type.currentText(),
            "group": self.cmb_sub.currentText(),
            "filter": self.ed_filter.text().strip(),
        })
        self.accept()


class ChainProxyDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, parent=None, nodes: Optional[List[dict]] = None):
        super().__init__(parent)
        self.setWindowTitle("链式代理")
        self.resize(700, 440)
        self.nodes = nodes or []
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_name = _line()
        self.cmb_core = _combo(["Xray", "sing-box", "mihomo"])
        form.addRow("别名 (remarks)", self.ed_name)
        form.addRow("Core 类型", self.cmb_core)
        lay.addLayout(form)
        tabs = QTabWidget()
        w = QWidget(); vl = QVBoxLayout(w)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["类型", "别名", "地址", "端口", "传输协议", "TLS"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        vl.addWidget(self.table)
        row = QHBoxLayout()
        b_add = QPushButton("从节点列表添加")
        b_add.clicked.connect(self._add_from_nodes)
        b_del = QPushButton("移除选中")
        b_del.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        row.addWidget(b_add); row.addWidget(b_del); row.addStretch(1)
        vl.addLayout(row)
        tabs.addTab(w, "子配置项二，从自建中选择添加")
        tabs.addTab(QLabel("预览（后续完善）"), "子配置项预览")
        lay.addWidget(tabs)
        lay.addLayout(_btn_row(self._ok, self.reject))
        self._chain: List[dict] = []

    def _add_from_nodes(self):
        if not self.nodes:
            QMessageBox.information(self, "提示", "当前没有可用节点")
            return
        # 简单：弹出选择第一个未添加的
        from PySide6.QtWidgets import QInputDialog
        names = [f"{n.get('name') or n.get('address')} [{n.get('protocol')}]" for n in self.nodes]
        name, ok = QInputDialog.getItem(self, "选择节点", "节点", names, 0, False)
        if not ok:
            return
        idx = names.index(name)
        n = self.nodes[idx]
        self._chain.append(n)
        r = self.table.rowCount()
        self.table.insertRow(r)
        vals = [
            str(n.get("protocol") or ""),
            str(n.get("name") or ""),
            str(n.get("address") or ""),
            str(n.get("port") or ""),
            str(n.get("network") or n.get("net") or ""),
            str(n.get("tls") or ""),
        ]
        for c, v in enumerate(vals):
            self.table.setItem(r, c, QTableWidgetItem(v))

    def _ok(self):
        if not self.ed_name.text().strip():
            QMessageBox.warning(self, "提示", "请填写别名")
            return
        if len(self._chain) < 2:
            QMessageBox.warning(self, "提示", "链式代理至少需要 2 个节点")
            return
        self.saved.emit({
            "protocol": "chain",
            "name": self.ed_name.text().strip(),
            "core": self.cmb_core.currentText(),
            "chain": self._chain,
        })
        self.accept()


class CustomOutboundDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("添加自定义出站")
        self.resize(520, 300)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.ed_name = _line()
        self.ed_addr = _line()
        self.cmb_core = _combo(["Xray", "sing-box", "mihomo"])
        self.chk_ep = QCheckBox("Sing-Box Endpoint")
        tip = QLabel("仅支持 xray/sing-box 的单个 outbound/endpoint")
        tip.setStyleSheet("color:#6B7280;font-size:11px;")
        form.addRow("别名 (remarks)", self.ed_name)
        addr_row = QHBoxLayout()
        addr_row.addWidget(self.ed_addr, 1)
        b1 = QPushButton("浏览"); b2 = QPushButton("编辑")
        for b in (b1, b2):
            b.setStyleSheet("QPushButton{background:#3B82F6;color:white;padding:4px 12px;border-radius:4px;}")
        b1.clicked.connect(self._browse)
        addr_row.addWidget(b1); addr_row.addWidget(b2)
        w = QWidget(); w.setLayout(addr_row)
        form.addRow("地址 (address)", w)
        form.addRow("Core 类型", self.cmb_core)
        form.addRow("", self.chk_ep)
        lay.addLayout(form)
        lay.addWidget(tip)
        lay.addLayout(_btn_row(self._ok, self.reject))

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择出站配置", "", "JSON (*.json);;All (*.*)")
        if path:
            self.ed_addr.setText(path)

    def _ok(self):
        if not self.ed_name.text().strip():
            QMessageBox.warning(self, "提示", "请填写别名")
            return
        self.saved.emit({
            "protocol": "outbound",
            "name": self.ed_name.text().strip(),
            "address": self.ed_addr.text().strip(),
            "core": self.cmb_core.currentText(),
            "endpoint": self.chk_ep.isChecked(),
        })
        self.accept()


PROTO_DIALOGS = {
    "VMess": VMessDialog,
    "VLESS": VLESSDialog,
    "Shadowsocks": ShadowsocksDialog,
    "Trojan": TrojanDialog,
    "Hysteria2": Hysteria2Dialog,
    "WireGuard": WireGuardDialog,
    "MASQUE": MasqueDialog,
    "SOCKS": SocksDialog,
    "HTTP": HttpDialog,
    "TUIC": TuicDialog,
    "Anytls": AnytlsDialog,
    "Naive": NaiveDialog,
}
