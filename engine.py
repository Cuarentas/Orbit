# -*- coding: utf-8 -*-
"""Orbit 核心逻辑（与 UI 解耦，供 PySide6 界面调用）"""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

APP_VERSION = "0.1.15"
APP_NAME = "Orbit"

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def get_core_dir() -> Path:
    d = get_base_dir() / "core"
    d.mkdir(parents=True, exist_ok=True)
    return d

def get_log_dir() -> Path:
    """独立日志目录：程序目录/logs/"""
    d = get_base_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d

def write_log(msg: str, level: str = "INFO") -> Path:
    """追加写入 logs/orbit-YYYYMMDD.log，返回日志文件路径"""
    from datetime import datetime
    log_dir = get_log_dir()
    fp = log_dir / f"orbit-{datetime.now().strftime('%Y%m%d')}.log"
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{level}] {msg}\n"
    try:
        with open(fp, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass
    return fp

def write_core_log(name: str, text: str) -> Path:
    """内核完整输出单独存 logs/core-*.log"""
    from datetime import datetime
    log_dir = get_log_dir()
    fp = log_dir / f"core-{name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
    try:
        fp.write_text(text or "", encoding="utf-8", errors="replace")
        write_log(f"核心输出已写入 {fp.name}", "ERROR" if text else "INFO")
    except Exception as e:
        write_log(f"写核心日志失败: {e}", "ERROR")
    return fp


def settings_path() -> Path:
    return get_base_dir() / "orbit_orbit_settings.json"

def load_settings() -> dict:
    p = settings_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}

def save_settings(data: dict) -> None:
    try:
        settings_path().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

def node_key(n: dict) -> str:
    if not isinstance(n, dict):
        return ""
    return "|".join([
        str(n.get("protocol") or ""),
        str(n.get("address") or ""),
        str(n.get("port") or ""),
        str(n.get("uuid") or n.get("password") or n.get("id") or ""),
        str(n.get("name") or ""),
    ])

def normalize_group_name(name: str, local: bool = False) -> str:
    name = (name or "默认").strip() or "默认"
    if local and not name.startswith("本地:"):
        return "本地:" + name[:40]
    return name[:48]

def _b64decode(s: str) -> str:
    s = (s or "").strip()
    pad = (-len(s)) % 4
    if pad:
        s += "=" * pad
    for decoder in (base64.urlsafe_b64decode, base64.b64decode):
        try:
            return decoder(s.encode("utf-8", errors="ignore")).decode("utf-8", errors="ignore")
        except Exception:
            continue
    return ""

