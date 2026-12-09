#!/usr/bin/env python3
"""
agent-session-hub CLI — 搜索/查看/汇总所有 agent 会话
用法:
  hub search <关键词>           全文搜索所有会话
  hub list [--source claude|codex] [--project <名称>]
                                列出会话
  hub show <session-id>         显示某次会话全文
  hub summary <session-id>      打印该会话要点（首尾消息）
  hub live                      显示当前 Herdr 活跃 agent
  hub send <terminal> <msg>     向活跃 agent 发消息
  hub read <terminal>           读取活跃 agent 屏幕
  hub index [--rebuild]         重新索引会话文件
"""
import sys, os, sqlite3, subprocess, json, textwrap, shutil
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parent
DB_PATH = HUB_DIR / "index.sqlite"
HC      = Path.home() / ".local/bin/hc"

TERM_WIDTH = shutil.get_terminal_size().columns

def sanitize_fts(q: str) -> str:
    """把裸查询（无 FTS5 特殊语法）中的连字符替换为空格，避免 SQLite 把它解析成列减法。
    含 OR/NOT/*/引号/括号时视为用户手写的 FTS5 表达式，原样返回。"""
    if any(c in q for c in ('"', '*', '(', ')')) or \
       any(kw in q.upper().split() for kw in ("OR", "NOT", "AND")):
        return q
    return q.replace("-", " ")

def db():
    if not DB_PATH.exists():
        print("⚠ 索引库不存在，先运行: hub index")
        sys.exit(1)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def fmt_time(ts):
    if not ts:
        return ""
    return ts[:16].replace("T", " ")

def wrap(text, indent=4):
    return textwrap.fill(text, width=TERM_WIDTH - indent, initial_indent=" "*indent,
                         subsequent_indent=" "*indent)

# ── search ────────────────────────────────────────────────────
def cmd_search(args):
    if not args:
        print("用法: hub search <关键词>"); return
    query = " ".join(args)
    conn  = db()
    rows  = conn.execute("""
        SELECT m.session_id, m.role, m.ts, m.text,
               s.source, s.project, s.started_at
        FROM messages_fts f
        JOIN messages m ON m.rowid = f.rowid
        JOIN sessions s ON s.id = m.session_id
        WHERE messages_fts MATCH ?
        ORDER BY m.ts DESC
        LIMIT 40
    """, (sanitize_fts(query),)).fetchall()

    if not rows:
        print(f"未找到包含「{query}」的记录"); return

    print(f"\n🔍 搜索「{query}」共 {len(rows)} 条结果\n")
    seen = set()
    for r in rows:
        key = r["session_id"]
        marker = "" if key in seen else f"\n📁 {r['source']} / {r['project']}  [{fmt_time(r['started_at'])}]  id:{r['session_id'][:8]}"
        if marker:
            print(marker)
            seen.add(key)
        role_icon = "👤" if r["role"] == "user" else "🤖"
        snippet = r["text"].replace("\n", " ")[:200]
        print(f"  {role_icon} [{fmt_time(r['ts'])}] {snippet}")
    print()

# ── list ──────────────────────────────────────────────────────
def cmd_list(args):
    source = project = None
    i = 0
    while i < len(args):
        if args[i] == "--source" and i+1 < len(args):
            source = args[i+1]; i += 2
        elif args[i] == "--project" and i+1 < len(args):
            project = args[i+1]; i += 2
        else:
            i += 1

    sql  = "SELECT id, source, project, started_at, updated_at, msg_count FROM sessions WHERE 1=1"
    pars = []
    if source:
        sql += " AND source=?"; pars.append(source)
    if project:
        sql += " AND project LIKE ?"; pars.append(f"%{project}%")
    sql += " ORDER BY updated_at DESC LIMIT 60"

    conn = db()
    rows = conn.execute(sql, pars).fetchall()
    if not rows:
        print("无会话记录"); return

    print(f"\n{'来源':<8} {'项目':<30} {'开始时间':<17} {'消息数':>5}  ID")
    print("─" * TERM_WIDTH)
    for r in rows:
        proj = r["project"][:28]
        print(f"{r['source']:<8} {proj:<30} {fmt_time(r['started_at']):<17} {r['msg_count']:>5}  {r['id'][:8]}")
    print(f"\n共 {len(rows)} 条 (最多显示 60)\n")

