import { thresholds } from "../alerts/rules.js";
import { aggregate } from "../core/greeks.js";
import { payoff } from "../core/payoff.js";
import { daysBetween, isOpen, mark, pnl, units } from "../core/portfolio.js";
import { risk } from "../core/risk.js";
import { insurance } from "./insurance.js";
import { wheel } from "./wheel.js";

// Same-day shocks are changes in model value. Center the curve on the actual
// marked P&L so provider/model basis differences don't masquerade as a shock.
export function profile(legs, b, symbol) {
  const spot = b.quotes[symbol];
  const end = legs.reduce(
    (d, p) => (p.type !== "stock" && p.expiration > d ? p.expiration : d),
    b.asOf,
  );
  const start = legs.reduce((sum, p) => sum + pnl(p, b), 0);
  const center = payoff(legs, b, spot, b.asOf);
  const change = (x, shift = 0) =>
    payoff(legs, b, x, b.asOf, "cost", shift) - center;
  const expiryBook = { ...b, dayFraction: 0 };
  const expiry = (x) => payoff(legs, expiryBook, x, end);
  return {
    end,
    start,
    expiry,
    today: (x) => start + change(x),
    crash: change(spot * 0.5, 0.2),
    rally: change(spot * 1.5, 0.2),
    greeks: aggregate(legs, b),
    // A positive slope at zero means losing more as the underlying falls.
    slope: legs.reduce(
      (v, p) =>
        v + (p.type === "call" ? 0 : (p.type === "put" ? -1 : 1) * units(p)),
      0,
    ),
  };
}

export function review(view, symbol) {
  const b = view.book,
    t = thresholds(b);
  const legs = b.positions.filter((p) => p.symbol === symbol);
  const before = profile(legs, b, symbol);
  const active = legs.filter((p) => p.type === "stock" || isOpen(p, b));
  const { shares, putShares, callShares } = wheel(active);
  const { uncovered } = risk(active, b);
  const { reserve, assignment } = risk(b.positions, b);
  const { remaining } = insurance(b);
  const gap = Math.max(0, Math.ceil(shares * b.minimumCoverage) - putShares);
  const shorts = active.filter((p) => p.type !== "stock" && p.quantity < 0);
  const protection = active
    .filter((p) => p.type === "put" && p.quantity > 0)
    .sort((a, b) => a.expiration.localeCompare(b.expiration));
  const renewing = protection.filter(
    (p) => daysBetween(b.asOf, p.expiration) < b.thresholds[0],
  );
  const weak = protection.filter(
    (p) => Math.abs(aggregate([p], b).delta / units(p)) < t.putDelta,
  );
  const delta = before.greeks.delta;
  const excess = t.deltaLimit ? Math.max(0, Math.abs(delta) - t.deltaLimit) : 0;
  const result = {
    before,
    excess,
    weak,
    gap,
    shares,
    putShares,
    uncovered,
    assignment,
    reserve,
    remaining,
    renewing,
    unsettled: legs.length !== active.length,
    shortGamma: before.greeks.gamma < -t.shortGamma,
  };
  if (result.unsettled) return result;

  // Compare a single, existing contract at a time. Never create a strike,
  // select a nonexistent quote, or open a new short position.
  const candidates = shorts
    .map((p) => {
      const g = aggregate([{ ...p, quantity: 1 }], b);
      const put = p.type === "put";
      let reason;
      if (put && reserve < 0) reason = "指派现金不足";
      else if (!put && uncovered) reason = "交割股数不足";
      else if (result.shortGamma && g.gamma > 0) reason = "净负 Gamma 超限";
      else if (
        Math.abs(g.delta / p.multiplier) > (put ? t.shortDelta : t.callDelta)
      )
        reason = "卖方 |Delta| 超限";
      else if (daysBetween(b.asOf, p.expiration) < t.shortDte)
        reason = "卖方临近到期";
      else if (put && before.slope > 0) reason = "卖出 Put 增加左尾损失";
      return { p, g, reason };
    })
    .filter((c) => c.reason)
    .sort((a, b) => {
      const priority = (c) =>
        ["指派现金不足", "交割股数不足"].includes(c.reason) ? 1 : 0;
      return priority(b) - priority(a) || b.g.gamma - a.g.gamma;
    });
  const choice = candidates[0];
  const p =
    choice?.p ??
    (gap
      ? protection.find((p) => !renewing.includes(p) && !weak.includes(p))
      : null);
  if (!p) {
    // A Delta band is opt-in. Only reduce existing shares, leaving stock
    // reserved for short calls untouched. Do not initiate a short stock hedge.
    const available = delta > 0 ? shares - callShares : -shares;
    const count = Math.min(available, Math.ceil(excess));
    if (count > 0 && Math.abs(Math.abs(delta) - count) < Math.abs(delta)) {
      const quantity = -Math.sign(delta) * count;
      const q = view.stocks[symbol];
      const price = (quantity > 0 ? q?.ask : q?.bid) ?? b.quotes[symbol];
      const extra = {
        symbol,
        quantity,
        type: "stock",
        entry: price,
        multiplier: 1,
        commission: 0,
      };
      const cost = quantity * price;
      result.trial = {
        p: extra,
        after: profile([...legs, extra], b, symbol),
        price,
        cost,
        bidAsk: !!q?.bid,
        reason: "净 Delta 超限",
        cashShortfall: Math.max(0, cost - b.cash),
        reserveAfter: reserve - cost,
      };
    }
    return result;
  }
  const quote = view.rows.get(p.id)?.quote;
  const price = quote?.ask ?? mark(p, b);
  const cost = price * p.multiplier;
  // A simulated offset retains the original entry, realized difference and fees.
  const extra = { ...p, entry: price, quantity: 1, commission: 0 };
  const after = profile([...legs, extra], b, symbol);
  const released =
    p.quantity < 0 && p.type === "put" ? p.strike * p.multiplier : 0;
  result.trial = {
    p,
    after,
    price,
    cost,
    bidAsk: Boolean(quote?.ask),
    released,
    reason: choice?.reason ?? "正股保护低于目标",
    cashShortfall: Math.max(0, cost - b.cash),
    reserveAfter: reserve + released - cost,
    overBudget: p.quantity > 0 && cost > remaining,
  };
  return result;
}
