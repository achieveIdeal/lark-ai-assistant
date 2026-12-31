"""检索工具：只读检索工作目录代码 + 只读查询 Odoo 数据库。"""
import asyncio
import os
import re
import shutil
from pathlib import Path

import psycopg2

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

CODE_EXTENSIONS = {
    ".py", ".xml", ".js", ".json", ".csv", ".md", ".txt", ".yml", ".yaml",
    ".html", ".css", ".scss", ".sql", ".sh", ".bat", ".ps1",
}
DEFAULT_GLOBS = ["*.py", "*.xml", "*.js", "*.csv", "*.md", "*.txt", "*.yml", "*.yaml"]
DEFAULT_EXCLUDES = [
    "!node_modules", "!.git", "!__pycache__", "!.venv", "!dist", "!build",
    "!migration-diff", "!*.po", "!*.pot", "!*.min.js", "!package-lock.json",
]
SKIP_DIRS = {
    "node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build",
    ".idea", ".vscode", "migration-diff", ".dsh-vision-toolkit", "doubao-drawing",
}

FORBIDDEN_SQL = (
    "insert", "update", "delete", "drop", "alter", "truncate", "create", "grant", "revoke",
    "copy", "call", "vacuum", "merge", "refresh", "reindex", "cluster", "listen", "notify",
    "lock", "dblink", "prepare", "execute", "begin", "commit", "rollback", "set",
)


class ToolError(Exception):
    pass