def parse_uri_line(line: str) -> Optional[dict]:
    line = (line or "").strip()
    if not line or line.startswith("#"):
        return None
    low = line.lower()
    try:
        if low.startswith("vmess://"):
            raw = _b64decode(line[8:])
            data = json.loads(raw) if raw.startswith("{") else {}
            if not data:
                return None
            return {
                "protocol": "vmess",
                "name": data.get("ps") or data.get("remark") or "vmess",
                "address": data.get("add") or data.get("address") or "",
                "port": int(data.get("port") or 443),
                "uuid": data.get("id") or "",
                "alterId": int(data.get("aid") or 0),
                "security": data.get("scy") or "auto",
                "network": data.get("net") or "tcp",
                "path": data.get("path") or "",
                "host": data.get("host") or "",
                "tls": data.get("tls") or "",
                "sni": data.get("sni") or data.get("host") or "",
            }
        if low.startswith("vless://"):
            u = urlparse(line)
            qs = parse_qs(u.query)
            def q(k, default=""):
                v = qs.get(k, [default])
                return unquote(v[0]) if v else default
            name = unquote(u.fragment) if u.fragment else (u.hostname or "vless")
            return {
                "protocol": "vless",
                "name": name,
                "address": u.hostname or "",
                "port": int(u.port or 443),
                "uuid": unquote(u.username or ""),
                "network": q("type", "tcp"),
                "path": q("path", ""),
                "host": q("host", ""),
                "tls": q("security", ""),
                "sni": q("sni", "") or q("host", ""),
                "flow": q("flow", ""),
                "fp": q("fp", ""),
                "pbk": q("pbk", ""),
                "sid": q("sid", ""),
            }
        if low.startswith("trojan://"):
            u = urlparse(line)
            qs = parse_qs(u.query)
            def q(k, default=""):
                v = qs.get(k, [default])
                return unquote(v[0]) if v else default
            name = unquote(u.fragment) if u.fragment else (u.hostname or "trojan")
            return {
                "protocol": "trojan",
                "name": name,
                "address": u.hostname or "",
                "port": int(u.port or 443),
                "password": unquote(u.username or ""),
                "network": q("type", "tcp"),
                "path": q("path", ""),
                "host": q("host", ""),
                "sni": q("sni", "") or q("host", "") or (u.hostname or ""),
                "tls": "tls",
            }
        if low.startswith("ss://"):
            rest = line[5:]
            name = ""
            if "#" in rest:
                rest, frag = rest.split("#", 1)
                name = unquote(frag)
            # ss://base64 or ss://method:pass@host:port
            if "@" not in rest:
                rest = _b64decode(rest)
            if "@" in rest:
                userinfo, hostpart = rest.rsplit("@", 1)
                if ":" in hostpart:
                    host, port_s = hostpart.rsplit(":", 1)
                else:
                    host, port_s = hostpart, "443"
                userinfo_d = userinfo
                if ":" not in userinfo:
                    userinfo_d = _b64decode(userinfo) or userinfo
                method, password = (userinfo_d.split(":", 1) + [""])[:2]
                return {
                    "protocol": "shadowsocks",
                    "name": name or host,
                    "address": host,
                    "port": int(re.sub(r"[^\d]", "", port_s) or 443),
                    "method": method,
                    "password": password,
                    "network": "tcp",
                }
        if low.startswith("socks://") or low.startswith("socks5://"):
            u = urlparse(line.replace("socks5://", "socks://", 1))
            name = unquote(u.fragment) if u.fragment else (u.hostname or "socks")
            return {
                "protocol": "socks",
                "name": name,
                "address": u.hostname or "",
                "port": int(u.port or 1080),
                "user": unquote(u.username or ""),
                "password": unquote(u.password or ""),
                "network": "tcp",
            }
    except Exception:
        return None
    return None

def parse_subscription_content(text: str) -> List[dict]:
    text = (text or "").strip()
    if not text:
        return []
    # maybe whole body is base64
    if "://" not in text[:200] and re.match(r"^[A-Za-z0-9+/=\s]+$", text[:80] or ""):
        dec = _b64decode(re.sub(r"\s+", "", text))
        if "://" in dec:
            text = dec
    nodes = []
    for line in text.splitlines():
        n = parse_uri_line(line.strip())
        if n:
            nodes.append(n)
    return nodes

def parse_nodes_any(text: str) -> List[dict]:
    text = (text or "").strip()
    if not text:
        return []
    nodes = parse_subscription_content(text)
    if nodes:
        return nodes
    # minimal clash: type: + server:
    if "proxies:" in text and "type:" in text:
        # very light yaml-ish line scrape
        blocks = re.split(r"\n\s*-\s+", text)
        for b in blocks:
            m_type = re.search(r"type:\s*(\w+)", b)
            m_server = re.search(r"server:\s*([^\s#]+)", b)
            m_port = re.search(r"port:\s*(\d+)", b)
            m_name = re.search(r"name:\s*['\"]?([^'\"\n]+)", b)
            if not (m_type and m_server and m_port):
                continue
            typ = m_type.group(1).lower()
            n = {
                "protocol": "shadowsocks" if typ in ("ss", "shadowsocks") else typ,
                "name": (m_name.group(1).strip() if m_name else m_server.group(1)),
                "address": m_server.group(1).strip(),
                "port": int(m_port.group(1)),
                "network": "tcp",
            }
            m_uuid = re.search(r"uuid:\s*([^\s#]+)", b)
            m_pw = re.search(r"password:\s*['\"]?([^'\"\n]+)", b)
            m_cipher = re.search(r"cipher:\s*([^\s#]+)", b)
            if m_uuid:
                n["uuid"] = m_uuid.group(1).strip()
            if m_pw:
                n["password"] = m_pw.group(1).strip()
            if m_cipher:
                n["method"] = m_cipher.group(1).strip()
            nodes.append(n)
    return nodes

