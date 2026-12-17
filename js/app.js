import { rules } from "./alerts/rules.js";
import { load, save, validate, emptyBook } from "./core/storage.js";
import {
  closePosition,
  daysBetween,
  mark,
  units,
  pnl,
} from "./core/portfolio.js";
import { expiryStats } from "./core/payoff.js";
import {
  cash,
  number,
  percent,
  icon,
  pages,
  panel,
  table,
  field,
  legName,
} from "./ui/components.js";
import { draw, clearChart } from "./ui/charts.js";
import { dashboard, holdings, greekPanel } from "./ui/dashboard.js";
import {
  scenario,
  samples,
  payoffPage,
  labPage,
  rollPage,
} from "./ui/analyzers.js";
import {
  settings,
  riskPage,
  insurancePage,
  journalPage,
} from "./ui/account.js";
import { editor, readPosition, updateEstimate } from "./ui/editor.js";

import { QuoteMonitor } from "./core/monitor.js";
import { today, fetchQuotes, easternTime } from "./core/market.js";
import { feedBar, greekRows, welcome } from "./ui/monitor.js";
import { mountMarketWatch } from "./ui/market-watch.js";

import { mountSandbox } from "./ui/sandbox.js";
let leaveMarket, leaveSandbox;
const app = document.querySelector("#app"),
  dialog = document.querySelector("#dialog");
let account,
  revision = 0,
  symbol = "",
  scenarioInputs = {},
  rollInputs = {},
  period = "all",
  dashboardMode = "profile",
  busy = false;
const monitor = new QuoteMonitor(() => {
  if (
    account &&
    !busy &&
    !dialog.open &&
    !document.activeElement.matches("input,select,textarea") &&
    pages.indexOf(page()) <= 6
  )
    render();
});
const hasDemo = (book) =>
  book.positions.some((p) => ["demo-put", "demo-stock"].includes(p.id));
const editingBook = () =>
  monitor.enabled && account.asOf < today()
    ? { ...account, asOf: today() }
    : account;
