import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { aggregate } from "../js/core/greeks.js";
import {
  contract,
  instruments,
  marketView,
  recordPoint,
  today,
} from "../js/core/market.js";
import { closePosition, mark, model, totals } from "../js/core/portfolio.js";
import { expiryStats } from "../js/core/payoff.js";
import { risk } from "../js/core/risk.js";
import { emptyBook, validate } from "../js/core/storage.js";
import { alerts } from "../js/alerts/engine.js";
import { review } from "../js/strategy/review.js";

const base = JSON.parse(
  readFileSync(new URL("../data/demo.json", import.meta.url)),
);
const [stock, put] = base.positions;
const now = Date.parse("2026-12-17T18:00:00Z"),
  time = now / 1000;
const code = "TQQQ271125P00030000";
const greeks = {
  delta: -0.2,
  gamma: 0.02,
  theta: -0.01,
  vega: 0.05,
  rho: -0.03,
};
const price = { price: 40, bid: 39.99, ask: 40.01, time };
const option = { price: 2.5, bid: 2.4, ask: 2.6, time, iv: 0.6, greeks };
const snapshot = {
  feed: "alpaca",
  stocks: { TQQQ: price },
  options: { [code]: option },
  errors: [],
};
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-7, a + " != " + b);

test("first account is empty; no implicit quote or demo inventory", () => {
  const book = validate(emptyBook(today(now)));
  assert.equal(today(Date.parse("2026-12-17T01:00Z")), "2026-12-16");
  assert.deepEqual(instruments(book), { symbols: [], contracts: [] });
  assert.equal(totals(book).nav, 0);
  assert.throws(() => validate({ ...book, positions: [stock] }));
  assert.throws(() => validate({ ...book, dayFraction: 1 }));
});

test("request contains only unique identifiers; rejects unrepresentable contracts", () => {
  assert.equal(contract(put), code);
  assert.equal(
    contract({ ...put, type: "call", strike: 31.125 }),
    "TQQQ271125C00031125",
  );
  for (const edit of [
    { strike: 30.0001 },
    { strike: 100000 },
    { multiplier: 50 },
    { symbol: "BRK.B" },
  ])
    assert.equal(contract({ ...put, ...edit }), null);
  const b = {
    ...base,
    positions: [stock, put, put, { ...put, expiration: "2026-12-01" }],
  };
  assert.deepEqual(instruments(b, "2026-12-17"), {
    symbols: ["TQQQ"],
    contracts: [code],
  });
});

test("live marks and provider Greeks override the view only and use signed units once", () => {
  const b = {
    ...base,
    positions: [stock, { ...put, quantity: -2, greeks: { delta: -0.9 } }],
  };
  const raw = structuredClone(b);
  const v = marketView(b, snapshot, now);
  assert.ok(v.live);
  assert.equal(v.book.asOf, "2026-12-17");
  assert.equal(v.book.dayFraction, 3 / 24);
  assert.deepEqual(aggregate(v.book.positions, v.book), {
    delta: 640,
    gamma: -4,
    theta: 2,
    vega: -10,
    rho: 6,
  });
  assert.equal(totals(v.book).unrealized, -15100);
  assert.deepEqual(b, raw);
  assert.equal(marketView(b, null, now).book, b);
  assert.equal(mark(b.positions[1], b), 2);
  assert.equal(review(v, "TQQQ").before.today(40), -15100);
});

test("public prices reprice options with input IV and never reuse manual Greeks", () => {
  const b = { ...base, positions: [{ ...put, greeks: { delta: -0.9 } }] };
  const v = marketView(b, { ...snapshot, feed: "public", options: {} }, now);
  const p = v.book.positions[0];
  assert.equal(v.live, false);
  assert.equal(v.complete, true);
  assert.equal(p.market, null);
  assert.equal(p.greeks, null);
  assert.equal(p.iv, 0.55);
  near(aggregate([p], v.book).delta, model(p, v.book).delta * 600);
  assert.match(v.rows.get(p.id).kind, /录入 IV/);
  assert.equal(
    marketView(base, { ...snapshot, feed: "indicative" }, now).live,
    false,
  );
});

test("no IV or partial upstream Greeks use inversion; impossible IV blocks history", () => {
  const options = { [code]: { price: 2.5, time, greeks: { delta: -0.3 } } };
  const view = marketView(base, { ...snapshot, options }, now);
  const p = view.book.positions[1];
  assert.equal(view.live, false);
  assert.equal(p.greeks, null);
  near(model(p, view.book).price, 2.5);
  options[code].price = 90;
  const bad = marketView(base, { ...snapshot, options }, now);
  assert.equal(bad.complete, false);
  assert.equal(bad.book.positions[1].iv, 0.55);
});