def find_core_exe(name: str) -> Optional[Path]:
    core = get_core_dir()
    for cand in (core / f"{name}.exe", core / name, get_base_dir() / f"{name}.exe"):
        if cand.exists():
            return cand
    return None


def build_xray_config(node: dict, socks_port: int = 10808, http_port: int = 10809, allow_lan: bool = False) -> dict:
    """生成 Xray 配置：经典 vnext/servers 结构（兼容 Xray 1.8~26.x），支持 xhttp/ws/grpc/tcp + reality/tls。"""
    listen = "0.0.0.0" if allow_lan else "127.0.0.1"
    proto = (node.get("protocol") or "").lower()
    if proto in ("ss", "shadowsocks"):
        proto = "shadowsocks"

    address = str(node.get("address") or "").strip()
    try:
        port = int(node.get("port") or 443)
    except Exception:
        port = 443

    # ---- streamSettings ----
    net = str(node.get("network") or node.get("net") or node.get("transport") or "tcp").lower()
    if net in ("http", "h2"):
        net = "h2"
    stream: Dict[str, Any] = {"network": net}

    tls_raw = str(node.get("tls") or node.get("security") or "").lower()
    sni = str(node.get("sni") or node.get("host") or address or "")
    fp = str(node.get("fp") or node.get("fingerprint") or "chrome")

    if tls_raw == "reality" or (node.get("pbk") and tls_raw != "none"):
        stream["security"] = "reality"
        stream["realitySettings"] = {
            "serverName": sni,
            "fingerprint": fp,
            "publicKey": str(node.get("pbk") or ""),
            "shortId": str(node.get("sid") or ""),
            "spiderX": str(node.get("spx") or ""),
        }
    elif tls_raw in ("tls", "xtls") or (proto == "trojan" and tls_raw != "none"):
        stream["security"] = "tls"
        stream["tlsSettings"] = {
            "serverName": sni,
            "allowInsecure": bool(node.get("allowInsecure") or node.get("insecure") or False),
            "fingerprint": fp,
        }
    else:
        stream["security"] = "none"

    path = str(node.get("path") or node.get("serviceName") or "/")
    host = str(node.get("host") or node.get("sni") or "")

    if net == "ws":
        ws: Dict[str, Any] = {"path": path or "/"}
        if host:
            ws["host"] = host
            ws["headers"] = {"Host": host}
        stream["wsSettings"] = ws
    elif net in ("xhttp", "splithttp"):
        stream["network"] = "xhttp"
        xh: Dict[str, Any] = {"path": path or "/", "mode": str(node.get("mode") or "auto")}
        if host:
            xh["host"] = host
        stream["xhttpSettings"] = xh
    elif net == "grpc":
        stream["grpcSettings"] = {
            "serviceName": path if path != "/" else str(node.get("serviceName") or ""),
            "multiMode": bool(node.get("multiMode") or False),
        }
    elif net == "h2":
        stream["httpSettings"] = {
            "path": path or "/",
            "host": [host] if host else [],
        }
    elif net == "tcp":
        if node.get("headerType") == "http" or node.get("type") == "http":
            stream["tcpSettings"] = {
                "header": {
                    "type": "http",
                    "request": {
                        "path": [path] if path else ["/"],
                        "headers": {"Host": [host] if host else [address]},
                    },
                }
            }

    # ---- outbound (经典结构) ----
    outbound: Dict[str, Any] = {"tag": "proxy", "protocol": proto, "streamSettings": stream}

    if proto == "vmess":
        outbound["settings"] = {
            "vnext": [{
                "address": address,
                "port": port,
                "users": [{
                    "id": str(node.get("uuid") or node.get("id") or ""),
                    "alterId": int(node.get("alterId") or node.get("aid") or 0),
                    "security": str(node.get("security") or node.get("scy") or "auto"),
                }],
            }]
        }
    elif proto == "vless":
        user: Dict[str, Any] = {
            "id": str(node.get("uuid") or node.get("id") or ""),
            "encryption": "none",
        }
        flow = node.get("flow")
        if flow:
            user["flow"] = flow
        outbound["settings"] = {
            "vnext": [{
                "address": address,
                "port": port,
                "users": [user],
            }]
        }
    elif proto == "trojan":
        outbound["settings"] = {
            "servers": [{
                "address": address,
                "port": port,
                "password": str(node.get("password") or node.get("uuid") or ""),
            }]
        }
    elif proto == "shadowsocks":
        outbound["settings"] = {
            "servers": [{
                "address": address,
                "port": port,
                "method": str(node.get("method") or "aes-128-gcm"),
                "password": str(node.get("password") or ""),
            }]
        }
        outbound["streamSettings"] = {"network": "tcp"}
    elif proto == "socks":
        srv: Dict[str, Any] = {"address": address, "port": int(node.get("port") or 1080)}
        if node.get("user") or node.get("password"):
            srv["users"] = [{
                "user": str(node.get("user") or ""),
                "pass": str(node.get("password") or ""),
            }]
        outbound["settings"] = {"servers": [srv]}
        outbound["streamSettings"] = {"network": "tcp"}
    elif proto == "http":
        srv = {"address": address, "port": int(node.get("port") or 80)}
        if node.get("user") or node.get("password"):
            srv["users"] = [{
                "user": str(node.get("user") or ""),
                "pass": str(node.get("password") or ""),
            }]
        outbound["settings"] = {"servers": [srv]}
        outbound["streamSettings"] = {"network": "tcp"}
    else:
        outbound = {"tag": "proxy", "protocol": "freedom", "settings": {}}

    routing = {
        "domainStrategy": "AsIs",
        "rules": [
            {"type": "field", "outboundTag": "direct", "ip": ["geoip:private"]},
            {"type": "field", "outboundTag": "direct", "domain": ["geosite:private"]},
        ],
    }
    # 绕过大陆时追加（由调用方可再改；默认直连国内可减少国内卡顿）
    if node.get("_route") == "whitelist" or True:
        routing["rules"].append({
            "type": "field",
            "outboundTag": "direct",
            "domain": ["geosite:cn"],
        })
        routing["rules"].append({
            "type": "field",
            "outboundTag": "direct",
            "ip": ["geoip:cn"],
        })

    return {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {
                "tag": "socks",
                "port": socks_port,
                "listen": listen,
                "protocol": "socks",
                "settings": {"udp": True, "auth": "noauth"},
                "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
            },
            {
                "tag": "http",
                "port": http_port,
                "listen": listen,
                "protocol": "http",
                "settings": {},
                "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
            },
        ],
        "outbounds": [
            outbound,
            {"tag": "direct", "protocol": "freedom", "settings": {}},
            {"tag": "block", "protocol": "blackhole", "settings": {}},
        ],
        "routing": routing,
    }



