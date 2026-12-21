#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通过当前代理层 SSH 到远程服务器，执行 `cfnew-argo status` 检测容器状态。

依赖环境变量（由 workflow 注入）：
  SSH_HOST / SSH_PORT / SSH_USER   目标主机（默认 us-dal03.altare.global:26409 root）
  SSH_PRIVATE_KEY                  私钥认证（推荐，Secret）
  SSH_PASSWORD                     密码认证（Secret，无可用私钥时使用）
  PROXY_SERVER                     当前工作流代理地址（GITHUB_ENV 写入：http://... 或 socks5://...）
  TG_BOT_TOKEN / TG_CHAT_ID        可选，仅在检测异常/失败时发送 Telegram 通知
"""

import os
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

import requests

SSH_HOST = (os.environ.get("SSH_HOST") or "us-dal03.altare.global").strip()
SSH_PORT = (os.environ.get("SSH_PORT") or "26409").strip()
SSH_USER = (os.environ.get("SSH_USER") or "root").strip()
SSH_COMMAND = (os.environ.get("SSH_COMMAND") or "cfnew-argo status").strip()
SSH_KEY_ENV = os.environ.get("SSH_PRIVATE_KEY") or ""
SSH_PASSWORD = os.environ.get("SSH_PASSWORD") or ""
PROXY_SERVER = (os.environ.get("PROXY_SERVER") or "").strip()

STATUS_RUNNING = "running"
STATUS_STOPPED = "stopped"
STATUS_UNKNOWN = "unknown"

NOT_RUNNING_KEYWORDS = (
    "not running",
    "not started",
    "not active",
    "stopped",
    "exited",
    "inactive",
    "dead",
    "not found",
    "no such container",
    "failed",
    "error",
    "未运行",
    "未启动",
    "已停止",
    "没有运行",
    "不存在",
    "未安装",
    "异常",
    "失败",
)
RUNNING_KEYWORDS = (
    "running",
    "active",
    "started",
    "healthy",
    "up ",
    "运行中",
    "正常运行",
    "已启动",
    "运行",
    "正常",
    "ok",
)


def send_telegram(message: str) -> None:
    token = os.environ.get("TG_BOT_TOKEN") or ""
    chat_id = os.environ.get("TG_CHAT_ID") or ""
    if not token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": message},
            timeout=15,
        )
    except Exception as e:
        print(f"⚠️ Telegram 通知发送失败: {type(e).__name__}")


def build_proxy_option(proxy: str) -> list:
    """把当前代理地址转换为 ssh 的 ProxyCommand 参数。"""
    if not proxy:
        return []
    url = proxy if "://" in proxy else "http://" + proxy
    parsed = urlparse(url)
    scheme = (parsed.scheme or "http").lower()
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (1080 if scheme.startswith("socks") else 7890)

    nc = shutil.which("nc") or shutil.which("netcat")
    if not nc:
        raise RuntimeError("未找到 nc，无法通过代理建立 SSH 连接")

    if scheme.startswith("socks"):
        proxy_cmd = f"{nc} -X 5 -x {host}:{port} %h %p"
    else:
        proxy_cmd = f"{nc} -X connect -x {host}:{port} %h %p"
    return ["-o", f"ProxyCommand={proxy_cmd}"]


def write_private_key(key_text: str):
    if not key_text.strip() or "BEGIN" not in key_text:
        return None
    normalized = key_text.replace("\r\n", "\n").strip() + "\n"
    fd, path = tempfile.mkstemp(prefix="gh_ssh_key_", suffix=".key")
    os.close(fd)
    os.chmod(path, 0o600)
    with open(path, "w", encoding="utf-8") as f:
        f.write(normalized)
    return path


def run_ssh(auth: str, key_path: str = "") -> tuple:
    common_opts = [
        "-p", SSH_PORT,
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=20",
        "-o", "ServerAliveInterval=15",
        "-o", "LogLevel=ERROR",
    ]
    common_opts.extend(build_proxy_option(PROXY_SERVER))

    env = os.environ.copy()
    if auth == "key":
        ssh_cmd = [
            "ssh",
            *common_opts,
            "-i", key_path,
            "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes",
            f"{SSH_USER}@{SSH_HOST}",
            SSH_COMMAND,
        ]
    else:
        sshpass = shutil.which("sshpass")
        if not sshpass:
            return 127, "", "未找到 sshpass，无法使用密码认证（建议配置 SSH_PRIVATE_KEY 私钥）"
        env["SSHPASS"] = SSH_PASSWORD
        ssh_cmd = [
            sshpass, "-e", "ssh",
            *common_opts,
            "-o", "PreferredAuthentications=password,keyboard-interactive",
            "-o", "PubkeyAuthentication=no",
            f"{SSH_USER}@{SSH_HOST}",
            SSH_COMMAND,
        ]

    try:
        result = subprocess.run(
            ssh_cmd,
            env=env,
            capture_output=True,
            timeout=75,
        )
        return (
            result.returncode,
            result.stdout.decode("utf-8", errors="replace"),
            result.stderr.decode("utf-8", errors="replace"),
        )
    except subprocess.TimeoutExpired:
        return 124, "", "SSH 执行超时（75 秒）"
    except Exception as e:
        return 1, "", f"{type(e).__name__}: {e}"


def classify_output(text: str) -> str:
    low = text.lower()
    if any(k in low for k in NOT_RUNNING_KEYWORDS):
        return STATUS_STOPPED
    if any(k in low for k in RUNNING_KEYWORDS):
        return STATUS_RUNNING
    return STATUS_UNKNOWN


def main() -> int:
    host_desc = f"{SSH_USER}@{SSH_HOST}:{SSH_PORT}"
    print(f"🖥️ 远程容器状态检测: {host_desc}")
    if PROXY_SERVER:
        print(f"🔗 当前使用代理: {PROXY_SERVER}")
    else:
        print("⚠️ 未检测到 PROXY_SERVER，将直接连接")

    key_path = None
    try:
        key_source = SSH_KEY_ENV.strip() or SSH_PASSWORD.strip()
        if not key_source:
            msg = "未配置 SSH_PRIVATE_KEY / SSH_PASSWORD"
            print(f"❌ {msg}")
            send_telegram(f"🚨 容器检测异常\n主机: {host_desc}\n原因: {msg}")
            return 1

        attempts = []
        key_path = write_private_key(SSH_KEY_ENV)
        if key_path:
            attempts.append("key")
        if SSH_PASSWORD.strip():
            attempts.append("password")

        last_code, last_out, last_err = 1, "", "未执行"
        for auth in attempts:
            label = "私钥" if auth == "key" else "密码"
            print(f"🔐 尝试 SSH 认证方式: {label}")
            code, out, err = run_ssh(auth, key_path or "")
            if out.strip():
                print("---- 远程命令输出 ----")
                print(out.strip())
                print("----------------------")
            if err.strip():
                print(f"⚠️ SSH stderr: {err.strip()[:500]}")

            auth_failed = code == 255
            last_code, last_out, last_err = code, out, err
            if not auth_failed:
                break
            if auth != attempts[-1]:
                print(f"⚠️ {label}认证失败，尝试下一种认证方式...")
                continue
            break

        combined = (last_out + "\n" + last_err).strip()
        if last_code == 127:
            print(f"❌ 检测失败: {last_err.strip()}")
            send_telegram(f"🚨 容器检测异常\n主机: {host_desc}\n原因: {last_err.strip()}")
            return 1

        if last_code == 124:
            print(f"❌ 检测失败: {last_err.strip()}")
            send_telegram(f"🚨 容器检测异常\n主机: {host_desc}\n原因: {last_err.strip()}")
            return 1

        if last_code == 255:
            print("❌ SSH 连接或认证失败，请检查代理连通性、SSH_PRIVATE_KEY / SSH_PASSWORD")
            send_telegram(f"🚨 容器检测异常\n主机: {host_desc}\n原因: SSH 连接或认证失败\n{combined[:400]}")
            return 1

        status = classify_output(last_out or last_err)
        if status == STATUS_RUNNING:
            print("✅ 容器运行中")
            if last_code == 0:
                print("ℹ️ 状态正常，不发送 Telegram 通知")
                return 0
            title = f"⚠️ 容器输出显示运行中，但远程命令退出码为 {last_code}"
        elif status == STATUS_STOPPED:
            print("❌ 容器未运行")
            title = "❌ 容器未运行"
        else:
            print("❔ 状态未知（请查看远程命令输出）")
            title = "❔ 状态未知（无法从输出判断，请检查）"

        summary = (last_out.strip() or last_err.strip() or "无输出")[:800]
        send_telegram(
            f"🚨 容器检测异常\n主机: {host_desc}\n状态: {title}\n命令: {SSH_COMMAND}\n输出:\n{summary}"
        )
        return 1
    finally:
        if key_path:
            try:
                os.unlink(key_path)
            except OSError:
                pass


if __name__ == "__main__":
    sys.exit(main())
