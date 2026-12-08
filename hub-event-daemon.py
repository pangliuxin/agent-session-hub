#!/usr/bin/env python3
"""
hub-event-daemon.py — 监听 hc events，本地 agent 变为 idle 时触发增量 hub index
只处理本机终端（无 machine/ 前缀），忽略远端。
"""
import subprocess, json, sys, os, time
from pathlib import Path

HUB_DIR  = Path(__file__).resolve().parent
HC       = Path.home() / ".local/bin/hc"
INDEXER  = HUB_DIR / "indexer.py"
PYTHON   = sys.executable

AGENT_TYPES = {"claude-code", "opencode", "codex", "pi"}

last_indexed = 0
MIN_INTERVAL = 30  # 同一终端两次触发之间最少间隔秒数
cooldown: dict[str, float] = {}


def run_index():
    global last_indexed
    now = time.time()
    if now - last_indexed < 10:
        return
    last_indexed = now
    result = subprocess.run([PYTHON, str(INDEXER)], capture_output=True, text=True)
    ts = time.strftime("%H:%M:%S")
    if result.returncode == 0:
        # 只打印摘要行
        for line in result.stdout.splitlines():
            if "完成" in line:
                print(f"[{ts}] ✅ {line.strip()}")
    else:
        print(f"[{ts}] ⚠ index 失败: {result.stderr[:200]}")


def handle_event(ev: dict):
    params = ev.get("params", {})
    terminal = params.get("terminal", "")
    etype    = params.get("type", "")
    data     = params.get("data", {})

    # 只处理本机终端（远端带 machine/ 前缀如 herdr/t2、47server/t3）
    if "/" in terminal:
        return

    # status 事件：agent 变为 idle/done 时触发
    if etype == "status":
        status = data.get("status", {})
        state  = status.get("state") if isinstance(status, dict) else None
        app    = status.get("app", "") if isinstance(status, dict) else ""

        if state in ("idle", "done") and any(a in app for a in AGENT_TYPES):
            now = time.time()
            last = cooldown.get(terminal, 0)
            if now - last >= MIN_INTERVAL:
                cooldown[terminal] = now
                ts = time.strftime("%H:%M:%S")
                print(f"[{ts}] 🔔 {terminal} ({app}) → {state}，触发增量索引…")
                run_index()


def main():
    print(f"[hub-event-daemon] 启动，监听本机 agent 状态变更…")
    print(f"[hub-event-daemon] 触发条件: 本机 agent 变为 idle/done，冷却 {MIN_INTERVAL}s")

    while True:
        try:
            proc = subprocess.Popen(
                [str(HC), "events"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True, bufsize=1
            )
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                    handle_event(ev)
                except json.JSONDecodeError:
                    pass
            proc.wait()
        except Exception as e:
            print(f"[hub-event-daemon] 连接断开: {e}，5 秒后重连…")
        time.sleep(5)


if __name__ == "__main__":
    main()
