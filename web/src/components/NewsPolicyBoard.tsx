import { useEffect, useMemo, useState, type FormEvent } from "react";

export type NewsPolicyItem = {
  id: string;
  title: string;
  summary: string;
  category: "policy" | "macro" | "market" | "sector" | "company";
  market: "US" | "HK" | "CN" | "GLOBAL";
  symbols: string[];
  tags: string[];
  source: string;
  url: string;
  published_at: string | null;
  fetched_at: string;
  origin: "feed" | "manual";
};

type SourceStatus = {
  id: string;
  name: string;
  fetched_at?: string | null;
  error?: string | null;
  stale?: boolean;
};

type NewsPolicyPayload = {
  items: NewsPolicyItem[];
  total: number;
  last_refresh_at: string | null;
  sources: SourceStatus[];
  note?: string;
};

const MARKET_LABEL: Record<NewsPolicyItem["market"], string> = {
  US: "美股",
  HK: "港股",
  CN: "A股",
  GLOBAL: "全球",
};

const CATEGORY_LABEL: Record<NewsPolicyItem["category"], string> = {
  policy: "政策",
  macro: "宏观",
  market: "市场",
  sector: "行业",
  company: "个股",
};

const stamp = (value: string | null | undefined) =>
  value ? (/^\d{4}-\d{2}-\d{2}$/.test(value) ? value : new Date(value).toLocaleString("zh-CN", { hour12: false })) : "尚未获取";

const sourceSafe = (url: string) => /^https?:\/\//.test(url);

