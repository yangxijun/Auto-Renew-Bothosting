#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""家宽代理层（mihomo / Clash.Meta）

读取环境变量 CLASH_SUB_URL（Clash 订阅链接），下载并启动 mihomo，
在本机暴露 HTTP/SOCKS 混合端口（默认 7890），并把后续签到脚本使用的
PROXY_SERVER 指向该端口，使最终出口为家宽 IP。

- 若现有 sing-box 层可用（127.0.0.1:1080），则家宽节点经由 sing-box 拨号：
    浏览器 -> mihomo -> sing-box(NODE_LINK) -> 家宽节点 -> 目标站点
  链式拨号失败时自动回退为直连家宽节点：
    浏览器 -> mihomo -> 家宽节点 -> 目标站点
- 若未配置 CLASH_SUB_URL，则跳过本层，保持原有代理设置不变。
"""

import gzip
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import requests
import yaml

ROOT = Path.cwd()
MIHOMO_BIN = Path(os.environ.get("MIHOMO_BIN", str(ROOT / "mihomo")))
CONFIG_FILE = ROOT / "mihomo-config.yaml"
LOG_FILE = ROOT / "mihomo.log"
WORK_DIR = ROOT / "mihomo-work"

LOCAL_PORT = int(os.environ.get("CLASH_PROXY_PORT", "7890"))
SINGBOX_HOST = "127.0.0.1"
SINGBOX_PORT = int(os.environ.get("SINGBOX_SOCKS_PORT", "1080"))
UPSTREAM_NAME = "SINGBOX-UPSTREAM"
GROUP_NAME = "RESIDENTIAL"

FALLBACK_MIHOMO_VERSION = "v1.19.35"
TEST_URLS = ("https://api.ip.sb/ip", "https://api.ipify.org")

# 过滤机场常见的“剩余流量/到期时间”等信息伪节点
INFO_NODE_RE = re.compile(
    r"(剩余|套餐|到期|过期|官网|订阅|重置|expire|traffic|bandwidth|invalid)", re.I
)


def have_port(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def set_github_env(**values) -> None:
    """写入 GITHUB_ENV，供后续步骤（app.py）读取。"""
    env_file = os.environ.get("GITHUB_ENV")
    if env_file:
        with open(env_file, "a", encoding="utf-8") as f:
            for key, value in values.items():
                f.write(f"{key}={value}\n")
    os.environ.update({k: str(v) for k, v in values.items()})


def tail_file(path: Path, lines: int = 25) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return "\n".join(text.splitlines()[-lines:])
    except OSError:
        return ""


def arch_name() -> str:
    machine = ""
    if hasattr(os, "uname"):
        machine = os.uname().machine.lower()
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    raise RuntimeError(f"不支持的 CPU 架构: {machine or 'unknown'}")


def ensure_mihomo() -> None:
    """确保 mihomo 可执行文件存在（CI 中每次下载最新版，失败回退固定版本）。"""
    if MIHOMO_BIN.exists() and (os.name == "nt" or os.access(MIHOMO_BIN, os.X_OK)):
        print(f"✅ 使用现有 mihomo: {MIHOMO_BIN}")
        return

    session = requests.Session()
    session.trust_env = False
    headers = {"User-Agent": "Auto-Renew-Bothosting"}

    tags = []
    try:
        resp = session.get(
            "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest",
            headers=headers,
            timeout=20,
        )
        resp.raise_for_status()
        tag = (resp.json().get("tag_name") or "").strip()
        if re.match(r"^v\d+\.\d+\.\d+", tag):
            tags.append(tag)
    except Exception as e:
        print(f"⚠️ 获取 mihomo 最新版本失败: {type(e).__name__}，使用备用版本")

    if FALLBACK_MIHOMO_VERSION not in tags:
        tags.append(FALLBACK_MIHOMO_VERSION)

    arch = arch_name()
    last_err = None
    for tag in tags:
        asset = f"mihomo-linux-{arch}-compatible-{tag}.gz"
        url = f"https://github.com/MetaCubeX/mihomo/releases/download/{tag}/{asset}"
        try:
            print(f"⬇️ 下载 mihomo {tag} ({asset}) ...")
            resp = session.get(url, headers=headers, stream=True, timeout=180)
            resp.raise_for_status()
            buf = bytearray()
            for chunk in resp.iter_content(256 * 1024):
                if chunk:
                    buf.extend(chunk)
            raw = gzip.decompress(bytes(buf))
            if len(raw) < 5_000_000:
                raise RuntimeError(f"文件大小异常: {len(raw)}")
            tmp = MIHOMO_BIN.with_name(MIHOMO_BIN.name + ".tmp")
            tmp.write_bytes(raw)
            if os.name != "nt":
                tmp.chmod(0o755)
            tmp.replace(MIHOMO_BIN)
            print("✅ mihomo 下载完成")
            return
        except Exception as e:
            last_err = e
            print(f"⚠️ 下载 mihomo {tag} 失败: {type(e).__name__}")

    raise RuntimeError(f"mihomo 下载失败: {type(last_err).__name__}: {last_err}")


def _safe_err(e: Exception, secret: str) -> str:
    """格式化异常信息，避免把带 token 的订阅链接打印到公开日志。"""
    if isinstance(e, requests.RequestException):
        status = getattr(getattr(e, "response", None), "status_code", None)
        msg = f"HTTP {status}" if status else type(e).__name__
    else:
        msg = f"{type(e).__name__}: {e}"
    if secret:
        msg = msg.replace(secret, "<CLASH_SUB_URL>")
    # requests 的异常信息可能只带 host/path?query，不含完整 URL，这里把查询串也脱敏
    msg = re.sub(
        r"(https?://[^\s'\"<>]+?|/[^\s'\"<>]*)\?[^\s'\"<>]*",
        r"\1?<redacted>",
        msg,
    )
    return msg


def _fetch_error(ua: str, e: Exception) -> str:
    if isinstance(e, requests.HTTPError):
        code = getattr(getattr(e, "response", None), "status_code", "?")
        return f"{ua}: HTTP {code}"
    return f"{ua}: {type(e).__name__}"


def fetch_subscription(url: str) -> str:
    """拉取 Clash 订阅文本，尝试常见客户端 UA 以获取 Clash YAML。"""
    errors = []
    for ua in ("clash-verge/v2.0.0", "clash.meta/1.19.0", "mihomo/1.19.35", "Clash/1.18.0"):
        try:
            resp = requests.get(url, headers={"User-Agent": ua, "Accept": "*/*"}, timeout=20)
            resp.raise_for_status()
            text = resp.text.strip()
            if text:
                return text
            errors.append(f"{ua}: 空响应")
        except Exception as e:
            errors.append(_fetch_error(ua, e))
    raise RuntimeError("下载 Clash 订阅失败（" + "；".join(errors[-2:]) + "）")


def parse_subscription_proxies(text: str) -> list:
    try:
        data = yaml.safe_load(text)
    except Exception as e:
        raise ValueError(f"订阅内容不是有效 YAML: {e}")
    if isinstance(data, dict) and isinstance(data.get("proxies"), list):
        return data["proxies"]
    raise ValueError("订阅中没有 proxies 列表，请确认填入的是 Clash 订阅链接（非 v2ray 通用订阅）")


def select_proxies(proxies: list, keyword: str) -> list:
    selected, seen = [], set()
    for raw in proxies:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        ptype = str(raw.get("type") or "").strip().lower()
        if not name or not ptype:
            continue
        if INFO_NODE_RE.search(name):
            continue
        if keyword and keyword.lower() not in name.lower():
            continue
        if name in seen:
            continue
        seen.add(name)
        item = {k: v for k, v in raw.items() if k != "dialer-proxy"}
        item["name"] = name
        selected.append(item)
    return selected


def build_config(proxies: list, use_singbox: bool) -> dict:
    names = [p["name"] for p in proxies]
    out_proxies = []
    if use_singbox:
        out_proxies.append(
            {
                "name": UPSTREAM_NAME,
                "type": "socks5",
                "server": SINGBOX_HOST,
                "port": SINGBOX_PORT,
            }
        )
    for proxy in proxies:
        item = dict(proxy)
        if use_singbox:
            # 让家宽节点的连接经由 sing-box 的 socks5 入站拨出
            item["dialer-proxy"] = UPSTREAM_NAME
        out_proxies.append(item)

    return {
        "mixed-port": LOCAL_PORT,
        "allow-lan": False,
        "bind-address": "127.0.0.1",
        "mode": "rule",
        "log-level": "info",
        "ipv6": False,
        "proxies": out_proxies,
        "proxy-groups": [
            {
                "name": GROUP_NAME,
                "type": "url-test",
                "url": "https://www.gstatic.com/generate_204",
                "interval": 300,
                "tolerance": 100,
                "lazy": False,
                "proxies": names,
            }
        ],
        "rules": [f"MATCH,{GROUP_NAME}"],
    }


def write_config(config: dict) -> None:
    CONFIG_FILE.write_text(
        yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def launch(config: dict) -> subprocess.Popen:
    WORK_DIR.mkdir(exist_ok=True)
    write_config(config)
    log_handle = open(LOG_FILE, "wb")
    try:
        proc = subprocess.Popen(
            [str(MIHOMO_BIN), "-d", str(WORK_DIR), "-f", str(CONFIG_FILE)],
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=(os.name != "nt"),
        )
    finally:
        log_handle.close()
    return proc


def stop_proc(proc) -> None:
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass


def try_egress_ip(timeout: int = 10):
    """通过本地 mihomo 端口访问查 IP 接口，返回 (ip, 最后错误)。"""
    proxy = f"http://127.0.0.1:{LOCAL_PORT}"
    proxies = {"http": proxy, "https": proxy}
    session = requests.Session()
    session.trust_env = False
    last_err = ""
    for url in TEST_URLS:
        try:
            resp = session.get(url, proxies=proxies, timeout=timeout)
            resp.raise_for_status()
            ip = resp.text.strip().splitlines()[0].strip() if resp.text.strip() else ""
            if ip:
                return ip, ""
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
    return None, last_err


def wait_ready(proc, timeout: int = 75):
    """等待 mihomo 端口就绪并成功通过代理获取到出口 IP。"""
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            return None, f"mihomo 进程提前退出 (code={proc.returncode})"
        if have_port("127.0.0.1", LOCAL_PORT, timeout=1):
            ip, last_err = try_egress_ip(timeout=8)
            if ip:
                return ip, ""
        time.sleep(2)
    return None, last_err or "等待家宽代理就绪超时"


def main() -> int:
    sub_url = (os.environ.get("CLASH_SUB_URL") or "").strip()
    if not sub_url:
        print("ℹ️ 未配置 CLASH_SUB_URL，跳过家宽代理层，沿用现有代理设置")
        return 0

    node_keyword = (os.environ.get("CLASH_NODE") or "").strip()

    print("🏠 启动家宽代理层 (mihomo / Clash 订阅)")
    try:
        ensure_mihomo()
        text = fetch_subscription(sub_url)
        all_proxies = parse_subscription_proxies(text)
        usable = select_proxies(all_proxies, "")
        proxies = select_proxies(all_proxies, node_keyword)
        if not proxies:
            if node_keyword:
                print(
                    f"❌ 订阅中没有匹配 CLASH_NODE='{node_keyword}' 的节点"
                    f"（可用节点 {len(usable)} 个，订阅共 {len(all_proxies)} 条）"
                )
            else:
                print(f"❌ 订阅中没有可用节点（订阅共 {len(all_proxies)} 条）")
            return 1
        preview = ", ".join(p["name"] for p in proxies[:5])
        suffix = " ..." if len(proxies) > 5 else ""
        print(f"📦 可用节点 {len(usable)} 个，本次使用 {len(proxies)} 个: {preview}{suffix}")
    except Exception as e:
        print(f"❌ 准备家宽代理失败: {_safe_err(e, sub_url)}")
        return 1

    attempts = []
    singbox_ready = (
        os.environ.get("IS_PROXY", "").lower() == "true"
        and have_port(SINGBOX_HOST, SINGBOX_PORT)
    )
    if singbox_ready:
        attempts.append(True)
    else:
        print("ℹ️ 未检测到可用的 sing-box 本地代理，家宽层将直连家宽节点")
    attempts.append(False)  # 链式失败或没有 sing-box 时，直连家宽节点兜底

    last_error = ""
    for use_singbox in attempts:
        if have_port("127.0.0.1", LOCAL_PORT):
            print(f"❌ 本地端口 {LOCAL_PORT} 已被占用，无法启动 mihomo")
            return 1

        chain_desc = (
            f"mihomo -> sing-box(socks5://{SINGBOX_HOST}:{SINGBOX_PORT}) -> 家宽节点"
            if use_singbox
            else "mihomo -> 家宽节点（直连）"
        )
        print(f"🔗 尝试链路: {chain_desc}")
        if LOG_FILE.exists():
            try:
                LOG_FILE.unlink()
            except OSError:
                pass

        proc = None
        try:
            proc = launch(build_config(proxies, use_singbox))
            ip, err = wait_ready(proc, timeout=75)
        except Exception as e:
            ip, err = None, f"{type(e).__name__}: {e}"

        if ip:
            print(f"✅ 家宽代理层已就绪，出口 IP: {ip}")
            print(f"🚀 代理地址: http://127.0.0.1:{LOCAL_PORT}")
            set_github_env(IS_PROXY="true", PROXY_SERVER=f"http://127.0.0.1:{LOCAL_PORT}")
            print("✅ 已设置 PROXY_SERVER，后续签到将使用家宽出口")
            return 0

        last_error = err or "未知错误"
        print(f"❌ 链路失败: {last_error}")
        log_tail = tail_file(LOG_FILE)
        if log_tail:
            print("---- mihomo 日志(末尾) ----")
            print(log_tail)
            print("--------------------------")
        stop_proc(proc)
        time.sleep(1)

    print(f"❌ 家宽代理层启动失败: {last_error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
