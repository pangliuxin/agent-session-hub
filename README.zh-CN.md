# agent-session-hub

**AI 编码 agent 统一会话中枢** —— 用一条命令搜索、恢复、跨 agent 交接 Claude Code / OpenCode / Codex 的所有会话。

[English](./README.md) | 中文

## 解决什么问题

当你同时在多个 AI agent（Claude Code、OpenCode、Codex）之间切换、跨项目跨机器工作时，会话散落在互不兼容的格式和目录里。想找"上周我处理 k8s RBAC 那个事"，得翻四套历史记录。想让一个 agent 接手另一个 agent 的会话，只能从零开始。

**agent-session-hub** 一次解决：

- **统一索引** —— 所有 agent 的全部会话，SQLite FTS5 全文检索
- **一条命令恢复** —— 关键词搜索 → 排名列表选一个 → 自动启动正确的 agent，完整上下文恢复
- **跨 agent 交接** —— 把 OpenCode 的会话交给 Claude Code 继续（或反过来），长会话自动用 LLM 压缩成结构化摘要桥接上下文
- **事件驱动索引** —— agent 空闲时自动增量索引，不靠定时轮询
- **Herdr 侧边栏面板** —— 不离开窗口就能看到 agent 实时状态、搜索会话

## 支持的 agent

| Agent | 会话存储位置 | 恢复命令 |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | `claude --resume <id>` |
| OpenCode | `~/.local/share/opencode/opencode.db` | `opencode --session <id>` |
| Codex | `~/.codex/sessions/**/*.jsonl.zst` | `codex resume <id>` |
| Antigravity (Gemini) | `~/.gemini/antigravity-cli/conversation_summaries.db` | `agy --conversation <id>` |

## 安装

```bash
git clone https://github.com/pangliuxin/agent-session-hub ~/.local/share/agent-session-hub
cd ~/.local/share/agent-session-hub
pip install zstandard   # Codex .zst 解压需要

# 把 CLI 加入 PATH
ln -sf ~/.local/share/agent-session-hub/hub.py ~/.local/bin/hub
chmod +x ~/.local/bin/hub

# 建立初始索引
hub index
```

## 使用

```bash
# 跨所有 agent 全文搜索
hub search kubeconfig
hub search "k8s rbac"
hub search 容灾

# 列出会话
hub list
hub list --source claude
hub list --project k8s

# 查看某次会话
hub show 4f71898e          # 完整记录
hub summary 4f71898e       # 只看任务 + 最终结论

# 恢复 —— 搜索 → 排名列表选择 → agent 带完整上下文启动
hub resume k8s rbac
hub resume 容灾
hub resume 4f71898e        # 直接按 id 前缀

# 跨 agent 交接（长会话自动 LLM 压缩摘要）
hub handoff k8s rbac opencode    # claude 会话 → opencode
hub handoff ses_db06 claude      # opencode 会话 → claude

# 实时 agent 状态（依赖 Herdr）
hub live
hub read t23               # 读取某 agent 的屏幕
hub send t23 "继续"        # 给某 agent 发消息

# 手动更新索引
hub index
hub index --rebuild        # 从零全量重建
```

## 搜索语法（SQLite FTS5）

```bash
hub search "k8s rbac"          # AND：两个词都要出现
hub search "k8s OR 多活"        # OR
hub search "kube*"             # 前缀匹配
hub search "\"同城多活\""       # 精确短语
hub search "密钥 NOT 证书"      # NOT
```

> 含连字符的关键词（如 `wink-deploy`）会自动处理为分词搜索，不会报错。

## 配合 Herdr 的事件驱动索引

如果你用 [Herdr](https://herdr.dev)，本地 agent 一空闲就自动索引：

```bash
# 启动事件守护进程（keep-alive 后台终端）
hc run --bg --keep ~/.local/share/agent-session-hub/hub-event-daemon.sh

# 确认在跑
hc ls --all
```

## Herdr 侧边栏面板

把 `herdr-mod-hub-panel/` 复制到 `~/.config/herdr-app/mods/hub-panel/`，Herdr 会立刻热加载。侧边栏出现：

- 本机 agent 实时列表（点击聚焦）
- 会话搜索（复制关键词，点搜索框）
- 点结果行 → `hub resume <id>` 命令进剪贴板
- 点搜索框再次点击 → 清空重新输入

## 安全

- **索引前脱敏** —— 匹配 `LTAI…`（阿里云）、`AKIA…`（AWS）、`sk-…`（OpenAI）、`password=/token=` 键值对的内容替换为 `[REDACTED]`。原始会话文件不会被修改。
- `index.sqlite` 含完整会话文本。放在加密卷上（macOS 开 FileVault：`fdesetup status`）。
- 建议 `chmod 700 ~/.local/share/agent-session-hub` 限制访问。

## 架构

```
~/.claude/projects/**/*.jsonl          ─┐
~/.local/share/opencode/opencode.db    ─┼─ indexer.py ──► index.sqlite (FTS5)
~/.codex/sessions/**/*.jsonl.zst       ─┘
                                              │
                                           hub.py
                              ┌────────────────────────────┐
                              │  search / list / show       │
                              │  resume / handoff           │
                              │  live / read / send (hc)   │
                              └────────────────────────────┘
```

## 文件说明

| 文件 | 用途 |
|---|---|
| `hub.py` | CLI：search、list、show、summary、resume、handoff、live、read、send、index |
| `indexer.py` | 解析 Claude / OpenCode / Codex 会话 → SQLite FTS5 |
| `hub-event-daemon.py` | 监听 `hc events`，agent 空闲时触发索引 |
| `hub-event-daemon.sh` | Herdr keep-alive 终端包装脚本 |
| `herdr-mod-hub-panel/` | Herdr 侧边栏 mod |

## 环境要求

- Python 3.10+
- `zstandard` pip 包（Codex 支持）
- Claude Code、OpenCode、Codex 至少一个
- [Herdr](https://herdr.dev)（可选，用于 `hub live/read/send` 和侧边栏面板）

## 路线图

- [ ] 支持 Cursor / Gemini CLI 会话
- [ ] 跨机器索引同步
- [ ] handoff 交互式向导
- [ ] Web 界面

## 许可

MIT
