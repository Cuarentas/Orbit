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

APP_VERSION = "0.1.50"


def list_available_cores():
    """扫描 core/ 下可执行文件，对标 v2rayN 常见核心名。"""
    from pathlib import Path
    names = [
        ("xray", ["xray.exe", "xray-core.exe", "Xray.exe"]),
        ("v2fly", ["v2ray.exe", "v2fly.exe"]),
        ("v2fly_v5", ["v2ray-v5.exe", "v2fly_v5.exe"]),
        ("sing-box", ["sing-box.exe", "singbox.exe"]),
        ("mihomo", ["mihomo.exe", "clash-meta.exe", "Clash.Meta.exe", "clash.exe"]),
        ("hysteria", ["hysteria.exe"]),
        ("hysteria2", ["hysteria2.exe", "hy2.exe"]),
        ("tuic", ["tuic-client.exe", "tuic.exe"]),
        ("naiveproxy", ["naive.exe", "naiveproxy.exe"]),
        ("juicity", ["juicity-client.exe", "juicity.exe"]),
        ("brook", ["brook.exe"]),
        ("overtls", ["overtls.exe"]),
        ("mieru", ["mieru.exe"]),
        ("shadowquic", ["shadowquic.exe"]),
    ]
    base = Path(__file__).resolve().parent
    candidates = [base / "core", base, Path.cwd() / "core", Path.cwd()]
    found, seen = [], set()
    for key, files in names:
        for d in candidates:
            hit = None
            for f in files:
                p = d / f
                if p.is_file():
                    hit = str(p); break
            if hit and key not in seen:
                found.append((key, hit)); seen.add(key); break
    return found


def detect_core_file(name: str):
    alias = {
        "xray": "xray", "v2fly": "v2fly", "v2fly_v5": "v2fly_v5",
        "sing_box": "sing-box", "sing-box": "sing-box",
        "mihomo": "mihomo", "hysteria": "hysteria", "hysteria2": "hysteria2",
        "tuic": "tuic", "naiveproxy": "naiveproxy", "juicity": "juicity",
        "brook": "brook", "overtls": "overtls", "mieru": "mieru", "shadowquic": "shadowquic",
    }
    key = alias.get((name or "").lower().replace("-", "_"), (name or "").lower())
    for k, p in list_available_cores():
        if k == key or k.replace("-", "_") == key.replace("-", "_"):
            return k, p
    return key, None


def is_full_clash_config(text: str) -> bool:
    t = (text or "").lower()
    # 有 proxies 即视为可整份运行的 Clash/mihomo 配置（对标 v2rayN 自定义配置）
    if "proxies:" in t or "proxy-providers:" in t:
        return True
    if "rules:" in t and ("proxy-groups:" in t or "proxy-group:" in t):
        return True
    return False


def import_yaml_file(path: str, mode: str = "auto") -> dict:
    """完整 Clash/mihomo YAML -> custom 配置项（整份跑核心分流）；否则拆节点。"""
    from pathlib import Path
    p = Path(path)
    raw = p.read_text(encoding="utf-8", errors="ignore")
    full = is_full_clash_config(raw)
    nodes = []
    try:
        if "parse_clash_yaml" in globals():
            nodes = parse_clash_yaml(raw)
        elif "parse_nodes_from_text" in globals():
            nodes = parse_nodes_from_text(raw)
    except Exception:
        nodes = []
    gname = f"本地:{p.stem}"
    for n in nodes:
        n.setdefault("_group", gname)
        n.setdefault("group", gname)
    if mode == "profile" or (mode == "auto" and full):
        profile = {
            "protocol": "custom",
            "name": p.stem,
            "remarks": p.stem,
            "address": str(p.resolve()),
            "port": 0,
            "core": "mihomo",
            "config_path": str(p.resolve()),
            "config_type": "clash",
            "_group": gname,
            "group": gname,
            "is_profile": True,
        }
        return {"kind": "profile", "profile": profile, "nodes": nodes, "group": gname}
    return {"kind": "nodes", "profile": None, "nodes": nodes, "group": gname}


