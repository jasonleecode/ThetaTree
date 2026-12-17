import {
  card,
  panel,
  line,
  table,
  cash,
  number,
  percent,
  tone,
  legName,
} from "./components.js";
import { names, aggregate } from "../core/greeks.js";
import {
  isOpen,
  mark,
  pnl,
  totals,
  yearProfit,
  daysBetween,
  addDays,
} from "../core/portfolio.js";
import { risk, shockedExposure } from "../core/risk.js";
import { insurance } from "../strategy/insurance.js";
import { reviewPanel } from "./monitor.js";
import { chartBox } from "./charts.js";
import { review } from "../strategy/review.js";
import { alerts } from "../alerts/engine.js";
export function holdings(positions, b, view) {
  if (!positions.length)
    return '<p class="empty">暂无持仓。请手动录入第一笔持仓。</p>';
  return table(
    [
      "持仓 / 到期日",
      "股 / 张",
      "单位成本",
      "当前估值",
      "DTE",
      "未实现盈亏",
      "",
    ],
    positions.map((p) => [
      "<b>" +
        p.symbol +
        "</b><small>" +
        legName(p) +
        " " +
        (p.type === "stock" ? "" : p.expiration) +
        "</small>",
      number(p.quantity),
      cash(p.entry),
      cash(mark(p, b)) +
        "<small>" +
        (p.type === "stock"
          ? view.stocks[p.symbol]
            ? "标的报价"
            : "手动参考价"
          : p.market != null && isOpen(p, b)
          ? view.rows.get(p.id)?.quote
            ? "买卖中点"
            : "手动估值"
          : isOpen(p, b)
          ? "BSM"
          : "待结算") +
        "</small>",
      p.type === "stock" ? "—" : daysBetween(b.asOf, p.expiration),
      '<span class="' + tone(pnl(p, b)) + '">' + cash(pnl(p, b)) + "</span>",
      '<button data-edit="' + p.id + '">编辑</button>',
    ]),
  );
}
export function greekPanel(b, symbol) {
  const g = aggregate(
    b.positions.filter((p) => p.symbol === symbol),
    b,
  );
  return panel(
    symbol + " · 净 Greeks",
    '<div class="greekgrid">' +
      names
        .map(
          (k, i) =>
            "<div><span><em>" +
            ["Δ", "Γ", "Θ", "ν", "ρ"][i] +
            "</em>Net " +
            k[0].toUpperCase() +
            k.slice(1) +
            "</span><strong>" +
            number(g[k]) +
            "</strong><small>" +
            [
              "等效股数",
              "股 / $1",
              "USD / 天",
              "USD / 1pp IV",
              "USD / 1pp 利率",
            ][i] +
            "</small></div>",
        )
        .join("") +
      "</div>",
    '<span class="pill">按持仓加权</span>',
  );
}
function historySeries(points) {
  const values = new Map(points.map((p) => [p.time, p.value]));
  const series =
    values.size > 1 ? [["已实现 + 未实现", (x) => values.get(x)]] : null;
  return { series, xs: [...values.keys()] };
}
export function dashboard(view, symbol, mode, points) {
  const b = view.book;
  if (!symbol) {
    const { series, xs } = historySeries(points);
    const html = panel(
      "当前已空仓",
      line("现金余额", cash(b.cash)) +
        line("已实现盈亏", cash(totals(b).realized)) +
        (series
          ? chartBox(series, true) +
            "<small>全账户历史采样，最后一次报价可能早于平仓成交。</small>"
          : ""),
      '<button class="primary" data-add>＋ 录入持仓</button>',
    );
    return { html, series, xs, history: true };
  }
  const report = review(view, symbol),
    a = report.before,
    t = report.trial;
  if (mode === "trial" && !t) mode = "profile";
  const history = mode === "history";
  const control =
    '<div class="switch">' +
    [
      ["profile", "价格情景"],
      ...(t ? [["trial", "调整对比"]] : []),
      ["history", "盈亏记录"],
    ]
      .map(
        ([key, text]) =>
          `<button data-mode="${key}" class="${
            key === mode ? "selected" : ""
          }">${text}</button>`,
      )
      .join("") +
    "</div>";
  let series, caption, xs;
  if (history) {
    ({ series, xs } = historySeries(points));
    caption =
      "全账户 · 每分钟保留一次行情估值，取最新报价时间。修改持仓快照、设置或切换行情源后重新记录。";
  } else if (mode === "trial") {
    series = [
      ["调整前", a.expiry],
      ["调整后", t.after.expiry],
    ];
    caption = "按试算成交价比较 " + a.end + " 到期盈亏，已含原持仓成本。";
  } else {
    series = [["当前估值", a.today]];
    if (b.positions.some((p) => p.symbol === symbol && p.type !== "stock"))
      series.push(["最终到期", a.expiry]);
    caption =
      "原始成本基准 · 当日模型曲线对齐当前浮盈亏。" +
      (series.length > 1 ? "最终到期 " + a.end + "，跨期按横轴同价结算。" : "");
  }
  const chart =
    (series
      ? chartBox(series, history)
      : '<div class="empty">已记录 ' +
        points.length +
        " 个时间点。自动行情取得两个不同分钟的完整报价后显示曲线。</div>") +
    "<small>" +
    caption +
    "</small>";
  const account = totals(b),
    r = risk(b.positions, b),
    ins = insurance(b);
  const rows = b.journal.filter((e) => e.type !== "stock");
  const premium = (since) =>
    rows.filter((e) => e.date >= since).reduce((s, e) => s + e.cashflow, 0);
  const monday = addDays(b.asOf, -((new Date(b.asOf).getUTCDay() + 6) % 7));
  const coverage = percent(r.coverage),
    ytd = yearProfit(b);
  const html =
    '<div class="cards">' +
    card("账户净资产", cash(account.nav), "USD · 含现金", "Portfolio") +
    card(
      "未实现盈亏",
      cash(account.unrealized),
      "持仓成本基准",
      "Payoff Analyzer",
      tone(account.unrealized),
    ) +
    card("现金余额", cash(b.cash), "指派后 " + cash(r.reserve), "cash") +
    card(
      "正股名义保护",
      coverage,
      "最低目标 " + percent(b.minimumCoverage),
      "Insurance Manager",
      r.coverage == null ? "" : r.coverage < b.minimumCoverage ? "warn" : "pos",
    ) +
    '</div><div class="maincols">' +
    panel(history ? "账户盈亏" : symbol + " · 收益曲线", chart, control) +
    reviewPanel(report, view, symbol) +
    "</div>" +
    greekPanel(b, symbol) +
    panel(
      "手动持仓",
      holdings(b.positions, b, view),
      '<button data-page="Portfolio">逐腿 Greeks</button>',
    ) +
    panel(
      "全账户风险",
      '<div class="ringarea"><div class="ring" style="--coverage:' +
        (r.coverage ?? 0) * 100 +
        '%"><b>' +
        coverage +
        "</b></div><div><b>Put protection</b><small>正股名义保护比例</small></div></div>" +
        line("Cash reserve", cash(r.reserve)) +
        line("Assignment exposure", cash(r.assignment)) +
        line("Uncovered calls", number(r.uncovered) + " 股") +
        line(
          "Liquidity risk",
          r.reserve < 0 ? "指派资金不足" : "指派现金充足",
        ) +
        line("Active alerts", String(alerts(b).length)),
    ) +
    panel(
      "账户活动",
      '<div class="grid2"><div>' +
        line("股票市值", cash(account.stock)) +
        line("期权市值", cash(account.options)) +
        line("已实现收益", cash(account.realized)) +
        line("年度累计交易盈亏", ytd === null ? "缺年初估值" : cash(ytd)) +
        line("全标的 −10% 敞口¹", cash(shockedExposure(b, -0.1))) +
        "</div><div>" +
        line("本周权利金净现金流", cash(premium(monday))) +
        line("本月权利金净现金流", cash(premium(b.asOf.slice(0, 7) + "-01"))) +
        line("年度保险支出", cash(ins.spent)) +
        line("全标的 +10% 敞口¹", cash(shockedExposure(b, 0.1))) +
        "</div></div><small>¹ 同日同 IV 的模型价值变化。流动性指标仅衡量指派资金。</small>",
    );
  return { html, series, xs, history };
}
