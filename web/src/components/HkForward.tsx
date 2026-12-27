import { lazy, Suspense, useMemo, useState } from "react";

import { isDay, usePaperReport } from "./usePaperReport";
import "./hkForward.css";

const PerspectiveBoard = lazy(() => import("./PerspectiveBoard").then(mod => ({ default: mod.PerspectiveBoard })));

const statuses = {
  pending: "待结算",
  settled: "已结算",
  no_entry: "未能入场",
  no_contract: "无合格合约",
  zero_recovery: "按零回收",
};

const ranking = {
  ic: "用历史排名相关性加权，纳入宏观环境与个股因子的交互。",
  rule: "将低风险、流动性和基本面三组因子的排名等权合并。",
  put: "按基本面与低风险组合的排名，给弱势正股匹配活跃认沽证。",
};

type Sample = {
  day: string;
  entry: string;
  due: string;
  exit: string | null;
  symbols: string[];
  contract: string | null;
  net: number | null;
  benchmark: number | null;
  status: keyof typeof statuses;
};
type Track = {
  id: "ic" | "rule" | "put";
  name: string;
  horizon: number;
  lastSignal: string | null;
  signalDays: number;
  pending: number;
  settled: number;
  skipped: number;
  meanNet: number | null;
  benchmark: number | null;
  benchmarkCount?: number;
  zeroRecovery?: number;
  error: string | null;
  recent: Sample[];
};
type Forward = {
  registeredAt: string | null;
  firstSession: string | null;
  checkedAt: string | null;
  nextSession: string | null;
  reportAvailable: boolean;
  error: string | null;
  tracks: Track[];
};

const text = (v: unknown) => typeof v === "string" && v.trim().length > 0;
const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const nullableNumber = (v: unknown) => v === null || Number.isFinite(v);

function validSample(s: Sample) {
  return isDay(s?.day) && isDay(s.entry) && isDay(s.due) && (s.exit === null || isDay(s.exit)) &&
    Array.isArray(s.symbols) && s.symbols.length > 0 && s.symbols.every(text) &&
    (s.contract === null || text(s.contract)) && text(s.status) &&
    Object.prototype.hasOwnProperty.call(statuses, s.status) &&
    nullableNumber(s.net) && nullableNumber(s.benchmark);
}

function validTrack(t: Track) {
  return text(t?.name) && ["ic", "rule", "put"].includes(t.id) &&
    t.horizon === (t.id === "put" ? 5 : 20) &&
    [t.signalDays, t.pending, t.settled, t.skipped].every(count) &&
    [t.zeroRecovery, t.benchmarkCount].every(n => n === undefined || (count(n) && n <= t.settled)) &&
    (t.lastSignal === null || isDay(t.lastSignal)) && (t.error === null || text(t.error)) &&
    nullableNumber(t.meanNet) && nullableNumber(t.benchmark) &&
    Array.isArray(t.recent) && t.recent.every(validSample);
}

function validForward(data: Forward) {
  if (!Array.isArray(data?.tracks) || typeof data.reportAvailable !== "boolean" ||
      !(data.error === null || text(data.error))) return false;
  if (data.registeredAt === null) return !data.tracks.length;
  return text(data.registeredAt) && Number.isFinite(Date.parse(data.registeredAt)) &&
    isDay(data.firstSession) && (data.checkedAt === null || text(data.checkedAt)) &&
    (data.nextSession === null || isDay(data.nextSession)) &&
    data.tracks.length === 3 && data.tracks.every(validTrack) &&
    new Set(data.tracks.map(t => t.id)).size === 3;
}

function useForward() {
  return usePaperReport<Forward>("hk-matrix/forward", true, validForward);
}

function missingBenchmark(t: Track) {
  return t.settled > 0 && (t.benchmarkCount !== t.settled || t.benchmark === null);
}

function timestamp(time: string | null) {
  return time ? time.slice(0, 16).replace("T", " ") : "—";
}

function pct(value: number | null) {
  if (value === null || !Number.isFinite(value)) return "—";
  return (value > 0 ? "+" : "") + (100 * value).toFixed(2) + "%";
}

