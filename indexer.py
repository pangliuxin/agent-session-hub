#!/usr/bin/env python3
"""
agent-session-hub indexer — 扫描 Claude Code / Codex 会话文件，建 SQLite FTS 索引
用法: python3 indexer.py [--rebuild]
"""
import os, json, sqlite3, re, glob, hashlib
from pathlib import Path
from datetime import datetime

HUB_DIR   = Path(__file__).parent
DB_PATH   = HUB_DIR / "index.sqlite"
HOME      = Path.home()

CLAUDE_SESSIONS = HOME / ".claude/projects"
CODEX_SESSIONS  = HOME / ".codex/sessions"
OPENCODE_DB     = HOME / ".local/share/opencode/opencode.db"
ANTIGRAVITY_DB  = HOME / ".gemini/antigravity-cli/conversation_summaries.db"
HERDR_LOG       = HOME / ".config/herdr/herdr-server.log"

REDACT = re.compile(
    r'LTAI[A-Za-z0-9]{16,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9\-]{20,}|'
    r'(?i:(?:secret[_-]?key|access[_-]?key|password|token)\s*[:=]\s*\S+)'
)

def redact(text: str) -> str:
    return REDACT.sub("[REDACTED]", text)

def init_db(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY,
        source TEXT,
        project TEXT,
        started_at TEXT,
        updated_at TEXT,
        file_path TEXT,
        msg_count INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        session_id TEXT,
        ts TEXT,
        role TEXT,
        text TEXT,
        FOREIGN KEY(session_id) REFERENCES sessions(id)
    );
    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
        USING fts5(text, role, session_id UNINDEXED, content='messages', content_rowid='rowid');
    CREATE TRIGGER IF NOT EXISTS msg_ai AFTER INSERT ON messages BEGIN
        INSERT INTO messages_fts(rowid, text, role, session_id)
        VALUES (new.rowid, new.text, new.role, new.session_id);
    END;
    CREATE TABLE IF NOT EXISTS indexed_files (
        path TEXT PRIMARY KEY,
        mtime REAL,
        hash TEXT
    );
    """)
    conn.commit()

def file_changed(conn, path: Path) -> bool:
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return False
    row = conn.execute("SELECT mtime FROM indexed_files WHERE path=?", (str(path),)).fetchone()
    return row is None or row[0] != mtime

def mark_indexed(conn, path: Path):
    mtime = path.stat().st_mtime
    conn.execute("INSERT OR REPLACE INTO indexed_files(path,mtime) VALUES(?,?)",
                 (str(path), mtime))

def project_from_claude_path(p: Path) -> str:
    """~/.claude/projects/<encoded-path>/<session>.jsonl  → 友好项目名"""
    part = p.parent.name
    return part.replace("-Users-abc-", "").replace("-", "/").strip("/") or "home"

def index_claude_session(conn, path: Path):
    if not file_changed(conn, path):
        return 0
    session_id = path.stem
    project    = project_from_claude_path(path)
    msgs       = []
    started_at = updated_at = None
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                role = obj.get("role") or obj.get("type", "")
                text = ""
                if isinstance(obj.get("content"), str):
                    text = obj["content"]
                elif isinstance(obj.get("content"), list):
                    for block in obj["content"]:
                        if isinstance(block, dict) and block.get("type") == "text":
                            text += block.get("text", "")
                elif isinstance(obj.get("message"), dict):
                    mc = obj["message"].get("content","")
                    if isinstance(mc, str):
                        text = mc
                    elif isinstance(mc, list):
                        for b in mc:
                            if isinstance(b, dict) and b.get("type") == "text":
                                text += b.get("text","")
                ts = obj.get("timestamp") or obj.get("ts") or ""
                if ts and not started_at:
                    started_at = ts
                if ts:
                    updated_at = ts
                if text and role in ("user","assistant","human"):
                    msgs.append((session_id, ts, role, redact(text)))
    except Exception as e:
        print(f"  ⚠ 读取失败 {path.name}: {e}")
        return 0

    if not started_at:
        started_at = datetime.fromtimestamp(path.stat().st_mtime).isoformat()
    if not updated_at:
        updated_at = started_at

    conn.execute("""
        INSERT OR REPLACE INTO sessions(id,source,project,started_at,updated_at,file_path,msg_count)
        VALUES (?,?,?,?,?,?,?)
    """, (session_id, "claude", project, started_at, updated_at, str(path), len(msgs)))

    for session_id, ts, role, text in msgs:
        mid = hashlib.md5(f"{session_id}{ts}{role}{text[:40]}".encode()).hexdigest()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO messages(id,session_id,ts,role,text) VALUES(?,?,?,?,?)",
                (mid, session_id, ts, role, text)
            )
        except Exception:
            pass

    mark_indexed(conn, path)
    conn.commit()
    return len(msgs)

def index_codex_session(conn, path: Path):
    if not file_changed(conn, path):
        return 0
    try:
        import zstandard as zstd
        with open(path, "rb") as fh:
            dctx   = zstd.ZstdDecompressor()
            raw    = dctx.decompress(fh.read(), max_output_size=20*1024*1024)
            lines  = raw.decode("utf-8", errors="ignore").splitlines()
    except Exception as e:
        print(f"  ⚠ codex 解压失败 {path.name}: {e}")
        return 0

    session_id = path.stem.replace(".jsonl","")
    # 从路径提取日期作为项目分组
    parts   = path.parts
    ymd     = "/".join(parts[-4:-1]) if len(parts) >= 4 else "unknown"
    project = f"codex/{ymd}"
    msgs    = []
    started_at = updated_at = None

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        role = obj.get("role","")
        text = ""
        if isinstance(obj.get("content"), str):
            text = obj["content"]
        elif isinstance(obj.get("content"), list):
            for b in obj["content"]:
                if isinstance(b, dict) and b.get("type") == "text":
                    text += b.get("text","")
        ts = obj.get("timestamp","")
        if ts and not started_at:
            started_at = ts
        if ts:
            updated_at = ts
        if text and role in ("user","assistant"):
            msgs.append((session_id, ts, role, redact(text)))

    if not started_at:
        started_at = datetime.fromtimestamp(path.stat().st_mtime).isoformat()
    if not updated_at:
        updated_at = started_at

    conn.execute("""
        INSERT OR REPLACE INTO sessions(id,source,project,started_at,updated_at,file_path,msg_count)
        VALUES (?,?,?,?,?,?,?)
    """, (session_id, "codex", project, started_at, updated_at, str(path), len(msgs)))

    for session_id, ts, role, text in msgs:
        mid = hashlib.md5(f"{session_id}{ts}{role}{text[:40]}".encode()).hexdigest()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO messages(id,session_id,ts,role,text) VALUES(?,?,?,?,?)",
                (mid, session_id, ts, role, text)
            )
        except Exception:
            pass

    mark_indexed(conn, path)
    conn.commit()
    return len(msgs)

def index_opencode(conn):
    """从 opencode 的 SQLite 数据库索引会话"""
    if not OPENCODE_DB.exists():
        return 0, 0
    try:
        src = sqlite3.connect(str(OPENCODE_DB))
        src.row_factory = sqlite3.Row
    except Exception as e:
        print(f"  ⚠ opencode DB 打开失败: {e}")
        return 0, 0

    sessions = src.execute("""
        SELECT id, title, model, time_created, time_updated
        FROM session_v2
        WHERE time_archived IS NULL
        ORDER BY time_updated DESC
    """).fetchall()

    total_s = total_m = 0
    for s in sessions:
        sid      = s["id"]
        title    = s["title"] or sid[:8]
        tc       = s["time_created"] or 0
        tu       = s["time_updated"] or 0
        started  = datetime.fromtimestamp(tc/1000).isoformat() if tc else ""
        updated  = datetime.fromtimestamp(tu/1000).isoformat() if tu else ""

        # 用 updated 时间做增量检测
        row = conn.execute("SELECT updated_at FROM sessions WHERE id=?", (sid,)).fetchone()
        if row and row[0] == updated:
            continue

        # 拉消息：user/assistant 类型，data 是 JSON
        import json as _json
        msg_rows = src.execute("""
            SELECT type, data, time_created
            FROM session_message
            WHERE session_id=?
            ORDER BY time_created
        """, (sid,)).fetchall()

        msgs = []
        for m in msg_rows:
            role = m["type"]  # "user" | "assistant"
            if role not in ("user", "assistant"):
                continue
            ts_ms = m["time_created"] or 0
            ts    = datetime.fromtimestamp(ts_ms/1000).isoformat() if ts_ms else ""
            try:
                data = _json.loads(m["data"])
                text = data.get("text", "")
                # assistant 消息 text 可能在 parts 里
                if not text and isinstance(data.get("parts"), list):
                    for p in data["parts"]:
                        if isinstance(p, dict) and p.get("type") == "text":
                            text += p.get("text", "")
            except Exception:
                continue
            if text:
                msgs.append((sid, ts, role, redact(text)))

        project = f"opencode/{title[:40]}"
        conn.execute("""
            INSERT OR REPLACE INTO sessions(id,source,project,started_at,updated_at,file_path,msg_count)
            VALUES (?,?,?,?,?,?,?)
        """, (sid, "opencode", project, started, updated, str(OPENCODE_DB), len(msgs)))

        for session_id, ts, role, text in msgs:
            mid = hashlib.md5(f"{session_id}{ts}{role}{text[:40]}".encode()).hexdigest()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO messages(id,session_id,ts,role,text) VALUES(?,?,?,?,?)",
                    (mid, session_id, ts, role, text)
                )
            except Exception:
                pass

        conn.commit()
        if msgs:
            print(f"  ✓ {title[:40]}  ({len(msgs)} 条消息)")
            total_s += 1; total_m += len(msgs)

    src.close()
    return total_s, total_m


def _ts_to_iso(v) -> str:
    """Antigravity 时间戳有两种：纳秒整数（FTS 分块）和 ISO 文本（summary 表）"""
    if v is None:
        return ""
    s = str(v).strip()
    if not s or s in ("0", "-1"):
        return ""
    try:
        if re.fullmatch(r"\d{15,}", s):          # 纳秒（Unix 纪元）
            return datetime.fromtimestamp(int(s) / 1e9).isoformat()
        if re.fullmatch(r"\d{10,14}", s):        # 秒 / 毫秒
            return datetime.fromtimestamp(int(s) / (1000 if len(s) >= 13 else 1)).isoformat()
    except (ValueError, OSError, OverflowError):
        return ""
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().isoformat()
    except ValueError:
        return s[:19].replace(" ", "T")

def _split_steps(body, offsets_blob):
    """把 user_body/agent_body 按字节偏移切成单条消息。
    offsets_blob 解码后是 '[[step_idx, byte_offset], ...]'"""
    if not body:
        return []
    if not offsets_blob:
        return [body]
    try:
        raw = offsets_blob.decode("utf-8") if isinstance(offsets_blob, (bytes, bytearray)) else str(offsets_blob)
        pairs = json.loads(raw)
        offs = sorted(int(p[1]) for p in pairs)
    except Exception:
        return [body]
    data = body.encode("utf-8")
    out = []
    for i, start in enumerate(offs):
        end = offs[i + 1] if i + 1 < len(offs) else len(data)
        seg = data[start:end].decode("utf-8", errors="ignore")
        if seg.strip():
            out.append(seg)
    return out or [body]

def index_antigravity(conn):
    """从 Antigravity CLI 的 conversation_summaries.db 索引会话"""
    if not ANTIGRAVITY_DB.exists():
        return 0, 0
    try:
        src = sqlite3.connect(str(ANTIGRAVITY_DB))
        src.row_factory = sqlite3.Row
    except Exception as e:
        print(f"  ⚠ antigravity DB 打开失败: {e}")
        return 0, 0

    try:
        rows = src.execute("""
            SELECT conversation_id, title, step_count, last_modified_time,
                   last_user_input_time, workspace_uris, nesting_depth, agent_name
            FROM conversation_summaries
        """).fetchall()
    except sqlite3.Error as e:
        print(f"  ⚠ antigravity 表读取失败: {e}")
        src.close()
        return 0, 0

    total_s = total_m = 0
    for r in rows:
        sid     = r["conversation_id"]
        updated = _ts_to_iso(r["last_modified_time"])
        started = _ts_to_iso(r["last_user_input_time"]) or updated

        # 增量检测
        row = conn.execute("SELECT updated_at FROM sessions WHERE id=?", (sid,)).fetchone()
        if row and row[0] == updated:
            continue

        # workspace → 项目名
        ws = ""
        try:
            uris = json.loads(r["workspace_uris"] or "[]")
            if uris:
                ws = str(uris[0]).replace("file://", "")
        except Exception:
            pass
        title   = (r["title"] or "").strip() or sid[:8]
        nested  = (r["nesting_depth"] or 0) > 0
        project = "subagents" if nested else f"antigravity/{Path(ws).name if ws else title[:30]}"

        # 拉 FTS 分块，切成单条消息
        try:
            chunks = src.execute("""
                SELECT user_body, agent_body, user_step_byte_offsets,
                       agent_step_byte_offsets, last_modified_time
                FROM conversations_fts
                WHERE conversation_id=?
                ORDER BY chunk_index
            """, (sid,)).fetchall()
        except sqlite3.Error:
            chunks = []

        msgs = []
        for c in chunks:
            ts = _ts_to_iso(c["last_modified_time"]) or updated
            for seg in _split_steps(c["user_body"], c["user_step_byte_offsets"]):
                msgs.append((sid, ts, "user", redact(seg)))
            for seg in _split_steps(c["agent_body"], c["agent_step_byte_offsets"]):
                msgs.append((sid, ts, "assistant", redact(seg)))

        conn.execute("""
            INSERT OR REPLACE INTO sessions(id,source,project,started_at,updated_at,file_path,msg_count)
            VALUES (?,?,?,?,?,?,?)
        """, (sid, "antigravity", project, started, updated, str(ANTIGRAVITY_DB), len(msgs)))

        # 重新索引时先清掉该会话旧消息，避免时间戳修正后留下重复
        conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))

        for i, (session_id, ts, role, text) in enumerate(msgs):
            mid = hashlib.md5(f"{session_id}{i}{role}{text[:40]}".encode()).hexdigest()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO messages(id,session_id,ts,role,text) VALUES(?,?,?,?,?)",
                    (mid, session_id, ts, role, text)
                )
            except Exception:
                pass

        conn.commit()
        if msgs:
            print(f"  ✓ {title[:40]}  ({len(msgs)} 条消息)")
            total_s += 1; total_m += len(msgs)

    src.close()
    return total_s, total_m

def run_index(rebuild=False):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    if rebuild:
        conn.executescript("DROP TABLE IF EXISTS sessions; DROP TABLE IF EXISTS messages; DROP TABLE IF EXISTS messages_fts; DROP TABLE IF EXISTS indexed_files;")
    init_db(conn)

    total_sessions = total_msgs = 0

    # Claude Code
    print("📂 索引 Claude Code 会话...")
    for f in sorted(CLAUDE_SESSIONS.rglob("*.jsonl")):
        n = index_claude_session(conn, f)
        if n:
            print(f"  ✓ {f.parent.name[:30]}…/{f.stem[:20]}  ({n} 条消息)")
            total_sessions += 1; total_msgs += n

    # Codex
    print("📂 索引 Codex 会话...")
    for f in sorted(CODEX_SESSIONS.rglob("*.zst")):
        n = index_codex_session(conn, f)
        if n:
            print(f"  ✓ {f.name[:40]}  ({n} 条消息)")
            total_sessions += 1; total_msgs += n

    # OpenCode
    print("📂 索引 OpenCode 会话...")
    oc_s, oc_m = index_opencode(conn)
    total_sessions += oc_s; total_msgs += oc_m

    # Antigravity
    print("📂 索引 Antigravity 会话...")
    ag_s, ag_m = index_antigravity(conn)
    total_sessions += ag_s; total_msgs += ag_m

    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
    conn.commit()
    conn.close()
    print(f"\n✅ 完成：{total_sessions} 个新/更新会话，{total_msgs} 条消息写入索引")
    print(f"   数据库: {DB_PATH}")

if __name__ == "__main__":
    import sys
    rebuild = "--rebuild" in sys.argv
    run_index(rebuild)
