#!/usr/bin/env python3
# 单词记录本后端：零依赖（Python 标准库 + SQLite），多用户版
# - 数据文件：$DATA_DIR/words.db（compose 里挂到 NAS 的 ./data 文件夹）
# - 多用户：首个注册账号自动成为管理员；也可用环境变量 ADMIN_USERNAME/ADMIN_PASSWORD 预置管理员。
#   之后每人注册自己的账号，单词、复习进度、AI 设置互不可见。
# - 智能短文：每用户可配 OpenAI 兼容 API（地址/模型/Key），用自己的生词生成 A2 短文。
#   API Key 只存在服务器数据库里，接口永不回传明文；请保护好 data 文件夹，不要把服务暴露到公网。
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", "8765"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
PUBLIC_DIR = Path(__file__).resolve().parent / "public"
DB_PATH = DATA_DIR / "words.db"
LOCK = threading.Lock()
SESSION_DAYS = int(os.environ.get("SESSION_DAYS", "30"))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").lower() in ("1", "true", "yes")

COLUMNS = ["word", "meaning", "example", "tag", "phonetic", "mastered",
           "interval_days", "ease", "repetitions", "due_at"]
USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fff-]{2,32}$")
LOGIN_FAILS = {}  # (ip, username) -> [count, locked_until]

# 内置离线词库（ECDICT 精简版，约 4.1 万词，见 tools/build_dict.py）
DICT_PATH = Path(__file__).resolve().parent / "dict.json.gz"
_DICT = None


def load_dict():
    global _DICT
    if _DICT is None:
        try:
            rows = json.loads(gzip.decompress(DICT_PATH.read_bytes()))
            _DICT = {r[0]: r for r in rows}
        except Exception:
            _DICT = {}
    return _DICT


def dict_lookup(word):
    d = load_dict()
    w = word.strip().lower()
    candidates = [w]
    if w.endswith("ies") and len(w) > 3:
        candidates.append(w[:-3] + "y")
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) > len(suf) + 2:
            base = w[:-len(suf)]
            candidates += [base, base + "e"]
            if len(base) >= 2 and base[-1] == base[-2]:
                candidates.append(base[:-1])
    for c in candidates:
        if c in d:
            r = d[c]
            return {"word": r[0], "phonetic": r[1], "meaning": r[2],
                    "tags": r[3], "frq": r[4],
                    "definition": r[5] if len(r) > 5 else "", "matched": c}
    return None


def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"pbkdf2_sha256$200000${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, AttributeError):
        return False


