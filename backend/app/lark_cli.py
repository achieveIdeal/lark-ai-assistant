"""lark-cli 封装：以当前用户身份读取会话/消息，回复或发送消息。"""
import asyncio
import html
import json
import os
import re
import shutil
import time
from datetime import datetime

from .config import load_settings

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

MEDIA_PLACEHOLDER = {
    "image": "[图片]",
    "file": "[文件]",
    "audio": "[语音]",
    "media": "[视频]",
    "video": "[视频]",
    "sticker": "[表情]",
    "merge_forward": "[合并转发]",
    "share_chat": "[群名片]",
    "share_user": "[个人名片]",
}


class LarkError(Exception):
    def __init__(self, message: str, raw: str = ""):
        super().__init__(message)
        self.message = message
        self.raw = raw


def _guess_cli_from_npm() -> str | None:
    candidates = []
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidates.append(os.path.join(appdata, "npm", "node_modules", "@larksuite", "cli", "bin", "lark-cli.exe"))
    else:
        candidates.append(os.path.join(os.path.expanduser("~"), ".local", "bin", "lark-cli"))
    candidates.append(os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "npm", "node_modules", "@larksuite", "cli", "bin", "lark-cli.exe"))
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def find_cli() -> str:
    configured = (load_settings().get("lark_cli_path") or "").strip()
    if configured and os.path.exists(configured):
        return configured
    env_path = (os.environ.get("LARK_CLI_PATH") or "").strip()
    if env_path and os.path.exists(env_path):
        return env_path
    guessed = _guess_cli_from_npm()
    if guessed:
        return guessed
    found = shutil.which("lark-cli")
    if found:
        return found
    raise LarkError("未找到 lark-cli，可安装 @larksuite/cli 或在设置中填写 lark-cli 路径")


async def run_lark(args: list[str], timeout: int = 90) -> dict:
    """执行 lark-cli 并解析 JSON 输出。"""
    exe = find_cli()
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        raise LarkError(f"启动 lark-cli 失败：{exc}") from exc
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        raise LarkError(f"lark-cli 执行超时（{timeout}s）：{' '.join(args[:3])}")

    out = out_b.decode("utf-8", errors="replace").strip()
    err = err_b.decode("utf-8", errors="replace").strip()
    text = out or err
    data = _parse_json(text)
    if data is None:
        raise LarkError(f"lark-cli 输出无法解析：{(text or err or '空响应')[:300]}")
    if data.get("ok") is False:
        error = data.get("error") or {}
        msg = error.get("message") if isinstance(error, dict) else str(error)
        raise LarkError(msg or "lark-cli 调用失败", text[:1000])
    return data


def _parse_json(text: str) -> dict | None:
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except Exception:
            return None
    return None


def clean_content(raw: str, msg_type: str) -> str:
    """把 lark-cli 返回的消息内容转成可读纯文本。"""
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    if msg_type in MEDIA_PLACEHOLDER:
        return MEDIA_PLACEHOLDER[msg_type]
    # 兼容 post 的原始 JSON 结构
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict) and "content" in obj:
                lines = []
                if obj.get("title"):
                    lines.append(str(obj["title"]))
                for row in obj.get("content") or []:
                    parts = []
                    for cell in row or []:
                        if isinstance(cell, dict) and cell.get("text"):
                            parts.append(str(cell["text"]))
                    if parts:
                        lines.append("".join(parts))
                text = "\n".join(lines) if lines else text
            elif isinstance(obj, dict) and "text" in obj:
                text = str(obj["text"])
        except Exception:
            pass
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r'<at\s+user_id="[^"]*"\s*>(.*?)</at>', lambda m: "@" + m.group(1), text, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_time(value: str) -> tuple[str, float]:
    """解析 lark-cli 的时间字符串（本地时区）。"""
    value = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(value, fmt).astimezone()
            return dt.strftime("%Y-%m-%d %H:%M:%S"), dt.timestamp()
        except ValueError:
            continue
    return value, time.time()