def start_custom_profile(profile: dict, socks_port: int = 10808, http_port: int = 10809):
    """整份 Clash/mihomo YAML：保留 rules/dns/proxy-groups，仅统一本地端口。"""
    import subprocess, sys, re as _re
    from pathlib import Path
    cfg = profile.get("config_path") or profile.get("address") or ""
    if not cfg or not Path(cfg).is_file():
        raise FileNotFoundError(f"配置文件不存在: {cfg}")
    core_name = profile.get("core") or "mihomo"
    key, exe = detect_core_file(core_name)
    if not exe:
        for fb in ("mihomo", "sing-box", "xray"):
            key, exe = detect_core_file(fb)
            if exe:
                break
    if not exe:
        raise FileNotFoundError("未找到 mihomo/sing-box/xray")

    raw = Path(cfg).read_text(encoding="utf-8", errors="ignore")
    listen = int(socks_port)

    def _force_port(text, k, port):
        if _re.search(rf"(?m)^\s*{_re.escape(k)}\s*:", text):
            return _re.sub(rf"(?m)^(\s*{_re.escape(k)}\s*:\s*)\d+", rf"\g<1>{port}", text)
        return text

    raw2 = raw
    for k in ("mixed-port", "port", "socks-port"):
        raw2 = _force_port(raw2, k, listen)
    if not _re.search(r"(?m)^\s*mixed-port\s*:", raw2):
        raw2 = f"mixed-port: {listen}\n" + raw2
    if not _re.search(r"(?m)^\s*allow-lan\s*:", raw2):
        raw2 = "allow-lan: true\n" + raw2
    else:
        raw2 = _re.sub(r"(?m)^(\s*allow-lan\s*:\s*)\S+", r"\g<1>true", raw2)
    if _re.search(r"(?m)^\s*tun\s*:", raw2):
        raw2 = _re.sub(r"(?m)^(\s*tun\s*:\s*\n(?:\s{2,}[^\n]*\n)*)", "tun:\n  enable: false\n", raw2, count=1)
    if _re.search(r"(?m)^\s*external-controller\s*:", raw2):
        raw2 = _re.sub(r"(?m)^(\s*external-controller\s*:\s*).*$", r"\g<1>127.0.0.1:9090", raw2)
    else:
        raw2 = "external-controller: 127.0.0.1:9090\n" + raw2

    tmp_cfg = Path(exe).resolve().parent / "orbit-custom-run.yaml"
    tmp_cfg.write_text(raw2, encoding="utf-8")

    if key == "mihomo":
        cmd = [exe, "-f", str(tmp_cfg), "-d", str(Path(exe).resolve().parent)]
    elif key == "sing-box":
        cmd = [exe, "run", "-c", str(tmp_cfg)]
    else:
        cmd = [exe, "run", "-config", str(tmp_cfg)]
    creation = 0x08000000 if sys.platform == "win32" else 0
    proc = subprocess.Popen(
        cmd, cwd=str(Path(exe).parent),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=creation, text=True, encoding="utf-8", errors="replace",
    )
    return proc, key, exe, listen



def pick_core_for_node(node):
    proto = (node.get("protocol") or "").lower()
    cores = {k: p for k, p in list_available_cores()}
    tls = str(node.get("tls") or node.get("security") or "").lower()
    addr = str(node.get("address") or "")
    is_public = bool(addr) and not (
        addr.startswith("10.") or addr.startswith("192.168.")
        or addr.startswith("127.") or addr.endswith(".local")
    )
    if proto in ("hysteria", "hysteria2", "hy2", "hy"):
        prefer = ["hysteria2", "hysteria", "sing-box", "mihomo", "xray"]
    elif proto in ("tuic", "anytls", "wireguard", "wg"):
        prefer = ["sing-box", "mihomo", "xray"]
    elif proto in ("ss", "shadowsocks"):
        prefer = ["xray", "sing-box", "mihomo"]
    elif proto in ("vless", "vmess") and (not tls or tls in ("none", "-", "null")) and is_public:
        # Xray 26 禁止公网无 TLS 的 VLESS；VMess 仍可先试 xray 再 sing-box
        if proto == "vmess":
            prefer = ["xray", "sing-box", "mihomo"]
        else:
            prefer = ["sing-box", "mihomo", "xray"]
    else:
        prefer = ["xray", "sing-box", "mihomo"]
    for k in prefer:
        if k in cores:
            return k, cores[k]
    if cores:
        k = next(iter(cores))
        return k, cores[k]
    return "xray", None



def is_admin() -> bool:
    import sys
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def ensure_admin(extra_args=None):
    """非管理员时重新以管理员启动。成功启动后当前进程退出。
    extra_args: 传给新进程的附加参数列表，如 ['--resume-tun']
    """
    import sys, os
    if sys.platform != "win32" or is_admin():
        return False
    try:
        import ctypes
        args = list(extra_args or [])
        if getattr(sys, "frozen", False):
            exe = sys.executable
            # 保留原 argv 中非 elevation 参数
            base = [a for a in sys.argv[1:] if a not in ("--resume-tun",)]
            all_args = base + args
            params = " ".join(f'"{a}"' for a in all_args) if all_args else ""
        else:
            exe = sys.executable
            script = os.path.abspath(sys.argv[0])
            base = [a for a in sys.argv[1:] if a not in ("--resume-tun",)]
            all_args = [script] + base + args
            params = " ".join(f'"{a}"' for a in all_args)
        # 标记：若 UI 已写入节点 key 则保留，勿覆盖
        try:
            flag = Path(DATA_DIR) / "pending_tun.flag"
            flag.parent.mkdir(parents=True, exist_ok=True)
            if not flag.exists():
                flag.write_text("1", encoding="utf-8")
        except Exception:
            pass
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params or None, None, 1)
        if int(ret) > 32:
            # 立即退出，避免任务栏双图标
            try:
                os._exit(0)
            except Exception:
                try:
                    sys.exit(0)
                except Exception:
                    pass
        return False
    except Exception:
        return False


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


_log_session_id = 0