function registration(data: Forward) {
  if (!data.registeredAt) return "尚未登记";
  return `已登记 ${data.tracks.length} 组`;
}

function checkWarning(data: Forward) {
  if (!data.registeredAt) return "";
  if (!data.checkedAt) return "尚无检查记录";
  const checked = Date.parse(data.checkedAt);
  if (!Number.isFinite(checked)) return "检查时间异常";
  return Date.now() - checked > 3_600_000 ? "距上次检查已超过 1 小时" : "";
}

export function HkForwardLink() {
  const { data, error } = useForward();
  let state = error ? "读取异常" : "读取中";
  if (data && !error) {
    const issue = data.error ? "更新异常" :
      data.tracks.some((t) => t.error || missingBenchmark(t)) ? "有数据缺口" : "仅研究";
    state = registration(data) + " · " + (checkWarning(data) || issue);
  }
  return (
    <a className="hf-link" href="/hk-auto?view=forward">
      <b>港股前瞻跟踪 →</b>
      <span>IC 多因子选股 · 基本面与低风险组合 · 弱势股认沽</span>
      <span>{state}</span>
    </a>
  );
}

function TrackSummary({ track: t }: { track: Track }) {
  const put = t.id === "put";
  const gap = !!t.error || missingBenchmark(t);
  const status = gap ? "有数据缺口" : t.pending ? "待结算" :
    t.settled ? "已有结算" : t.signalDays ? "暂无结算" : "等待首次信号";
  return (
    <article className="hf-track" aria-label={t.name}>
      <header>
        <h3>{t.name}</h3>
        <span className={"status-pill " + (gap ? "warning" : "neutral")}>{status}</span>
      </header>
      <p>{ranking[t.id]}{put ? "逐日取后五名，每只单独跟踪。" : "每 20 个交易日取前五名，每期记一组。"}</p>
      <dl className="hf-counts">
        <div><dt>信号日</dt><dd>{t.signalDays}</dd></div>
        <div><dt>待结算</dt><dd>{t.pending}</dd></div>
        <div><dt>已结算</dt><dd>{t.settled}</dd></div>
        <div><dt>跳过</dt><dd>{t.skipped}</dd></div>
      </dl>
      <dl className="hf-returns">
        <div><dt>平均净收益</dt><dd>{t.settled ? pct(t.meanNet) : "—"}</dd></div>
        <div><dt>{put ? "正股跌幅均值" : "同池等权均值"}</dt><dd>{t.settled && !missingBenchmark(t) ? pct(t.benchmark) : "—"}</dd></div>
      </dl>
      {t.settled > 0 && <p>
        对照样本 {t.benchmarkCount ?? "—"} / {t.settled}
        {put && <> · 已结算中按零回收 {t.zeroRecovery ?? "—"} 笔</>}
        {missingBenchmark(t) && "。对照数据不全，暂不展示对照均值。"}
      </p>}
      <small>持有 {t.horizon} 个交易日 · 最近信号 {t.lastSignal ?? "—"}</small>
      {t.error && <p role="alert">{t.error}</p>}
    </article>
  );
}