def set_windows_proxy(enable: bool, socks_port: int = 10808, http_port: int = 10809) -> str:
    if sys.platform != "win32":
        return "非 Windows"
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            0, winreg.KEY_SET_VALUE,
        )
        if enable:
            server = f"127.0.0.1:{http_port}"
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, server)
            winreg.SetValueEx(
                key, "ProxyOverride", 0, winreg.REG_SZ,
                "localhost;127.*;10.*;172.16.*;192.168.*;<local>",
            )
        else:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            try:
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, "")
            except Exception:
                pass
        winreg.CloseKey(key)
        # 通知系统立即生效（否则浏览器仍用旧代理）
        try:
            import ctypes
            InternetSetOptionW = ctypes.windll.wininet.InternetSetOptionW
            InternetSetOptionW(0, 39, 0, 0)  # SETTINGS_CHANGED
            InternetSetOptionW(0, 37, 0, 0)  # REFRESH
        except Exception:
            pass
        return "ok"
    except Exception as e:
        return str(e)


def port_in_use(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False

def pick_ports(preferred=(10808, 10809)) -> Tuple[int, int]:
    sp, hp = preferred
    if not port_in_use(sp) and not port_in_use(hp):
        return sp, hp
    return 20808, 20809

def tcp_ping(host: str, port: int, timeout: float = 2.5) -> int:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return int((time.perf_counter() - t0) * 1000)
    except Exception:
        return -1


def parse_local_file(path: str):
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="ignore")
    name = p.stem
    nodes = parse_nodes_any(text)
    for n in nodes:
        n.setdefault("_group", f"本地:{name}")
    # try yaml clash
    if not nodes and p.suffix.lower() in (".yaml", ".yml"):
        try:
            nodes = parse_clash_yaml(text, group=f"本地:{name}")
        except Exception:
            pass
    return nodes or []