# ── show ──────────────────────────────────────────────────────
def cmd_show(args):
    if not args:
        print("用法: hub show <session-id-前缀>"); return
    sid = args[0]
    conn = db()
    row = conn.execute(
        "SELECT * FROM sessions WHERE id LIKE ?", (sid+"%",)
    ).fetchone()
    if not row:
        print(f"未找到 session: {sid}"); return

    print(f"\n📁 {row['source']} / {row['project']}")
    print(f"   ID: {row['id']}")
    print(f"   时间: {fmt_time(row['started_at'])} → {fmt_time(row['updated_at'])}")
    print(f"   文件: {row['file_path']}")
    print(f"   消息: {row['msg_count']} 条\n")

    msgs = conn.execute(
        "SELECT role, ts, text FROM messages WHERE session_id=? ORDER BY ts",
        (row["id"],)
    ).fetchall()

    for m in msgs:
        icon = "👤 User" if m["role"] == "user" else "🤖 Assistant"
        print(f"{'─'*60}")
        print(f"{icon}  {fmt_time(m['ts'])}")
        print(wrap(m["text"][:800] + ("…" if len(m["text"]) > 800 else "")))
    print()

# ── summary ───────────────────────────────────────────────────
def cmd_summary(args):
    if not args:
        print("用法: hub summary <session-id-前缀>"); return
    sid = args[0]
    conn = db()
    row = conn.execute(
        "SELECT * FROM sessions WHERE id LIKE ?", (sid+"%",)
    ).fetchone()
    if not row:
        print(f"未找到 session: {sid}"); return

    msgs = conn.execute(
        "SELECT role, ts, text FROM messages WHERE session_id=? ORDER BY ts",
        (row["id"],)
    ).fetchall()

    print(f"\n📋 会话摘要  {row['source']} / {row['project']}  [{row['id'][:8]}]")
    print(f"   {fmt_time(row['started_at'])} → {fmt_time(row['updated_at'])}  共 {len(msgs)} 条消息\n")

    # 首条用户消息（任务）
    for m in msgs:
        if m["role"] == "user":
            print("🎯 任务:")
            print(wrap(m["text"][:400]))
            break

    # 最后两条 assistant 消息（结论）
    assistant_msgs = [m for m in msgs if m["role"] == "assistant"]
    if assistant_msgs:
        print("\n📌 最终输出（末尾）:")
        for m in assistant_msgs[-2:]:
            print(wrap(m["text"][:600]))
    print()

# ── live ──────────────────────────────────────────────────────
def cmd_live(args):
    result = subprocess.run([str(HC), "ls"], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"hc 错误: {result.stderr}"); return
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        print(result.stdout); return

    terminals = data.get("terminals", [])
    agents    = [t for t in terminals if t.get("agent") not in ("zsh","bash","sh") and t.get("state") == "live"]

    print(f"\n🖥  活跃 Agent ({len(agents)} 个)\n")
    print(f"{'地址':<10} {'类型':<14} {'状态':<10} {'轮次':>5}  {'空间':<20}  路径")
    print("─" * TERM_WIDTH)
    for t in agents:
        status = t.get("status","")
        icon   = "⚡" if status == "working" else "✅" if status == "done" else "💤"
        print(f"{t['address']:<10} {t['agent']:<14} {icon} {status:<8} {t.get('turn',0):>5}  "
              f"{t.get('where',''):<20}  {t.get('cwd','')[-30:]}")

    machines = data.get("machines", [])
    if machines:
        print(f"\n🔗 远程机器: " + "  ".join(f"{m['name']}({m['state']})" for m in machines))
    print()

# ── send ──────────────────────────────────────────────────────
def cmd_send(args):
    if len(args) < 2:
        print("用法: hub send <terminal地址> <消息>"); return
    terminal = args[0]
    msg      = " ".join(args[1:])
    result   = subprocess.run([str(HC), "send", terminal, msg], capture_output=True, text=True)
    if result.returncode == 0:
        print(f"✅ 已发送到 {terminal}")
    else:
        print(f"❌ 发送失败: {result.stderr}")

# ── read ──────────────────────────────────────────────────────
def cmd_read(args):
    if not args:
        print("用法: hub read <terminal地址>"); return
    terminal = args[0]
    result   = subprocess.run([str(HC), "read", terminal], capture_output=True, text=True)
    if result.returncode == 0:
        print(result.stdout[-3000:])
    else:
        print(f"❌ 读取失败: {result.stderr}")