def normalize_message(raw: dict, default_chat_type: str = "") -> dict:
    sender = raw.get("sender") or {}
    create_time, create_ts = parse_time(raw.get("create_time", ""))
    msg_type = raw.get("msg_type") or ""
    return {
        "message_id": raw.get("message_id") or "",
        "chat_id": raw.get("chat_id") or "",
        "chat_name": raw.get("chat_name") or "",
        "chat_type": raw.get("chat_type") or default_chat_type,
        "sender_id": sender.get("id") or raw.get("sender_id") or "",
        "sender_name": sender.get("name") or raw.get("sender_name") or "",
        "sender_type": sender.get("sender_type") or "",
        "msg_type": msg_type,
        "content": clean_content(raw.get("content", ""), msg_type),
        "create_time": create_time,
        "create_ts": create_ts,
        "message_app_link": raw.get("message_app_link") or "",
    }


async def get_identity() -> dict:
    data = await run_lark(["whoami"], timeout=30)
    on_behalf = data.get("onBehalfOf") or {}
    return {
        "identity": data.get("identity") or "",
        "userName": on_behalf.get("userName") or data.get("userName") or "",
        "openId": on_behalf.get("openId") or data.get("openId") or "",
        "appId": data.get("appId") or "",
        "brand": data.get("brand") or "",
        "tokenStatus": data.get("tokenStatus") or "",
        "available": bool(data.get("available", True)),
    }


async def list_chats() -> list[dict]:
    """拉取当前用户加入的全部群聊和单聊。"""
    chats: list[dict] = []
    for chat_type in ("group", "p2p"):
        data = await run_lark(
            ["im", "+chat-list", "--as", "user", "--types", chat_type, "--page-all", "--page-size", "100", "--format", "json"],
            timeout=120,
        )
        for item in (data.get("data") or {}).get("chats") or []:
            chats.append(
                {
                    "chat_id": item.get("chat_id") or "",
                    "name": item.get("name") or "",
                    "chat_type": item.get("chat_mode") or chat_type,
                    "external": bool(item.get("external")),
                }
            )
    return [c for c in chats if c["chat_id"]]


async def search_messages(start_iso: str, end_iso: str) -> list[dict]:
    """跨会话搜索时间窗口内的消息。"""
    data = await run_lark(
        [
            "im", "+messages-search", "--as", "user",
            "--start", start_iso, "--end", end_iso,
            "--page-all", "--page-limit", "20", "--page-size", "50",
            "--no-reactions", "--format", "json",
        ],
        timeout=120,
    )
    items = (data.get("data") or {}).get("messages") or []
    result = []
    for raw in items:
        if raw.get("deleted"):
            continue
        result.append(normalize_message(raw))
    return result


_MEMBERS_CACHE: dict[str, tuple[float, list[dict]]] = {}
_MEMBERS_TTL = 300.0


async def chat_members(chat_id: str, refresh: bool = False) -> list[dict]:
    """读取会话成员（open_id + 姓名），用于把草稿里的 @姓名 转成真实 @ 提醒。"""
    if not chat_id:
        return []
    now = time.time()
    cached = _MEMBERS_CACHE.get(chat_id)
    if not refresh and cached and now - cached[0] < _MEMBERS_TTL:
        return cached[1]
    try:
        data = await run_lark(
            [
                "im", "+chat-members-list", "--as", "user", "--chat-id", chat_id,
                "--member-types", "user", "--page-all", "--format", "json",
            ],
            timeout=60,
        )
    except LarkError:
        return cached[1] if cached else []
    users = (data.get("data") or {}).get("users") or []
    members = [
        {"id": u.get("member_id") or "", "name": (u.get("name") or "").strip()}
        for u in users
        if u.get("member_id") and (u.get("name") or "").strip()
    ]
    _MEMBERS_CACHE[chat_id] = (now, members)
    return members