def begin_log_session():
    """启动代理：清空本周期日志，避免无限堆积。"""
    global _log_session_id
    try:
        from datetime import datetime
        d = get_core_dir().parent / "logs"
        d.mkdir(parents=True, exist_ok=True)
        _log_session_id += 1
        head = f"==== session {_log_session_id} {datetime.now().isoformat(timespec='seconds')} start ====\n"
        for name in ("orbit.log", "core.log", "app.log"):
            try:
                (d / name).write_text(head, encoding="utf-8")
            except Exception:
                pass
        err = d / "orbit-error.log"
        try:
            if err.exists() and err.stat().st_size > 512_000:
                err.write_text("", encoding="utf-8")
            with open(err, "a", encoding="utf-8") as f:
                f.write("\n" + head)
        except Exception:
            pass
    except Exception:
        pass


def end_log_session():
    try:
        from datetime import datetime
        d = get_core_dir().parent / "logs"
        line = f"==== session end {datetime.now().isoformat(timespec='seconds')} ====\n"
        for name in ("orbit.log", "core.log"):
            try:
                with open(d / name, "a", encoding="utf-8") as f:
                    f.write(line)
            except Exception:
                pass
    except Exception:
        pass


def write_log(msg: str, level: str = "INFO"):
    """当前周期 orbit.log；ERROR/WARN 进 orbit-error.log（限制体积）。"""
    try:
        from datetime import datetime
        d = get_core_dir().parent / "logs"
        d.mkdir(parents=True, exist_ok=True)
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{level}] {msg}\n"
        with open(d / "orbit.log", "a", encoding="utf-8") as f:
            f.write(line)
        if level in ("ERROR", "WARN", "WARNING", "FATAL"):
            err = d / "orbit-error.log"
            with open(err, "a", encoding="utf-8") as f:
                f.write(line)
            try:
                if err.stat().st_size > 512_000:
                    data = err.read_text(encoding="utf-8", errors="ignore")[-300000:]
                    err.write_text(data, encoding="utf-8")
            except Exception:
                pass
    except Exception:
        pass



def write_core_log(text: str, core_key: str = "xray"):
    """核心输出只写一份 logs/core.log（覆盖式追加当天，不按时间戳拆文件）。"""
    try:
        from datetime import datetime
        d = get_core_dir().parent / "logs"
        d.mkdir(parents=True, exist_ok=True)
        path = d / "core.log"
        # 超过 2MB 则截断重写，避免无限膨胀
        if path.is_file() and path.stat().st_size > 2 * 1024 * 1024:
            path.write_text("", encoding="utf-8")
        with open(path, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"\n----- {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{core_key}] -----\n")
            f.write(text if text.endswith("\n") else text + "\n")
    except Exception:
        pass



def settings_path() -> Path:
    d = get_base_dir() / "data"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d / "orbit_settings.json"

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
    base = get_base_dir()
    names = {
        "mihomo": ["mihomo.exe", "mihomo", "clash-meta.exe", "ClashMeta.exe", "clash.exe"],
        "sing-box": ["sing-box.exe", "sing-box", "singbox.exe"],
        "xray": ["xray.exe", "xray", "xray-core.exe"],
        "hysteria": ["hysteria.exe", "hysteria", "hysteria2.exe"],
    }
    cands = []
    for n in names.get(name, [f"{name}.exe", name]):
        cands.extend([core / n, base / n, core / "bin" / n])
    for cand in cands:
        if cand.exists() and cand.is_file():
            return cand
    # 模糊匹配
    try:
        key = name.lower().replace("-", "")
        for folder in (core, base, core / "bin"):
            if not folder.is_dir():
                continue
            for p in folder.iterdir():
                if p.is_file() and key in p.name.lower().replace("-", ""):
                    if p.suffix.lower() in (".exe", "") or not p.suffix:
                        return p
    except Exception:
        pass
    return None