# ── resume ────────────────────────────────────────────────────
def cmd_resume(args):
    """
    hub resume <关键词或session-id前缀>
    搜到会话后自动拉起对应的 agent 并恢复上下文。
    """
    if not args:
        print("用法: hub resume <关键词或session-id前缀>"); return

    query = " ".join(args)
    conn  = db()

    # 先尝试按 id 前缀直接匹配
    row = conn.execute(
        "SELECT * FROM sessions WHERE id LIKE ?", (query+"%",)
    ).fetchone()

    # 如果没直接匹配，做全文搜索，列出候选让用户选（排除 subagent 会话）
    if not row:
        hits = conn.execute("""
            SELECT DISTINCT s.id, s.source, s.project, s.started_at, s.updated_at, s.msg_count
            FROM messages_fts f
            JOIN messages m ON m.rowid = f.rowid
            JOIN sessions s ON s.id = m.session_id
            WHERE messages_fts MATCH ? AND s.project != 'subagents'
            ORDER BY s.updated_at DESC LIMIT 10
        """, (sanitize_fts(query),)).fetchall()
        if not hits:
            print(f"未找到包含「{query}」的会话"); return
        if len(hits) == 1:
            row = conn.execute("SELECT * FROM sessions WHERE id=?", (hits[0]["id"],)).fetchone()
        else:
            print(f"\n找到 {len(hits)} 个相关会话，选一个继续:\n")
            print(f"{'#':<3} {'来源':<8} {'项目':<28} {'最后更新':<17} {'消息':>5}  ID")
            print("─" * 72)
            for i, h in enumerate(hits, 1):
                print(f"{i:<3} {h['source']:<8} {h['project'][:26]:<28} "
                      f"{fmt_time(h['updated_at']):<17} {h['msg_count']:>5}  {h['id'][:8]}")
            print()
            try:
                choice = input("输入编号 (回车取消): ").strip()
                if not choice:
                    return
                idx = int(choice) - 1
                row = conn.execute("SELECT * FROM sessions WHERE id=?",
                                   (hits[idx]["id"],)).fetchone()
            except (ValueError, IndexError):
                print("无效编号"); return

    sid     = row["id"]
    source  = row["source"]
    project = row["project"]
    fpath   = row["file_path"]

    print(f"\n📁 找到会话: {source} / {project}")
    print(f"   ID     : {sid}")
    print(f"   时间   : {fmt_time(row['started_at'])} → {fmt_time(row['updated_at'])}")
    print(f"   消息数 : {row['msg_count']}")

    # 打印首条用户消息作为任务提示
    first_user = conn.execute(
        "SELECT text FROM messages WHERE session_id=? AND role='user' ORDER BY ts LIMIT 1",
        (sid,)
    ).fetchone()
    if first_user:
        print(f"\n   任务: {first_user['text'][:120]}")

    print()

    # 判断恢复命令
    if source == "claude":
        launch_cmd = ["claude", "--resume", sid]
        print(f"▶ 启动: claude --resume {sid[:8]}…\n")
        if sys.stdout.isatty():
            os.execvp("claude", launch_cmd)
        else:
            print(" ".join(launch_cmd))

    elif source == "codex":
        launch_cmd = ["codex", "resume", sid]
        print(f"▶ 启动: codex resume {sid[:8]}…\n")
        if sys.stdout.isatty():
            os.execvp("codex", launch_cmd)
        else:
            print(" ".join(launch_cmd))

    elif source == "opencode":
        launch_cmd = ["opencode", "--session", sid]
        print(f"▶ 启动: opencode --session {sid[:8]}…\n")
        if sys.stdout.isatty():
            os.execvp("opencode", launch_cmd)
        else:
            print(" ".join(launch_cmd))

    elif source == "antigravity":
        launch_cmd = ["agy", "--conversation", sid]
        print(f"▶ 启动: agy --conversation {sid[:8]}…\n")
        if sys.stdout.isatty():
            os.execvp("agy", launch_cmd)
        else:
            print(" ".join(launch_cmd))

    else:
        # 其他来源：导出最近 20 条消息为 markdown 上下文文件
        ctx_path = HUB_DIR / f"ctx_{sid[:8]}.md"
        msgs = conn.execute(
            "SELECT role, ts, text FROM messages WHERE session_id=? ORDER BY ts",
            (sid,)
        ).fetchall()
        lines = [f"# 恢复上下文 — {source}/{project}\n",
                 f"时间: {fmt_time(row['started_at'])} → {fmt_time(row['updated_at'])}\n"]
        for m in msgs[-20:]:
            icon = "User" if m["role"] == "user" else "Assistant"
            lines.append(f"\n## {icon} {fmt_time(m['ts'])}\n{m['text'][:600]}")
        ctx_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"⚠  {source} 暂不支持命令行直接恢复。")
        print(f"   已将最近 20 条消息导出到:\n   {ctx_path}")
        ctx_path = HUB_DIR / f"ctx_{sid[:8]}.md"
        msgs = conn.execute(
            "SELECT role, ts, text FROM messages WHERE session_id=? ORDER BY ts",
            (sid,)
        ).fetchall()
        lines = [f"# 恢复上下文 — {source}/{project}\n",
                 f"时间: {fmt_time(row['started_at'])} → {fmt_time(row['updated_at'])}\n"]
        for m in msgs[-20:]:  # 保留最近 20 条
            icon = "User" if m["role"] == "user" else "Assistant"
            lines.append(f"\n## {icon} {fmt_time(m['ts'])}\n{m['text'][:600]}")
        ctx_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"⚠  {source} 不支持命令行直接恢复。")
        print(f"   已将最近 20 条消息导出到:\n   {ctx_path}")
        print(f"\n   在 opencode 里用以下方式加载上下文:")
        print(f"   opencode  →  /read {ctx_path}\n")