def init_db():
    with LOCK, connect() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              username TEXT NOT NULL UNIQUE COLLATE NOCASE,
              password_hash TEXT NOT NULL,
              is_admin INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
              token_hash TEXT PRIMARY KEY,
              user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              expires_at TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_settings (
              user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
              ai_base_url TEXT NOT NULL DEFAULT '',
              ai_model TEXT NOT NULL DEFAULT '',
              ai_api_key TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS api_tokens (
              token_hash TEXT PRIMARY KEY,
              user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_settings (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS words (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
              word TEXT NOT NULL,
              meaning TEXT NOT NULL DEFAULT '',
              example TEXT NOT NULL DEFAULT '',
              tag TEXT NOT NULL DEFAULT '',
              phonetic TEXT NOT NULL DEFAULT '',
              mastered INTEGER NOT NULL DEFAULT 0,
              interval_days INTEGER NOT NULL DEFAULT 0,
              ease REAL NOT NULL DEFAULT 2.5,
              repetitions INTEGER NOT NULL DEFAULT 0,
              due_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
        """)
        # 旧版单用户数据库升级：补 user_id 列，旧单词先挂空，首个管理员创建时自动归到他名下
        cols = {r[1] for r in conn.execute("PRAGMA table_info(words)").fetchall()}
        if "user_id" not in cols:
            conn.execute("ALTER TABLE words ADD COLUMN user_id INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS words_user_idx ON words (user_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS words_word_idx ON words (word)")
        conn.execute("CREATE INDEX IF NOT EXISTS words_due_idx ON words (due_at)")
        # 可选：环境变量预置管理员（第一次部署时定义的用户）
        admin_name = os.environ.get("ADMIN_USERNAME", "").strip()
        admin_pass = os.environ.get("ADMIN_PASSWORD", "")
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0 and admin_name and admin_pass:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, is_admin, created_at) VALUES (?, ?, 1, ?)",
                (admin_name, hash_password(admin_pass), now_iso()))
            conn.execute("UPDATE words SET user_id = ? WHERE user_id IS NULL", (cur.lastrowid,))
            print(f"已按环境变量创建管理员账号：{admin_name}", flush=True)
        # 防重复唯一索引：同一用户同一单词（trim + 不分大小写）只能有一条。
        # 存量数据里若已有重复（或旧版未归属数据里有重复），先不建索引，
        # 保证启动不受影响；用户在设置页「清理重复单词」后，下次重启自动建上。
        dup = conn.execute(
            "SELECT 1 FROM words WHERE user_id IS NOT NULL"
            " GROUP BY user_id, lower(trim(word)) HAVING COUNT(*) > 1 LIMIT 1").fetchone()
        legacy_dup = conn.execute(
            "SELECT 1 FROM words WHERE user_id IS NULL"
            " GROUP BY lower(trim(word)) HAVING COUNT(*) > 1 LIMIT 1").fetchone()
        if not dup and not legacy_dup:
            try:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS words_user_word_uniq"
                    " ON words (user_id, lower(trim(word)))")
            except sqlite3.Error as e:
                print(f"防重复索引创建跳过：{e}", flush=True)
        conn.commit()


def registration_open(conn):
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'registration_open'").fetchone()
    if row is not None:
        return row[0] == "1"
    return os.environ.get("ALLOW_REGISTRATION", "1").lower() not in ("0", "false", "no")


def row_to_word(row):
    w = dict(row)
    w.pop("user_id", None)
    w["mastered"] = bool(w["mastered"])
    return w


def user_public(row):
    return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"])}


def clean(data, partial=False):
    out = {}
    for key in COLUMNS:
        if key not in data:
            if not partial:
                out[key] = None
            continue
        val = data[key]
        if key in ("word", "meaning", "example", "tag", "phonetic", "due_at"):
            out[key] = "" if val is None else str(val).strip()
        elif key == "mastered":
            out[key] = 1 if val else 0
        elif key in ("interval_days", "repetitions"):
            try:
                out[key] = int(val)
            except (TypeError, ValueError):
                out[key] = 0
        elif key == "ease":
            try:
                out[key] = float(val)
            except (TypeError, ValueError):
                out[key] = 2.5
    return out


def insert_word(conn, user_id, data):
    fields = clean(data)
    if not fields["word"]:
        return None
    ts = now_iso()
    fields["meaning"] = fields["meaning"] or ""
    fields["example"] = fields["example"] or ""
    fields["tag"] = fields["tag"] or ""
    fields["phonetic"] = fields["phonetic"] or ""
    fields["mastered"] = fields["mastered"] or 0
    fields["interval_days"] = fields["interval_days"] or 0
    fields["ease"] = fields["ease"] if fields["ease"] is not None else 2.5
    fields["repetitions"] = fields["repetitions"] or 0
    fields["due_at"] = fields["due_at"] or ts
    created = str(data.get("created_at") or ts)
    cur = conn.execute(
        "INSERT INTO words (user_id, word, meaning, example, tag, phonetic, mastered,"
        " interval_days, ease, repetitions, due_at, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, fields["word"], fields["meaning"], fields["example"], fields["tag"],
         fields["phonetic"], fields["mastered"], fields["interval_days"],
         fields["ease"], fields["repetitions"], fields["due_at"], created, ts))
    row = conn.execute("SELECT * FROM words WHERE id = ?", (cur.lastrowid,)).fetchone()
    return row_to_word(row)


def find_existing_word(conn, user_id, word, exclude_id=None):
    """同一用户下 trim + 不分大小写匹配已有单词，返回行或 None。"""
    sql = ("SELECT * FROM words WHERE user_id = ? AND lower(trim(word)) = lower(?)")
    params = [user_id, str(word or "").strip()]
    if exclude_id is not None:
        sql += " AND id != ?"
        params.append(exclude_id)
    return conn.execute(sql, params).fetchone()


def dedupe_words(conn, user_id):
    """合并当前用户的重复单词：每组保留复习进度最高的一条
    （repetitions 优先，其次 interval_days，再其次最早创建），
    空字段用其他条目补齐，任一条已掌握则合并后为已掌握。
    返回 (合并组数, 删除条数)。"""
    rows = conn.execute(
        "SELECT * FROM words WHERE user_id = ? ORDER BY id", (user_id,)).fetchall()
    groups = {}
    for r in rows:
        groups.setdefault(r["word"].strip().lower(), []).append(r)
    merged_groups = 0
    removed = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        ranked = sorted(group, key=lambda r: (
            -(r["repetitions"] or 0), -(r["interval_days"] or 0),
            r["created_at"] or "", r["id"]))
        keeper = ranked[0]
        fill = {}
        for field in ("meaning", "example", "phonetic", "tag"):
            value = (keeper[field] or "").strip()
            if not value:
                for other in ranked[1:]:
                    if (other[field] or "").strip():
                        value = other[field]
                        break
            fill[field] = value
        mastered = 1 if any(r["mastered"] for r in group) else 0
        conn.execute(
            "UPDATE words SET meaning = ?, example = ?, phonetic = ?, tag = ?,"
            " mastered = ?, updated_at = ? WHERE id = ?",
            (fill["meaning"], fill["example"], fill["phonetic"], fill["tag"],
             mastered, now_iso(), keeper["id"]))
        for other in ranked[1:]:
            conn.execute("DELETE FROM words WHERE id = ?", (other["id"],))
            removed += 1
        merged_groups += 1
    return merged_groups, removed


# ---------- 链接抓词：抓取网页并提取正文 ----------
FETCH_MAX_BYTES = 2 * 1024 * 1024
FETCH_MAX_CHARS = 30000
_SKIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "noscript",
              "svg", "form", "button", "select", "textarea", "iframe", "object"}


class _ArticleExtractor(HTMLParser):
    """提取页面标题与正文段落：跳过导航/页眉/页脚/脚本等，
    优先 article/main 内的 p/li/blockquote，没有时用全页段落，
    再没有就退化为可见文本。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.in_title = False
        self.skip_depth = 0
        self.article_depth = 0
        self.para_tag = None        # 当前段落标签
        self.para_in_article = False
        self.para_parts = []
        self.article_paras = []
        self.all_paras = []
        self.text_chunks = []       # 退化方案：全部可见文本

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        elif tag in _SKIP_TAGS:
            self.skip_depth += 1
        elif tag in ("article", "main"):
            self.article_depth += 1
        elif tag in ("p", "li", "blockquote") and not self.skip_depth:
            if self.para_tag is None:
                self.para_tag = tag
                self.para_in_article = self.article_depth > 0
                self.para_parts = []
        elif tag == "br" and self.para_tag is not None:
            self.para_parts.append(" ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag in _SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
        elif tag in ("article", "main"):
            self.article_depth = max(0, self.article_depth - 1)
        elif tag == self.para_tag:
            text = " ".join("".join(self.para_parts).split())
            if len(text) >= 2:
                self.all_paras.append(text)
                if self.para_in_article:
                    self.article_paras.append(text)
            self.para_tag = None
            self.para_parts = []

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.skip_depth:
            return
        if self.para_tag is not None:
            self.para_parts.append(data)
        chunk = " ".join(data.split())
        if chunk:
            self.text_chunks.append(chunk)

    def result(self):
        title = " ".join("".join(self.title_parts).split())
        paras = self.article_paras
        if sum(len(p) for p in paras) < 200:
            paras = self.all_paras
        if sum(len(p) for p in paras) < 200 and self.text_chunks:
            paras = self.text_chunks
        deduped = []
        for p in paras:
            if not deduped or deduped[-1] != p:
                deduped.append(p)
        return title, deduped


def _decode_page(raw, content_type):
    charset = ""
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if m:
        charset = m.group(1)
    if not charset:
        head = raw[:4096].decode("ascii", "ignore")
        m = re.search(r"<meta[^>]+charset=[\"']?([\w\-]+)", head, re.I)
        if m:
            charset = m.group(1)
    for enc in [charset, "utf-8", "gb18030"]:
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def fetch_url_text(url, timeout=15):
    """抓取链接并提取正文，返回 {title, text, truncated}；失败抛 ValueError（中文原因）。"""
    url = str(url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("链接格式不对，要以 http:// 或 https:// 开头")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"
                      " (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8",
        "Accept-Language": "en,zh-CN;q=0.8",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type") or ""
            raw = resp.read(FETCH_MAX_BYTES + 1)[:FETCH_MAX_BYTES]
    except urllib.error.HTTPError as e:
        raise ValueError(f"抓取失败：对方服务器返回 HTTP {e.code}"
                         "（页面不存在、需要登录或拒绝访问）")
    except (TimeoutError, ConnectionError) as e:
        raise ValueError(f"抓取超时或连接中断（{e}），对方站点太慢或连不上")
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            raise ValueError("抓取超时（15 秒），对方站点太慢或连不上")
        raise ValueError(f"连不上这个链接：{reason}")
    except (ValueError, OSError) as e:
        raise ValueError(f"抓取失败：{e}")
    ctype = content_type.split(";")[0].strip().lower()
    if ctype and ctype not in ("text/html", "application/xhtml+xml", "text/plain"):
        raise ValueError(f"这个链接不是网页内容（{ctype}），没法提取正文")
    text = _decode_page(raw, content_type)
    if ctype == "text/plain":
        title, paras = "", [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    else:
        parser = _ArticleExtractor()
        try:
            parser.feed(text)
            parser.close()
        except Exception:
            pass
        title, paras = parser.result()
    body = "\n\n".join(paras).strip()
    if not body:
        raise ValueError("没能从这个页面提取到正文，可能需要登录或内容由脚本加载，"
                         "可以手动复制粘贴")
    truncated = len(body) > FETCH_MAX_CHARS
    if truncated:
        body = body[:FETCH_MAX_CHARS].rstrip()
    return {"title": title, "text": body, "truncated": truncated}


def ai_settings(conn, user_id):
    row = conn.execute(
        "SELECT ai_base_url, ai_model, ai_api_key FROM user_settings WHERE user_id = ?",
        (user_id,)).fetchone()
    if row is None:
        return {"ai_base_url": "", "ai_model": "", "ai_api_key": ""}
    return dict(row)


def generate_story(settings, words, level):
    base = settings["ai_base_url"].strip().rstrip("/")
    model = settings["ai_model"].strip()
    if not base or not model:
        raise ValueError("还没配 AI 接口：先在「智能短文设置」里填 API 地址和模型名")
    if not re.match(r"^https?://", base):
        raise ValueError("API 地址要以 http:// 或 https:// 开头")
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    word_list = "\n".join(f"- {w['word']}（{w['meaning']}）" for w in words)
    prompt = (
        f"Write a short English story for a Chinese learner at CEFR {level} level, "
        "150-200 words, simple clear sentences, warm and interesting.\n"
        "Naturally include every target word below at least once, in the sense given, "
        "and wrap each target word in **bold** markdown every time it appears.\n"
        "Format exactly:\n"
        "1) A short title line.\n"
        "2) The story in 2-3 paragraphs.\n"
        "3) A line starting with 中文大意： followed by 2-3 Chinese sentences summarizing the story.\n"
        "4) Three simple comprehension questions in English, numbered 1-3.\n"
        "5) A final line starting with Answers: followed by the three short answers.\n"
        f"Target words:\n{word_list}"
    )
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a friendly English teacher writing graded reading stories."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.7,
        "max_tokens": 1200,
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "WordNotebook/2.0"}
    if settings["ai_api_key"]:
        headers["Authorization"] = "Bearer " + settings["ai_api_key"]
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise ValueError(f"AI 接口返回 {e.code}：{detail}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise ValueError(f"连不上 AI 接口：{e}")
    try:
        return data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("AI 接口返回格式不对，请确认这是 OpenAI 兼容接口（/chat/completions）")


def test_ai_connection(settings):
    """向当前 AI 设置发一个最小请求，区分：成功 / 鉴权失败 / 网络不通 / 其他 HTTP 错误。
    返回结构化 dict 给前端展示；永不回传 Key。"""
    base = settings["ai_base_url"].strip().rstrip("/")
    model = settings["ai_model"].strip()
    if not base or not model:
        return {"ok": False, "kind": "config",
                "message": "还没填 API 地址或模型名，先填好再测。"}
    if not re.match(r"^https?://", base):
        return {"ok": False, "kind": "config",
                "message": "API 地址要以 http:// 或 https:// 开头。"}
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 16,
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "WordNotebook/2.0"}
    if settings["ai_api_key"]:
        headers["Authorization"] = "Bearer " + settings["ai_api_key"]
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = resp.status
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        if e.code in (401, 403):
            return {"ok": False, "kind": "auth", "status": e.code,
                    "message": f"网络是通的，但鉴权失败（HTTP {e.code}）：多半是 API Token 不对、"
                               f"权限不够、Account ID 填错，或该模型需要付费计划。接口返回：{detail}"}
        return {"ok": False, "kind": "http", "status": e.code,
                "message": f"网络是通的，接口返回 HTTP {e.code}"
                           f"（如模型名不对/已停用、免费额度用完）：{detail}"}
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        reason = getattr(e, "reason", e)
        return {"ok": False, "kind": "network",
                "message": f"网络不通：服务器连不上这个地址（{reason}）。"
                           "如果 NAS 不能直连外网，需要给 NAS 配代理，或换能直连的接口。"}
    latency_ms = int((time.time() - started) * 1000)
    try:
        data = json.loads(body)
        data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        return {"ok": False, "kind": "http", "status": status,
                "message": "网络是通的，但返回的不是 OpenAI 兼容格式，请确认 API 地址填对了。"}
    return {"ok": True, "kind": "ok", "status": status, "latency_ms": latency_ms,
            "message": f"连接成功 ✓ 模型 {model} 有响应（{latency_ms} ms）。"}


class Handler(BaseHTTPRequestHandler):
    server_version = "WordNotebook/1.5.1"

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def send_json(self, status, obj, extra_headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8")) if raw else {}

    def session_cookie(self, token, max_age):
        parts = [f"wn_session={token}", "Path=/", "HttpOnly", "SameSite=Lax",
                 f"Max-Age={max_age}"]
        if COOKIE_SECURE:
            parts.append("Secure")
        return "; ".join(parts)

    def create_session(self, conn, user_id):
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        expires = datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (token_hash, user_id, expires.isoformat().replace("+00:00", "Z"), now_iso()))
        return token

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def current_user(self, conn):
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            token_hash = hashlib.sha256(auth[7:].strip().encode()).hexdigest()
            row = conn.execute(
                "SELECT u.* FROM api_tokens t JOIN users u ON u.id = t.user_id"
                " WHERE t.token_hash = ?", (token_hash,)).fetchone()
            if row:
                return row
        cookie = SimpleCookie(self.headers.get("Cookie") or "")
        morsel = cookie.get("wn_session")
        if not morsel or not morsel.value:
            return None
        token_hash = hashlib.sha256(morsel.value.encode()).hexdigest()
        row = conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id"
            " WHERE s.token_hash = ? AND s.expires_at > ?",
            (token_hash, now_iso())).fetchone()
        return row

    def require_user(self, conn):
        user = self.current_user(conn)
        if user is None:
            self.send_json(401, {"error": "请先登录"})
        return user

    # ---------- GET ----------
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self.send_json(200, {"ok": True, "app": "word-notebook",
                                        "dict_entries": len(load_dict())})
        if parsed.path == "/api/dict":
            word = (parse_qs(parsed.query).get("word") or [""])[0]
            hit = dict_lookup(word) if word else None
            if hit:
                return self.send_json(200, {"found": True, **hit})
            return self.send_json(200, {"found": False})
        if parsed.path == "/api/auth/me":
            with LOCK, connect() as conn:
                user = self.current_user(conn)
                total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                return self.send_json(200, {
                    "user": user_public(user) if user else None,
                    "needs_setup": total == 0,
                    "registration_open": registration_open(conn) or total == 0,
                })
        if parsed.path == "/api/words":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                rows = conn.execute(
                    "SELECT * FROM words WHERE user_id = ? ORDER BY created_at DESC, id DESC",
                    (user["id"],)).fetchall()
            return self.send_json(200, [row_to_word(r) for r in rows])
        if parsed.path == "/api/settings/token":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                n = conn.execute("SELECT COUNT(*) FROM api_tokens WHERE user_id = ?",
                                 (user["id"],)).fetchone()[0]
            return self.send_json(200, {"has_token": n > 0})
        if parsed.path == "/api/settings/ai":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                s = ai_settings(conn, user["id"])
            return self.send_json(200, {
                "ai_base_url": s["ai_base_url"], "ai_model": s["ai_model"],
                "has_api_key": bool(s["ai_api_key"]),
            })
        if parsed.path in ("/", "/index.html"):
            index = PUBLIC_DIR / "index.html"
            if not index.exists():
                return self.send_json(500, {"error": "index.html 不存在"})
            body = index.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        return self.send_json(404, {"error": "not found"})

    # ---------- POST ----------
    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            data = self.read_json()
        except (ValueError, UnicodeDecodeError):
            return self.send_json(400, {"error": "JSON 格式不对"})
        if not isinstance(data, dict):
            data = {"words": data}

        if parsed.path == "/api/auth/register":
            username = str(data.get("username") or "").strip()
            password = str(data.get("password") or "")
            if not USERNAME_RE.match(username):
                return self.send_json(400, {"error": "用户名 2-32 位，只能用字母、数字、中文、_ 和 -"})
            if len(password) < 6:
                return self.send_json(400, {"error": "密码至少 6 位"})
            with LOCK, connect() as conn:
                total = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                if total > 0 and not registration_open(conn):
                    return self.send_json(403, {"error": "管理员已关闭注册"})
                is_admin = 1 if total == 0 else 0
                try:
                    cur = conn.execute(
                        "INSERT INTO users (username, password_hash, is_admin, created_at)"
                        " VALUES (?, ?, ?, ?)",
                        (username, hash_password(password), is_admin, now_iso()))
                except sqlite3.IntegrityError:
                    return self.send_json(409, {"error": "这个用户名已被注册"})
                user_id = cur.lastrowid
                if is_admin:
                    # 旧版单用户数据归到首个管理员名下
                    conn.execute("UPDATE words SET user_id = ? WHERE user_id IS NULL", (user_id,))
                token = self.create_session(conn, user_id)
                conn.commit()
                user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self.send_json(201, {"user": user_public(user)},
                                  {"Set-Cookie": self.session_cookie(token, SESSION_DAYS * 86400)})

        if parsed.path == "/api/auth/login":
            username = str(data.get("username") or "").strip()
            password = str(data.get("password") or "")
            key = (self.client_address[0], username.lower())
            fails, locked_until = LOGIN_FAILS.get(key, (0, 0))
            if time.time() < locked_until:
                return self.send_json(429, {"error": "登录失败次数太多，请 5 分钟后再试"})
            with LOCK, connect() as conn:
                user = conn.execute(
                    "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
                if user is None or not verify_password(password, user["password_hash"]):
                    fails += 1
                    LOGIN_FAILS[key] = (fails, time.time() + 300 if fails >= 10 else 0)
                    return self.send_json(401, {"error": "用户名或密码不对"})
                LOGIN_FAILS.pop(key, None)
                token = self.create_session(conn, user["id"])
                conn.commit()
            return self.send_json(200, {"user": user_public(user)},
                                  {"Set-Cookie": self.session_cookie(token, SESSION_DAYS * 86400)})

        if parsed.path == "/api/auth/logout":
            cookie = SimpleCookie(self.headers.get("Cookie") or "")
            morsel = cookie.get("wn_session")
            if morsel and morsel.value:
                token_hash = hashlib.sha256(morsel.value.encode()).hexdigest()
                with LOCK, connect() as conn:
                    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                    conn.commit()
            return self.send_json(200, {"ok": True},
                                  {"Set-Cookie": self.session_cookie("", 0)})

        if parsed.path == "/api/auth/change-password":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                if not verify_password(str(data.get("old_password") or ""), user["password_hash"]):
                    return self.send_json(401, {"error": "原密码不对"})
                new_password = str(data.get("new_password") or "")
                if len(new_password) < 6:
                    return self.send_json(400, {"error": "新密码至少 6 位"})
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                             (hash_password(new_password), user["id"]))
                conn.commit()
            return self.send_json(200, {"ok": True})

        if parsed.path == "/api/story/generate":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                settings = ai_settings(conn, user["id"])
                count = max(3, min(10, int(data.get("count") or 8)))
                rows = conn.execute(
                    "SELECT * FROM words WHERE user_id = ? AND word != ''"
                    " ORDER BY (due_at <= ?) DESC, mastered ASC, created_at DESC LIMIT ?",
                    (user["id"], now_iso(), count)).fetchall()
            words = [row_to_word(r) for r in rows]
            if len(words) < 3:
                return self.send_json(400, {"error": "至少先记 3 个单词，再生成智能短文"})
            level = str(data.get("level") or "A2").strip()[:10] or "A2"
            try:
                story = generate_story(settings, words, level)
            except ValueError as e:
                return self.send_json(400, {"error": str(e)})
            return self.send_json(200, {
                "story": story,
                "words": [{"word": w["word"], "meaning": w["meaning"]} for w in words],
                "model": settings["ai_model"],
            })

        if parsed.path == "/api/settings/ai/test":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                saved = ai_settings(conn, user["id"])
            # 优先测表单里当前填的内容（没保存也能测）；Key 留空时用已保存的 Key
            settings = {
                "ai_base_url": str(data.get("ai_base_url") or "").strip() or saved["ai_base_url"],
                "ai_model": str(data.get("ai_model") or "").strip() or saved["ai_model"],
                "ai_api_key": str(data.get("ai_api_key") or "").strip() or saved["ai_api_key"],
            }
            return self.send_json(200, test_ai_connection(settings))

        if parsed.path == "/api/settings/token":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user["id"],))
                token = "wn_" + secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO api_tokens (token_hash, user_id, created_at) VALUES (?, ?, ?)",
                    (hashlib.sha256(token.encode()).hexdigest(), user["id"], now_iso()))
                conn.commit()
            return self.send_json(200, {"token": token})
        if parsed.path == "/api/capture":
            # 抓词入口（阅读页 / 浏览器插件）：只给单词和上下文例句，
            # 服务器用内置词库补释义、音标、考试标签；已有的词不重复存。
            word = str(data.get("word") or "").strip()
            if not word:
                return self.send_json(400, {"error": "word 必填"})
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                existing = find_existing_word(conn, user["id"], word)
                if existing:
                    return self.send_json(200, {"exists": True, "word": row_to_word(existing)})
                hit = dict_lookup(word) or {}
                phonetic = hit.get("phonetic") or ""
                if phonetic and not phonetic.startswith("/"):
                    phonetic = "/" + phonetic.strip("/") + "/"
                saved = insert_word(conn, user["id"], {
                    "word": word,
                    "meaning": str(data.get("meaning") or hit.get("meaning") or ""),
                    "example": str(data.get("example") or ""),
                    "tag": str(data.get("tag") or ""),
                    "phonetic": phonetic,
                })
                conn.commit()
            return self.send_json(200, {"exists": False, "word": saved,
                                        "dict_found": bool(hit)})
        if parsed.path == "/api/words":
            word_text = str(data.get("word") or "").strip()
            if not word_text:
                return self.send_json(400, {"error": "word 必填"})
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                existing = find_existing_word(conn, user["id"], word_text)
                if existing:
                    return self.send_json(409, {
                        "error": f"「{existing['word']}」已经在单词本里了",
                        "duplicate": True,
                        "existing": row_to_word(existing),
                    })
                word = insert_word(conn, user["id"], data)
                conn.commit()
            return self.send_json(201, word)

        if parsed.path == "/api/words/dedupe":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                merged_groups, removed = dedupe_words(conn, user["id"])
                conn.commit()
            return self.send_json(200, {"merged_groups": merged_groups,
                                        "removed": removed})

        if parsed.path == "/api/fetch-url":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
            try:
                result = fetch_url_text(data.get("url"))
            except ValueError as e:
                return self.send_json(400, {"error": str(e)})
            return self.send_json(200, result)

        if parsed.path == "/api/import":
            items = data.get("words")
            if not isinstance(items, list):
                return self.send_json(400, {"error": "words 必须是数组"})
            added = skipped = 0
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                existing = {r[0].strip().lower() for r in conn.execute(
                    "SELECT word FROM words WHERE user_id = ?", (user["id"],)).fetchall()}
                for item in items:
                    if not isinstance(item, dict):
                        skipped += 1
                        continue
                    key = str(item.get("word") or "").strip().lower()
                    if not key or key in existing:
                        skipped += 1
                        continue
                    if insert_word(conn, user["id"], item) is None:
                        skipped += 1
                        continue
                    existing.add(key)
                    added += 1
                conn.commit()
            return self.send_json(200, {"added": added, "skipped": skipped})

        return self.send_json(404, {"error": "not found"})

    # ---------- PUT ----------
    def do_PUT(self):
        parsed = urlparse(self.path)
        try:
            data = self.read_json()
        except (ValueError, UnicodeDecodeError):
            return self.send_json(400, {"error": "JSON 格式不对"})
        if parsed.path == "/api/settings/ai":
            base_url = str(data.get("ai_base_url") or "").strip()
            model = str(data.get("ai_model") or "").strip()
            if base_url and not re.match(r"^https?://", base_url):
                return self.send_json(400, {"error": "API 地址要以 http:// 或 https:// 开头"})
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                current = ai_settings(conn, user["id"])
                api_key = current["ai_api_key"]
                if data.get("clear_api_key"):
                    api_key = ""
                elif str(data.get("ai_api_key") or "").strip():
                    api_key = str(data["ai_api_key"]).strip()
                conn.execute(
                    "INSERT INTO user_settings (user_id, ai_base_url, ai_model, ai_api_key)"
                    " VALUES (?, ?, ?, ?)"
                    " ON CONFLICT(user_id) DO UPDATE SET ai_base_url = excluded.ai_base_url,"
                    " ai_model = excluded.ai_model, ai_api_key = excluded.ai_api_key",
                    (user["id"], base_url, model, api_key))
                conn.commit()
            return self.send_json(200, {"ok": True, "has_api_key": bool(api_key)})
        if parsed.path == "/api/admin/settings":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                if not user["is_admin"]:
                    return self.send_json(403, {"error": "只有管理员能改这个设置"})
                conn.execute(
                    "INSERT INTO app_settings (key, value) VALUES ('registration_open', ?)"
                    " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    ("1" if data.get("registration_open") else "0",))
                conn.commit()
            return self.send_json(200, {"ok": True})
        return self.send_json(404, {"error": "not found"})

    # ---------- PATCH / DELETE ----------
    def do_PATCH(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/words":
            return self.send_json(404, {"error": "not found"})
        word_id = (parse_qs(parsed.query).get("id") or [None])[0]
        if not word_id:
            return self.send_json(400, {"error": "缺少 id"})
        try:
            data = self.read_json()
        except (ValueError, UnicodeDecodeError):
            return self.send_json(400, {"error": "JSON 格式不对"})
        fields = clean(data, partial=True)
        if "word" in fields and not fields["word"]:
            return self.send_json(400, {"error": "word 不能为空"})
        if not fields:
            return self.send_json(400, {"error": "没有要更新的字段"})
        sets = ", ".join(f"{k} = ?" for k in fields)
        with LOCK, connect() as conn:
            user = self.require_user(conn)
            if user is None:
                return
            if "word" in fields:
                # 改名也不能改成已有的词（排除自己）
                existing = find_existing_word(conn, user["id"], fields["word"],
                                              exclude_id=word_id)
                if existing:
                    return self.send_json(409, {
                        "error": f"「{existing['word']}」已经在单词本里了",
                        "duplicate": True,
                        "existing": row_to_word(existing),
                    })
            cur = conn.execute(
                f"UPDATE words SET {sets}, updated_at = ? WHERE id = ? AND user_id = ?",
                (*fields.values(), now_iso(), word_id, user["id"]))
            if cur.rowcount == 0:
                return self.send_json(404, {"error": "找不到这条单词"})
            row = conn.execute("SELECT * FROM words WHERE id = ?", (word_id,)).fetchone()
            conn.commit()
        return self.send_json(200, row_to_word(row))

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/settings/token":
            with LOCK, connect() as conn:
                user = self.require_user(conn)
                if user is None:
                    return
                conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user["id"],))
                conn.commit()
            return self.send_json(200, {"ok": True})
        if parsed.path != "/api/words":
            return self.send_json(404, {"error": "not found"})
        word_id = (parse_qs(parsed.query).get("id") or [None])[0]
        if not word_id:
            return self.send_json(400, {"error": "缺少 id"})
        with LOCK, connect() as conn:
            user = self.require_user(conn)
            if user is None:
                return
            conn.execute("DELETE FROM words WHERE id = ? AND user_id = ?", (word_id, user["id"]))
            conn.commit()
        return self.send_json(200, {"ok": True})


if __name__ == "__main__":
    init_db()
    print(f"单词记录本启动：http://0.0.0.0:{PORT}  数据文件：{DB_PATH}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