def build_xray_config(node: dict, socks_port: int = 10808, http_port: int = 10809, allow_lan: bool = False, tun: bool = False) -> dict:
    """Xray 26.12+：出站必须用扁平 settings（address/port/…），禁止 vnext / servers。"""
    listen = "0.0.0.0" if allow_lan else "127.0.0.1"
    proto = (node.get("protocol") or "").lower()
    if proto in ("ss", "shadowsocks"):
        proto = "shadowsocks"

    address = str(node.get("address") or "").strip()
    try:
        port = int(node.get("port") or 443)
    except Exception:
        port = 443

    net = str(node.get("network") or node.get("net") or node.get("transport") or "tcp").lower()
    if net in ("http", "h2"):
        net = "h2"
    if net == "splithttp":
        net = "xhttp"
    stream: Dict[str, Any] = {"network": net}

    tls_raw = str(node.get("tls") or node.get("security") or "").lower()
    sni = str(node.get("sni") or node.get("host") or address or "")
    fp = str(node.get("fp") or node.get("fingerprint") or "chrome")
    path = str(node.get("path") or node.get("serviceName") or "/")
    host = str(node.get("host") or node.get("sni") or "")

    if tls_raw == "reality" or (node.get("pbk") and tls_raw not in ("none", "tls", "")):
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
            "fingerprint": fp,
        }
    else:
        stream["security"] = "none"

    if net == "ws":
        ws: Dict[str, Any] = {"path": path or "/"}
        if host:
            # Xray 26+：独立 host 字段，不要再写 headers.Host
            ws["host"] = host
        stream["wsSettings"] = ws
    elif net == "xhttp":
        xh: Dict[str, Any] = {"path": path or "/", "mode": str(node.get("mode") or "auto")}
        if host:
            xh["host"] = host
        stream["xhttpSettings"] = xh
    elif net == "grpc":
        stream["grpcSettings"] = {
            "serviceName": path if path != "/" else str(node.get("serviceName") or ""),
        }
    elif net == "h2":
        stream["httpSettings"] = {
            "path": path or "/",
            "host": [host] if host else [],
        }
    elif net == "tcp":
        if str(node.get("headerType") or node.get("type") or "") == "http":
            stream["tcpSettings"] = {
                "header": {
                    "type": "http",
                    "request": {
                        "path": [path] if path else ["/"],
                        "headers": {"Host": [host] if host else [address]},
                    },
                }
            }

    # ---- 扁平 outbound settings（Xray 26 强制）----
    outbound: Dict[str, Any] = {"tag": "proxy", "protocol": proto}

    # Xray 26.12+：VLESS/VMess 出站已取消 vnext，改为 settings 扁平字段
    # 参考报错: settings.vnext has been removed and migrated to flat settings
    if proto == "vmess":
        outbound["settings"] = {
            "address": address,
            "port": port,
            "id": str(node.get("uuid") or node.get("id") or ""),
            "alterId": int(node.get("alterId") or node.get("aid") or 0),
            "security": str(node.get("scy") or node.get("cipher") or "auto"),
        }
        outbound["streamSettings"] = stream
    elif proto == "vless":
        settings: Dict[str, Any] = {
            "address": address,
            "port": port,
            "id": str(node.get("uuid") or node.get("id") or ""),
            "encryption": str(node.get("encryption") or "none"),
        }
        if node.get("flow"):
            settings["flow"] = str(node.get("flow"))
        outbound["settings"] = settings
        outbound["streamSettings"] = stream
    elif proto == "trojan":
        # Trojan 同样扁平
        outbound["settings"] = {
            "address": address,
            "port": port,
            "password": str(node.get("password") or node.get("id") or ""),
        }
        outbound["streamSettings"] = stream
    elif proto == "shadowsocks":
        outbound["settings"] = {
            "address": address,
            "port": port,
            "method": str(node.get("method") or node.get("cipher") or "aes-128-gcm"),
            "password": str(node.get("password") or ""),
        }
        outbound["streamSettings"] = {"network": "tcp", "security": "none"}
    elif proto in ("socks", "http"):
        st: Dict[str, Any] = {
            "address": address,
            "port": port,
        }
        if node.get("user") or node.get("username"):
            st["user"] = str(node.get("user") or node.get("username") or "")
            st["pass"] = str(node.get("pass") or node.get("password") or "")
        outbound["settings"] = st
        outbound["streamSettings"] = {"network": "tcp", "security": "none"}
    else:
        outbound = {"tag": "proxy", "protocol": "freedom", "settings": {}}

    routing = {
        "domainStrategy": "IPIfNonMatch",
        "rules": [
            {"type": "field", "outboundTag": "direct", "ip": ["geoip:private"]},
            {"type": "field", "outboundTag": "direct", "domain": ["geosite:private"]},
            {"type": "field", "outboundTag": "direct", "domain": ["geosite:cn"]},
            {"type": "field", "outboundTag": "direct", "ip": ["geoip:cn"]},
            {"type": "field", "outboundTag": "proxy", "network": "tcp,udp"},
        ],
    }

    return {
        "log": {"loglevel": "warning"},
        "dns": {
            "servers": [
                "8.8.8.8",
                "1.1.1.1",
                "localhost"
            ]
        },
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


def kill_all_cores(extra_names=None):
    """强制结束后台核心，避免热切残留占用端口。"""
    import sys, subprocess, time
    names = [
        "xray.exe", "xray", "sing-box.exe", "sing-box", "singbox.exe",
        "mihomo.exe", "mihomo", "ClashMeta.exe", "clash-meta.exe", "clash.exe",
        "hysteria.exe", "hysteria", "hysteria2.exe",
    ]
    if extra_names:
        names.extend(extra_names)
    if sys.platform == "win32":
        for n in names:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/IM", n],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=0x08000000, timeout=5,
                )
            except Exception:
                pass
        time.sleep(0.3)
    else:
        for n in names:
            try:
                subprocess.run(["pkill", "-f", n], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass



def set_windows_proxy(enable: bool, socks_port: int = 10808, http_port: int = 10809) -> str:
    """写入/清除 WinINET 系统代理，并刷新；关闭时顺带 reset WinHTTP，避免影响其它代理软件。"""
    import sys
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
            hp = int(http_port)
            server = f"http=127.0.0.1:{hp};https=127.0.0.1:{hp}"
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, server)
            try:
                winreg.SetValueEx(
                    key, "ProxyOverride", 0, winreg.REG_SZ,
                    "localhost;127.*;10.*;172.16.*;192.168.*;<local>"
                )
            except Exception:
                pass
        else:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            try:
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, "")
            except Exception:
                pass
        winreg.CloseKey(key)
        try:
            import ctypes
            internet_set_option = ctypes.windll.Wininet.InternetSetOptionW
            # INTERNET_OPTION_SETTINGS_CHANGED=39, INTERNET_OPTION_REFRESH=37
            internet_set_option(0, 39, 0, 0)
            internet_set_option(0, 37, 0, 0)
        except Exception:
            pass
        if not enable:
            # 清除 WinHTTP 代理，避免其它软件读到残留
            try:
                import subprocess
                subprocess.run(
                    ["netsh", "winhttp", "reset", "proxy"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=0x08000000, timeout=5,
                )
            except Exception:
                pass
        return "ok" if enable else "cleared"
    except Exception as e:
        return f"失败: {e}"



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
    """本地文件导入。完整 Clash/mihomo YAML 返回 1 条 is_profile 自定义配置 + 可选拆节点由 UI 决定。"""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="ignore")
    name = p.stem
    suf = p.suffix.lower()
    if suf in (".yaml", ".yml") and is_full_clash_config(text):
        profile = {
            "protocol": "custom",
            "name": name,
            "remarks": name,
            "address": str(p.resolve()),
            "port": 0,
            "core": "mihomo",
            "config_path": str(p.resolve()),
            "config_type": "clash",
            "_group": f"配置:{name}",
            "group": f"配置:{name}",
            "is_profile": True,
        }
        return [profile]
    nodes = parse_nodes_any(text)
    for n in nodes:
        n.setdefault("_group", f"本地:{name}")
        n.setdefault("group", f"本地:{name}")
    if not nodes and suf in (".yaml", ".yml"):
        try:
            nodes = parse_clash_yaml(text, group=f"本地:{name}")
        except Exception:
            try:
                nodes = parse_clash_yaml(text)
                for n in nodes:
                    n.setdefault("_group", f"本地:{name}")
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