test("stale, mismatched, absent or failed snapshots cannot become live measurements", () => {
  const delayed = marketView(base, snapshot, now + 91000);
  assert.equal(delayed.live, false);
  assert.equal(delayed.complete, false);
  const lost = marketView(base, snapshot, now, "故障");
  assert.equal(lost.live, false);
  assert.equal(lost.book.quotes.TQQQ, 40);
  assert.deepEqual(recordPoint([], lost), []);
  for (const offset of [-91, 60]) {
    const options = { [code]: { ...option, time: time + offset } };
    const v = marketView(base, { ...snapshot, options }, now);
    assert.equal(v.live, false);
    assert.equal(v.book.positions[1].market, null);
  }
  assert.equal(marketView(base, { ...snapshot, stocks: {} }, now).book, base);
  const b = {
    ...base,
    positions: [stock, { ...stock, symbol: "QQQ" }],
    quotes: { ...base.quotes, QQQ: 500 },
  };
  const mixed = marketView(b, snapshot, now);
  assert.equal(mixed.book.quotes.QQQ, 500);
  assert.equal(mixed.complete, false);
  assert.equal(mixed.live, false);
  assert.equal(marketView(base, snapshot, now + 6 * 86400000).book, base);
});

test("expiry day keeps intraday time value, then drops expired protection", () => {
  const p = { ...put, expiration: today(now), strike: 40 };
  const b = { ...base, positions: [stock, p] };
  const before = marketView(
    b,
    { ...snapshot, feed: "public", options: {} },
    now,
  );
  assert.ok(mark(before.book.positions[1], before.book) > 0);
  assert.equal(risk(before.book.positions, before.book).coverage, 1);
  assert.equal(expiryStats(before.book.positions, before.book).maxLoss, 16200);
  assert.equal(review(before, "TQQQ").before.expiry(40), -16200);
  const after = marketView(b, snapshot, now + 3 * 3600000);
  assert.equal(risk(after.book.positions, after.book).coverage, 0);
  assert.equal(mark(after.book.positions[1], after.book), 0);
  assert.ok(review(after, "TQQQ").unsettled);
  assert.ok(alerts(after.book).some((x) => x.title.includes("待核实")));
});

test("time series keeps a single observation per minute and rejects duplicates or regressions", () => {
  const v = marketView(base, snapshot, now);
  let points = recordPoint([], v);
  assert.equal(points[0].value, totals(v.book).unrealized);
  assert.equal(recordPoint(points, v), points);
  points = recordPoint(points, { ...v, time: time + 20 });
  assert.equal(points.length, 1);
  for (let i = 1; i <= 730; i++)
    points = recordPoint(points, { ...v, time: time + i * 60 });
  assert.equal(points.length, 720);
  assert.equal(
    recordPoint(points, { ...v, time: time + 730 * 60 + 20 }).length,
    720,
  );
  assert.equal(recordPoint(points, v), points);
});

test("buyback includes ask spread, original P&L, assigned cash release and no account writes", () => {
  const b = { ...base, positions: [{ ...put, quantity: -1, commission: 5 }] };
  const v = marketView(b, snapshot, now);
  const r = review(v, "TQQQ"),
    t = r.trial;
  assert.equal(t.reason, "指派现金不足");
  assert.equal(t.cost, 260);
  assert.equal(t.reserveAfter, -260);
  assert.equal(t.released, 3000);
  near(t.after.start, -65);
  near(t.after.crash, 0);
  for (const s of [0, 20, 40, 100]) near(t.after.expiry(s), -65);
  assert.equal(t.after.greeks.delta, 0);
  assert.equal(v.book.positions.length, 1);
  const closed = closePosition(b, put.id, 2.6);
  near(closed.cash, -260);
  near(closed.journal[0].realized, -65);
  assert.throws(() => closePosition(b, put.id, -2));
});

test("protective trial shows cost, remaining budget, cash and slope separately", () => {
  const b = {
    ...base,
    positions: [stock, { ...put, quantity: 3 }],
    budget: 700,
  };
  const r = review(marketView(b, snapshot, now), "TQQQ");
  assert.equal(r.gap, 150);
  assert.equal(r.before.slope, 300);
  assert.equal(r.trial.after.slope, 200);
  assert.equal(r.trial.overBudget, true);
  near(r.trial.after.expiry(0) - r.before.expiry(0), 2740);
  near(r.trial.after.expiry(40) - r.before.expiry(40), -260);
  near(r.trial.after.start - r.before.start, -10);
});

