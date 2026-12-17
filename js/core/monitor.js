import { fetchQuotes, instruments, marketView, recordPoint } from "./market.js";

const key = "tt-pnl-history";
export class QuoteMonitor {
  constructor(update) {
    this.update = update;
    this.enabled = localStorage.getItem("tt-auto") !== "off";
    this.points = [];
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.stop();
      else {
        this.update();
        this.refresh();
      }
    });
  }
  stop() {
    clearTimeout(this.timer);
    this.pending?.abort();
    this.pending = null;
  }
  persist() {
    try {
      const current = JSON.parse(localStorage.getItem(key));
      if (current?.revision > this.revision) return;
      if (
        current?.revision === this.revision &&
        current.feed === this.source &&
        current.points?.at(-1)?.time > this.points.at(-1)?.time
      )
        return;
      localStorage.setItem(
        key,
        JSON.stringify({
          revision: this.revision,
          feed: this.source,
          points: this.points,
        }),
      );
    } catch {
      /* Storage may be full. Continue recording in memory. */
    }
  }
  reset(book, revision, keepHistory = false) {
    this.stop();
    this.book = book;
    this.revision = revision;
    this.snapshot = null;
    this.error = "";
    if (keepHistory) this.persist();
    else this.points = [];
    try {
      const saved = JSON.parse(localStorage.getItem(key));
      if (saved?.revision === revision && Array.isArray(saved.points)) {
        this.points = saved.points.filter(
          (p) => Number.isFinite(p?.time) && Number.isFinite(p.value),
        );
        this.source = saved.feed;
      }
    } catch {
      /* A damaged observation cache must not block the account. */
    }
    this.refresh();
  }
  toggle() {
    this.enabled = !this.enabled;
    localStorage.setItem("tt-auto", this.enabled ? "on" : "off");
    this.reset(this.book, this.revision);
  }
  view() {
    return marketView(this.book, this.snapshot, Date.now(), this.error);
  }
  async refresh() {
    if (
      !this.enabled ||
      this.pending ||
      !this.book?.positions.length ||
      document.hidden
    )
      return;
    clearTimeout(this.timer);
    const controller = (this.pending = new AbortController());
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const next = await fetchQuotes(instruments(this.book), controller.signal);
      if (controller !== this.pending) return;
      if (next.feed !== this.source) this.points = [];
      this.source = next.feed;
      // Preserve the last valuation during an outage, but block live status
      // and history writes until an actual new quote arrives.
      if (
        !Object.keys(next.stocks).length &&
        this.snapshot?.feed === next.feed
      ) {
        this.error = (next.errors.join(" · ") || "报价缺失") + "，沿用上次报价";
      } else {
        this.error = "";
        this.snapshot = next;
      }
      const points = recordPoint(this.points, this.view());
      if (points !== this.points) {
        this.points = points;
        this.persist();
      }
    } catch (err) {
      if (controller !== this.pending) return;
      this.error =
        (err.name === "AbortError"
          ? "行情请求超时"
          : err instanceof TypeError
          ? "行情连接失败"
          : err.message) +
        (this.snapshot ? "，沿用上次报价" : "，保留手动快照");
    } finally {
      clearTimeout(timeout);
      if (controller === this.pending) {
        this.pending = null;
        this.timer = setTimeout(
          () => this.refresh(),
          this.source === "alpaca" ? 15000 : 30000,
        );
        this.update();
      }
    }
  }
}