def fetch_subscription(url: str, group_name: str = None):
    """拉取订阅；每条 URL 独立分组，避免互相覆盖。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Orbit/0.1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
    text = raw.decode("utf-8", errors="ignore")
    try:
        import base64
        dec = base64.b64decode(text.strip() + "===")
        if b"://" in dec or b"vmess" in dec:
            text = dec.decode("utf-8", errors="ignore")
    except Exception:
        pass
    # 分组名：优先调用方指定，否则 在线:host
    if not group_name:
        try:
            from urllib.parse import urlparse
            host = urlparse(url).hostname or "sub"
            group_name = f"在线:{host}"
        except Exception:
            group_name = "在线订阅"
    nodes = parse_nodes_any(text)
    for n in nodes:
        n["_group"] = group_name
        n["group"] = group_name
    if not nodes and ("proxies:" in text or "proxy-groups:" in text):
        nodes = parse_clash_yaml(text, group=group_name)
        for n in nodes:
            n["_group"] = group_name
            n["group"] = group_name
    return nodes or []


def parse_share_links(text: str):
    """兼容入口：统一走 parse_nodes_any（URI + base64 订阅 + 简易 Clash）"""
    return parse_nodes_any(text or "")


def ping_node(node: dict, timeout: float = 3.0) -> int:
    """TCP connect latency ms; -1 on fail"""
    host = str(node.get("address") or "")
    try:
        port = int(node.get("port") or 0)
    except Exception:
        return -1
    if not host or not port:
        return -1
    t0 = time.time()
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.close()
        return int((time.time() - t0) * 1000)
    except Exception:
        return -1


def parse_clash_yaml(text: str, group: str = "Clash"):
    # minimal: extract name/type/server/port lines-ish — fallback empty if no yaml lib
    nodes = []
    try:
        import yaml
        data = yaml.safe_load(text)
        for p in (data or {}).get("proxies") or []:
            if not isinstance(p, dict):
                continue
            n = {
                "name": p.get("name") or "",
                "protocol": str(p.get("type") or "").lower(),
                "address": p.get("server") or "",
                "port": p.get("port") or 0,
                "uuid": p.get("uuid") or p.get("password") or "",
                "password": p.get("password") or "",
                "network": p.get("network") or "tcp",
                "_group": group,
            }
            if n["address"] and n["port"]:
                nodes.append(n)
    except Exception:
        pass
    return nodes