def quick_speed_mbps(node: dict, timeout: float = 5.0, http_port: int = None):
    """粗测下载速度 MB/s。
    优先走本地 HTTP 代理端口（已启动代理时）；否则对节点地址做短连接估算（偏低）。
    """
    import time
    # 1) 经本地系统代理端口测（真代理路径）
    ports = []
    if http_port:
        ports.append(int(http_port))
    ports.extend([10809, 20809, 10808, 20808])
    url = "http://speed.cloudflare.com/__down?bytes=200000"
    for p in ports:
        try:
            import urllib.request
            proxy = f"http://127.0.0.1:{p}"
            h = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            opener = urllib.request.build_opener(h)
            t0 = time.perf_counter()
            with opener.open(url, timeout=timeout) as resp:
                data = resp.read()
            dt = max(time.perf_counter() - t0, 1e-3)
            if data and len(data) > 1000:
                return round((len(data) / 1024 / 1024) / dt, 2)
        except Exception:
            continue
    # 2) 无代理时：用 TCP RTT 粗估（仅作参考）
    try:
        host = str(node.get("address") or "")
        port = int(node.get("port") or 0)
        if host and port:
            ms = tcp_ping(host, port, timeout=min(2.5, timeout))
            if isinstance(ms, int) and ms > 0:
                # 经验换算：延迟越低估速越高（仅填充显示，非真实吞吐）
                est = max(0.1, min(50.0, 800.0 / ms))
                return round(est, 2)
    except Exception:
        pass
    return None


def node_to_share(node: dict) -> str:
    """把节点还原为分享链接，便于 Ctrl+C。"""
    if not isinstance(node, dict):
        return ""
    if node.get("_raw"):
        return str(node.get("_raw"))
    proto = str(node.get("protocol") or "").lower()
    name = quote = __import__("urllib.parse").quote
    try:
        if proto == "vmess":
            import json, base64
            data = {
                "v": "2",
                "ps": node.get("name") or "",
                "add": node.get("address") or "",
                "port": str(node.get("port") or 443),
                "id": node.get("uuid") or node.get("id") or "",
                "aid": str(node.get("alterId") or 0),
                "scy": node.get("security") or "auto",
                "net": node.get("network") or "tcp",
                "type": node.get("type") or "none",
                "host": node.get("host") or "",
                "path": node.get("path") or "",
                "tls": node.get("tls") or "",
                "sni": node.get("sni") or "",
            }
            raw = base64.b64encode(json.dumps(data, ensure_ascii=False).encode()).decode()
            return "vmess://" + raw
        if proto == "vless":
            from urllib.parse import urlencode, quote as q
            uid = node.get("uuid") or node.get("id") or ""
            host = node.get("address") or ""
            port = node.get("port") or 443
            qs = {
                "type": node.get("network") or "tcp",
                "security": node.get("tls") or "none",
                "path": node.get("path") or "",
                "host": node.get("host") or "",
                "sni": node.get("sni") or node.get("host") or "",
                "fp": node.get("fp") or node.get("fingerprint") or "",
                "flow": node.get("flow") or "",
            }
            if node.get("pbk"):
                qs["pbk"] = node.get("pbk")
            if node.get("sid"):
                qs["sid"] = node.get("sid")
            query = urlencode({k: v for k, v in qs.items() if v})
            frag = q(node.get("name") or "")
            return f"vless://{uid}@{host}:{port}?{query}#{frag}"
        if proto in ("trojan",):
            from urllib.parse import urlencode, quote as q
            pwd = node.get("password") or node.get("uuid") or ""
            host = node.get("address") or ""
            port = node.get("port") or 443
            qs = {"type": node.get("network") or "tcp", "security": "tls",
                  "sni": node.get("sni") or node.get("host") or host,
                  "path": node.get("path") or "", "host": node.get("host") or ""}
            query = urlencode({k: v for k, v in qs.items() if v})
            frag = q(node.get("name") or "")
            return f"trojan://{pwd}@{host}:{port}?{query}#{frag}"
        if proto in ("ss", "shadowsocks"):
            import base64
            method = node.get("method") or node.get("security") or "aes-256-gcm"
            pwd = node.get("password") or ""
            host = node.get("address") or ""
            port = node.get("port") or 443
            user = base64.b64encode(f"{method}:{pwd}".encode()).decode().rstrip("=")
            from urllib.parse import quote as q
            frag = q(node.get("name") or "")
            return f"ss://{user}@{host}:{port}#{frag}"
    except Exception:
        return ""
    return ""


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



