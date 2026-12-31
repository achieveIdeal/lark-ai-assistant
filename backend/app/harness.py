"""DeepSeek Harness（dsh headless）调用封装。"""
import asyncio
import json
import os
import shutil
import time
from pathlib import Path

from .config import load_settings

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class HarnessError(Exception):
    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.detail = detail


def _npmpkg_dsh_bin() -> Path | None:
    """定位 npm 全局安装的 @deepseek-ai/dsh 入口脚本。"""
    candidates = []
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidates.append(Path(appdata) / "npm" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js")
    else:
        for prefix in ("/usr/local/lib/node_modules", "/usr/lib/node_modules", str(Path.home() / ".npm-global/lib/node_modules")):
            candidates.append(Path(prefix) / "@deepseek-ai" / "dsh" / "lib" / "bin.js")
    for path in candidates:
        if path.exists():
            return path
    return None


def resolve_dsh(settings: dict | None = None) -> list[str]:
    """返回启动 dsh 的命令前缀。"""
    settings = settings or load_settings()
    harness = settings.get("harness") or {}
    configured = (harness.get("dsh_path") or "").strip()
    if configured:
        p = Path(configured)
        if not p.exists():
            raise HarnessError(f"配置的 dsh 路径不存在：{configured}")
        if p.suffix.lower() in (".js", ".cjs", ".mjs"):
            node = shutil.which("node") or "node"
            return [node, str(p)]
        if p.suffix.lower() in (".cmd", ".bat"):
            return ["cmd", "/c", str(p)]
        return [str(p)]
    bin_js = _npmpkg_dsh_bin()
    if bin_js:
        node = shutil.which("node") or "node"
        return [node, str(bin_js)]
    found = shutil.which("dsh")
    if found:
        if found.lower().endswith((".cmd", ".bat")):
            return ["cmd", "/c", found]
        return [found]
    raise HarnessError("未找到 dsh（DeepSeek Harness CLI），请先安装 @deepseek-ai/dsh 或在设置中填写 dsh 路径")


def _read_env_key_from_file(path: Path) -> str:
    try:
        if not path.exists():
            return ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == "DEEPSEEK_API_KEY":
                return value.strip().strip('"').strip("'")
    except Exception:
        return ""
    return ""


def _dsh_profile_dir(profile: str) -> Path:
    dsh_home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    return dsh_home / "profiles" / profile


def api_key_available(settings: dict | None = None) -> bool:
    settings = settings or load_settings()
    harness = settings.get("harness") or {}
    # lark-headless profile 使用本机 dsh 已保存的账号授权，不需要单独提供 API Key
    profile = (harness.get("profile") or "lark-headless").strip()
    if profile == "lark-headless" and _dsh_profile_dir(profile).exists():
        return True
    if (harness.get("api_key") or "").strip():
        return True
    if (os.environ.get("DEEPSEEK_API_KEY") or "").strip():
        return True
    dsh_home = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh"))
    if _read_env_key_from_file(dsh_home / ".env"):
        return True
    return False


def _parse_events(stdout_text: str) -> dict:
    session_id = ""
    final_event: dict | None = None
    error_event: dict | None = None
    pending: dict[str, dict] = {}
    trace: list[dict] = []
    texts: list[str] = []
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        etype = event.get("type")
        if etype == "session":
            session_id = event.get("sessionId") or ""
        elif etype == "tool_call":
            item = {
                "call_id": event.get("callId") or "",
                "tool": event.get("tool") or "",
                "args": event.get("input") if isinstance(event.get("input"), dict) else {"input": event.get("input")},
                "started": time.monotonic(),
                "duration_ms": 0,
                "result_preview": "",
                "result_empty": False,
            }
            pending[item["call_id"]] = item
            trace.append(item)
        elif etype == "tool_result":
            call_id = event.get("callId") or ""
            item = pending.pop(call_id, None)
            if item is None:
                item = {"call_id": call_id, "tool": "", "args": {}, "duration_ms": 0, "result_preview": "", "result_empty": False}
                trace.append(item)
            item["duration_ms"] = int((time.monotonic() - item["started"]) * 1000)
            result = event.get("result")
            if not isinstance(result, str):
                try:
                    result = json.dumps(result, ensure_ascii=False)
                except Exception:
                    result = str(result)
            error = event.get("error")
            if isinstance(error, dict):
                result = (result or "") + f"\n[错误] {error.get('code') or ''} {error.get('reason') or error.get('message') or ''}"
            item["result_preview"] = (result or "")[:800]
            item["result_empty"] = (event.get("status") == "error") or not (result or "").strip()
        elif etype == "text":
            t = event.get("text")
            if isinstance(t, str) and t.strip():
                texts.append(t)
        elif etype == "final":
            final_event = event
        elif etype == "error":
            error_event = event

    cleaned_trace = []
    for item in trace:
        cleaned_trace.append(
            {
                "round": 0,
                "tool": item.get("tool") or "tool",
                "args": item.get("args") or {},
                "duration_ms": item.get("duration_ms") or 0,
                "result_preview": item.get("result_preview") or "",
                "result_empty": bool(item.get("result_empty")),
            }
        )
    return {
        "session_id": session_id,
        "final": final_event,
        "error": error_event,
        "trace": cleaned_trace,
        "texts": texts,
    }


async def run_harness(task_text: str, workdir: str, extra_env: dict | None = None) -> dict:
    """以所选工作目录为 cwd 运行一次 dsh headless，返回最终文本与工具轨迹。"""
    settings = load_settings()
    harness = settings.get("harness") or {}
    if not task_text.strip():
        raise HarnessError("任务内容为空")
    root = Path(workdir).expanduser()
    if not root.exists() or not root.is_dir():
        raise HarnessError(f"工作目录不存在：{workdir}")

    cmd = resolve_dsh(settings)
    profile = (harness.get("profile") or "lark-headless").strip()
    permission_mode = (harness.get("permission_mode") or "workspace-write").strip()
    approval_policy = (harness.get("approval_policy") or "never").strip()
    timeout = max(30, int(harness.get("timeout") or 900))

    args = cmd + ["--profile", profile, "--json"]
    if permission_mode:
        args += ["--permission-mode", permission_mode]
    if approval_policy:
        args += ["--approval-policy", approval_policy]
    args.append("-")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    key = (harness.get("api_key") or "").strip()
    if key:
        env["DEEPSEEK_API_KEY"] = key
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items() if v is not None})

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(root),
            env=env,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        raise HarnessError(f"启动 deepseek harness 失败：{exc}")

    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(task_text.encode("utf-8")), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        raise HarnessError(f"deepseek harness 执行超时（{timeout} 秒），可在设置中调大超时时间或简化提示词")

    stdout_text = out_b.decode("utf-8", errors="replace")
    stderr_text = err_b.decode("utf-8", errors="replace").strip()
    parsed = _parse_events(stdout_text)
    final = parsed.get("final") or {}
    error = parsed.get("error") or {}
    reason = final.get("reason") if isinstance(final.get("reason"), dict) else {}
    reason_kind = reason.get("kind") or ""
    reason_error = reason.get("error") if isinstance(reason.get("error"), dict) else {}

    if proc.returncode != 0 or reason_kind != "completed":
        message = ""
        if reason_error.get("message"):
            message = str(reason_error["message"])
        elif error.get("message"):
            message = str(error["message"])
        elif stderr_text:
            # 取最后一行 dsh: 诊断
            lines = [l.strip() for l in stderr_text.splitlines() if l.strip()]
            message = lines[-1] if lines else ""
        if "MISSING_CREDENTIAL" in stdout_text or "no API key for provider" in message:
            message = "DeepSeek Harness 缺少 API Key：请在设置中填写 DeepSeek API Key，或设置环境变量 DEEPSEEK_API_KEY"
        elif "AUTO_REVIEW" in message:
            message = f"deepseek harness 拒绝了需要人工审批的操作：{message}"
        raise HarnessError(message or f"deepseek harness 运行失败（退出码 {proc.returncode}）", detail=(stderr_text + "\n" + stdout_text)[-2000:])

    text = (final.get("text") or "").strip()
    if not text:
        texts = parsed.get("texts") or []
        text = (texts[-1] if texts else "").strip()
    if not text:
        raise HarnessError("deepseek harness 未返回最终回复内容，请重试")

    return {
        "text": text,
        "trace": parsed.get("trace") or [],
        "session_id": parsed.get("session_id") or "",
        "model": f"deepseek-harness/{profile}",
    }
