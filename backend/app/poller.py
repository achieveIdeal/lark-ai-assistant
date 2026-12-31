"""后台轮询：通过 lark-cli 跨会话搜索增量抓取新消息，产出待处理提醒。"""
import asyncio
import time
from datetime import datetime

from . import database as db
from .config import load_settings
from .events import bus
from . import lark_cli
from . import win_notify
from . import auto_reply
from .lark_cli import LarkError

NOTIFY_TYPES = {"text", "post"}
INTERACTIVE_TYPES = {"interactive"}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


class Poller:
    def __init__(self) -> None:
        self.task: asyncio.Task | None = None
        self.running = False
        self.cursor: float = 0.0
        self.last_poll_at: str = ""
        self.last_error: str = ""
        self.last_fetched: int = 0
        self.identity: dict = {}
        self.started_at: float = 0.0
        self._syncing_chats = False
        self._auto_tasks: set[asyncio.Task] = set()
        self._auto_inflight: set[str] = set()

    async def start(self) -> None:
        self.started_at = time.time()
        settings = load_settings()
        self.cursor = time.time() - float(settings.get("catchup_minutes") or 0) * 60
        asyncio.create_task(self._bootstrap())
        self.task = asyncio.create_task(self._loop())

    async def _bootstrap(self) -> None:
        try:
            self.identity = await lark_cli.get_identity()
        except Exception as exc:
            self.last_error = f"获取 Lark 身份失败：{exc}"
        try:
            await self.sync_chats()
        except Exception as exc:
            self.last_error = f"同步会话失败：{exc}"

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except Exception:
                pass
        for task in list(self._auto_tasks):
            task.cancel()
        if self._auto_tasks:
            await asyncio.gather(*self._auto_tasks, return_exceptions=True)

    def _schedule_auto_reply(self, msg: dict, chat_type: str) -> None:
        """后台执行自动介入回复，避免阻塞轮询。"""
        message_id = msg.get("message_id") or ""
        if not message_id or message_id in self._auto_inflight:
            return
        self._auto_inflight.add(message_id)
        payload = dict(msg)
        payload["chat_type"] = chat_type

        async def runner() -> None:
            try:
                await auto_reply.run_auto_reply(payload, dict(self.identity or {}), chat_type)
            finally:
                self._auto_inflight.discard(message_id)

        task = asyncio.create_task(runner())
        self._auto_tasks.add(task)
        task.add_done_callback(self._auto_tasks.discard)

    async def _loop(self) -> None:
        self.running = True
        try:
            while True:
                try:
                    await self.poll_once()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_error = str(exc)
                interval = max(5.0, float(load_settings().get("poll_interval") or 15))
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            pass
        finally:
            self.running = False

    async def sync_chats(self) -> int:
        if self._syncing_chats:
            return 0
        self._syncing_chats = True
        try:
            chats = await lark_cli.list_chats()
            for chat in chats:
                db.upsert_chat(chat)
            bus.publish("chats_updated", {"count": len(chats)})
            return len(chats)
        finally:
            self._syncing_chats = False

    def _should_notify(self, msg: dict, settings: dict) -> bool:
        if not settings.get("notifications_enabled", True):
            return False
        if not msg.get("message_id") or msg.get("sender_type") != "user":
            return False
        me = self.identity.get("openId") or ""
        if me and msg.get("sender_id") == me:
            return False
        msg_type = msg.get("msg_type") or ""
        if msg_type not in NOTIFY_TYPES and msg_type not in INTERACTIVE_TYPES:
            return False
        if not msg.get("content"):
            return False
        if msg_type in INTERACTIVE_TYPES:
            # 卡片消息只保留真人发的；应用/审批卡片不打扰
            if msg.get("sender_type") != "user":
                return False
        scope = settings.get("notify_scope") or "all"
        chat = db.get_chat(msg["chat_id"])
        chat_type = (chat or {}).get("chat_type") or msg.get("chat_type") or ""
        if chat and not chat.get("enabled", 1):
            return False
        if scope == "mention_or_p2p":
            if chat_type == "p2p":
                return True
            text = msg.get("content") or ""
            my_name = self.identity.get("userName") or ""
            return ("@_user_1" in text) or (bool(my_name) and f"@{my_name}" in text) or ("@" + my_name) in text
        return True

    async def poll_once(self, manual: bool = False) -> dict:
        settings = load_settings()
        now = time.time()
        # 留 90 秒重叠窗口，避免搜索延迟/分页导致的漏消息
        start_ts = max(self.cursor - 90 if self.cursor else now - 120, now - 3600 * 6)
        end_ts = now + 20
        messages = await lark_cli.search_messages(_iso(start_ts), _iso(end_ts))
        self.last_fetched = len(messages)

        new_incoming: list[dict] = []
        auto_candidates: list[tuple[dict, str]] = []
        for msg in messages:
            message_id = msg.get("message_id")
            if not message_id:
                continue
            db.touch_chat_last_message(msg["chat_id"], msg["create_time"], msg.get("chat_name") or "")
            if db.message_exists(message_id):
                continue
            chat = db.get_chat(msg["chat_id"]) or {}
            incoming = self._should_notify(msg, settings)
            msg["chat_name"] = chat.get("name") or msg.get("chat_name") or ""
            msg["chat_type"] = chat.get("chat_type") or msg.get("chat_type") or ""
            msg["status"] = "pending"
            msg["notified"] = 1 if incoming else 0
            if not chat.get("chat_type") and msg.get("chat_type"):
                db.upsert_chat({"chat_id": msg["chat_id"], "name": chat.get("name") or "", "chat_type": msg["chat_type"]})
            db.insert_message(msg)
            chat_enabled = True if not chat else bool(chat.get("enabled", 1))
            if chat_enabled and auto_reply.should_trigger(msg, settings, self.identity, msg["chat_type"]):
                auto_candidates.append((msg, msg["chat_type"]))
            if incoming:
                new_incoming.append(msg)

        self.cursor = now
        self.last_poll_at = db.now_iso()
        self.last_error = ""
        for msg in sorted(new_incoming, key=lambda m: m.get("create_ts") or 0):
            payload = dict(msg)
            payload["display_chat_name"] = msg.get("chat_name") or ("单聊" if msg.get("chat_type") == "p2p" else "群聊")
            bus.publish("new_message", payload)
            # 同步弹 Windows 系统通知，浏览器最小化/未打开时也能醒目提醒
            if settings.get("windows_notifications_enabled", True):
                win_notify.notify_new_message(payload)
        for msg, chat_type in sorted(auto_candidates, key=lambda x: x[0].get("create_ts") or 0):
            self._schedule_auto_reply(msg, chat_type)
        if new_incoming:
            bus.publish("inbox_updated", {"new": len(new_incoming)})
        return {
            "fetched": len(messages),
            "new": len(new_incoming),
            "auto": len(auto_candidates),
            "manual": manual,
        }


poller = Poller()