def build_singbox_config(node: dict, socks_port: int = 10808, http_port: int = 10809, allow_lan: bool = False, tun: bool = False) -> dict:
    """sing-box 1.8+ 兼容配置：入站无顶层 udp 字段。"""
    listen = "0.0.0.0" if allow_lan else "127.0.0.1"
    proto = (node.get("protocol") or "").lower()
    if proto in ("ss", "shadowsocks"):
        proto = "shadowsocks"
    if proto in ("hysteria2", "hy2", "hy"):
        proto = "hysteria2"
    if proto == "hysteria":
        proto = "hysteria"
    address = str(node.get("address") or "").strip()
    try:
        port = int(node.get("port") or 443)
    except Exception:
        port = 443
    tag = "proxy"
    outbound: dict = {"tag": tag, "type": proto if proto != "shadowsocks" else "shadowsocks"}

    def _tls_block():
        tls_raw = str(node.get("tls") or node.get("security") or "").lower()
        sni = str(node.get("sni") or node.get("host") or address)
        if tls_raw in ("tls", "reality") or node.get("pbk"):
            tls = {"enabled": True, "server_name": sni}
            if node.get("fp"):
                tls["utls"] = {"enabled": True, "fingerprint": str(node.get("fp") or "chrome")}
            if tls_raw == "reality" or node.get("pbk"):
                tls["reality"] = {
                    "enabled": True,
                    "public_key": str(node.get("pbk") or ""),
                    "short_id": str(node.get("sid") or ""),
                }
            return tls
        return None

    if proto == "vless":
        outbound.update({
            "server": address, "server_port": port,
            "uuid": str(node.get("uuid") or node.get("id") or ""),
        })
        if node.get("flow"):
            outbound["flow"] = node.get("flow")
        t = _tls_block()
        if t:
            outbound["tls"] = t
        net = str(node.get("network") or "tcp").lower()
        if net == "ws":
            outbound["transport"] = {
                "type": "ws",
                "path": str(node.get("path") or "/"),
                "headers": {"Host": str(node.get("host") or "")},
            }
        elif net == "grpc":
            outbound["transport"] = {
                "type": "grpc",
                "service_name": str(node.get("path") or node.get("serviceName") or ""),
            }
    elif proto == "vmess":
        outbound.update({
            "server": address, "server_port": port,
            "uuid": str(node.get("uuid") or node.get("id") or ""),
            "security": str(node.get("scy") or node.get("security") or "auto"),
            "alter_id": int(node.get("alterId") or node.get("aid") or 0),
        })
        t = _tls_block()
        if t:
            outbound["tls"] = t
        net = str(node.get("network") or "tcp").lower()
        if net == "ws":
            outbound["transport"] = {
                "type": "ws",
                "path": str(node.get("path") or "/"),
                "headers": {"Host": str(node.get("host") or "")},
            }
    elif proto == "trojan":
        outbound.update({
            "server": address, "server_port": port,
            "password": str(node.get("password") or node.get("uuid") or ""),
        })
        t = _tls_block() or {"enabled": True, "server_name": str(node.get("sni") or node.get("host") or address)}
        outbound["tls"] = t
        net = str(node.get("network") or "tcp").lower()
        if net == "ws":
            outbound["transport"] = {
                "type": "ws",
                "path": str(node.get("path") or "/"),
                "headers": {"Host": str(node.get("host") or "")},
            }
    elif proto == "shadowsocks":
        outbound = {
            "tag": tag,
            "type": "shadowsocks",
            "server": address,
            "server_port": port,
            "method": str(node.get("method") or "aes-128-gcm"),
            "password": str(node.get("password") or ""),
        }
    elif proto == "hysteria2":
        outbound = {
            "tag": tag,
            "type": "hysteria2",
            "server": address,
            "server_port": port,
            "password": str(node.get("password") or node.get("auth") or node.get("uuid") or ""),
            "tls": {
                "enabled": True,
                "server_name": str(node.get("sni") or node.get("host") or address),
                "insecure": True,
            },
        }
    elif proto == "hysteria":
        outbound = {
            "tag": tag,
            "type": "hysteria",
            "server": address,
            "server_port": port,
            "auth_str": str(node.get("password") or node.get("auth") or ""),
            "tls": {
                "enabled": True,
                "server_name": str(node.get("sni") or address),
                "insecure": True,
            },
        }
    elif proto == "tuic":
        outbound = {
            "tag": tag,
            "type": "tuic",
            "server": address,
            "server_port": port,
            "uuid": str(node.get("uuid") or ""),
            "password": str(node.get("password") or ""),
            "tls": {
                "enabled": True,
                "server_name": str(node.get("sni") or address),
                "insecure": True,
            },
        }
    else:
        outbound = {"tag": tag, "type": "direct"}

    # mixed 收 SOCKS；http 收浏览器系统代理（必须有，否则 ProxyServer:http_port 无监听）
    cfg = {
        "log": {"level": "warn"},
        "inbounds": [
            {
                "type": "mixed",
                "tag": "mixed-in",
                "listen": listen,
                "listen_port": int(socks_port),
            },
            {
                "type": "http",
                "tag": "http-in",
                "listen": listen,
                "listen_port": int(http_port),
            },
        ],
        "outbounds": [
            outbound,
            {"type": "direct", "tag": "direct"},
            {"type": "block", "tag": "block"},
        ],
        "route": {
            "rules": [
                {"ip_is_private": True, "outbound": "direct"},
            ],
            "final": tag,
            "auto_detect_interface": True,
        },
    }
    if tun:
        cfg["inbounds"].insert(0, {
            "type": "tun",
            "tag": "tun-in",
            "interface_name": "ORBIT",
            "inet4_address": "172.19.0.1/30",
            "mtu": 9000,
            "auto_route": True,
            "strict_route": False,
            "stack": "system",
            "sniff": True,
        })
    return cfg




