"""自动介入回复：下班后 / 请假期间，抓到私聊或 @我 的消息时自动生成并发送回复。"""
import asyncio
from datetime import date, datetime

from . import database as db
from . import lark_cli
from . import win_notify
from .config import load_settings
from .draft import generate_draft
from .events import bus

AUTO_REPLY_TYPES = {"text", "post"}


def _parse_date(value: str) -> date | None:
    try:
        return datetime.strptime(str(value or "").strip()[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _hour(value, default: int) -> int:
    try:
        return max(0, min(23, int(value)))
    except Exception:
        return default


def is_leave_day(settings: dict, today: date | None = None) -> bool:
    """当前日期是否落在请假/节假日日期范围内（含首尾）。"""
    today = today or datetime.now().date()
    for item in (settings.get("auto_reply") or {}).get("leave_ranges") or []:
        if not isinstance(item, dict):
            continue
        start = _parse_date(item.get("start"))
        end = _parse_date(item.get("end")) or start
        if not start:
            continue
        if start > end:
            start, end = end, start
        if start <= today <= end:
            return True
    return False


def is_off_hours(settings: dict, now: datetime | None = None) -> bool:
    """是否处于下班时段：start_hour 起，到次日 end_hour 前。"""
    now = now or datetime.now()
    cfg = settings.get("auto_reply") or {}
    start = _hour(cfg.get("start_hour"), 18)
    end = _hour(cfg.get("end_hour"), 9)
    hour = now.hour
    if start == end:
        return False
    if start > end:
        # 跨天：例如 18:00 - 次日 09:00
        return hour >= start or hour < end
    return start <= hour < end


def auto_reply_state(settings: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    cfg = settings.get("auto_reply") or {}
    enabled = bool(cfg.get("enabled", False))
    leave = is_leave_day(settings, now.date())
    off_hours = is_off_hours(settings, now)
    reason = "请假/节假日" if leave else ("下班时段" if off_hours else "")
    return {
        "enabled": enabled,
        "active": bool(enabled and (leave or off_hours)),
        "leave": leave,
        "off_hours": off_hours,
        "reason": reason,
        "start_hour": _hour(cfg.get("start_hour"), 18),
        "end_hour": _hour(cfg.get("end_hour"), 9),
    }


def is_p2p_or_mention(msg: dict, chat_type: str, identity: dict) -> bool:
    """判断是否私聊或 @我 的消息。"""
    if chat_type == "p2p":
        return True
    content = msg.get("content") or ""
    my_name = (identity or {}).get("userName") or ""
    if my_name and f"@{my_name}" in content:
        return True
    return False


def should_trigger(msg: dict, settings: dict, identity: dict, chat_type: str) -> bool:
    """满足自动介入条件：功能开启且处于下班/请假时段，且为私聊或 @我 的真实消息。"""
    state = auto_reply_state(settings)
    if not state["active"]:
        return False
    if not msg.get("message_id") or msg.get("sender_type") != "user":
        return False
    if msg.get("msg_type") not in AUTO_REPLY_TYPES:
        return False
    if not (msg.get("content") or "").strip():
        return False
    me_id = (identity or {}).get("openId") or ""
    if me_id and msg.get("sender_id") == me_id:
        return False
    return is_p2p_or_mention(msg, chat_type, identity)


def _resolve_default_workdir(settings: dict) -> tuple[str, str]:
    workdirs = settings.get("workdirs") or []
    target_id = settings.get("default_workdir_id") or (workdirs[0]["id"] if workdirs else "")
    for w in workdirs:
        if w.get("id") == target_id:
            return w.get("path") or "", w.get("id") or ""
    if workdirs:
        return workdirs[0].get("path") or "", workdirs[0].get("id") or ""
    return "", ""


def _resolve_default_db(settings: dict) -> tuple[str | None, str]:
    db_id = settings.get("default_database_id") or ""
    if db_id in ("", "none", "__none__"):
        return None, ""
    for d in settings.get("databases") or []:
        if d.get("id") == db_id:
            return d.get("conf_path") or "", d.get("id") or ""
    return None, ""


async def run_auto_reply(msg: dict, identity: dict, chat_type: str) -> None:
    """自动生成回复草稿并直接以用户身份发送。"""
    message_id = msg["message_id"]
    settings = load_settings()
    sender = msg.get("sender_name") or "对方"
    chat_name = msg.get("chat_name") or ("单聊" if chat_type == "p2p" else "群聊")
    draft_id = 0
    try:
        workdir_path, workdir_id = _resolve_default_workdir(settings)
        if not workdir_path:
            raise RuntimeError("未配置可用工作目录")
        db_conf_path, db_id = _resolve_default_db(settings)
        prompt = settings.get("default_prompt") or ""
        me_id = (identity or {}).get("openId") or ""

        try:
            history = await lark_cli.chat_history(msg["chat_id"], 20)
        except Exception:
            history = []
        if not any(h.get("message_id") == message_id for h in history):
            history.append(
                {
                    "message_id": message_id,
                    "sender_id": msg.get("sender_id", ""),
                    "sender_name": msg.get("sender_name", ""),
                    "content": msg.get("content", ""),
                    "create_time": msg.get("create_time", ""),
                    "create_ts": msg.get("create_ts") or 0,
                }
            )
        try:
            members = await lark_cli.chat_members(msg["chat_id"])
        except Exception:
            members = []

        msg_for_draft = dict(msg)
        msg_for_draft["chat_name"] = chat_name
        msg_for_draft["chat_type"] = chat_type

        result = await generate_draft(
            message=msg_for_draft,
            history=history,
            workdir=workdir_path,
            prompt=prompt,
            db_conf_path=db_conf_path,
            allow_db=bool(db_conf_path),
            allow_code=False,
            me_id=me_id,
            members=members,
        )
        text = (result.get("text") or "").strip()
        if not text:
            raise RuntimeError("Harness 未返回回复内容")

        # 把 @姓名 转成真实 @ 提醒
        send_text, mentions = text, []
        if "@" in text:
            send_text, mentions = lark_cli.apply_mentions(text, members)
            if "@" in send_text:
                try:
                    fresh = await lark_cli.chat_members(msg["chat_id"], refresh=True)
                except Exception:
                    fresh = []
                if fresh:
                    send_text, mentions = lark_cli.apply_mentions(text, fresh)

        draft_id = db.insert_draft(
            {
                "message_id": message_id,
                "workdir": workdir_path,
                "prompt": prompt,
                "database_id": db_id,
                "allow_db": 1 if db_conf_path else 0,
                "allow_code": 0,
                "text": text,
                "trace": "",
                "llm_model": result.get("model") or "",
                "auto": 1,
            }
        )
        await lark_cli.reply_message(message_id, send_text)
        db.mark_draft_sent(draft_id, text)
        db.set_message_status(message_id, "replied")
        bus.publish(
            "auto_replied",
            {
                "message_id": message_id,
                "draft_id": draft_id,
                "sender_name": sender,
                "display_chat_name": chat_name,
                "text": text,
                "mentions": mentions,
                "unresolved_mentions": lark_cli.find_unresolved_mentions(send_text),
            },
        )
        bus.publish("inbox_updated", {"message_id": message_id, "auto": True})
        if settings.get("windows_notifications_enabled", True):
            preview = " ".join(text.split())[:120]
            win_notify.toast(f"已自动回复 · {sender}（{chat_name}）", preview)
    except Exception as exc:
        if draft_id:
            # 草稿已生成但发送失败：保留草稿，人工可在界面继续发送
            pass
        bus.publish(
            "auto_reply_failed",
            {
                "message_id": message_id,
                "sender_name": sender,
                "display_chat_name": chat_name,
                "error": str(exc),
            },
        )
        bus.publish("inbox_updated", {"message_id": message_id, "auto_failed": True})
        try:
            if settings.get("windows_notifications_enabled", True):
                win_notify.toast(f"自动回复失败 · {sender}（{chat_name}）", str(exc)[:120])
        except Exception:
            pass
