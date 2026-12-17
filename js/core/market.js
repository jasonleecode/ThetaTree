import { names } from "./greeks.js";
import { daysBetween, isOpen, totals } from "./portfolio.js";
import { impliedVolatility } from "./pricing.js";

const clock = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "America/New_York",
  dateStyle: "short",
  timeStyle: "medium",
});
export const easternTime = (now = Date.now()) => clock.format(now);
export const today = (now) => easternTime(now).slice(0, 10);
export const feeds = {
  public: "腾讯美股 · 可能延迟",
  indicative: "Alpaca · IEX / 指示性期权",
  alpaca: "Alpaca · SIP / OPRA",
};
export function contract(p) {
  const strike = Math.round(p.strike * 1000);
  if (
    p.type === "stock" ||
    p.multiplier !== 100 ||
    !/^[A-Z]{1,6}$/.test(p.symbol) ||
    !p.expiration.startsWith("20") ||
    strike < 1 ||
    strike > 99999999 ||
    Math.abs(strike / 1000 - p.strike) > 1e-9
  )
    return null;
  return (
    p.symbol +
    p.expiration.slice(2).replaceAll("-", "") +
    (p.type === "call" ? "C" : "P") +
    String(strike).padStart(8, "0")
  );
}
export function instruments(b, date = today()) {
  const symbols = [...new Set(b.positions.map((p) => p.symbol))].filter((s) =>
    /^[A-Z][A-Z0-9.-]{0,14}$/.test(s),
  );
  const contracts = [
    ...new Set(
      b.positions
        .filter((p) => p.expiration >= date)
        .map(contract)
        .filter(Boolean),
    ),
  ];
  return { symbols, contracts };
}

export async function fetchQuotes(ids, signal) {
  if (!ids.symbols.length) throw Error("未找到支持的美股代码");
  const res = await fetch("/api/portfolio-quotes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(ids),
    signal,
  });
  if (res.status === 400) throw Error((await res.json()).error);
  if (!res.ok) throw Error("行情服务不可用，请用 python3 server.py 启动");
  const data = await res.json();
  if (
    !Object.hasOwn(feeds, data.feed) ||
    !data.stocks ||
    !data.options ||
    !Array.isArray(data.errors)
  )
    throw Error("无效行情响应");
  return data;
}

const valid = (q, now) =>
  Number.isFinite(q?.price) &&
  q.price > 0 &&
  Number.isInteger(q.time) &&
  q.time > 0 &&
  q.time <= now + 5;
const fresh = (q, now) => valid(q, now) && now - q.time <= 90;

// Only the view holds market data. The editable account is never mutated.
export function marketView(base, snapshot, nowMs = Date.now(), error = "") {
  const now = nowMs / 1000,
    date = today(nowMs);
  const issues = [...(snapshot?.errors ?? [])];
  if (error) issues.unshift(error);
  const stocks = {},
    rows = new Map();
  const manual = {
    book: base,
    stocks,
    rows,
    issues,
    live: false,
    time: null,
    feed: snapshot?.feed,
  };
  if (!snapshot) return manual;
  if (date < base.asOf) {
    issues.push("手动估值日在未来，暂停行情估值");
    return manual;
  }
  const [hour, minute, second] = easternTime(nowMs)
    .slice(-8)
    .split(":")
    .map(Number);
  const dayFraction =
    Math.max(0, 16 * 3600 - hour * 3600 - minute * 60 - second) / 86400;
  const book = { ...base, quotes: { ...base.quotes }, asOf: date, dayFraction };
  const times = [];
  let complete = true,
    direct = true;
  for (const symbol of new Set(base.positions.map((p) => p.symbol))) {
    const q = snapshot.stocks[symbol];
    if (!valid(q, now) || now - q.time > 5 * 86400) {
      issues.push(symbol + " 缺少标的报价，保留手动参考值");
      complete = false;
      continue;
    }
    stocks[symbol] = q;
    book.quotes[symbol] = q.price;
    times.push(q.time);
  }
  if (!times.length) return manual;
  book.positions = base.positions.map((p) => {
    if (p.type === "stock") return p;
    const spot = stocks[p.symbol],
      code = contract(p);
    if (!isOpen(p, book)) {
      complete = false;
      issues.push(
        p.symbol + " " + p.expiration + " 已到期，按内在价值暂估，请核实结算",
      );
      return p;
    }
    if (!spot) return p;
    const q = code && snapshot.options[code];
    // A current underlying must never silently reuse an old option mark or Greek.
    const leg = { ...p, greeks: null, market: null };
    if (
      !valid(q, now) ||
      Math.abs(spot.time - q.time) > 90 ||
      fresh(spot, now) !== fresh(q, now)
    ) {
      if (snapshot.feed !== "public") {
        issues.push(
          (code ?? p.symbol + " 非标准合约") + " 缺少同步报价，采用录入 IV",
        );
        complete = false;
      }
      direct = false;
      rows.set(p.id, { kind: "录入 IV · BSM" });
      return leg;
    }
    const years = (daysBetween(date, p.expiration) + dayFraction) / 365;
    const suppliedIV = Number.isFinite(q.iv) && q.iv > 0;
    const iv = suppliedIV
      ? q.iv
      : impliedVolatility(
          p.type,
          spot.price,
          p.strike,
          years,
          q.price,
          book.rate,
          book.dividend,
        );
    const greeks = names.every((k) => Number.isFinite(q.greeks?.[k]))
      ? q.greeks
      : null;
    leg.market = q.price;
    leg.greeks = greeks;
    leg.iv = iv ?? p.iv;
    if (!suppliedIV || !greeks) direct = false;
    if (iv == null) {
      complete = false;
      issues.push(code + " 无法反推 IV，曲线使用录入值");
    }
    rows.set(p.id, {
      quote: q,
      kind:
        (suppliedIV ? "行情 IV" : iv == null ? "录入 IV" : "反推 IV") +
        (greeks ? " · 行情 Greeks" : " · BSM"),
    });
    times.push(q.time);
    return leg;
  });
  const time = Math.max(...times),
    oldest = Math.min(...times);
  const stale = now - oldest > 90;
  if (stale) issues.push("报价超过 90 秒，可能休市或延迟");
  if (time - oldest > 90) {
    complete = false;
    issues.push("不同标的报价时间相差超过 90 秒");
  }
  // Do not backfill a prior closing price as today's holding performance.
  if (
    now - oldest > (snapshot.feed === "alpaca" ? 90 : 1200) ||
    today(oldest * 1000) !== date
  )
    complete = false;
  const live =
    snapshot.feed === "alpaca" && !issues.length && complete && direct;
  return {
    book,
    stocks,
    rows,
    issues: [...new Set(issues)],
    live,
    time,
    oldest,
    feed: snapshot.feed,
    direct,
    complete: complete && !error && !snapshot.errors.length,
  };
}

// A minute-by-minute observation series, isolated from edits and provider switches.
export function recordPoint(previous, view) {
  if (!view.complete || !view.time) return previous;
  const last = previous.at(-1);
  if (last && last.time >= view.time) return previous;
  const t = totals(view.book);
  const point = { time: view.time, value: t.realized + t.unrealized };
  const sameMinute =
    last && Math.floor(last.time / 60) === Math.floor(point.time / 60);
  return [
    ...previous.slice(sameMinute ? -720 : -719, sameMinute ? -1 : undefined),
    point,
  ];
}