def apply_mentions(text: str, members: list[dict]) -> tuple[str, list[dict]]:
    """把纯文本里的 @姓名 转成飞书真实 @ 标签（<at user_id="ou_xxx">姓名</at>）。
    返回 (转换后文本, 已转换的提及列表)。已存在的 <at> 标签保持不变。"""
    if not text:
        return text, []
    candidates: list[tuple[str, str]] = []
    for m in members or []:
        name = (m.get("name") or "").strip()
        mid = m.get("id") or ""
        if name and mid:
            candidates.append((name, mid))
    # 长名字优先，避免 "@Toby Yang" 被较短的 "@Toby" 抢先匹配
    candidates.sort(key=lambda x: len(x[0]), reverse=True)

    # 保护已有的 <at ...>...</at> 片段，不在其中做替换
    segments = re.split(r"(<at\b[^>]*>.*?</at>)", text, flags=re.S)
    mentions: list[dict] = []
    out_segments: list[str] = []
    for seg in segments:
        if seg.startswith("<at"):
            out_segments.append(seg)
            continue
        converted = seg
        for name, mid in candidates:
            pattern = re.compile(r"@" + re.escape(name) + r"(?![A-Za-z0-9_])")
            if pattern.search(converted):
                converted = pattern.sub(f'<at user_id="{mid}">{name}</at>', converted)
                mentions.append({"id": mid, "name": name})
        if re.search(r"@所有人(?![A-Za-z0-9_\u4e00-\u9fff])", converted):
            converted = converted.replace("@所有人", '<at user_id="all">所有人</at>')
            mentions.append({"id": "all", "name": "所有人"})
        out_segments.append(converted)

    uniq: list[dict] = []
    seen: set[str] = set()
    for m in mentions:
        if m["id"] not in seen:
            seen.add(m["id"])
            uniq.append(m)
    return "".join(out_segments), uniq


def find_unresolved_mentions(text: str) -> list[str]:
    """找出文本中仍是纯文本的 @某某（发送后不会变成真实 @ 提醒的），用于前端提示。"""
    if not text:
        return []
    stripped = re.sub(r"<at\b[^>]*>.*?</at>", "", text, flags=re.S)
    names: list[str] = []
    pattern = re.compile(r"@([\u4e00-\u9fff]{2,8}|[A-Za-z][A-Za-z.'-]*(?: [A-Za-z][A-Za-z.'-]*){0,2})")
    for match in pattern.finditer(stripped):
        name = match.group(1).strip()
        if not name:
            continue
        # 排除邮箱之类的词（@ 前面紧贴字母数字）
        start = match.start()
        if start > 0 and re.match(r"[A-Za-z0-9._%+-]", stripped[start - 1]):
            continue
        if name not in names:
            names.append(name)
    return names


async def chat_history(chat_id: str, limit: int = 20) -> list[dict]:
    """读取某会话最近 N 条消息（按时间正序返回）。"""
    limit = max(1, min(int(limit), 50))
    data = await run_lark(
        [
            "im", "+chat-messages-list", "--as", "user", "--chat-id", chat_id,
            "--page-size", str(limit), "--order", "desc", "--no-reactions", "--format", "json",
        ],
        timeout=60,
    )
    items = (data.get("data") or {}).get("messages") or []
    result = [normalize_message(raw) for raw in items if not raw.get("deleted")]
    result.reverse()
    return result


async def reply_message(message_id: str, text: str) -> dict:
    key = f"reply-{int(time.time())}-{message_id[-8:]}"
    data = await run_lark(
        [
            "im", "+messages-reply", "--as", "user", "--message-id", message_id,
            "--text", text, "--idempotency-key", key[:50], "--format", "json",
        ],
        timeout=60,
    )
    return data.get("data") or {}


async def send_message(chat_id: str, text: str) -> dict:
    key = f"send-{int(time.time())}-{chat_id[-8:]}"
    data = await run_lark(
        [
            "im", "+messages-send", "--as", "user", "--chat-id", chat_id,
            "--text", text, "--idempotency-key", key[:50], "--format", "json",
        ],
        timeout=60,
    )
    return data.get("data") or {}
