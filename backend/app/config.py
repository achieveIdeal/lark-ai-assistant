"""全局配置：读写 data/settings.json，带默认值深合并。"""
import copy
import json
import threading
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA_DIR / "settings.json"

DEFAULT_SETTINGS = {
    "llm": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "temperature": 0.3,
        "max_tokens": 1500,
        "max_tool_rounds": 12,
    },
    "poll_interval": 15,
    "notify_scope": "all",  # all | mention_or_p2p
    "notifications_enabled": True,
    # Windows 系统气泡通知（Windows.UI.Notifications Toast）
    "windows_notifications_enabled": True,
    "catchup_minutes": 0,
    # 自动介入回复：下班后 / 请假期间，私聊或 @我 的消息自动生成并发送回复
    "auto_reply": {
        "enabled": False,
        "start_hour": 18,
        "end_hour": 9,
        "leave_ranges": [],
    },
    "default_prompt": (
        "请先结合聊天上下文判断对方的问题和真实诉求，再检索相关业务代码（必要时只读查询数据库），"
        "用业务语言帮我回复。回复要简洁、专业、像我在 Lark 里说话；不要出现代码、字段名或技术细节。"
    ),
    "default_workdir_id": "odoo17",
    "workdirs": [
        {"id": "odoo17", "name": "Odoo 17 全工作区", "path": "d:\\Projects\\odoo17.0"},
        {"id": "eu", "name": "EU 自研模块 (Eu-Tenways)", "path": "d:\\Projects\\odoo17.0\\Eu-Tenways"},
        {"id": "uk", "name": "UK 自研模块 (Uk-Tenways)", "path": "d:\\Projects\\odoo17.0\\Uk-Tenways"},
    ],
    "databases": [
        {"id": "eu", "name": "EU (odoo.conf)", "conf_path": "d:\\Projects\\odoo17.0\\odoo.conf"},
        {"id": "uk", "name": "UK (odoo-uk.conf)", "conf_path": "d:\\Projects\\odoo17.0\\odoo-uk.conf"},
    ],
    "default_database_id": "eu",
    "lark_cli_path": "",
    # DeepSeek Harness (dsh headless) 配置
    "harness": {
        # lark-headless 为本项目专用 profile：启用本机 dsh 已保存的账号登录，无需另配 API Key
        "profile": "lark-headless",
        "permission_mode": "workspace-write",
        "approval_policy": "never",
        "timeout": 900,
        "api_key": "",
        "dsh_path": "",
    },
}

_lock = threading.RLock()


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_settings() -> dict:
    with _lock:
        if SETTINGS_FILE.exists():
            try:
                raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except Exception:
                raw = {}
            return _deep_merge(DEFAULT_SETTINGS, raw)
        return copy.deepcopy(DEFAULT_SETTINGS)


def save_settings(data: dict) -> dict:
    with _lock:
        merged = _deep_merge(DEFAULT_SETTINGS, data)
        SETTINGS_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        return merged


def update_settings(patch: dict) -> dict:
    """局部更新；api_key 为空或带掩码时保持原值。"""
    with _lock:
        current = load_settings()
        patch = copy.deepcopy(patch or {})
        for section in ("llm", "harness"):
            sec_patch = patch.get(section)
            if isinstance(sec_patch, dict):
                key = sec_patch.get("api_key")
                if key is None or key == "" or "***" in str(key):
                    sec_patch.pop("api_key", None)
                if sec_patch.get("clear_api_key"):
                    current[section]["api_key"] = ""
                    sec_patch.pop("clear_api_key", None)
                    sec_patch.pop("api_key", None)
        return save_settings(_deep_merge(current, patch))


def mask_settings(settings: dict) -> dict:
    """返回给前端的配置：密钥做掩码。"""
    out = copy.deepcopy(settings)
    key = out.get("llm", {}).get("api_key", "")
    out["llm"].pop("api_key", None)
    out["llm"]["has_api_key"] = bool(key)
    out["llm"]["api_key_masked"] = (key[:4] + "***" + key[-3:]) if len(key) > 8 else ("***" if key else "")
    harness = out.setdefault("harness", {})
    hkey = harness.get("api_key", "")
    harness.pop("api_key", None)
    harness["has_api_key"] = bool(hkey)
    harness["api_key_masked"] = (hkey[:4] + "***" + hkey[-3:]) if len(hkey) > 8 else ("***" if hkey else "")
    return out