export function NewsPolicyBoard() {
  const [market, setMarket] = useState("");
  const [category, setCategory] = useState("");
  const [days, setDays] = useState(7);
  const [query, setQuery] = useState("");
  const [data, setData] = useState<NewsPolicyPayload | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [saving, setSaving] = useState(false);
  const [draft, setDraft] = useState({
    title: "",
    summary: "",
    category: "policy" as NewsPolicyItem["category"],
    market: "GLOBAL" as NewsPolicyItem["market"],
    source: "desk",
    url: "",
    symbols: "",
  });

  const params = useMemo(() => {
    const next = new URLSearchParams({ days: String(days), limit: "50" });
    if (market) next.set("market", market);
    if (category) next.set("category", category);
    if (query.trim()) next.set("q", query.trim());
    return next.toString();
  }, [market, category, days, query]);

  async function load(signal?: AbortSignal) {
    setLoading(true);
    try {
      const response = await fetch(`/api/v1/news-policy?${params}`, { signal });
      if (!response.ok) throw new Error(`读取失败（${response.status}）`);
      const payload = (await response.json()) as NewsPolicyPayload;
      setData(payload);
      setError("");
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [params]);

  async function refresh() {
    setRefreshing(true);
    try {
      const response = await fetch("/api/v1/news-policy/refresh", { method: "POST" });
      if (!response.ok) throw new Error(`刷新失败（${response.status}）`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRefreshing(false);
    }
  }

  async function submitManual(event: FormEvent) {
    event.preventDefault();
    if (!draft.title.trim() || saving) return;
    setSaving(true);
    try {
      const response = await fetch("/api/v1/news-policy", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: draft.title.trim(),
          summary: draft.summary.trim(),
          category: draft.category,
          market: draft.market,
          source: draft.source.trim() || "desk",
          url: draft.url.trim(),
          symbols: draft.symbols.split(/[,\s]+/).map((item) => item.trim()).filter(Boolean),
        }),
      });
      if (!response.ok) throw new Error(`保存失败（${response.status}）`);
      setDraft({ ...draft, title: "", summary: "", url: "", symbols: "" });
      setShowForm(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  async function removeManual(id: string) {
    const response = await fetch(`/api/v1/news-policy/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (!response.ok) {
      setError(`删除失败（${response.status}）`);
      return;
    }
    await load();
  }

  const failedSources = data?.sources.filter((source) => source.error) ?? [];
  const degraded = Boolean(failedSources.length) || Boolean(error);

  return (
    <div className="news-policy-board">
      <div className="news-policy-toolbar">
        <div>
          <p className="hint">跟踪美股、港股、A 股与全球的政策、宏观和市场催化。条目来自公开订阅源或手工记录，不触发交易。</p>
        </div>
        <div className="news-policy-actions">
          <span className="hint">最近更新 {stamp(data?.last_refresh_at)}</span>
          <button type="button" onClick={() => void refresh()} disabled={refreshing}>
            {refreshing ? "刷新中…" : "刷新"}
          </button>
          <button type="button" onClick={() => setShowForm((open) => !open)}>
            {showForm ? "取消记录" : "手工记录"}
          </button>
        </div>
      </div>

      <div className="news-policy-filters">
        <label>
          市场
          <select aria-label="新闻市场" value={market} onChange={(e) => setMarket(e.target.value)}>
            <option value="">全部市场</option>
            <option value="US">美股</option>
            <option value="HK">港股</option>
            <option value="CN">A股</option>
            <option value="GLOBAL">全球</option>
          </select>
        </label>
        <label>
          类别
          <select aria-label="新闻类别" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">全部类别</option>
            <option value="policy">政策</option>
            <option value="macro">宏观</option>
            <option value="market">市场</option>
            <option value="sector">行业</option>
            <option value="company">个股</option>
          </select>
        </label>
        <label>
          时间
          <select aria-label="新闻时间范围" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={2}>近2天</option>
            <option value={7}>近7天</option>
            <option value={30}>近30天</option>
            <option value={0}>全部</option>
          </select>
        </label>
        <label className="news-policy-search">
          关键词
          <input
            aria-label="新闻关键词"
            placeholder="例如：关税、PCE、证监会"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>
      </div>

      {showForm ? (
        <form className="news-policy-form" onSubmit={submitManual}>
          <label>
            标题
            <input aria-label="手工条目标题" value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} required />
          </label>
          <label>
            摘要
            <textarea aria-label="手工条目摘要" rows={2} value={draft.summary} onChange={(e) => setDraft({ ...draft, summary: e.target.value })} />
          </label>
          <div className="news-policy-form-row">
            <label>
              市场
              <select aria-label="手工条目市场" value={draft.market} onChange={(e) => setDraft({ ...draft, market: e.target.value as NewsPolicyItem["market"] })}>
                <option value="US">美股</option>
                <option value="HK">港股</option>
                <option value="CN">A股</option>
                <option value="GLOBAL">全球</option>
              </select>
            </label>
            <label>
              类别
              <select aria-label="手工条目类别" value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value as NewsPolicyItem["category"] })}>
                <option value="policy">政策</option>
                <option value="macro">宏观</option>
                <option value="market">市场</option>
                <option value="sector">行业</option>
                <option value="company">个股</option>
              </select>
            </label>
            <label>
              来源
              <input aria-label="手工条目来源" value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value })} />
            </label>
            <label>
              相关代码
              <input aria-label="手工条目代码" placeholder="AAPL, 0700.HK" value={draft.symbols} onChange={(e) => setDraft({ ...draft, symbols: e.target.value })} />
            </label>
          </div>
          <label>
            原文链接
            <input aria-label="手工条目链接" value={draft.url} onChange={(e) => setDraft({ ...draft, url: e.target.value })} />
          </label>
          <button type="submit" disabled={saving || !draft.title.trim()}>{saving ? "保存中…" : "写入本地库"}</button>
        </form>
      ) : null}

      {data?.sources.length ? (
        <div className="news-policy-sources">
          {data.sources.map((source) => (
            <span key={source.id} className={source.error || source.stale ? "source-warning" : ""} title={source.error ?? stamp(source.fetched_at)}>
              {source.name} · {source.error ? "更新失败，保留已存条目" : source.stale ? "等待更新" : "已更新"}
            </span>
          ))}
        </div>
      ) : null}

      {error ? <p className="banner error" role="alert">{error}。交易台其余功能仍可使用。</p> : null}
      {degraded && !error && failedSources.length ? (
        <p className="observatory-coverage">部分公开来源暂时不可用，页面继续展示本地库中的已存条目，不会补造新闻。</p>
      ) : null}

      {loading && !data ? <p role="status">正在读取新闻与政策…</p> : null}
      {!loading && data && data.items.length === 0 ? (
        <div className="observatory-empty" role="status">
          {degraded
            ? "当前离线或来源失败，本地库没有匹配条目。可稍后刷新，或手工记录一条政策/新闻备忘。"
            : "当前筛选没有新闻或政策条目。可扩大时间范围、清除关键词，或点击刷新拉取公开来源。"}
        </div>
      ) : null}

      {data?.items.length ? (
        <div className="news-policy-list">
          {data.items.map((item) => (
            <article key={item.id}>
              <div className="news-policy-meta">
                <span className={`news-policy-badge market-${item.market.toLowerCase()}`}>{MARKET_LABEL[item.market]}</span>
                <span className={`news-policy-badge category-${item.category}`}>{CATEGORY_LABEL[item.category]}</span>
                {item.origin === "manual" ? <span className="news-policy-badge">手工</span> : null}
                <time>{stamp(item.published_at || item.fetched_at)}</time>
                <span>{item.source}</span>
              </div>
              {item.url && sourceSafe(item.url) ? (
                <a href={item.url} target="_blank" rel="noreferrer">{item.title}</a>
              ) : (
                <strong>{item.title}</strong>
              )}
              {item.summary ? <p>{item.summary}</p> : null}
              {item.symbols.length ? <p className="hint">相关代码 {item.symbols.join(" · ")}</p> : null}
              {item.origin === "manual" ? (
                <button type="button" className="ghost" onClick={() => void removeManual(item.id)}>删除手工记录</button>
              ) : null}
            </article>
          ))}
        </div>
      ) : null}

      {data?.note ? <p className="observatory-definition">{data.note}</p> : null}
    </div>
  );
}