function Recent({ track }: { track: Track }) {
  const put = track.id === "put";
  const benchmark = put ? "正股同期跌幅" : "同池等权";
  return (
    <>
      <p>{put
        ? "按下一交易日收盘价入场，持满 5 个交易日按收盘价退出，单边成本 1.5%。无成交最多顺延 3 个交易日，仍无成交按零回收。整日资料缺失则等待补齐。对照取实际持有期内正股跌幅，未扣费用。信号可能重叠，收盘价不能证明实际可成交。"
        : "按下一交易日开盘价入场，持满 20 个交易日后按开盘价退出，单边成本 0.25%。与同期股票池等权组合比较。"}
      </p>
      {!track.recent.length ? (
        <p className="hf-empty">暂无可展示的样本。</p>
      ) : (
        <div className="ha-list">
          <table aria-label={track.name + "近期样本"}>
            <thead><tr>
              {["信号日", "正股", ...(put ? ["认沽证"] : []), "计划入场", "计划到期", "实际退出",
                "状态", "净收益", benchmark].map((label) => <th key={label}>{label}</th>)}
            </tr></thead>
            <tbody>
              {track.recent.map((s) => {
                const done = s.status === "settled" || s.status === "zero_recovery";
                return (
                  <tr key={s.day + s.symbols.join(",")}>
                    <td data-label="信号日">{s.day}</td>
                    <td data-label="正股">{s.symbols.join("、") || "—"}</td>
                    {put && <td data-label="认沽证">{s.contract ?? "—"}</td>}
                    <td data-label="计划入场">{s.entry ?? "—"}</td>
                    <td data-label="计划到期">{s.due ?? "—"}</td>
                    <td data-label="实际退出">{s.exit ?? "—"}</td>
                    <td data-label="状态">{statuses[s.status]}{s.exit && s.exit > s.due && "（顺延）"}</td>
                    <td data-label="净收益">{done ? pct(s.net) : "—"}</td>
                    <td data-label={benchmark}>{done ? pct(s.benchmark) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export function HkForward() {
  const { data, error } = useForward();
  const [selected, select] = useState<Track["id"]>("ic");
  const track = data?.tracks.find(t => t.id === selected) ?? data?.tracks[0];
  const warning = data && checkWarning(data);
  const cohortRows = useMemo(() => (data?.tracks ?? []).flatMap(item => item.recent.map(sample => ({
    track: item.id, name: item.name, day: sample.day, entry: sample.entry, due: sample.due,
    exit: sample.exit, symbols: sample.symbols.join("、"), contract: sample.contract,
    status: sample.status, net: sample.net, benchmark: sample.benchmark,
  }))), [data]);
  const cohortConfig = useMemo(() => ({ plugin: "Datagrid", group_by: ["track", "status"], settings: true }), []);
  return (
    <div className="hf" role="region" aria-label="港股前瞻研究">
      <section>
        <div className="ha-head">
          <h2>前瞻跟踪{data && " · " + registration(data)}</h2>
          {data?.reportAvailable
            ? <a href="/api/v1/hk-matrix/report" target="_blank" rel="noopener noreferrer">打开历史研究交互报告 ↗</a>
            : data && !data.error && <small>历史交互报告尚未发布</small>}
        </div>
        <p>只记录登记后的信号与结果，漏日不追开。三组独立统计，不建立账户、不下单、不加仓。</p>
        {error && <p role="alert">无法读取前瞻记录，稍后自动重试。{data && "下方为上次快照。"}</p>}
        {data?.error && <p role="alert">{data.error}</p>}
        {warning && !error && !data?.error && <p role="alert">{warning}。请核对采集状态。</p>}
        {!error && !data && <p role="status">正在读取前瞻记录…</p>}
        {data?.registeredAt && (
          <dl className="hf-time">
            <div><dt>登记时间</dt><dd>{timestamp(data.registeredAt)}</dd></div>
            <div><dt>首个跟踪日</dt><dd>{data.firstSession ?? "—"}</dd></div>
            <div><dt>最近检查</dt><dd>{timestamp(data.checkedAt)}</dd></div>
            <div><dt>待采集交易日</dt><dd>{data.nextSession ?? "—"}</dd></div>
          </dl>
        )}
      </section>
      {data && track && (
        <>
          <div className="hf-tracks">
            {data.tracks.map((item) => <TrackSummary key={item.id} track={item} />)}
          </div>
          <p>收益均为已结算样本的算术均值。没有结算样本或缺少数据时显示“—”。历史回测不计入前瞻结果。</p>
          <section>
            <div className="ha-head">
              <h2>近期样本</h2>
              <select aria-label="选择跟踪方向" value={track.id}
                onChange={(event) => select(event.target.value as Track["id"])}>
                {data.tracks.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
              </select>
            </div>
            <Recent track={track} />
          </section>
          <Suspense fallback={<p role="status">正在加载透视组件…</p>}>
            <PerspectiveBoard
              rows={cohortRows}
              title="前瞻队列透视"
              config={cohortConfig}
            />
          </Suspense>
        </>
      )}
    </div>
  );
}
