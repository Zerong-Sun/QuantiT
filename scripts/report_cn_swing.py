"""Render auditable trade attribution and charts from saved research results."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib import font_manager
from matplotlib.patches import Rectangle

from quantit.data.cn_quality import atomic_json
from quantit.data.cn_quality_pool import CANDIDATES
from quantit.research.cn_quality_swing import EXAMPLES
from quantit.research.cn_quality import replay
from quantit.research.cn_quality_annual import save_result
from scripts.research_cn_swing import ROOT, START, END

NAMES={**CANDIDATES,**EXAMPLES}
BASE="2025-10-24_2026-10-23"


def load_run(universe,mode,case,stop=.20,cost=1):
    return ROOT/"runs"/universe/mode/BASE/f"{case}-stop{stop:.2f}-cost{cost}-window252"


def accounting(path, symbols):
    trades=json.loads((path/"trades.json").read_text())
    curve=pd.read_csv(path/"equity.csv",index_col=0,parse_dates=True)
    rows=[];parts=[];worst_fill=None
    for symbol in symbols:
        f=pd.read_parquet(ROOT/"announcement_approximate/panels"/f"{symbol}.parquet").loc[curve.index[0]:curve.index[-1]]
        ts={}
        for t in trades:
            if t["symbol"]==symbol:ts.setdefault(t["date"],[]).append(t)
        qty=0;cycle=None;cycles=[];average=0.
        for day,row in f.iterrows():
            if qty:
                qty=int(round(qty*row.stock_splits));average/=row.stock_splits
                cycle["dividends"]+=qty*row.dividends*.8
            for t in ts.get(str(day.date()),[]):
                if t["side"]=="buy":
                    if not qty:
                        cycle={"symbol":symbol,"name":NAMES[symbol]["name"],"entry":t["date"],"exit":None,
                            "buy_cost":0.,"sell_cash":0.,"dividends":0.,"buys":0,"sells":0}
                    cost=t["notional"]+t["fee"]
                    average=(average*qty+cost)/(qty+t["quantity"])
                    qty+=t["quantity"];cycle["buy_cost"]+=cost;cycle["buys"]+=1
                else:
                    fill_return=(t["notional"]-t["fee"])/t["quantity"]/average-1
                    worst_fill=fill_return if worst_fill is None else min(worst_fill,fill_return)
                    qty-=t["quantity"];cycle["sell_cash"]+=t["notional"]-t["fee"];cycle["sells"]+=1
                    if not qty:
                        cycle.update(exit=t["date"],ending_value=0.)
                        cycles.append(cycle);cycle=None;average=0.
        if cycle:
            cycle["ending_value"]=qty*float(f.close.iloc[-1]);cycles.append(cycle)
        for c in cycles:
            c["pnl"]=c["sell_cash"]+c["dividends"]+c["ending_value"]-c["buy_cost"]
            c["pnl_over_total_buy_cost"]=c["pnl"]/c["buy_cost"]
        rows.extend(cycles)
        parts.append({"symbol":symbol,"name":NAMES[symbol]["name"],"pnl":sum(c["pnl"] for c in cycles),
            "closed_cycles":sum(c["exit"] is not None for c in cycles),"ending_value":sum(c["ending_value"] for c in cycles)})
    total=sum(p["pnl"] for p in parts)
    assert abs(total-(curve.equity.iloc[-1]-1e6))<.01,(path,total,curve.equity.iloc[-1]-1e6)
    result={"attribution":parts,"cycles":rows,"pnl_reconciled":total,"worst_sell_fill_vs_average_cost":worst_fill}
    atomic_json(path/"attribution.json",result)
    pd.DataFrame(rows).to_csv(path/"cycles.csv",index=False)
    return result


def benchmark():
    class BuyHold:
        turnover_band=.02
        def __init__(self,**kwargs):pass
        def evaluate(self,panels,day,held,state=None):
            state=state or {"bought":[]}
            state["bought"]=list(set(state["bought"])|set(held))
            return {**held,**{s:.95/len(EXAMPLES) for s in EXAMPLES if s not in state["bought"]}},state,{}
    panels={s:pd.read_parquet(ROOT/"strict/panels"/f"{s}.parquet").loc["2024-01-01":END] for s in EXAMPLES}
    r=replay(panels,START,END,strategy_class=BuyHold,record_details=True)
    save_result(ROOT/"examples-buy-hold",r)
    return r["metrics"]


def charts(paths):
    font_manager.fontManager.addfont("/System/Library/Fonts/PingFang.ttc")
    plt.rcParams.update({"font.family":font_manager.FontProperties(fname="/System/Library/Fonts/PingFang.ttc").get_name(),
        "axes.unicode_minus":False,"font.size":11,"axes.spines.top":False,"axes.spines.right":False})
    fig,axes=plt.subplots(1,2,figsize=(14,5.4))
    for ax,selection,title in [(axes[0],paths[:3],"原24只候选池：修正入场逻辑"),(axes[1],paths[3:],"你举的4只股票：同一买卖规则，不同仓位")]:
        for path,label in selection:
            f=pd.read_csv(path/"equity.csv",index_col=0,parse_dates=True)
            ax.plot(f.index,(f.equity/1e6-1)*100,label=label,lw=1.8)
        ax.axhline(0,color="#b4bcc7",lw=.7);ax.grid(alpha=.15)
        ax.set_title(title);ax.set_ylabel("组合累计收益（%，扣成本）")
        ax.legend(fontsize=9,loc="best");ax.xaxis.set_major_locator(mdates.MonthLocator(interval=3));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    fig.suptitle("低位分批买入能否赚钱：2025-10-24 至 2026-10-23",fontsize=17)
    fig.text(.5,.01,"历史探索结果；两图股票池不同。右图取消财务门槛，仅检验波段交易；不能直接视为质量策略。",ha="center",fontsize=10)
    fig.tight_layout(rect=[0,.04,1,.93]);fig.savefig(ROOT/"comparison.png",dpi=160);plt.close(fig)

    path=load_run("examples","price_only","range_bounce",.15)
    t=pd.DataFrame(json.loads((path/"trades.json").read_text()));t["date"]=pd.to_datetime(t.date)
    positions=pd.DataFrame(json.loads((path/"daily_positions.json").read_text()));positions["date"]=pd.to_datetime(positions.date)
    fig,axes=plt.subplots(2,2,figsize=(15,9))
    for ax,(symbol,meta) in zip(axes.flat,EXAMPLES.items()):
        f=pd.read_parquet(ROOT/"strict/panels"/f"{symbol}.parquet").loc[START:END]
        x=mdates.date2num(f.index)
        for xx,(_,row) in zip(x,f.iterrows()):
            color="#d65755" if row.close>=row.open else "#219a79"
            ax.vlines(xx,row.low,row.high,color=color,lw=.5,alpha=.7)
            ax.add_patch(Rectangle((xx-.36,min(row.open,row.close)),.72,max(abs(row.close-row.open),.015),facecolor=color,edgecolor=color,lw=.4))
        for side,marker,color,label in [("buy","^","#1565c0","买入/加仓"),("sell","v","#ef6c00","卖出/减仓")]:
            trades=t[(t.symbol==symbol)&(t.side==side)]
            ax.scatter(trades.date,trades.price,marker=marker,color=color,s=65,label=label,zorder=4,edgecolor="white",linewidth=.4)
        pos=positions[positions.symbol==symbol].set_index("date").reindex(f.index)
        ax.plot(pos.index,pos.average_cost,color="#7c4dff",ls="--",lw=1.1,label="实际持仓平均成本")
        ax.set_title(f"{meta['name']}  {symbol[:6]}",loc="left",fontweight="bold")
        ax.set_ylabel("未复权价格（元）");ax.grid(alpha=.13)
        ax.xaxis.set_major_locator(mdates.MonthLocator(interval=3));ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    axes[0,0].legend(fontsize=9,loc="upper right")
    fig.suptitle("把你的方法落到实际交易：低位试仓、下跌加仓、反弹分批卖出",fontsize=17)
    fig.text(.5,.015,"每股仓位上限15%，平均成本浮亏15%触发退出；收盘发信号，下一交易日开盘成交。无预知未来高低点。",ha="center",fontsize=11)
    fig.tight_layout(rect=[0,.04,1,.94]);fig.savefig(ROOT/"example-trades.png",dpi=160);plt.close(fig)


def mdtable(rows,columns):
    return "|"+"|".join(label for key,label in columns)+"|\n|"+"|".join("---" for _ in columns)+"|\n"+"\n".join("|"+"|".join(str(row.get(key,"")) for key,label in columns)+"|" for row in rows)


def main():
    base=pd.read_csv(ROOT/"comparison.csv")
    follow=pd.read_csv(ROOT/"regime-followup.csv")
    hybrid=pd.read_csv(ROOT/"hybrid-followup.csv")
    sizes=pd.read_csv(ROOT/"size-followup.csv")
    archival=pd.read_csv(ROOT/"archival-retest.csv")
    b=benchmark()
    selected=[
        (load_run("quality","strict","baseline"),"原版：保守财务日期"),
        (load_run("quality","strict","range_hybrid"),"区间＋估值：保守财务日期"),
        (load_run("quality","announcement_approximate","range_hybrid"),"区间＋估值：公告日近似"),
        (load_run("examples","price_only","range_bounce",.15),"单股上限15%，浮亏线15%"),
        (load_run("examples","price_only","range_example_25",.15),"单股上限25%，浮亏线15%"),
        (ROOT/"examples-buy-hold","四股等权买入持有（95%仓位）")]
    summary=[]
    for path,label in selected:
        m=json.loads((path/"metrics.json").read_text())
        a=accounting(path,CANDIDATES if "quality" in path.parts[-4:-1] else EXAMPLES)
        summary.append({"方案":label,"收益":f'{m["total_return"]:.2%}',"组合最大回撤":f'{m["max_drawdown"]:.2%}',
            "平均仓位":f'{m["average_exposure"]:.1%}',"成交笔数":m["fills"]})
    charts(selected)
    ex=accounting(load_run("examples","price_only","range_bounce",.15),EXAMPLES)
    ex20=accounting(load_run("examples","price_only","range_bounce"),EXAMPLES)
    qual=accounting(load_run("quality","announcement_approximate","range_bounce"),CANDIDATES)
    amp=pd.read_csv(ROOT/"amplitudes-1y.csv")
    amp["name"]=amp.symbol.map(lambda s:NAMES[s]["name"])
    amprows=[{"股票":r["name"],"全年度最高/最低-1":f'{r["amplitude_high_over_low"]:.1%}',"先低后高的最大涨幅":f'{r["chronological_best_runup"]:.1%}',"最低→随后最高":r["trough"]+" → "+r["subsequent_peak"]} for r in amp.to_dict("records") if r["symbol"] in [*EXAMPLES,"600900.SS","601398.SS","000858.SZ"]]
    yearrows=[]
    for year in range(2021,2026):
        h=hybrid[(hybrid.start==f"{year}-10-24")&(hybrid.stop==.2)&(hybrid.cost==1)] if year<2025 else base[(base.start==START)&(base.universe=="quality")&(base["mode"]=="announcement_approximate")&(base["case"]=="range_hybrid")]
        s=sizes[(sizes.start==f"{year}-10-24")&(sizes["case"]=="range_example_25")&(sizes.cost==1)]
        yearrows.append({"年度窗口":f"{year}/10–{year+1}/10","质量池混合规则（近似财务）":f'{h.iloc[0].total_return:.2%}',"四股区间规则（25%上限/15%浮亏线）":f'{s.iloc[0].total_return:.2%}'})
    rec=json.loads((ROOT/"archives/recovery-coverage.json").read_text())
    exrows=[{"股票":r["name"],"盈亏（元）":f'{r["pnl"]:,.2f}',"完成交易周期":r["closed_cycles"]}
            for r in ex["attribution"]]
    case_labels={"baseline":"原估值规则","sizing_only":"仅放大仓位","range_direct":"区间直接买入",
        "range_bounce":"区间止跌后买入＋逢低加仓","range_confirm":"允许反弹确认后追加",
        "range_hybrid":"区间＋估值约束","range_no_add":"区间首笔后不加仓"}
    failures=base[(base.start==START)&(base.universe=="quality")&(base["mode"]=="announcement_approximate")]
    failrows=[{"方案":case_labels[r["case"]],"收益":f'{r["total_return"]:.2%}',"组合最大回撤":f'{r["max_drawdown"]:.2%}',"平均仓位":f'{r["average_exposure"]:.1%}'} for r in failures.to_dict("records")]
    md=f'''# A股波段策略：诊断、重构与复测

本次已完成规则重构、逐笔成交对账、原始年报的局部恢复和多组复测。主要结论：你的方法能够抓到可交易的反弹，原代码没有忠实表达它；但把“看着低”直接变成所有质量股的统一加仓规则也会亏钱。收益问题同时来自选股、触发条件、资金投入和止损口径。**研究候选已实现；当前运行策略参数没有自动替换。**

回测近一年：{START} 至 {END}，初始100万元人民币，无杠杆。用户风险口径是单只股票相对实际加权买入成本浮亏10%–20%，不是组合回撤。下表回撤为组合净值回撤，不能混为单股损失。均计入手续费、滑点及卖出印花税，分红按20%税率估计并延后30日到账；最终收益包含未卖出持仓的市值和应收分红。

## 为什么此前收益低

1. 原版买点是“历史估值中枢折价20%＋20日均线企稳”，而用户的方法是“熟悉股票的区间低位试仓和加仓”。两者并不相同。高质量公司不一定在这一年有大反弹，能反弹的股票也不一定通过本模型的财务质量门槛。
2. 原版单股上限10%，第一笔仅约3.33%；近一年公告日近似口径平均仓位17.77%。资金大部分等待，不能期待某一笔赚20%就等于整个账户赚20%。茅台还受100股一手约束，首笔资金不够一手。
3. 原版加仓由折价档位和周度审查控制，同时要求企稳；原有风险锚是首次持有收盘价，未使用加仓后实际平均成本。新研究模型使用真实成交价和买入费用，成交之后才推进档位。
4. 低位与下降通道仍需区别：在24只池里取消财务与估值约束，区间买入/加仓的近一年收益为-5.69%；仅提高仓位并不能修复错误买点。失败对照一并保留。

## 近一年主结果

{mdtable(summary,[(k,k) for k in summary[0]])}

左右两组股票池不同，不可把四股结果直接当成原24只质量池的同条件改进。公告日近似口径使用最新修订财务值，存在修订偏差；保守口径按较晚更新日期可用，缺失较多；两者都不是完整的历史原始财务数据库。四股价格实验完全取消财务门槛，只用于核对用户的K线方法，不能据此宣称这四股都是“质量合格”。

同一24只股票池、同一公告日近似财务口径的全部初始规则对照：

{mdtable(failrows,[(k,k) for k in failrows[0]])}

![组合收益与仓位实验](comparison.png)

## 可以复核的买卖

![四只股票的K线与实际成交](example-trades.png)

新华制药的20%浮亏线实验，在2026-03-27、06-05、06-22约14.28、12.86、12.11元买入，反弹后分批卖出；这说明程序能执行用户所说的低买、跌后加仓、反弹兑现。图使用15%浮亏线，价格信号统一在收盘决定，下一交易日开盘成交。部分小额卖出来自上涨后的单股仓位上限收缩，不能都解释成预测顶部。

四股15%浮亏线逐股总盈亏（包括未平仓浮盈亏及分红）：

{mdtable(exrows,[("股票","股票"),("盈亏（元）","盈亏（元）"),("完成交易周期","完成交易周期")])}

完整逐笔成交、持仓成本和周期现金收支位于各实验目录。脚本校验每只股票盈亏之和精确对应组合最终权益减初始100万元，误差不超过0.01元。`cycles.csv` 的收益率分母是本轮累计买入金额，不是年化收益或资金加权收益率。

## 40%–50%振幅能否吃到

以下为近一年复权日收盘价计算，不含日内极值。第一列振幅不考虑先后顺序；第二列要求低点在高点之前，但仍是事后最优、不是策略收益。区间规则只使用当日之前252个交易日形成的上下沿，不使用这些事后日期交易。

{mdtable(amprows,[(k,k) for k in amprows[0]])}

例如新华制药确实存在较大的反弹空间。五粮液的全年度高低差很大，但先低后高的最大反弹明显小得多，直接套用“每次都能涨回旧高点”的假设就会买早、加早。长江电力与工商银行也并非没有波动，只是这一年振幅与用户举的传媒、医药例子不同。

## 新规则的具体定义

- 固定当前候选池做探索；区间取前252个交易日复权收盘价的最高/最低。价格处于区间底部25%，距区间高点至少下跌15%，历史区间高/低至少25%，才允许首笔。
- 等待5日均线与3日涨幅确认短期止跌；直接抄底、加入更强趋势过滤都作为单独对照。
- 计划仓位分40%/35%/25%三笔。后两笔在相对首笔实际成交价下跌8%/16%后考虑；两笔至少隔5个自然日；每股最多三次实际买入，不无限摊平。
- 浮亏按实际加权买入成本计算，测试10%/15%/20%。组合无杠杆，有单股、行业、总仓位上限。15%与25%单股上限的对照只改变资本预算。
- 盈利12%/22%/32%，或接近历史区间上部且已有相应盈利，分批兑现固定股数；盈利后回落8%也退出。卖出后不在同一轮立刻加回，退出后冷却20个自然日。
- 质量路线保留已知财务门槛；混合规则再要求价格不高于估值中枢，解决部分“跌了很多但仍不便宜”的情况。

这可称为“基本面约束下的区间均值回归、分批建仓与状态化退出”。盈利依赖价格偏离有后续修复，而不是依赖A股指数存在固定天花板或一年必有两轮行情；本实验没有把这两个判断写成确定性前提。

## 优化后又测试了什么

初始矩阵52组，之后分别追加混合模型、趋势过滤、仓位与长区间、原始财报局部修复实验。所有试验方案及结果CSV保留；追加试验明确标注为看过首轮结果后的探索，不称为独立样本外验证。

同一组规则逐年冷启动100万元，未逐年挑参数：

{mdtable(yearrows,[(k,k) for k in yearrows[0]])}

这些是年度独立实验，不是五年连续复利曲线；当前24只/4只股票名单是现在选的，存在选择及幸存者偏差。15%并非所有年度都胜过20%；25%集中持仓也不能消除亏损年度。

新增“60日均线下行或区间下沿下移就不买”的过滤，在四股近一年把收益从5.33%降到-0.56%，没有保留为推荐候选。简单排除下跌趋势会漏掉真正的低位反弹。增加确认后追加入场，原质量池也变差；不采用。双倍成本、126/252/504/1260日区间与止损敏感性详见CSV，不能只取最好的一格作为未来承诺。

## 原始财报修复与证据边界

已下载美的集团、长江电力2024年原始年报，以及新华制药2024年年报摘要。前两家公司从原始披露中重建了年报指标，存储文件哈希、页码、原数值及计算公式，并保留后续修订版本的原更新时间。局部修复使24只股票近一年估值数据覆盖率从57.27%提高到{rec["annual_valuation_coverage"]:.2%}，本次三组重测的交易和收益没有改变。没有把补了两家公司说成完成了全池历史财报恢复；其余22家公司及其他期间仍待原始版本逐项核验。

文件与核验记录：`archives/sources.json`、`archives/verified-original-vintages.json`、`archives/recovery-coverage.json`、`archival-retest.csv`。新华制药摘要用于原始业务/财务核对，未用不完整摘要去强行补齐全套财务指标。

成交模拟仍以日线和方向性涨跌停代理为基础，缺少逐笔盘口、完整停牌/ST历史和精确可成交队列；实际止损可能因日内急跌、隔夜跳空或跌停超过设定浮亏线。真实例子：四股25%仓位上限/15%浮亏线实验中，新华网在2024-02-05收盘相对均价已浮亏22.33%，次日开盘才卖出，含卖出费亏损约24.44%。这一笔没有记录到涨跌停拒单，超额损失主要体现日线触发和次日执行的延迟，不能错误归因于停牌或跌停。若要求20%绝对不被突破，当前日线模型不满足；盘中风控可缩短响应时间，但也不能保证跳空时按指定价成交。分红税使用保守简化，现金收益计零。没有保证永远回本，也没有把上述历史收益说成实盘结果。

## 当前落地状态

保留两个研究候选：原质量池的“区间＋估值”规则；用户四股的价格波段对照。后者25%单股上限结果更高，但主要是投入资金更多，且公司质量证据不同，不直接并入质量池。保留有限加仓与平均成本风控；舍弃本次无效的趋势过滤。当前生产/模拟账户配置未自动晋级这些探索参数。

复现：`PYTHONPATH=. .venv311/bin/python scripts/research_cn_swing.py prepare`，再执行同脚本`run`；趋势追加实验运行`research_cn_swing_followup.py`；混合规则与仓位追加实验运行`replay_cn_swing_contracts.py`；年报局部恢复运行`recover_cn_annual_vintages.py`。图表与报告运行`report_cn_swing.py`。请使用已保存源文件和固定日期，避免重抓数据改变样本。
'''
    (ROOT/"REPORT.md").write_text(md)
    atomic_json(ROOT/"headline-results.json",{"results":summary,"examples_buy_hold":b,"example_attribution_15":ex,"example_attribution_20":ex20,"quality_bounce_attribution":qual})
    print("SAVED",ROOT/"REPORT.md",flush=True)


if __name__=="__main__":
    main()