const titles = [
  "持仓与风险",
  "持仓管理",
  "Payoff analyzer",
  "Roll analyzer",
  "Antifragility lab",
  "Insurance manager",
  "Risk monitor",
  "Trade journal",
  "市场观察",
  "模拟沙盘",
  "Workspace settings",
];
const descriptions = [
  "跟踪组合盈亏、尾部敞口与保护成本。",
  "管理股票、期权及组合持仓。",
  "比较标的价格、时间与波动率对损益的影响。",
  "比较平旧开新的现金流、损益与 Greeks。",
  "观察下跌尾部的收益斜率与压力情景。",
  "跟踪保险预算、保费支出和保护结构。",
  "检查指派现金、覆盖水平与保险期限。",
  "按成交区分现金流和已实现收益。",
  "查看全球市场指标、自选股报价与历史走势。",
  "用独立模拟持仓试验比率价差、W 型结构与动态对冲。",
  "设置账户、模型参数与本地数据。",
];
function page() {
  try {
    const name = decodeURIComponent(location.hash.slice(1));
    return pages.includes(name) ? name : pages[0];
  } catch {
    return pages[0];
  }
}
function notify(message) {
  const el = document.querySelector("#toast");
  el.textContent = message;
  clearTimeout(notify.timer);
  notify.timer = setTimeout(() => (el.textContent = ""), 4800);
}
function render() {
  leaveSandbox?.();
  leaveSandbox = null;
  leaveMarket?.();
  leaveMarket = null;
  clearChart();
  const active = page(),
    idx = pages.indexOf(active);
  document.querySelector("#nav").innerHTML = pages
    .map(
      (n) =>
        '<button data-page="' +
        n +
        '" class="' +
        (n === active ? "active" : "") +
        '" ' +
        (n === active ? 'aria-current="page"' : "") +
        ">" +
        icon(n) +
        n +
        "</button>",
    )
    .join("");
  document.querySelector("#crumb").textContent = active;
  const view = monitor.view(),
    b = view.book;
  const symbols = [...new Set(b.positions.map((p) => p.symbol))];
  if (!symbols.includes(symbol)) symbol = symbols[0] ?? "";
  const c = scenario(b, symbol, active === "Dashboard" ? {} : scenarioInputs);
  let content,
    series,
    xs,
    history,
    legs = c.legs,
    spot = c.spot;
  const empty = !symbols.length && idx < 6 && !(idx === 0 && b.journal.length);
  switch (empty ? "empty" : active) {
    case "empty":
      content = welcome(b, monitor.enabled);
      break;
    case "Dashboard": {
      const result = dashboard(view, symbol, dashboardMode, monitor.points);
      content = result.html;
      ({ series, xs, history } = result);
      break;
    }
    case "Portfolio":
      content =
        panel("手动持仓", holdings(b.positions, b, view)) +
        greekPanel(b, symbol) +
        greekRows(view) +
        panel(
          "Position analytics",
          table(
            [
              "Instrument",
              "Moneyness",
              "Intrinsic",
              "Extrinsic",
              "Break-even",
              "Max profit",
              "Max loss",
              "Notional",
              "Cash secured",
              "ROC¹",
              "年化¹",
            ],
            b.positions.map((p) => {
              const s = b.quotes[p.symbol],
                intrinsic =
                  p.type === "stock"
                    ? 0
                    : Math.max(
                        0,
                        p.type === "put" ? p.strike - s : s - p.strike,
                      ),
                stats = expiryStats([p], b);
              const capital = stats.maxLoss,
                roc =
                  Number.isFinite(capital) && capital > 0
                    ? pnl(p, b) / capital
                    : null,
                days = daysBetween(p.open, b.asOf);
              return [
                p.symbol + " " + legName(p),
                p.type === "stock"
                  ? "—"
                  : s === p.strike
                  ? "ATM"
                  : intrinsic
                  ? "ITM"
                  : "OTM",
                p.type === "stock" ? "—" : cash(intrinsic),
                p.type === "stock" ? "—" : cash(mark(p, b) - intrinsic),
                stats.roots.map(cash).join(" / ") || "—",
                cash(stats.maxProfit),
                cash(stats.maxLoss),
                cash(Math.abs(s * units(p))),
                cash(
                  p.type === "put" && p.quantity < 0 ? -units(p) * p.strike : 0,
                ),
                percent(roc),
                roc !== null && days > 0 ? percent((roc * 365) / days) : "—",
              ];
            }),
          ) +
            '<p class="note">¹ 按单腿最大风险资本计算，年化使用简单折算。跨腿抵消效果见 Payoff Analyzer。</p>',
        );
      break;
    case "Payoff Analyzer":
      content = payoffPage(c, scenarioInputs);
      series = c.series;
      break;
    case "Antifragility Lab":
      content = labPage(c, scenarioInputs, symbol);
      series = c.series;
      break;
    case "Roll Analyzer": {
      const result = rollPage(b, symbol, rollInputs);
      content = result.html;
      series = result.series;
      legs = result.legs;
      spot = b.quotes[symbol];
      break;
    }
    case "Insurance Manager":
      content = insurancePage(scenario(b, symbol, {}), b);
      break;
    case "Risk Monitor":
      content = riskPage(b);
      break;
    case "Trade Journal":
      content = journalPage(b, period);
      break;
    case "市场观察":
      content = '<div id="market-watch"></div>';
      break;
    case "模拟沙盘":
      content = '<div id="sandbox"></div>';
      break;
    case "Settings":
      content = settings(account);
      break;
  }
  const selector =
    '<select aria-label="分析标的" id="symbol">' +
    symbols
      .map(
        (k) =>
          "<option " + (k === symbol ? "selected" : "") + ">" + k + "</option>",
      )
      .join("") +
    "</select>";
  app.innerHTML =
    '<div class="pagehead"><div><div class="eyebrow">THETATREE / ' +
    (idx === 0 ? "TERMINAL" : active.toUpperCase()) +
    "</div><h1>" +
    titles[idx] +
    '</h1><p class="subtitle">' +
    descriptions[idx] +
    '</p></div><div class="actions">' +
    (idx < 6 && symbols.length ? selector : "") +
    (idx < 2 && symbols.length
      ? '<button class="primary" data-add>＋ 录入持仓</button>'
      : "") +
    "</div></div>" +
    (idx <= 6 && hasDemo(account)
      ? '<div class="demo-notice">账簿含演示持仓，请勿与实际持仓混用。<button data-empty>新建空账户</button></div>'
      : "") +
    (idx <= 6 && symbols.length
      ? feedBar(view, monitor.enabled, monitor.pending, symbol)
      : "") +
    content +
    (["市场观察", "模拟沙盘"].includes(active)
      ? ""
      : '<div class="foot">USD · 手动账簿 ' +
        account.asOf +
        " · 欧式 BSM 情景估值 · 仅供分析</div>");
  if (active === "市场观察")
    leaveMarket = mountMarketWatch(document.querySelector("#market-watch"));
  if (active === "模拟沙盘")
    leaveSandbox = mountSandbox(document.querySelector("#sandbox"));
  if (series) draw(series, xs ?? samples(spot, legs), spot, history);
}
function modal(html) {
  document.querySelector("#modal").innerHTML = html;
  if (!dialog.open) {
    dialog.returnValue = "";
    dialog.showModal();
  }
}
async function commit(next, { auto, keepHistory } = {}) {
  if (busy) throw Error("正在保存，请稍后重试");
  busy = true;
  try {
    revision = await save(next, revision);
    account = next;
    if (auto != null) {
      monitor.enabled = auto;
      localStorage.setItem("tt-auto", auto ? "on" : "off");
    }
    monitor.reset(account, revision, keepHistory);
    if (dialog.open) dialog.close("saved");
    scenarioInputs = {};
    rollInputs = {};
    render();
    notify("已保存至本地工作区");
  } finally {
    busy = false;
  }
}
function download(name, data, type) {
  const url = URL.createObjectURL(new Blob([data], { type })),
    a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
let pendingImport;
function previewImport(book) {
  pendingImport = validate(book);
  modal(
    "<h2>替换当前账户？</h2><p>新账户含 " +
      book.positions.length +
      " 笔持仓、" +
      book.journal.length +
      ' 笔流水。替换后将重新记录盈亏曲线，请先备份需要保留的账户。</p><div class="actions"><button data-dismiss>取消</button><button data-export>备份当前账户</button><button class="primary" data-confirm-import>确认替换</button></div>',
  );
}
function importBook() {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".json,application/json";
  input.onchange = async () => {
    try {
      previewImport(JSON.parse(await input.files[0].text()));
    } catch (e) {
      notify(e.message);
    }
  };
  input.click();
}
document.addEventListener("click", async (event) => {
  const btn = event.target.closest("button");
  if (!btn || !account) return;
  const d = btn.dataset;
  try {
    if (d.page) {
      location.hash = encodeURIComponent(d.page);
      document.body.classList.remove("open");
      return;
    }
    if (btn.id === "menu") {
      document.body.classList.toggle("open");
      return;
    }
    if (btn.id === "theme") {
      const next =
        document.documentElement.dataset.theme === "light" ? "dark" : "light";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("tt-theme", next);
      render();
      return;
    }
    if ("toggleFeed" in d) {
      monitor.toggle();
      render();
    }
    if ("refresh" in d) {
      monitor.refresh();
      render();
    }
    if ("empty" in d) previewImport(emptyBook(today()));
    if ("demo" in d) {
      const response = await fetch("data/demo.json");
      if (!response.ok) throw Error("演示账户读取失败");
      previewImport(await response.json());
    }
    if ("fetchSpot" in d) {
      const form = btn.form,
        ticker = form.elements.symbol.value.trim().toUpperCase();
      const tip = form.querySelector("#spotNote");
      if (!/^[A-Z][A-Z0-9.-]{0,14}$/.test(ticker)) {
        tip.textContent = "请先输入有效的美股代码。";
        return;
      }
      btn.disabled = true;
      tip.textContent = "正在获取参考价…";
      try {
        const data = await fetchQuotes(
          { symbols: [ticker], contracts: [] },
          AbortSignal.timeout(15000),
        );
        const q = data.stocks[ticker];
        if (!q) throw Error(data.errors.join(" · ") || "无有效报价");
        if (form.elements.symbol.value.trim().toUpperCase() !== ticker) return;
        form.elements.spot.value = q.price;
        tip.textContent =
          "已填入 " + easternTime(q.time * 1000) + " ET 的参考价，可能延迟。";
        updateEstimate(form, editingBook());
      } catch (err) {
        tip.textContent = "获取失败，可手填参考价。" + err.message;
      } finally {
        btn.disabled = false;
      }
    }
    if ("add" in d || d.edit) {
      const p = account.positions.find((p) => p.id === d.edit);
      modal(editor(editingBook(), p?.symbol ?? symbol, p));
      updateEstimate(document.querySelector("#positionForm"), editingBook());
    }
    if ("dismiss" in d) dialog.close();
    if (d.close) {
      const view = monitor.view(),
        leg = view.book.positions.find((p) => p.id === d.close);
      modal(
        '<h2>登记整笔平仓</h2><form id="closeForm" data-id="' +
          leg.id +
          '">' +
          '<p class="note">仅记账，不向券商下单。请按实际成交核对价格，当前估值为 ' +
          cash(mark(leg, view.book)) +
          "。</p>" +
          field("成交单价 · USD", "fill", "", "number", 'min="0" required') +
          '<div class="actions"><button type="button" data-dismiss>取消</button><button class="primary">确认登记</button></div></form>',
      );
    }
    if ("export" in d)
      download(
        "ThetaTree-" + account.asOf + ".json",
        JSON.stringify(account, null, 2),
        "application/json",
      );
    if ("import" in d) importBook();
    if ("confirmImport" in d && pendingImport) {
      const auto = hasDemo(pendingImport)
        ? false
        : pendingImport.positions.length
        ? monitor.enabled
        : true;
      await commit(pendingImport, { auto });
      location.hash = "Dashboard";
      pendingImport = null;
    }
    if ("csv" in d) {
      const keys = [
        "date",
        "event",
        "symbol",
        "type",
        "quantity",
        "cashflow",
        "realized",
      ];
      download(
        "ThetaTree-journal.csv",
        [
          keys.join(","),
          ...account.journal.map((e) => keys.map((k) => e[k]).join(",")),
        ].join("\r\n"),
        "text/csv",
      );
    }
    if (d.mode) {
      dashboardMode = d.mode;
      render();
    }
    if ("qty" in d || "days" in d) {
      const key = "qty" in d ? "qty" : "days";
      scenarioInputs[key] = Number(d[key]);
      if (key === "days") scenarioInputs.atExpiry = "expiry" in d;
      render();
    }
    if ("path" in d) {
      scenarioInputs.path = d.path;
      render();
    }
    if ("reset" in d) {
      scenarioInputs = {};
      render();
    }
  } catch (e) {
    notify(e.message);
  }
});
document.addEventListener("change", (event) => {
  const el = event.target;
  if (el.id === "symbol") {
    symbol = el.value;
    scenarioInputs = {};
    rollInputs = {};
    render();
    return;
  }
  if (!el.checkValidity?.() || el.value === "") return;
  const value = el.type === "number" ? el.valueAsNumber : el.value;
  if (el.closest("#scenario,#path")) {
    if (["qty", "days"].includes(el.name) && !Number.isInteger(value)) {
      notify("请输入整数");
      render();
      return;
    }
    if (el.name === "days") scenarioInputs.atExpiry = false;
    scenarioInputs[el.name] = value;
    render();
  }
  if (el.closest("#roll")) {
    if (el.name === "old") rollInputs = { old: value };
    else rollInputs[el.name] = value;
    render();
  }
  if (el.name === "period") {
    period = value;
    render();
  }
});
document.addEventListener("input", (e) => {
  if (e.target.closest("#positionForm")) {
    const form = e.target.form;
    if (e.target.name === "symbol") {
      form.elements.spot.value =
        account.quotes[e.target.value.trim().toUpperCase()] ?? "";
      form.querySelector("#spotNote").textContent = "";
    }
    updateEstimate(form, editingBook());
  }
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    if (form.id === "settings") {
      const f = new FormData(form),
        n = (k) => Number(f.get(k));
      await commit({
        ...account,
        asOf: f.get("asOf"),
        cash: n("cash"),
        rate: n("rate") / 100,
        dividend: n("dividend") / 100,
        budget: n("budget"),
        minimumCoverage: n("minimumCoverage") / 100,
        rules: Object.fromEntries(Object.keys(rules).map((k) => [k, n(k)])),
        thresholds: [0, 1, 2].map((i) => n("dte" + i)),
      });
    }
    if (form.id === "closeForm") {
      await commit(
        closePosition(
          editingBook(),
          form.dataset.id,
          form.elements.fill.valueAsNumber,
        ),
        { keepHistory: true },
      );
    }
    if (form.id === "positionForm") {
      const { p, spot, trade } = readPosition(form, account),
        next = structuredClone(editingBook());
      next.quotes[p.symbol] = spot;
      const index = next.positions.findIndex((x) => x.id === p.id);
      const flow = -p.entry * units(p) - p.commission;
      if (index >= 0) {
        next.positions[index] = p;
        const event = next.journal.find(
          (e) => e.event === "Open" && e.positionId === p.id,
        );
        if (event) {
          if (p.open !== event.date) throw Error("已记账交易须保留开仓日期");
          next.cash += flow - event.cashflow;
          Object.assign(event, {
            symbol: p.symbol,
            type: p.type,
            quantity: p.quantity,
            cashflow: flow,
          });
        }
      } else {
        next.positions.push(p);
        if (trade) {
          if (p.open !== next.asOf) throw Error("开仓交易日期须等于估值日");
          next.cash += flow;
          next.journal.push({
            date: next.asOf,
            event: "Open",
            positionId: p.id,
            symbol: p.symbol,
            type: p.type,
            quantity: p.quantity,
            cashflow: flow,
            realized: 0,
          });
        }
      }
      symbol = p.symbol;
      await commit(next, { keepHistory: trade && index < 0 });
    }
  } catch (err) {
    if (dialog.open) {
      let msg = form.querySelector("[role=alert]");
      if (!msg) {
        msg = document.createElement("p");
        msg.setAttribute("role", "alert");
        msg.className = "warn";
        form.prepend(msg);
      }
      msg.textContent = err.message;
    } else notify(err.message);
  }
});
dialog.addEventListener("close", () => {
  // A poll may have completed while an editor was open.
  if (
    account &&
    dialog.returnValue !== "saved" &&
    pages.indexOf(page()) <= 6 &&
    !busy
  )
    render();
});
window.addEventListener("hashchange", () => {
  if (account) {
    render();
    scrollTo(0, 0);
  }
});
try {
  document.documentElement.dataset.theme =
    localStorage.getItem("tt-theme") ?? "dark";
  const stored = await load();
  if (stored) {
    account = validate(stored.book);
    revision = stored.revision;
  } else {
    account = emptyBook(today());
    revision = await save(account, 0);
  }
  if (hasDemo(account) && !localStorage.getItem("tt-auto"))
    monitor.enabled = false;
  monitor.reset(account, revision);
  render();
} catch (e) {
  app.textContent =
    "无法加载本地工作区：" +
    e.message +
    "。请使用本地 HTTP Server 打开并允许 IndexedDB。";
}
