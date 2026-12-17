import {
  cash,
  esc,
  number,
  percent,
  panel,
  legName,
  line,
  table,
  tone,
} from "./components.js";
import { feeds, easternTime } from "../core/market.js";
import { aggregate, names } from "../core/greeks.js";
import { isOpen, daysBetween } from "../core/portfolio.js";

export function feedBar(view, enabled, pending, symbol) {
  const q = view.stocks[symbol];
  const status = view.live ? "实时快照" : view.time ? "参考估值" : "手动快照";
  const source = view.feed ? feeds[view.feed] : enabled ? "等待行情" : "已暂停";
  const notes = [...view.issues];
  if (enabled && view.time && !view.direct)
    notes.push("部分期权使用本地 BSM 估算，来源见 Portfolio");
  return `<section class="feed">
    <div class="feedtop"><div class="row">
    <b class="${view.live ? "pos" : "warn"}">${status}</b>
    <span>${source}</span>
    ${
      symbol
        ? `<strong>${symbol} ${cash(view.book.quotes[symbol])}</strong>`
        : ""
    }
    <span>${
      q ? easternTime(q.time * 1000) + " ET" : "估值日 " + view.book.asOf
    }</span>
    </div><div class="actions">
    ${
      enabled
        ? `<button data-refresh ${pending ? "disabled" : ""}>${
            pending ? "获取中…" : "刷新"
          }</button>`
        : ""
    }
    <button data-toggle-feed>${
      enabled ? "切回手动" : "开启自动行情"
    }</button></div></div>
    ${
      notes.length
        ? `<small class="warn">${esc(notes.join(" · "))}</small>`
        : ""
    }
    </section>`;
}

export function greekRows(view) {
  const b = view.book;
  return panel(
    "逐腿 Greeks 与行情来源",
    table(
      [
        "标的 / 合约",
        "标的参考价",
        "买 / 卖",
        "IV",
        "估值依据",
        "报价时间 · ET",
        "Δ",
        "Γ",
        "Θ",
        "Vega",
        "Rho",
      ],
      b.positions.map((p) => {
        const g = aggregate([p], b),
          stock = p.type === "stock";
        const source = view.rows.get(p.id),
          q = stock ? view.stocks[p.symbol] : source?.quote;
        const kind = stock
          ? q
            ? "行情"
            : "手动"
          : !isOpen(p, b)
          ? "待结算"
          : source?.kind ??
            (Object.keys(p.greeks ?? {}).length
              ? "手动 Greeks / BSM"
              : "录入 IV · BSM");
        return [
          p.symbol +
            " " +
            legName(p) +
            (stock ? "" : "<small>" + p.expiration + "</small>"),
          cash(b.quotes[p.symbol]),
          q?.bid ? cash(q.bid) + " / " + cash(q.ask) : "—",
          stock ? "—" : percent(p.iv),
          kind,
          q ? easternTime(q.time * 1000) : "—",
          ...names.map((k) => number(g[k])),
        ];
      }),
    ) +
      '<small class="note">已计入方向、数量与乘数。Θ 按日，Vega 与 Rho 按一个百分点。行情时间取自报价，数据源未单列 Greeks 时间。</small>',
  );
}

