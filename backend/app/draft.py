"""回复草稿生成：把最近 20 条聊天记录 + 工作目录 + 提示词交给 DeepSeek Harness，取回业务回复。"""
from datetime import datetime

from .harness import HarnessError, run_harness
from .tools import ToolError, parse_odoo_conf


def format_history(history: list[dict], me_id: str, trigger_id: str, per_char: int = 600) -> str:
    lines = []
    for item in history[-20:]:
        sender = item.get("sender_name") or item.get("sender_id") or "未知"
        if me_id and item.get("sender_id") == me_id:
            sender = f"{sender}（我 / Jason Yi）"
        content = (item.get("content") or "").strip()
        if len(content) > per_char:
            content = content[:per_char] + "…"
        mark = "  ◀◀ 触发消息（需要回复的就是这条）" if item.get("message_id") == trigger_id else ""
        lines.append(f"[{item.get('create_time', '')}] {sender}: {content}{mark}")
    return "\n".join(lines) if lines else "（无历史消息）"


def build_harness_task(
    message: dict,
    history: list[dict],
    workdir: str,
    prompt: str,
    db_conf_path: str | None,
    allow_db: bool,
    allow_code: bool,
    me_id: str = "",
    members: list[dict] | None = None,
) -> tuple[str, dict]:
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M")
    trigger_text = (message.get("content") or "").strip()
    chat_type_text = "单聊" if message.get("chat_type") == "p2p" else "群聊"
    chat_name = message.get("chat_name") or message.get("display_chat_name") or "（未命名会话）"

    member_block = ""
    if members:
        names = [m["name"] for m in members if m.get("name")]
        if names:
            member_block = (
                "\n【当前会话成员（如需在回复里 @ 某人，只能写以下姓名，格式为 @姓名，例如 @"
                + names[0]
                + "；系统发送时会自动转成真实的 @ 提醒）】\n"
                + "、".join(names)
                + "\n注意：不需要 @ 时不要强行 @；不要自己输出 <at ...> 标签或 open_id。\n"
            )

    code_rule = (
        "用户本次允许在回复中使用代码或技术细节，但仍要简洁、可读。"
        if allow_code
        else "除非用户提示词明确允许，最终回复里不要出现任何代码、函数名、字段名、SQL、文件路径等技术细节；要把技术结论转成业务人员能听懂的语言。"
    )

    db_block = ""
    extra_env: dict = {}
    if allow_db and db_conf_path:
        try:
            conf = parse_odoo_conf(db_conf_path)
            db_block = (
                "\n【业务数据库（只读查询授权）】\n"
                "本次允许只读查询 Odoo 业务数据库来核实数据。连接信息（PostgreSQL）：\n"
                f"- host: {conf['host']}\n- port: {conf['port']}\n- dbname: {conf['dbname']}\n"
                f"- user: {conf['user']}\n- password: {conf['password']}\n"
                "可用系统 python + psycopg2 执行只读查询（例如 python -c \"import psycopg2; ...\"），"
                "或使用 psql。环境变量 PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD 已经设置好。\n"
                "严格要求：只允许单条 SELECT / WITH 查询，语句加 LIMIT 100；禁止任何 INSERT/UPDATE/DELETE/DDL；"
                "必要时可用 information_schema 查看表结构。只有问题确实依赖具体数据时才查库。\n"
            )
            extra_env = {
                "PGHOST": conf["host"],
                "PGPORT": str(conf["port"]),
                "PGDATABASE": conf["dbname"],
                "PGUSER": conf["user"],
                "PGPASSWORD": conf["password"],
            }
        except ToolError as exc:
            db_block = f"\n【业务数据库】配置读取失败：{exc}；本次不要查库。\n"
    else:
        db_block = "\n【业务数据库】本次未授权查库，不要连接或查询数据库；如果必须查库才能确认，请在回复里说明需要确认。\n"

    task = f"""你是 Jason Yi（Tenways 的 Odoo 业务/研发负责人）的工作助理。现在需要帮 Jason 回复 Lark 上同事发来的消息。

当前时间：{now_text}
工作目录：{workdir}（进程工作目录已设为该目录，检索业务代码、模块、配置都以此目录为准）

【会话】
{chat_name}（{chat_type_text}）

【触发消息（需要回复的这条）】
{message.get('sender_name') or '对方'}: {trigger_text}

【最近聊天记录（按时间正序，最近 20 条）】
{format_history(history, me_id, message.get('message_id', ''))}

【Jason 的回复要求 / 提示词】
{prompt.strip()}
{member_block}{db_block}
【工作方式与要求】
1. 先通读聊天记录，抓住关键问题：明确对方真正在问什么、需要什么结论或动作（注意区分@别人和@我的内容，只回复需要 Jason 回答的问题）。
2. 理解问题后，结合工作目录里的业务代码、配置和（如已授权）数据库数据做分析核实；不要编造业务规则、数据、单号、金额或结论。
3. 回复约束：{code_rule}
4. 只做只读分析：不要修改、创建、删除工作目录里的任何文件，不要执行会改变系统状态的命令，不要发送任何 Lark 消息；你唯一的产出就是最终回复文本。
5. 回复要简洁、自然、专业，像 Jason 本人在 Lark 里说话，使用与对方提问相同的语言（中文提问用中文回复，英文提问用英文回复）；不要写“回复：”“根据分析”之类前缀，也不要解释你的检索过程。
6. 信息不足或有歧义时，在回复里直接说明需要进一步确认，不要瞎猜。
7. 最终输出就是可以直接发送给对方的回复正文（纯文本，可使用 Lark 支持的简单格式）。
"""
    return task, extra_env


async def generate_draft(
    message: dict,
    history: list[dict],
    workdir: str,
    prompt: str,
    db_conf_path: str | None,
    allow_db: bool,
    allow_code: bool,
    me_id: str = "",
    members: list[dict] | None = None,
) -> dict:
    task, extra_env = build_harness_task(
        message=message,
        history=history,
        workdir=workdir,
        prompt=prompt,
        db_conf_path=db_conf_path,
        allow_db=allow_db,
        allow_code=allow_code,
        me_id=me_id,
        members=members,
    )
    result = await run_harness(task, workdir, extra_env=extra_env)
    return {
        "text": result["text"],
        "trace": result.get("trace") or [],
        "model": result.get("model") or "deepseek-harness",
        "session_id": result.get("session_id") or "",
    }


__all__ = ["generate_draft", "build_harness_task", "format_history", "HarnessError"]