def find_rg() -> str | None:
    env_path = os.environ.get("RG_PATH", "").strip()
    if env_path and os.path.exists(env_path):
        return env_path
    found = shutil.which("rg")
    if found:
        return found
    candidates = [
        r"C:\Program Files\cursor\resources\app\node_modules\@vscode\ripgrep\bin\rg.exe",
        r"C:\Program Files\Microsoft VS Code\resources\app\node_modules\@vscode\ripgrep\bin\rg.exe",
        "/usr/local/bin/rg",
        "/usr/bin/rg",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def parse_odoo_conf(conf_path: str) -> dict:
    """解析 odoo.conf 的数据库连接信息。"""
    path = Path(conf_path)
    if not path.exists():
        raise ToolError(f"数据库配置文件不存在：{conf_path}")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(";") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    db_name = values.get("db_name") or ""
    if "," in db_name:
        db_name = db_name.split(",")[0].strip()
    if not db_name:
        raise ToolError(f"配置文件缺少 db_name：{conf_path}")
    return {
        "host": values.get("db_host") or "127.0.0.1",
        "port": int(values.get("db_port") or 5432),
        "user": values.get("db_user") or "odoo",
        "password": values.get("db_password") or "",
        "dbname": db_name,
    }


def validate_readonly_sql(sql: str) -> str:
    """只允许单条 SELECT/WITH 查询，拒绝任何写操作关键字。"""
    text = (sql or "").strip()
    if not text:
        raise ToolError("SQL 为空")
    cleaned = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    cleaned = re.sub(r"--[^\n]*", " ", cleaned)
    cleaned = cleaned.strip().rstrip(";").strip()
    if not cleaned:
        raise ToolError("SQL 为空")
    if ";" in cleaned:
        raise ToolError("只允许执行单条查询语句")
    if not re.match(r"(?is)^(select|with)\b", cleaned):
        raise ToolError("只允许 SELECT / WITH 只读查询")
    masked = re.sub(r"'(?:''|[^'])*'", "''", cleaned)
    lowered = masked.lower()
    for word in FORBIDDEN_SQL:
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            raise ToolError(f"检测到禁止的 SQL 关键字：{word}")
    return cleaned


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...（已截断，共 {len(text)} 字符）"


class ToolExecutor:
    """绑定一次草稿生成的工作目录和数据库。"""

    def __init__(self, workdir: str, db_conf_path: str | None = None) -> None:
        root = Path(workdir).expanduser()
        if not root.exists() or not root.is_dir():
            raise ToolError(f"工作目录不存在：{workdir}")
        self.workdir = root.resolve()
        self.db_conf_path = db_conf_path
        self.trace: list[dict] = []

    # ---------- 路径安全 ----------
    def _resolve(self, rel: str = "") -> Path:
        rel = (rel or "").strip().replace("\\", "/")
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
            raise ToolError("只允许使用工作目录内的相对路径")
        target = (self.workdir / rel).resolve()
        try:
            target.relative_to(self.workdir)
        except ValueError:
            raise ToolError("路径超出所选工作目录")
        return target

    # ---------- 工具实现 ----------
    async def search_code(self, pattern: str, path: str = "", glob: str = "") -> str:
        if not (pattern or "").strip():
            raise ToolError("pattern 不能为空")
        target = self._resolve(path)
        if not target.exists():
            raise ToolError(f"路径不存在：{path}")
        rg = find_rg()
        if rg:
            args = [
                rg, "--line-number", "--no-heading", "--color", "never",
                "--max-count", "5", "--max-columns", "240", "--max-columns-preview",
                "--regexp", pattern,
            ]
            if glob:
                args += ["-g", glob]
            else:
                for g in DEFAULT_GLOBS:
                    args += ["-g", g]
            for g in DEFAULT_EXCLUDES:
                args += ["-g", g]
            args.append(str(target))
            try:
                out = await self._run_rg(rg, args)
            except ToolError:
                # 正则语法非法时退回字面量搜索
                fb_args = [
                    rg, "--line-number", "--no-heading", "--color", "never",
                    "--max-count", "5", "--max-columns", "240", "--max-columns-preview",
                    "--fixed-strings", pattern,
                ]
                if glob:
                    fb_args += ["-g", glob]
                else:
                    for g in DEFAULT_GLOBS:
                        fb_args += ["-g", g]
                for g in DEFAULT_EXCLUDES:
                    fb_args += ["-g", g]
                fb_args.append(str(target))
                out = await self._run_rg(rg, fb_args)
            if not out.strip():
                return "未找到匹配结果。可尝试换关键词（中英文业务词、模型名、字段名）。"
            lines = out.splitlines()
            header = f"命中 {len(lines)} 行（最多展示前 80 行）：\n"
            return _clip(header + "\n".join(lines[:80]), 7500)
        return await asyncio.to_thread(self._search_code_python, pattern, target, glob)

    async def _run_rg(self, rg: str, args: list[str]) -> str:
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as exc:
            raise ToolError(f"启动 rg 失败：{exc}")
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=25)
        except asyncio.TimeoutError:
            proc.kill()
            raise ToolError("代码搜索超时（25s），请缩小路径或使用更精确的关键词")
        out = out_b.decode("utf-8", errors="replace")
        err = err_b.decode("utf-8", errors="replace")
        if proc.returncode not in (0, 1):
            raise ToolError(err.strip()[:300] or "rg 搜索失败")
        return out

    def _search_code_python(self, pattern: str, target: Path, glob: str) -> str:
        try:
            regex = re.compile(pattern, re.I)
        except re.error:
            regex = re.compile(re.escape(pattern), re.I)
        hits: list[str] = []
        files = [target] if target.is_file() else target.rglob("*")
        for path in files:
            if not path.is_file() or path.suffix.lower() not in CODE_EXTENSIONS:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    rel = path.relative_to(self.workdir).as_posix()
                    hits.append(f"{rel}:{idx}:{line.strip()[:220]}")
                    if len(hits) >= 80:
                        break
            if len(hits) >= 80:
                break
        if not hits:
            return "未找到匹配结果。"
        return _clip("\n".join(hits), 7500)

    async def read_file(self, path: str, start_line: int = 1, end_line: int = 200) -> str:
        target = await asyncio.to_thread(self._resolve, path)
        if not target.is_file():
            raise ToolError(f"文件不存在：{path}")
        if target.stat().st_size > 3_000_000:
            raise ToolError("文件过大，请改用 search_code 定位片段")

        def _read() -> str:
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            total = len(lines)
            start = max(1, int(start_line or 1))
            end = min(total, int(end_line or start + 199), start + 399)
            chunk = [f"{i}| {lines[i - 1]}" for i in range(start, end + 1)]
            return _clip(f"{path}（共 {total} 行，显示 {start}-{end}）：\n" + "\n".join(chunk), 8000)

        return await asyncio.to_thread(_read)

    async def list_dir(self, path: str = "") -> str:
        target = await asyncio.to_thread(self._resolve, path)
        if not target.is_dir():
            raise ToolError(f"目录不存在：{path}")

        def _list() -> str:
            entries = []
            for item in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
                if item.name in SKIP_DIRS:
                    continue
                entries.append(item.name + ("/" if item.is_dir() else ""))
                if len(entries) >= 200:
                    entries.append("...（更多条目已省略）")
                    break
            rel = target.relative_to(self.workdir).as_posix() or "."
            return _clip(f"目录 {rel}：\n" + ("\n".join(entries) if entries else "(空)"), 5000)

        return await asyncio.to_thread(_list)

    async def find_files(self, pattern: str) -> str:
        if not (pattern or "").strip():
            raise ToolError("pattern 不能为空")
        rg = find_rg()
        if rg:
            args = [rg, "--files", "-g", pattern]
            for g in DEFAULT_EXCLUDES:
                args += ["-g", g]
            args.append(str(self.workdir))
            try:
                out = await self._run_rg(rg, args)
            except ToolError:
                out = ""
            lines = [l for l in out.splitlines() if l.strip()]
            if not lines:
                return "未找到匹配文件。"
            rels = []
            for line in lines[:100]:
                try:
                    rels.append(Path(line).resolve().relative_to(self.workdir).as_posix())
                except Exception:
                    rels.append(line)
            return _clip("\n".join(rels), 6000)
        return await asyncio.to_thread(self._find_files_python, pattern)

    def _find_files_python(self, pattern: str) -> str:
        import fnmatch
        hits = []
        for path in self.workdir.rglob("*"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.is_file() and (fnmatch.fnmatch(path.name, pattern) or fnmatch.fnmatch(path.as_posix(), pattern)):
                hits.append(path.relative_to(self.workdir).as_posix())
                if len(hits) >= 100:
                    break
        return _clip("\n".join(hits), 6000) if hits else "未找到匹配文件。"

    async def sql_query(self, sql: str) -> str:
        if not self.db_conf_path:
            raise ToolError("本次未授权查询数据库")
        return await asyncio.to_thread(self._sql_query_sync, sql)

    def _sql_query_sync(self, sql: str) -> str:
        cleaned = validate_readonly_sql(sql)
        conf = parse_odoo_conf(self.db_conf_path)
        wrapped = f"SELECT * FROM ({cleaned}) AS _ro_sub LIMIT 101"
        try:
            conn = psycopg2.connect(
                host=conf["host"], port=conf["port"], user=conf["user"], password=conf["password"],
                dbname=conf["dbname"], connect_timeout=8, options="-c statement_timeout=8000",
            )
        except Exception as exc:
            raise ToolError(f"连接数据库失败（{conf['host']}:{conf['port']}/{conf['dbname']}）：{exc}")
        try:
            conn.set_session(readonly=True, autocommit=True)
            with conn.cursor() as cur:
                cur.execute(wrapped)
                columns = [d[0] for d in cur.description or []]
                rows = cur.fetchmany(101)
            if not rows:
                return f"（查询成功，无数据；列：{', '.join(columns)}）"
            truncated = len(rows) > 100
            rows = rows[:100]

            def _fmt(value) -> str:
                if value is None:
                    return "NULL"
                s = str(value).replace("\n", " ").replace("|", "/")
                return s if len(s) <= 120 else s[:120] + "…"

            lines = [" | ".join(columns), "-" * 40]
            for row in rows:
                lines.append(" | ".join(_fmt(v) for v in row))
            text = "\n".join(lines)
            if truncated:
                text += "\n...（结果超过 100 行，已截断）"
            return _clip(text, 8000)
        except Exception as exc:
            raise ToolError(f"SQL 执行失败：{exc}")
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ---------- 入口 ----------
    async def execute(self, name: str, args: dict) -> str:
        try:
            if name == "search_code":
                result = await self.search_code(args.get("pattern", ""), args.get("path", ""), args.get("glob", ""))
            elif name == "read_file":
                result = await self.read_file(args.get("path", ""), args.get("start_line", 1), args.get("end_line", 200))
            elif name == "list_dir":
                result = await self.list_dir(args.get("path", ""))
            elif name == "find_files":
                result = await self.find_files(args.get("pattern", ""))
            elif name == "sql_query":
                result = await self.sql_query(args.get("sql", ""))
            else:
                raise ToolError(f"未知工具：{name}")
        except ToolError as exc:
            result = f"[工具错误] {exc}"
        except Exception as exc:
            result = f"[工具异常] {exc}"
        return result


def tool_schemas(allow_db: bool) -> list[dict]:
    tools = [
        {
            "type": "function",
            "function": {
                "name": "search_code",
                "description": (
                    "在所选工作目录中按关键词搜索代码/配置（默认只搜 py/xml/js/csv/json/md 等文本文件，最多返回命中行）。"
                    "建议先用中文业务词或英文关键标识宽泛搜索，再针对文件细看。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string", "description": "搜索关键词（支持正则）"},
                        "path": {"type": "string", "description": "工作目录内的相对路径，可限定到某个模块目录，留空表示整个工作目录"},
                        "glob": {"type": "string", "description": "可选，文件名过滤，如 *.py"},
                    },
                    "required": ["pattern"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "读取工作目录内某个文件指定行范围的源码（带行号）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "工作目录内的相对文件路径"},
                        "start_line": {"type": "integer", "description": "起始行号，从 1 开始"},
                        "end_line": {"type": "integer", "description": "结束行号"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_dir",
                "description": "列出工作目录内某个目录下的文件和子目录。",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "相对目录路径，留空表示工作目录根"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "find_files",
                "description": "按文件名模式（如 *sale*.py 或 *account*.xml）查找工作目录内的文件。",
                "parameters": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string", "description": "文件名 glob 模式"}},
                    "required": ["pattern"],
                },
            },
        },
    ]
    if allow_db:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "sql_query",
                    "description": (
                        "只读查询当前业务数据库（PostgreSQL，Odoo 数据库），仅支持单条 SELECT/WITH 语句，最多返回 100 行。"
                        "仅在需要核实具体业务数据（单号、状态、金额、数量、客户、产品等）时使用；"
                        "Odoo 常用表：sale_order, sale_order_line, purchase_order, account_move, account_move_line, "
                        "stock_picking, stock_move, stock_move_line, stock_quant, res_partner, product_product, product_template, "
                        "sale_order_state 等字段可用 information_schema 或直接查询少量样本。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {"sql": {"type": "string", "description": "单条只读 SELECT 查询"}},
                        "required": ["sql"],
                    },
                },
            }
        )
    return tools
