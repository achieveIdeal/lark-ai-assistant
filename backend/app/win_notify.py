"""Windows 系统通知：通过 Windows.UI.Notifications 弹出 Toast 气泡提醒。"""
import base64
import hashlib
import os
import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
APP_ID = "Tenways.LarkAssistant"
DISPLAY_NAME = "Lark 回复助手"

_PS_SCRIPT = r"""
$ErrorActionPreference = "Stop"
$title = $env:LARK_TOAST_TITLE
$body = $env:LARK_TOAST_BODY
$appId = $env:LARK_TOAST_APPID
$fallback = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime] | Out-Null
$escTitle = [System.Security.SecurityElement]::Escape($title)
$escBody = [System.Security.SecurityElement]::Escape($body)
$xml = '<toast activationType="protocol" launch="http://127.0.0.1:8787"><visual><binding template="ToastGeneric"><text>' + $escTitle + '</text><text>' + $escBody + '</text><text placement="attribution">Lark 回复助手</text></binding></visual><audio src="ms-winsoundevent:Notification.Message"/></toast>'
$doc = [Windows.Data.Xml.Dom.XmlDocument]::new()
$doc.LoadXml($xml)
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
try {
  [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
} catch {
  [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($fallback).Show($toast)
}
"""

_PS_ENCODED = base64.b64encode(_PS_SCRIPT.encode("utf-16-le")).decode("ascii")


def _register_app_id() -> None:
    """在 HKCU 注册自定义 AppUserModelId，让 toast 显示应用名称与图标来源。"""
    if os.name != "nt":
        return
    try:
        import winreg

        key_path = rf"Software\Classes\AppUserModelId\{APP_ID}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, DISPLAY_NAME)
            winreg.SetValueEx(key, "ShowInSettings", 0, winreg.REG_DWORD, 0)
    except Exception:
        pass


def toast(title: str, body: str = "") -> bool:
    """非阻塞弹出 Windows 系统通知；非 Windows 平台直接返回 False。"""
    if os.name != "nt":
        return False
    try:
        title = (title or DISPLAY_NAME).strip()[:120]
        body = (body or "").strip()[:260]
        env = os.environ.copy()
        env["LARK_TOAST_TITLE"] = title
        env["LARK_TOAST_BODY"] = body
        env["LARK_TOAST_APPID"] = APP_ID
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                _PS_ENCODED,
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        return True
    except Exception:
        return False


def notify_new_message(msg: dict) -> bool:
    """收到新消息时弹窗：标题为发送人+会话，正文为消息摘要。"""
    sender = msg.get("sender_name") or "有人"
    chat = msg.get("display_chat_name") or msg.get("chat_name") or ("单聊" if msg.get("chat_type") == "p2p" else "群聊")
    content = (msg.get("content") or "").replace("\r", " ").replace("\n", " ")
    content = " ".join(content.split())[:160]
    return toast(f"Lark 新消息 · {sender}（{chat}）", content or "你有一条新消息，点击查看")


_register_app_id()

if __name__ == "__main__":
    title = sys.argv[1] if len(sys.argv) > 1 else "Lark 回复助手"
    body = sys.argv[2] if len(sys.argv) > 2 else "系统通知测试"
    print(toast(title, body))
