"""FastAPI 入口：提醒收件箱、会话监听、草稿生成、以用户身份回复。"""
import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import database as db
from . import lark_cli
from . import auto_reply as auto_reply_mod
from .config import ROOT_DIR, load_settings, mask_settings, update_settings
from .draft import generate_draft
from .events import bus
from .harness import HarnessError, api_key_available, resolve_dsh, run_harness
from .poller import poller
from .tools import find_rg

FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
_CONTEXT_CACHE: dict[str, tuple[float, list[dict]]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    await poller.start()
    try:
        yield
    finally:
        await poller.stop()


app = FastAPI(title="Lark 回复助手", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8787", "http://127.0.0.1:8787"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------- Pydantic 请求模型 ----------------

class ChatToggle(BaseModel):
    enabled: bool


class BulkToggle(BaseModel):
    enabled: bool
    chat_type: str | None = None


class MessagePatch(BaseModel):
    status: str


class DraftRequest(BaseModel):
    workdir_id: str | None = None
    workdir_path: str | None = None
    prompt: str | None = None
    database_id: str | None = None
    allow_db: bool = True
    allow_code: bool = False


class SendRequest(BaseModel):
    text: str | None = None


# ---------------- 基础状态 ----------------

@app.get("/api/status")
async def get_status():
    settings = load_settings()
    identity = poller.identity or {}
    if not identity:
        try:
            poller.identity = await lark_cli.get_identity()
            identity = poller.identity
        except Exception as exc:
            identity = {"error": str(exc)}
    harness_cfg = settings.get("harness") or {}
    dsh_available = False
    dsh_error = ""
    try:
        resolve_dsh(settings)
        dsh_available = True
    except HarnessError as exc:
        dsh_error = exc.message
    harness_configured = bool(dsh_available and api_key_available(settings))
    return {
        "identity": identity,
        "me": {"openId": identity.get("openId", ""), "userName": identity.get("userName", "")},
        "poller": {
            "running": poller.running,
            "last_poll_at": poller.last_poll_at,
            "last_error": poller.last_error,
            "last_fetched": poller.last_fetched,
            "cursor": poller.cursor,
        },
        "counts": {
            "pending": db.count_messages(status="pending"),
            "replied": db.count_messages(status="replied"),
            "ignored": db.count_messages(status="ignored"),
            "today": db.count_messages(today_only=True),
        },
        "harness_configured": harness_configured,
        "harness": {
            "configured": harness_configured,
            "dsh_available": dsh_available,
            "dsh_error": dsh_error,
            "key_available": api_key_available(settings),
            "profile": harness_cfg.get("profile") or "lark-headless",
        },
        "llm_configured": harness_configured,
        "auto_reply": auto_reply_mod.auto_reply_state(settings),
        "frontend_built": (FRONTEND_DIST / "index.html").exists(),
        "rg_available": bool(find_rg()),
        "server_time": db.now_iso(),
    }


@app.post("/api/poll-now")
async def poll_now():
    try:
        result = await poller.poll_once(manual=True)
        return {"ok": True, **result}
    except lark_cli.LarkError as exc:
        raise HTTPException(status_code=502, detail=exc.message)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------- 设置 ----------------

@app.get("/api/settings")
async def get_settings():
    return mask_settings(load_settings())


@app.put("/api/settings")
async def put_settings(payload: dict[str, Any]):
    current = load_settings()
    patch = dict(payload or {})
    # 仅允许修改白名单字段
    allowed = {
        "llm", "harness", "poll_interval", "notify_scope", "notifications_enabled", "windows_notifications_enabled", "catchup_minutes",
        "default_prompt", "default_workdir_id", "workdirs", "databases", "default_database_id", "lark_cli_path",
        "auto_reply",
    }
    patch = {k: v for k, v in patch.items() if k in allowed}
    if "auto_reply" in patch:
        base_ar = current.get("auto_reply") or {}
        raw_ar = patch.get("auto_reply") if isinstance(patch.get("auto_reply"), dict) else {}
        try:
            start_hour = max(0, min(23, int(raw_ar.get("start_hour", base_ar.get("start_hour", 18)))))
        except Exception:
            start_hour = 18
        try:
            end_hour = max(0, min(23, int(raw_ar.get("end_hour", base_ar.get("end_hour", 9)))))
        except Exception:
            end_hour = 9
        leave_ranges = []
        raw_ranges = raw_ar.get("leave_ranges", base_ar.get("leave_ranges", []))
        if isinstance(raw_ranges, list):
            for item in raw_ranges:
                if not isinstance(item, dict):
                    continue
                try:
                    start_d = time.strptime(str(item.get("start") or "").strip()[:10], "%Y-%m-%d")
                    end_s = str(item.get("end") or item.get("start") or "").strip()[:10]
                    end_d = time.strptime(end_s, "%Y-%m-%d")
                except Exception:
                    continue
                start_str = time.strftime("%Y-%m-%d", start_d)
                end_str = time.strftime("%Y-%m-%d", end_d)
                if start_str > end_str:
                    start_str, end_str = end_str, start_str
                leave_ranges.append(
                    {
                        "start": start_str,
                        "end": end_str,
                        "note": str(item.get("note") or "").strip()[:50],
                    }
                )
        patch["auto_reply"] = {
            "enabled": bool(raw_ar.get("enabled", base_ar.get("enabled", False))),
            "start_hour": start_hour,
            "end_hour": end_hour,
            "leave_ranges": leave_ranges,
        }
    if "workdirs" in patch and isinstance(patch["workdirs"], list):
        patch["workdirs"] = [
            {"id": str(w.get("id") or f"w{int(time.time() * 1000)}"), "name": str(w.get("name") or ""), "path": str(w.get("path") or "")}
            for w in patch["workdirs"] if isinstance(w, dict) and (w.get("path") or "").strip()
        ]
    if "databases" in patch and isinstance(patch["databases"], list):
        patch["databases"] = [
            {"id": str(d.get("id") or f"d{int(time.time() * 1000)}"), "name": str(d.get("name") or ""), "conf_path": str(d.get("conf_path") or "")}
            for d in patch["databases"] if isinstance(d, dict) and (d.get("conf_path") or "").strip()
        ]
    if "poll_interval" in patch:
        try:
            patch["poll_interval"] = max(5, min(int(patch["poll_interval"]), 300))
        except Exception:
            patch.pop("poll_interval", None)
    saved = update_settings(patch)
    _ = current
    return mask_settings(saved)


@app.post("/api/harness/test")
async def harness_test(payload: dict[str, Any] | None = None):
    """用配置好的 DeepSeek Harness 跑一个最小任务，验证连通性。"""
    settings = load_settings()
    workdirs = settings.get("workdirs") or []
    workdir = ""
    if payload and payload.get("workdir_id"):
        for w in workdirs:
            if w.get("id") == payload.get("workdir_id"):
                workdir = w.get("path") or ""
                break
    if not workdir and workdirs:
        workdir = workdirs[0].get("path") or ""
    if not workdir:
        raise HTTPException(status_code=400, detail="请先在设置中配置至少一个工作目录")
    try:
        result = await run_harness("请只回复：连接成功", workdir)
        return {"ok": True, "reply": (result.get("text") or "")[:50], "model": result.get("model") or ""}
    except HarnessError as exc:
        raise HTTPException(status_code=400, detail=exc.message)


# ---------------- 会话 ----------------

@app.get("/api/chats")
async def get_chats(q: str = ""):
    chats = db.list_chats()
    keyword = q.strip().lower()
    if keyword:
        chats = [c for c in chats if keyword in (c.get("name") or "").lower() or keyword in c["chat_id"].lower()]
    return {"chats": chats, "total": len(chats)}


@app.post("/api/chats/sync")
async def sync_chats():
    try:
        count = await poller.sync_chats()
        return {"ok": True, "count": count}
    except lark_cli.LarkError as exc:
        raise HTTPException(status_code=502, detail=exc.message)


@app.put("/api/chats/{chat_id}")
async def toggle_chat(chat_id: str, body: ChatToggle):
    db.set_chat_enabled(chat_id, body.enabled)
    bus.publish("chats_updated", {})
    return {"ok": True, "chat_id": chat_id, "enabled": body.enabled}


@app.post("/api/chats/bulk")
async def bulk_toggle(body: BulkToggle):
    count = db.set_all_chats_enabled(body.enabled, body.chat_type)
    bus.publish("chats_updated", {})
    return {"ok": True, "updated": count, "enabled": body.enabled}


# ---------------- 消息 ----------------

@app.get("/api/messages")
async def get_messages(
    status: str = Query("", description="pending / replied / ignored / 空表示全部"),
    chat_id: str = "",
    q: str = "",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    items = db.list_messages(status=status, chat_id=chat_id, keyword=q.strip(), limit=limit, offset=offset)
    for item in items:
        item["display_chat_name"] = item.get("display_chat_name") or ("单聊" if item.get("chat_type") == "p2p" else "群聊")
    return {"messages": items, "total": len(items)}


@app.patch("/api/messages/{message_id}")
async def patch_message(message_id: str, body: MessagePatch):
    if body.status not in ("pending", "ignored"):
        raise HTTPException(status_code=400, detail="status 仅支持 pending 或 ignored")
    if not db.get_message(message_id):
        raise HTTPException(status_code=404, detail="消息不存在")
    db.set_message_status(message_id, body.status)
    bus.publish("inbox_updated", {"message_id": message_id})
    return {"ok": True, "message_id": message_id, "status": body.status}


@app.get("/api/messages/{message_id}/context")
async def get_context(message_id: str, limit: int = Query(20, ge=5, le=50), refresh: bool = False):
    msg = db.get_message(message_id)
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    me_id = (poller.identity or {}).get("openId", "")
    cached = _CONTEXT_CACHE.get(msg["chat_id"])
    now = time.time()
    history: list[dict] = []
    error = ""
    if not refresh and cached and now - cached[0] < 20:
        history = cached[1]
    else:
        try:
            history = await lark_cli.chat_history(msg["chat_id"], limit)
        except lark_cli.LarkError as exc:
            # 历史拉取失败不影响当前消息展示
            history = []
            error = exc.message
        if history:
            _CONTEXT_CACHE[msg["chat_id"]] = (now, history)
    if not any(h.get("message_id") == msg["message_id"] for h in history):
        history = history + [
            {
                "message_id": msg["message_id"],
                "chat_id": msg["chat_id"],
                "sender_id": msg["sender_id"],
                "sender_name": msg["sender_name"],
                "sender_type": msg["sender_type"],
                "content": msg["content"],
                "create_time": msg["create_time"],
                "create_ts": msg["create_ts"],
                "msg_type": msg["msg_type"],
            }
        ]
        history.sort(key=lambda h: h.get("create_ts") or 0)
    enriched = []
    for h in history[-limit:]:
        item = dict(h)
        item["is_self"] = bool(me_id and h.get("sender_id") == me_id)
        item["is_trigger"] = h.get("message_id") == msg["message_id"]
        enriched.append(item)
    return {"messages": enriched, "error": error}


def _resolve_workdir(settings: dict, body: DraftRequest) -> tuple[str, str]:
    workdirs = settings.get("workdirs") or []
    if (body.workdir_path or "").strip():
        path = body.workdir_path.strip()
        matched = next((w for w in workdirs if Path(w["path"]) == Path(path)), None)
        return path, matched["id"] if matched else ""
    target_id = body.workdir_id or settings.get("default_workdir_id") or (workdirs[0]["id"] if workdirs else "")
    for w in workdirs:
        if w["id"] == target_id:
            return w["path"], w["id"]
    if workdirs:
        return workdirs[0]["path"], workdirs[0]["id"]
    raise HTTPException(status_code=400, detail="未配置可用工作目录，请先在设置中添加")


def _resolve_db(settings: dict, body: DraftRequest) -> tuple[str | None, str]:
    if not body.allow_db:
        return None, ""
    db_id = body.database_id if body.database_id is not None else (settings.get("default_database_id") or "")
    if db_id in ("", "none", "__none__"):
        return None, ""
    for d in settings.get("databases") or []:
        if d["id"] == db_id:
            return d.get("conf_path") or "", d["id"]
    return None, ""


@app.post("/api/messages/{message_id}/draft")
async def create_draft(message_id: str, body: DraftRequest):
    msg = db.get_message(message_id)
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    settings = load_settings()
    workdir_path, workdir_id = _resolve_workdir(settings, body)
    prompt = (body.prompt or "").strip() or settings.get("default_prompt") or ""
    db_conf_path, db_id = _resolve_db(settings, body)
    if body.allow_db and not db_conf_path:
        db_conf_path = None
    me_id = (poller.identity or {}).get("openId", "")
    if not me_id:
        try:
            poller.identity = await lark_cli.get_identity()
            me_id = poller.identity.get("openId", "")
        except Exception:
            pass

    # 读取最近 20 条聊天历史作为上下文（失败则退回只含当前消息）
    try:
        history = await lark_cli.chat_history(msg["chat_id"], 20)
    except Exception:
        history = []
    if not any(h.get("message_id") == message_id for h in history):
        history.append(
            {
                "message_id": msg["message_id"],
                "sender_id": msg["sender_id"],
                "sender_name": msg["sender_name"],
                "content": msg["content"],
                "create_time": msg["create_time"],
                "create_ts": msg["create_ts"],
            }
        )

    chat = db.get_chat(msg["chat_id"]) or {}
    msg_for_draft = dict(msg)
    msg_for_draft["chat_name"] = chat.get("name") or msg.get("chat_name") or ("单聊" if chat.get("chat_type") == "p2p" else "群聊")
    msg_for_draft["chat_type"] = chat.get("chat_type") or ""

    # 读取会话成员，告诉 Harness 可以 @ 哪些人，发送时据此把 @姓名 转成真实 @ 提醒
    try:
        members = await lark_cli.chat_members(msg["chat_id"])
    except Exception:
        members = []

    try:
        result = await generate_draft(
            message=msg_for_draft,
            history=history,
            workdir=workdir_path,
            prompt=prompt,
            db_conf_path=db_conf_path if body.allow_db else None,
            allow_db=bool(body.allow_db and db_conf_path),
            allow_code=bool(body.allow_code),
            me_id=me_id,
            members=members,
        )
    except HarnessError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"生成失败：{exc}")

    draft_id = db.insert_draft(
        {
            "message_id": message_id,
            "workdir": workdir_path,
            "prompt": prompt,
            "database_id": db_id,
            "allow_db": 1 if (body.allow_db and db_conf_path) else 0,
            "allow_code": int(bool(body.allow_code)),
            "text": result["text"],
            "trace": json.dumps(result.get("trace") or [], ensure_ascii=False),
            "llm_model": result.get("model") or "",
        }
    )
    draft = db.get_draft(draft_id)
    draft["trace"] = result.get("trace") or []
    return draft


@app.get("/api/messages/{message_id}/drafts")
async def get_drafts(message_id: str):
    drafts = db.list_drafts(message_id)
    for d in drafts:
        try:
            d["trace"] = json.loads(d.get("trace") or "[]")
        except Exception:
            d["trace"] = []
    return {"drafts": drafts}


@app.post("/api/drafts/{draft_id}/send")
async def send_draft(draft_id: int, body: SendRequest):
    draft = db.get_draft(draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="草稿不存在")
    if draft.get("sent_at"):
        raise HTTPException(status_code=400, detail="该草稿已发送过，请重新生成草稿")
    text = (body.text if body.text is not None else draft.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="回复内容为空")
    msg = db.get_message(draft["message_id"])
    if not msg:
        raise HTTPException(status_code=404, detail="原消息不存在")
    # 把文本里的 @姓名 转成飞书真实 @ 标签，确保发送后对方真的收到 @ 提醒
    members: list[dict] = []
    if "@" in text:
        try:
            members = await lark_cli.chat_members(msg["chat_id"])
            send_text, mentions = lark_cli.apply_mentions(text, members)
            if "@" in send_text:
                # 还有未匹配到成员的 @ 时刷新一次成员列表再试（可能是新入群成员或改名）
                fresh = await lark_cli.chat_members(msg["chat_id"], refresh=True)
                if fresh:
                    send_text, mentions = lark_cli.apply_mentions(text, fresh)
        except Exception:
            send_text, mentions = text, []
    else:
        send_text, mentions = text, []
    try:
        result = await lark_cli.reply_message(msg["message_id"], send_text)
    except lark_cli.LarkError as exc:
        raise HTTPException(status_code=502, detail=exc.message)
    db.mark_draft_sent(draft_id, text)
    db.set_message_status(msg["message_id"], "replied")
    bus.publish("inbox_updated", {"message_id": msg["message_id"]})
    return {
        "ok": True,
        "draft_id": draft_id,
        "message_id": msg["message_id"],
        "mentions": mentions,
        "unresolved_mentions": lark_cli.find_unresolved_mentions(send_text),
        "result": result,
    }


# ---------------- SSE ----------------

@app.get("/api/events")
async def sse_events(request: Request):
    queue = bus.subscribe()

    async def generator():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                    yield bus.encode(item)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ---------------- 静态前端 ----------------

if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/{full_path:path}")
async def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        return JSONResponse(
            {"detail": "前端尚未构建，请在 frontend 目录执行 npm install && npm run build"},
            status_code=503,
        )
    target = (FRONTEND_DIST / full_path).resolve()
    try:
        target.relative_to(FRONTEND_DIST.resolve())
        if full_path and target.is_file():
            return FileResponse(str(target))
    except ValueError:
        pass
    return FileResponse(str(index))