export function reviewPanel(r, view, symbol) {
  const b = view.book,
    t = r.trial,
    a = r.before,
    items = [];
  const add = (title, detail, cls = "warn") =>
    items.push(
      `<div class="advice"><b class="${cls}">${title}</b><small>${detail}</small></div>`,
    );
  if (r.unsettled)
    add(
      "先核实已到期合约",
      "请手动登记结算。曲线暂按情景价结算，暂停调整试算。",
      "neg",
    );
  if (r.assignment && r.reserve < 0)
    add(
      "全账户指派缺口 " + cash(-r.reserve),
      "按全部卖出 Put 同时指派测算。优先核对备付现金与可回补的合约。",
      "neg",
    );
  if (r.uncovered)
    add(
      "交割缺口 " + number(r.uncovered) + " 股",
      "先核对卖出 Call 对应的正股及价差保护，再评估回补。",
      "neg",
    );
  if (r.shares < 0)
    add(
      "净空头 " + number(-r.shares) + " 股",
      "检查快速上涨时的回补资金与看涨保护。",
    );
  if (r.shortGamma)
    add(
      "净 Gamma " + number(a.greeks.gamma),
      "已越过负 Gamma 警戒线。优先比较缩减卖方敞口，核对会放弃的 Theta。",
    );
  if (r.excess)
    add(
      "净 |Delta| 超出上限 " + number(r.excess) + " 股",
      "当前净 Delta " +
        number(a.greeks.delta) +
        " 股。复核方向仓位，保留卖出 Call 需要的正股。",
    );
  if (r.weak.length)
    add(
      "复核近端保护",
      r.weak.length +
        " 笔 Long Put 的 |Delta| 低于设定值。对比移高行权价的成本，保留远端保护的作用。",
    );
  if (r.renewing.length) {
    const p = r.renewing[0];
    add(
      "复核 " + p.expiration + " 的保护",
      "最近一笔 Long Put 还剩 " +
        daysBetween(b.asOf, p.expiration) +
        " 天，比较续期成本与保护中断风险。",
    );
  }
  if (r.gap) {
    const qty = Math.ceil(r.gap / 100);
    add(
      "保护缺口 " + number(r.gap) + " 股",
      "按 " +
        percent(b.minimumCoverage) +
        " 的名义目标，需再覆盖约 " +
        qty +
        " 张标准 Put（100 股/张）。" +
        (r.remaining > 0
          ? "剩余保费预算 " + cash(r.remaining) + "，核对行权价及期限。"
          : "本年预算已用完，先复核预算或减少敞口。"),
    );
  }
  if (a.slope > 0 && !r.unsettled)
    add(
      "左尾仍有损失",
      "在到期曲线最左段，标的每跌 $1 再亏 " +
        cash(a.slope) +
        "。核对正股与卖出 Put 的合计风险。",
    );
  if (t) {
    const stock = t.p.type === "stock";
    const label = stock
      ? (t.p.quantity < 0 ? "减持" : "回补") +
        number(Math.abs(t.p.quantity)) +
        " 股"
      : (t.p.quantity < 0 ? "回补" : "增购") +
        " 1 张 " +
        (t.p.type === "put" ? "Put" : "Call");
    add(
      t.reason + " · 试算" + label,
      (stock ? "" : t.p.expiration + " / K " + cash(t.p.strike) + "，") +
        "按" +
        (t.bidAsk ? (t.cost < 0 ? "买一" : "卖一") : "估值") +
        (t.cost < 0 ? "收回 " : "支出 ") +
        cash(Math.abs(t.cost)) +
        "。净 Δ " +
        number(a.greeks.delta) +
        " → " +
        number(t.after.greeks.delta) +
        "，净 Γ " +
        number(a.greeks.gamma) +
        " → " +
        number(t.after.greeks.gamma) +
        "，日 Θ " +
        cash(a.greeks.theta) +
        " → " +
        cash(t.after.greeks.theta) +
        "。" +
        (t.released ? "指派备付减少 " + cash(t.released) + "。" : "") +
        (t.overBudget ? "超出剩余保险预算。" : "") +
        (t.cashShortfall ? "账面现金不足。" : "") +
        (t.reserveAfter < 0
          ? "调整后备付缺口 " + cash(-t.reserveAfter) + "。"
          : ""),
      t.cashShortfall || t.overBudget || t.reserveAfter < 0 || !view.live
        ? "warn"
        : "pos",
    );
  }
  if (!items.length)
    add("暂未触发结构调整", "继续跟踪压力损失、保护期限与现金占用。", "pos");
  const value = (n) => '<span class="' + tone(n) + '">' + cash(n) + "</span>";
  return panel(
    symbol + " · 调整建议",
    (view.live
      ? ""
      : '<small class="warn">仅供情景复核。行情或 Greeks 未达到实时条件。</small>') +
      items.join("") +
      line("跳跌 50% · IV +20pp", value(a.crash)) +
      line("跳涨 50% · IV +20pp", value(a.rally)) +
      (t
        ? line(
            "试算后跳跌 / 跳涨",
            value(t.after.crash + t.after.start - a.start) +
              " / " +
              value(t.after.rally + t.after.start - a.start),
          )
        : "") +
      '<small class="note">同日模型价值变化。有买卖盘时计入价差，未计新增手续费及滑点。仅分析，不下单。</small>',
    '<button data-page="Risk Monitor">全部提醒</button>',
  );
}

export function welcome(b, enabled) {
  return panel(
    "从你的持仓开始",
    `<div class="onboard"><div>
    <h3>先录入正股或一份期权</h3>
    <p>每笔持仓单独填写数量、方向与成本。同一标的的合约会合并分析，期初持仓不会扣减现金。</p>
    <div class="actions"><button class="primary" data-add>＋ 录入第一笔持仓</button>
    <button data-page="Settings">现金与风控设置</button></div></div><div>
    ${line("现金余额", cash(b.cash))}${line("年度保险预算", cash(b.budget))}
    ${line("最低名义覆盖", percent(b.minimumCoverage))}</div></div>
    <div class="row note"><button data-toggle-feed>${
      enabled ? "关闭自动行情" : "开启自动行情"
    }</button><span>账簿保存在当前浏览器，自动行情只发送标的及合约代码。预算和覆盖为示例设置，可自行调整。</span></div>
    <small class="note">公开模式使用美股参考价与录入 IV，配置 Alpaca 后可获取期权快照。</small>`,
    "<button data-demo>载入演示账户</button>",
  );
}