def build_mihomo_config(node: dict, socks_port: int = 10808, http_port: int = 10809, allow_lan: bool = False, tun: bool = False) -> dict:
    """mihomo/Clash Meta 最小配置。"""
    proto = (node.get("protocol") or "").lower()
    if proto in ("ss",):
        proto = "ss"
    if proto in ("hysteria2", "hy2"):
        proto = "hysteria2"
    address = str(node.get("address") or "")
    try:
        port = int(node.get("port") or 443)
    except Exception:
        port = 443
    proxy = {"name": "proxy", "type": proto, "server": address, "port": port}
    if proto == "ss":
        proxy.update({"cipher": node.get("method") or "aes-128-gcm", "password": node.get("password") or ""})
    elif proto == "vmess":
        proxy.update({
            "uuid": node.get("uuid") or node.get("id") or "",
            "alterId": int(node.get("alterId") or 0),
            "cipher": node.get("scy") or "auto",
            "network": node.get("network") or "tcp",
            "tls": str(node.get("tls") or "").lower() == "tls",
            "servername": node.get("sni") or node.get("host") or "",
            "ws-opts": {"path": node.get("path") or "/", "headers": {"Host": node.get("host") or ""}} if (node.get("network") or "") == "ws" else None,
        })
        proxy = {k: v for k, v in proxy.items() if v is not None}
    elif proto == "vless":
        proxy.update({
            "uuid": node.get("uuid") or node.get("id") or "",
            "network": node.get("network") or "tcp",
            "tls": str(node.get("tls") or "").lower() in ("tls", "reality") or bool(node.get("pbk")),
            "servername": node.get("sni") or node.get("host") or "",
            "client-fingerprint": node.get("fp") or "chrome",
            "flow": node.get("flow") or "",
        })
        if node.get("pbk"):
            proxy["reality-opts"] = {"public-key": node.get("pbk"), "short-id": node.get("sid") or ""}
        if (node.get("network") or "") == "ws":
            proxy["ws-opts"] = {"path": node.get("path") or "/", "headers": {"Host": node.get("host") or ""}}
    elif proto == "trojan":
        proxy.update({
            "password": node.get("password") or node.get("uuid") or "",
            "sni": node.get("sni") or node.get("host") or address,
            "network": node.get("network") or "tcp",
        })
    elif proto == "hysteria2":
        proxy.update({
            "password": node.get("password") or node.get("auth") or "",
            "sni": node.get("sni") or address,
            "skip-cert-verify": True,
        })
    else:
        proxy = {"name": "proxy", "type": "ss", "server": address, "port": port, "cipher": "aes-128-gcm", "password": "x"}

    cfg = {
        "mixed-port": socks_port,
        "port": http_port,
        "socks-port": socks_port,
        "allow-lan": allow_lan,
        "mode": "rule",
        "log-level": "warning",
        "proxies": [proxy],
        "proxy-groups": [{"name": "PROXY", "type": "select", "proxies": ["proxy"]}],
        "rules": ["GEOIP,CN,DIRECT", "MATCH,PROXY"],
    }
    if tun:
        cfg["tun"] = {
            "enable": True,
            "stack": "system",
            "device": "ORBIT",
            "auto-route": True,
            "auto-detect-interface": True,
            "dns-hijack": ["any:53"],
            "strict-route": False,
        }
        cfg["dns"] = {
            "enable": True,
            "enhanced-mode": "fake-ip",
            "nameserver": ["8.8.8.8", "1.1.1.1"],
        }
    return cfg