test("Gamma does not net across underlyings; thresholds are strict and independently configurable", () => {
  const p = { ...put, quantity: -1, greeks: { ...greeks, gamma: 0.25 } };
  const b = {
    ...base,
    positions: [p, { ...p, id: "other", symbol: "QQQ", quantity: 1 }],
    quotes: { ...base.quotes, QQQ: 400 },
  };
  assert.equal(aggregate(b.positions, b).gamma, 0);
  assert.ok(alerts(b).some((a) => a.title === "TQQQ · 净负 Gamma"));
  assert.ok(
    !alerts({ ...b, rules: { shortGamma: 25 } }).some((a) =>
      a.title.includes("Gamma"),
    ),
  );
});

test("optional Delta band trims existing stock without taking shares reserved for short calls", () => {
  const p = {
    ...put,
    quantity: -5,
    type: "call",
    strike: 55,
    greeks: { delta: 0.1, gamma: 0.001 },
  };
  const b = {
    ...base,
    cash: 5000,
    positions: [stock, p],
    minimumCoverage: 0,
    rules: { deltaLimit: 200 },
  };
  const r = review(marketView(b, null, now), "TQQQ");
  assert.equal(r.excess, 350);
  assert.equal(r.trial.p.quantity, -100);
  assert.equal(r.trial.after.greeks.delta, 450);
  assert.equal(r.trial.after.start, r.before.start);
  assert.equal(
    review(marketView({ ...b, rules: {} }, null, now), "TQQQ").trial,
    undefined,
  );
});

test("analyzer never reuses vendor quotes or sensitivities for a hypothetical strike", async () => {
  const { scenario } = await import("../js/ui/analyzers.js");
  const b = marketView(base, snapshot, now).book;
  const hypothetical = scenario(b, "TQQQ", { strike: 33 });
  assert.equal(hypothetical.put.market, null);
  assert.equal(hypothetical.put.greeks, null);
  assert.equal(b.positions[1].greeks.delta, -0.2);
});

test("polling isolates cancellations, retains an outage mark, recovers and preserves history only for fills", async (t) => {
  const { QuoteMonitor } = await import("../js/core/monitor.js");
  const store = new Map();
  globalThis.localStorage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, v) => store.set(key, v),
  };
  globalThis.document = { hidden: true, addEventListener() {} };
  const original = globalThis.fetch;
  const monitor = new QuoteMonitor(() => {});
  t.after(() => {
    monitor.stop();
    globalThis.fetch = original;
    delete globalThis.localStorage;
    delete globalThis.document;
  });
  t.mock.method(Date, "now", () => now);
  monitor.reset(base, 1);
  globalThis.document.hidden = false;
  globalThis.fetch = async () => Response.json(snapshot);
  await monitor.refresh();
  assert.equal(monitor.points.length, 1);
  assert.ok(monitor.view().live);
  globalThis.fetch = async () => {
    throw TypeError("network");
  };
  await monitor.refresh();
  assert.match(monitor.error, /沿用/);
  assert.equal(monitor.view().book.quotes.TQQQ, 40);
  assert.equal(monitor.view().live, false);
  globalThis.fetch = async () => Response.json(snapshot);
  await monitor.refresh();
  assert.ok(monitor.view().live);
  globalThis.fetch = (_, opts) =>
    new Promise((resolve, reject) => {
      opts.signal.addEventListener("abort", () => reject(opts.signal.reason));
    });
  const pending = monitor.refresh();
  monitor.toggle();
  await pending;
  assert.equal(monitor.error, "");
  assert.equal(monitor.view().book, base);
  assert.equal(monitor.points.length, 1);
  monitor.reset(closePosition(base, put.id, 3), 2, true);
  assert.equal(monitor.points.length, 1);
  monitor.reset(emptyBook(today()), 3);
  assert.equal(monitor.points.length, 0);
});

test("0DTE intraday and final curves share the same cost or market basis", async () => {
  const { scenario } = await import("../js/ui/analyzers.js");
  const p = { ...put, expiration: today(now), strike: 40 };
  const b = marketView(
    { ...base, positions: [p] },
    { ...snapshot, options: {}, feed: "public" },
    now,
  ).book;
  const live = scenario(b, "TQQQ", { days: 0, base: "mark" });
  const expiry = scenario(b, "TQQQ", { days: 0, atExpiry: true, base: "mark" });
  near(live.series[0][1](40), 0);
  near(expiry.series[0][1](40), -mark(b.positions[0], b) * 600);
  assert.ok(expiry.series[0][1](40) < 0);
});
