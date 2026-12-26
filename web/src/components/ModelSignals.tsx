import type { HkSnapshot } from "./HkAuto";
import { HkForwardLink } from "./HkForward";
import type { UsSnapshot } from "./UsAuto";
import { useStrategySnapshot } from "./StrategyPaper";
import { hkScanTime, oldHkScan, usePaperReport } from "./usePaperReport";

function phase(
  scan: { day: string; final: boolean; stamp: string } | undefined,
  failed: boolean,
) {
  if (failed) return "更新异常";
  if (!scan?.stamp) return "等待快照";
  if (oldHkScan(scan)) return "上次快照";
  return scan.final ? "收盘确认" : "盘中预览";
}

export function ModelSignals() {
  const hk = usePaperReport<HkSnapshot>("hk-auto");
  const us = usePaperReport<UsSnapshot>("us-auto");
  const paper = useStrategySnapshot();
  const stock = hk.data?.report ?? undefined;
  const wheel = stock?.wheel;
  const failed = hk.error || !!hk.data?.status?.error;
  const usStale =
    us.data?.status &&
    Date.now() - Date.parse(us.data.status.stamp) > 12 * 60000;
  const longs = stock?.picks.filter((x) => x.side === 1) ?? [];
  const calls = wheel?.rows?.filter((x) => x.side === 1) ?? [];
  const usa = us.data?.report;
  const books = paper.snapshot?.books.filter((x) => x.created);
  return (
    <section aria-label="独立模拟信号" className="model-signals">
      <div className="model-pair">
        <article>
          <header>
            <h2>港股正股 · {stock?.version ?? "多空"}</h2>
            <span>{phase(stock, failed)}</span>
          </header>
          {stock ? (
            <>
              <strong>
                {stock.regime ?? "多空候选"}　·　拟做多{" "}
                {longs.filter((x) => x.action === "拟开仓").length} 只
              </strong>
              <p>
                {stock.version === "V2" ? "七因子排序" : "条件评级"} · 做多候选{" "}
                {longs.length} 只，市场过滤{" "}
                {longs.filter((x) => x.action === "市场过滤").length} 只
              </p>
            </>
          ) : (
            <p>{failed ? "暂时无法读取正股扫描" : "等待读取正股扫描"}</p>
          )}
          <small>香港时间 {hkScanTime(stock)}</small>
          <footer>
            <a href="/hk-auto?side=long">看做多候选 →</a>
            <a href="/hk-auto">全部多空</a>
          </footer>
        </article>
        <article>
          <header>
            <h2>港股轮证 · AA</h2>
            <span>{phase(wheel, hk.error || !!wheel?.error)}</span>
          </header>
          {wheel && !wheel.error ? (
            <>
              <strong>
                认购信号 {calls.length} 只　·　
                {wheel.call_missed ? "已错过认购登记窗口，未追开。" : wheel.final
                  ? "认购计划 " +
                    wheel.orders.filter((x) => x.side === 1).length +
                    " 笔"
                  : "收盘后筛合约"}
              </strong>
              <p>
                认沽信号 {wheel.rows.filter((x) => x.side === -1).length} 只 ·
                AA 只表示达标，旧版 9 组历史实验均亏损
              </p>
              <p>
                2026-12-28 起新认购灵活退出，最晚 T+10 开盘发起卖出。认沽仍持有 3 日。
              </p>
            </>
          ) : (
            <p>{wheel?.error || "等待轮证独立快照"}</p>
          )}
          <small>香港时间 {hkScanTime(wheel)}</small>
          <footer>
            <a href="/hk-auto?view=wheel&side=call">看认购证 →</a>
            <a href="/hk-auto?view=wheel&side=put">看认沽证</a>
          </footer>
        </article>
      </div>
      <HkForwardLink />
      <div className="model-other">
        <a href="/us-auto">
          <b>美股多空 →</b>
          {us.error || us.data?.status?.error ? (
            "更新异常"
          ) : usa ? (
            <>
              {usStale ? "调度待核对 · " : ""}
              {usa.day} {usa.slot} 纽约 · {usa.final ? "收盘确认" : "盘中预览"}{" "}
              · 拟开仓 {usa.picks.filter((x) => x.action === "拟开仓").length}{" "}
              只
            </>
          ) : (
            "等待快照"
          )}
        </a>
        <a href="/strategy-paper">
          <b>美股与 VX 策略模拟 →</b>
          {paper.error ? (
            "更新异常"
          ) : books ? (
            <>
              前瞻 {books.length} 本 · 仅历史{" "}
              {(paper.snapshot?.books.length ?? 0) - books.length} 项
              {paper.snapshot &&
              Date.now() - Date.parse(paper.snapshot.updated) > 7200000
                ? " · 快照超 2 小时"
                : paper.snapshot?.warnings.length
                  ? " · 有提醒"
                  : ""}
            </>
          ) : (
            "等待账本"
          )}
        </a>
      </div>
      <details>
        <summary>哪些模型在前瞻观察？怎么核对页面和问答？</summary>
        {books?.map((b) => (
          <a
            key={b.id}
            href={"/strategy-paper?book=" + encodeURIComponent(b.id)}
          >
            {b.kind === "equity" ? "美股" : "VX"} · {b.title}　{b.status} →
          </a>
        ))}
        <p>
          页面定时读取本机快照。提问时带上模型、方向、时间和代码，便于核对同一次扫描、解释过滤原因。问答不会自动刷新行情或改变账户。历史检验和月度影子排名不产生交易台委托。
        </p>
      </details>
    </section>
  );
}