def _compress_context(msgs, source, project):
    """用 claude -p 把长会话压缩成结构化摘要，失败则降级为截取最近 60 条"""
    if len(msgs) <= 20:
        return msgs, False  # 短会话不压缩

    # 拼接全部消息文本供摘要
    full_text = []
    for m in msgs:
        role = "用户" if m["role"] == "user" else "助手"
        full_text.append(f"[{role}] {fmt_time(m['ts'])}\n{m['text'][:1500]}")
    conversation = "\n\n---\n\n".join(full_text)

    prompt = f"""以下是来自 {source} 的 AI 会话（项目：{project}），共 {len(msgs)} 条消息。
请压缩为结构化交接摘要，格式如下（严格按此输出，不要多余说明）：

## 任务目标
<一句话描述这次会话要做什么>

## 已完成的工作
<按步骤列出已经完成的内容，每条一行>

## 关键结论 / 产出
<重要发现、方案决策、生成的文件/命令等>

## 未完成 / 待续
<还没做完的事，或下一步建议>

## 重要上下文
<对继续工作至关重要的背景信息，如环境变量、文件路径、特殊约束等>

---
会话内容如下：

{conversation[:12000]}"""

    try:
        result = subprocess.run(
            ["claude", "-p", prompt],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip(), True
    except Exception:
        pass
    return msgs, False  # 降级


# ── handoff ───────────────────────────────────────────────────
def cmd_handoff(args):
    """
    hub handoff <关键词或id> <claude|opencode>
    把任意来源的会话导出为上下文文件，交给目标 agent 继续工作。
    """
    if len(args) < 2 or args[-1] not in ("claude", "opencode", "antigravity"):
        print("用法: hub handoff <关键词或session-id前缀> <claude|opencode|antigravity>")
        print("  例: hub handoff ses_db06 claude     # opencode 会话 → claude 继续")
        print("  例: hub handoff 4f71898e opencode   # claude 会话 → opencode 继续")
        return

    target = args[-1]
    query  = " ".join(args[:-1])
    conn   = db()

    row = conn.execute(
        "SELECT * FROM sessions WHERE id LIKE ?", (query+"%",)
    ).fetchone()

    if not row:
        hits = conn.execute("""
            SELECT DISTINCT s.id, s.source, s.project, s.updated_at, s.msg_count
            FROM messages_fts f
            JOIN messages m ON m.rowid = f.rowid
            JOIN sessions s ON s.id = m.session_id
            WHERE messages_fts MATCH ? AND s.project != 'subagents'
            ORDER BY s.updated_at DESC LIMIT 10
        """, (sanitize_fts(query),)).fetchall()
        if not hits:
            print(f"未找到包含「{query}」的会话"); return
        if len(hits) == 1:
            row = conn.execute("SELECT * FROM sessions WHERE id=?",
                               (hits[0]["id"],)).fetchone()
        else:
            print(f"\n找到 {len(hits)} 个相关会话，选一个交接:\n")
            print(f"{'#':<3} {'来源':<8} {'项目':<28} {'最后更新':<17} {'消息':>5}  ID")
            print("─" * 72)
            for i, h in enumerate(hits, 1):
                print(f"{i:<3} {h['source']:<8} {h['project'][:26]:<28} "
                      f"{fmt_time(h['updated_at']):<17} {h['msg_count']:>5}  {h['id'][:8]}")
            print()
            try:
                choice = input("输入编号 (回车取消): ").strip()
                if not choice:
                    return
                row = conn.execute("SELECT * FROM sessions WHERE id=?",
                                   (hits[int(choice)-1]["id"],)).fetchone()
            except (ValueError, IndexError):
                print("无效编号"); return

    sid     = row["id"]
    source  = row["source"]
    project = row["project"]
    if source == target:
        print(f"该会话本身就是 {source} 的，直接用: hub resume {sid[:8]}")
        return

    # 导出会话：长会话先用 LLM 压缩成结构化摘要，短会话直接全量
    msgs = conn.execute(
        "SELECT role, ts, text FROM messages WHERE session_id=? ORDER BY ts",
        (sid,)
    ).fetchall()

    content, compressed = _compress_context(msgs, source, project)

    ctx_path = HUB_DIR / f"handoff_{sid[:8]}.md"
    if compressed:
        header = [
            f"# 会话交接上下文（已压缩）",
            f"",
            f"- 来源 agent: {source}（项目: {project}）",
            f"- 会话 ID: {sid}",
            f"- 原始消息数: {len(msgs)}，已压缩为结构化摘要",
            f"",
            f"---",
            f"",
            content,
        ]
    else:
        header = [
            f"# 会话交接上下文",
            f"",
            f"- 来源 agent: {source}（项目: {project}）",
            f"- 会话 ID: {sid}",
            f"- 时间范围: {fmt_time(row['started_at'])} → {fmt_time(row['updated_at'])}",
            f"- 共 {len(msgs)} 条消息，以下为最近 60 条",
            f"",
            f"---",
        ]
        for m in msgs[-60:]:
            role = "用户" if m["role"] == "user" else "助手"
            header.append(f"\n## [{role}] {fmt_time(m['ts'])}\n")
            text = m["text"][:2000] + ("\n…(截断)" if len(m["text"]) > 2000 else "")
            header.append(text)
    ctx_path.write_text("\n".join(header), encoding="utf-8")

    mode = "LLM 摘要" if compressed else f"全量 {min(len(msgs),60)} 条"
    print(f"\n📁 已导出会话: {source} / {project}  ({len(msgs)} 条消息, {mode})")
    print(f"   上下文文件: {ctx_path}")
    print(f"   交接目标:   {target}\n")

    prompt = (f"这是来自 {source} 的一个历史会话的完整上下文，"
              f"已导出到 {ctx_path}。请先完整阅读该文件，"
              f"理解之前的工作内容和结论，然后总结当前进度，"
              f"并等我给出下一步指令。不要重新开始无关的新任务。")

    if target == "claude":
        launch = ["claude", prompt]
        print(f"▶ 启动 claude 并加载上下文…\n")
        if sys.stdout.isatty():
            os.execvp("claude", launch)
        else:
            print(f"claude \"{prompt[:60]}…\"")

    elif target == "opencode":
        launch = ["opencode", "--session", f"handoff-{sid[:8]}", prompt]
        print(f"▶ 启动 opencode 并加载上下文…\n")
        if sys.stdout.isatty():
            os.execvp("opencode", launch)
        else:
            print(f"opencode --session handoff-{sid[:8]} \"{prompt[:60]}…\"")

    elif target == "antigravity":
        launch = ["agy", "-p", prompt]
        print(f"▶ 启动 antigravity 并加载上下文…\n")
        if sys.stdout.isatty():
            os.execvp("agy", launch)
        else:
            print(f"agy -p \"{prompt[:60]}…\"")

# ── index ─────────────────────────────────────────────────────
def cmd_index(args):
    rebuild = "--rebuild" in args
    idx     = HUB_DIR / "indexer.py"
    argv    = [sys.executable, str(idx)]
    if rebuild:
        argv.append("--rebuild")
    os.execv(sys.executable, argv)

# ── main ──────────────────────────────────────────────────────
COMMANDS = {
    "search":  cmd_search,
    "list":    cmd_list,
    "show":    cmd_show,
    "summary": cmd_summary,
    "resume":  cmd_resume,
    "handoff": cmd_handoff,
    "live":    cmd_live,
    "send":    cmd_send,
    "read":    cmd_read,
    "index":   cmd_index,
}

def main():
    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h","--help","help"):
        print(__doc__); return
    cmd = argv[0]
    if cmd not in COMMANDS:
        print(f"未知命令: {cmd}  可用: {' '.join(COMMANDS)}")
        sys.exit(1)
    COMMANDS[cmd](argv[1:])

if __name__ == "__main__":
    main()
