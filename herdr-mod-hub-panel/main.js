// Hub Panel mod — 显示本机活跃 agent + hub 搜索（点击复制 resume 命令）
import { View, div } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { agents, run, exec, home } from "herdr";

const PYTHON = "python3";
const HUB_PY = `${home()}/.local/share/agent-session-hub/hub.py`;

const STATUS_COLOR = {
  working: "#f59e0b",
  blocked: "#ef4444",
  done:    "#22c55e",
  idle:    "#6b7280",
};
const STATUS_ICON = {
  working: "⚡",
  blocked: "🔴",
  done:    "✅",
  idle:    "💤",
};

function localAgents() {
  return (agents() ?? []).filter(a => !a.address.includes("/"));
}

export default class HubPanel extends View {
  init(_props, cx) {
    this.query     = "";
    this.results   = [];
    this.searching = false;
    this.message   = "";
    cx.timer.every(5000, cx => cx.notify());
  }

  async doSearch(cx) {
    if (!this.query.trim()) return;
    this.searching = true;
    this.results   = [];
    this.message   = "";
    cx.notify();
    try {
      const r = await exec(PYTHON, [HUB_PY, "search", this.query], { timeout: 15000 });
      const lines = (r.stdout ?? "").split("\n").filter(l => l.trim());
      this.results = lines.slice(0, 30);
      if (!lines.length) this.message = "未找到结果";
    } catch (e) {
      this.message = "搜索失败: " + String(e).slice(0, 60);
    }
    this.searching = false;
    cx.notify();
  }

  async doIndex(cx) {
    this.message = "正在更新索引…";
    cx.notify();
    try {
      const r = await exec(PYTHON, [HUB_PY, "index"], { timeout: 60000 });
      const summary = (r.stdout ?? "").split("\n").find(l => l.includes("完成")) ?? "索引完成";
      this.message = "✅ " + summary.trim();
    } catch (e) {
      this.message = "索引失败: " + String(e).slice(0, 80);
    }
    cx.notify();
  }

  render(cx) {
    const t  = cx.theme();
    const c  = t?.colors ?? {};
    const bg       = c.background  ?? "#1a1a1a";
    const fg       = c.text        ?? "#e0e0e0";
    const muted    = c.text_muted  ?? "#888888";
    const border   = c.border      ?? "#333333";
    const elemBg   = c.element_background   ?? "#2a2a2a";
    const elemHov  = c.element_hover        ?? "#3a3a3a";
    const ghostAct = c.ghost_element_active ?? "#444444";
    const ag = localAgents();

    const header = h_flex()
      .w_full().px(12).py(8).gap(6)
      .child(div().flex_1().text_size(13).font_weight(600).text_color(fg).child("🤖 Hub"))
      .child(
        div().px(8).py(3)
          .bg(elemBg)
          .rounded(6)
          .cursor_pointer()
          .on_click((_e, cx) => this.doIndex(cx))
          .child(div().text_size(11).text_color(muted).child("⟳ 更新索引"))
      );

    const agentRows = ag.length === 0
      ? [div().px(12).child(div().text_size(12).text_color(muted).child("无活跃 Agent"))]
      : ag.map(a => {
          const st    = a.status ?? "idle";
          const icon  = STATUS_ICON[st] ?? "·";
          const stClr = STATUS_COLOR[st] ?? muted;
          const name  = (a.title || a.address || "?").slice(0, 28);
          return h_flex()
            .w_full().px(12).py(5).gap(8)
            .rounded(6)
            .cursor_pointer()
            .hover(d => d.bg(elemHov))
            .on_click(() => run("pane.focus", { terminal: a.address }))
            .child(div().text_size(12).w(16).child(icon))
            .child(div().flex_1().text_size(12).text_color(fg).truncate().child(name))
            .child(div().text_size(11).text_color(stClr).child(st));
        });

    const agentSection = v_flex()
      .w_full().gap(2).pb(8)
      .child(div().px(12).pb(4).text_size(11).font_weight(500).text_color(muted)
        .child(`本机 Agent (${ag.length})`))
      .children(agentRows);

    const divider = div().mx(12).h(1).bg(border);

    const searchBox = h_flex()
      .w_full().px(12).py(8).gap(6)
      .child(
        div().flex_1().px(8).py(5)
          .bg(elemBg)
          .rounded(6)
          .border(1).border_color(border)
          .child(div().text_size(12)
            .text_color(this.query ? fg : muted)
            .truncate()
            .child(this.query || "复制关键词后点击此处搜索"))
          .on_click((_e, cx) => {
            const clip = cx.read_from_clipboard()?.trim();
            if (clip) {
              this.query = clip;
              this.doSearch(cx);
            } else {
              this.message = "剪贴板为空：先复制关键词";
              cx.notify();
            }
          })
      )
      .child(
        div().px(10).py(5)
          .bg(ghostAct)
          .rounded(6)
          .cursor_pointer()
          .on_click((_e, cx) => { if (!this.searching) this.doSearch(cx); })
          .child(div().text_size(12).text_color(fg).child(this.searching ? "…" : "搜"))
      );

    const msgRow = this.message
      ? [div().px(12).pb(4).child(
          div().text_size(11).text_color(muted).truncate().child(this.message)
        )]
      : [];

    const resultRows = this.results.map(line => {
      const idMatch = line.match(/id:([a-f0-9\-]{8,})/);
      const isHeader = line.startsWith("📁");
      const shown = line.replace(/^[📁🤖👤]\s*/, "").slice(0, 72);
      return div()
        .w_full().px(12).py(3)
        .rounded(4)
        .cursor_pointer()
        .hover(d => d.bg(elemHov))
        .on_click((_e, cx) => {
          if (idMatch) {
            const cmd = `hub resume ${idMatch[1].slice(0, 8)}`;
            cx.write_to_clipboard(cmd);
            this.message = `已复制: ${cmd}`;
            cx.notify();
          }
        })
        .child(
          div().text_size(isHeader ? 12 : 11)
            .text_color(isHeader ? fg : muted)
            .truncate()
            .child(shown)
        );
    });

    const footer = div().px(12).pt(6).pb(8)
      .child(div().text_size(10).text_color(muted)
        .child("点击会话行 → resume 命令进剪贴板"));

    return v_flex()
      .w_full().h_full()
      .bg(bg)
      .children([
        header,
        agentSection,
        divider,
        searchBox,
        ...msgRow,
        ...resultRows,
        footer,
      ]);
  }
}