def get_core_version(exe_path: str) -> str:
    import subprocess, re as _re
    if not exe_path:
        return ""
    try:
        r = subprocess.run(
            [exe_path, "version"], capture_output=True, text=True, timeout=4,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        if not ((r.stdout or "") + (r.stderr or "")).strip():
            r = subprocess.run(
                [exe_path, "-v"], capture_output=True, text=True, timeout=4,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        text = (r.stdout or "") + "\n" + (r.stderr or "")
        m = _re.search(r"(\d+\.\d+\.\d+)", text)
        if m:
            return m.group(1)
        m = _re.search(r"[Vv]ersion[:\s]+([^\s]+)", text)
        if m:
            return m.group(1)[:20]
    except Exception:
        pass
    try:
        r = subprocess.run(
            [exe_path, "-version"], capture_output=True, text=True, timeout=4,
            creationflags=0x08000000 if sys.platform == "win32" else 0,
        )
        text = (r.stdout or "") + "\n" + (r.stderr or "")
        m = _re.search(r"(\d+\.\d+\.\d+)", text)
        if m:
            return m.group(1)
    except Exception:
        pass
    return ""


_ICON_KEY = b"OrbitIconGuard.v1"

def _xor_bytes(data: bytes, key: bytes = _ICON_KEY) -> bytes:
    if not data:
        return data
    k = key * (len(data) // len(key) + 1)
    return bytes(a ^ b for a, b in zip(data, k))


def pack_icons_dir(src_dir, out_file) -> bool:
    """构建时打包 icons -> assets.orb（异或混淆，防直接复制 png）。"""
    import struct
    src, out = Path(src_dir), Path(out_file)
    if not src.is_dir():
        return False
    parts = []
    for p in sorted(src.glob("*")):
        if p.suffix.lower() not in (".png", ".ico", ".svg"):
            continue
        raw = p.read_bytes()
        name = p.name.encode("utf-8")
        parts.append(struct.pack(">I", len(name)) + name + struct.pack(">I", len(raw)) + raw)
    out.write_bytes(_xor_bytes(b"ORB1" + b"".join(parts)))
    return True


def load_icon_bytes(name: str, search_dirs=None) -> bytes:
    import struct
    for b in list(search_dirs or []):
        orb = Path(b) / "assets.orb"
        if orb.exists():
            try:
                data = _xor_bytes(orb.read_bytes())
                if data.startswith(b"ORB1"):
                    data = data[4:]
                off = 0
                while off + 8 <= len(data):
                    nlen = struct.unpack(">I", data[off:off+4])[0]; off += 4
                    nm = data[off:off+nlen].decode("utf-8", errors="ignore"); off += nlen
                    blen = struct.unpack(">I", data[off:off+4])[0]; off += 4
                    raw = data[off:off+blen]; off += blen
                    if nm == name or nm.endswith("/" + name):
                        return raw
            except Exception:
                pass
        for sub in (Path(b) / "icons" / name, Path(b) / name):
            if sub.exists():
                return sub.read_bytes()
    return b""


def icon_from_name(name: str, search_dirs=None):
    from PySide6.QtGui import QIcon, QPixmap
    raw = load_icon_bytes(name, search_dirs)
    if not raw:
        return QIcon()
    pm = QPixmap()
    if not pm.loadFromData(raw):
        return QIcon()
    return QIcon(pm)


def reset_system_proxy_full():
    """彻底清理系统代理 / WinHTTP，减轻对其他代理软件的影响。"""
    try:
        set_windows_proxy(False, 10808, 10809)
    except Exception:
        pass
    try:
        import subprocess, sys
        if sys.platform == "win32":
            subprocess.run(
                ["netsh", "winhttp", "reset", "proxy"],
                capture_output=True, timeout=5,
                creationflags=0x08000000,
            )
    except Exception:
        pass


def restart_as_user(extra_args=None):
    """以普通用户重新启动，并释放单实例锁后退出。"""
    import sys, os, subprocess, time
    try:
        argv = [a for a in sys.argv[1:] if a not in ("--resume-tun", "--drop-admin")]
        args = list(extra_args or [])
        if "--drop-admin" not in args:
            args.append("--drop-admin")
        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + argv + args
        else:
            cmd = [sys.executable, os.path.abspath(sys.argv[0])] + argv + args
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        cwd = os.path.dirname(os.path.abspath(cmd[0])) if getattr(sys, "frozen", False) else os.getcwd()
        subprocess.Popen(cmd, cwd=cwd, close_fds=True, creationflags=flags)
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            # 尝试打开并释放同名互斥（若仍持有）
            h = kernel32.OpenMutexW(0x00100000, False, r"Global\OrbitProxySingleInstance_v040")
            if h:
                kernel32.ReleaseMutex(h)
                kernel32.CloseHandle(h)
        except Exception:
            pass
        time.sleep(0.5)
        os._exit(0)
    except Exception as e:
        try:
            print("restart_as_user failed:", e)
        except Exception:
            pass
        return False

