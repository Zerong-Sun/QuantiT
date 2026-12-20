from pathlib import Path
import json, hashlib
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from quantit.data.cn_quality import load_panels
from quantit.research.cn_quality_annual import score

out=Path('research/cn-quality-one-year-2026-10-25');r=json.loads((out/'report.json').read_text())
labels={'baseline':'现行版：20%折价＋企稳','direct20':'20%折价直接入场','entry15':'15%折价＋企稳','harvest20':'20%折价＋按实际仓位止盈','harvest15':'15%折价＋按实际仓位止盈','harvest25':'25%折价＋按实际仓位止盈'}
pct=lambda n:f'{n*100:.2f}%'
def metrics_row(name,m):
 return f'| {name} | {pct(m["total_return"])} | {pct(m["max_drawdown"])} | {pct(m["average_exposure"])} | {m["fills"]} | {m["completed_cycles"]} |'
header='| 版本 | 区间收益 | 最大回撤 | 平均股票仓位 | 成交笔数 | 完整退出次数 |\n|---|---:|---:|---:|---:|---:|'
full=header+'\n'+'\n'.join([metrics_row('现行版：严格可用数据口径',r['baselines']['strict']),metrics_row('现行版：公告日期近似口径',r['baselines']['announcement_approximate']),metrics_row('当前24股候选买入持有',r['comparators']['buy_hold']),metrics_row('原六股动量规则',r['comparators']['legacy']),metrics_row('沪深300 ETF参考',r['comparators']['market'])])
train=header+'\n'+'\n'.join(metrics_row(labels[k],v) for k,v in r['training'].items())
test=header+'\n'+'\n'.join([metrics_row('现行版：严格口径',r['test']['strict']['baseline']),metrics_row('现行版：公告日期近似',r['test']['announcement_approximate']['baseline']),metrics_row('改进候选：按实际仓位止盈（公告日期近似）',r['structural_retest'])])
train_df=pd.DataFrame(r['training']).T;train_df['selection_score']=[score(r['training'][k]) for k in train_df.index];train_df.to_csv(out/'training-comparison.csv')
rows={**{'baseline_'+k:v for k,v in r['baselines'].items()},**r['comparators']};pd.DataFrame(rows).T.to_csv(out/'full-year-comparison.csv')
for mode in ['strict','announcement_approximate']:
 pd.DataFrame(r['diagnostics'][mode]['attribution']).to_csv(out/mode/'attribution.csv',index=False)
 curves=[]
 for title,path in [('Baseline: strict data','strict/baseline/equity.csv'),('Baseline: announcement approximation','announcement_approximate/baseline/equity.csv'),('Current candidate basket: buy & hold','comparators/buy_hold/equity.csv'),('Legacy six-name momentum','comparators/legacy/equity.csv')]:
  curves.append((title,pd.read_csv(out/path,index_col=0,parse_dates=True)))
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,'axes.spines.right':False})
fig,(ax,exp)=plt.subplots(2,1,figsize=(11,7),sharex=True,gridspec_kw={'height_ratios':[2,1]},layout='constrained')
colors=['#697680','#24699C','#AA8041','#AA514C']
for (label,frame),color in zip(curves,colors): ax.plot(frame.index,(frame.equity/1e6-1)*100,label=label,color=color,lw=1.7)
ax.axhline(0,color='#888888',lw=.7);ax.set_ylabel('Cumulative return (%)');ax.legend(loc='lower left',frameon=False,fontsize=9);ax.grid(axis='y',alpha=.2)
for (label,frame),color in zip(curves[:2],colors[:2]): exp.plot(frame.index,frame.exposure*100,label=label,color=color,lw=1.5)
exp.set_ylim(0,100);exp.set_ylabel('Stocks / equity (%)');exp.grid(axis='y',alpha=.2)
for a in [ax,exp]: a.axvspan(pd.Timestamp('2026-07-01'),pd.Timestamp('2026-10-23'),alpha=.07,color='#24699C')
exp.xaxis.set_major_locator(mdates.MonthLocator(interval=2));exp.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
fig.suptitle('One-year exploratory replay | 2025-10-24 to 2026-10-23\nCurrent candidate list; incomplete historical financial vintages',fontsize=13)
fig.savefig(out/'one-year-comparison.png',dpi=170);plt.close(fig)
manifest=json.loads((out/'source-manifest.json').read_text());panels=load_panels(snapshot=manifest);calendar=sorted(set().union(*(set(f.loc['2025-10-24':'2026-10-23'].index) for f in panels.values())))
audit={s:{'sessions':len(f.loc['2025-10-24':'2026-10-23']),'missing_dates':[str(d.date()) for d in calendar if d not in f.index]} for s,f in panels.items()}
(out/'price-coverage-audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
strictcarry=r['continuous']['strict']['baseline']['test_with_carried_positions'];approxcarry=r['continuous']['announcement_approximate']['baseline']['test_with_carried_positions'];stress=r['stress']['baseline']
text=f'''# A股质量估值修复：近一年模拟、诊断与优化复测

日期：2026-10-25。模拟区间 **2025-10-24—2026-10-23，共242个交易日**。起始资金100万元；不沿用运行账户持仓；现金收益设为0。当前运行参数未修改。

结论：已完成全年行情回放、六组规则对照和分段复测，**这轮没有找到足够证据支持替换现行参数**。默认规则主要通过低仓位降低跌市损失，收益依赖少数交易；一年样本无法证明稳定的年度波段能力。

## 1. 数据口径决定结论强度

- **严格口径**：保留供应商公告/更新时间较晚者，再延迟一天。2025年底至2026年初可计算有效估值的候选仅约8.3%；整年平均覆盖57.3%。该模拟展示“证据不足时不买”的实际规则行为，不能代表数据齐全时的全年策略能力。它仍是保守对齐当前财务版本，不是完整历史版本库。
- **公告日期近似口径**：将当前财务版本按原公告日期加一天对齐，全年估值覆盖100%。这可能把后来修订值带回过去，**含财务版本前视偏差**；只用于规则敏感性实验，不能视为无偏回测或据此自动晋级。
- 两种口径都使用今天选定的24家候选，存在事后选择和幸存者偏差。历史中伟星新材等可以当时合格、后来失效；没有用今天的23家资格倒灌全年。
- 源快照 `{manifest['snapshot']}`，复制清单、检查源文件SHA256；近似面板在研究目录隔离，没有写入生产 `current.json`。原始版本时差见 `revision-date-audit.json`。
- 候选行情覆盖见 `price-coverage-audit.json`；沪深300 ETF原始数据缺2025-10-24，参考组合等到第一个有效信号后下一开盘建仓。已修正“首日无数据导致基准永远空仓”的回放问题。

## 2. 全年基线

{full}

![全年净值与股票仓位](one-year-comparison.png)

图中浅蓝区为7月起的复测段。近似口径末值约101.12万元，全年净赚约1.12万元；严格口径末值约99.52万元。不同版本风险暴露明显不同，不能把相对高仓位篮子/旧策略的收益差都解释为选股或择时超额。

## 3. 逐笔诊断

1. **现金占比高，交易很少**：近似口径平均股票仓位17.77%，242个交易日中61天低于10%，全年19笔成交、仅3次完整退出。不能据此推断每年每只股票有两个可捕获的大波段。
2. **收益集中**：近似口径潍柴动力贡献约+1.67万元，超过组合净收益；青岛啤酒贡献约−1.37万元，伊利约+0.80万元，海尔约−0.27万元。归因含未实现盈亏、费用、税后分红应收，并逐元核对到净值。保留全部候选检验，避免按事后赢家重新选池。
3. **小仓位止盈不充分**：原规则按10%的单股最大目标设定减仓档，小于档位的小仓位到达估值修复区间时可能没有实际减仓。研究候选改为按本轮实际峰值持仓的2/3、1/3减仓，且固定止盈档位，避免每天再次乘比例造成连续清仓。
4. **整手限制真实影响可交易性**：贵州茅台出现17次目标不足一手的记录。以期末约1335元股价计，一手约13.35万元，100万元账户的10%上限也无法容纳；第一档只有约3.33万元。不为买入高价股放宽集中度，未分配资金继续留现金。
5. **低价不保证恢复**：青岛啤酒等期末仍存在亏损持仓。分红、低估和经营稳定都不能替代退出及基本面复核。

## 4. 优化设计与训练结果

训练：2025-10-24—2026-06-30；复测：2026-07-01—2026-10-23。六组规则和评分事先写入 `experiment-contract.json`。评分=训练收益−0.5×最大回撤绝对值；至少5笔成交、回撤不超过12%，且比现行版提高至少0.2个百分点才选新参数。采用公告日期近似口径训练，故最终候选仍受其偏差限制。

15%入场组同时把最低修复空间从20%调至15%，避免两个门槛相互抵消。所有组保留财务质量、过热、行业/总仓位和退出约束，不以取消风险约束换取更高历史收益。

{train}

训练选择结果：**现行版**。直接抄底和降低折价门槛都变差。按实际持仓止盈将训练最大回撤从2.76%降至2.50%，但收益从−0.27%降至−0.41%，风险收益评分没有实质提高。25%折价明显降低交易，但收益也没有改善。

## 5. 后四个月复测

各版本在7月1日以100万元现金独立启动，避免用不同训练持仓混淆参数效果。训练选择先冻结在 `selection-before-test.json`；没有看复测结果后重新选择赢家。固定的结构改进候选也单独复测。

{test}

按实际仓位止盈候选与原版的近似口径复测净值路径相同：该区间没有产生有效的差异成交，所以既没有证明提升，也没有充分检验这种止盈方式的长期效果。

现金重启与连续持有的结果不能混用。若从去年10月持续持有，7月以后的收益为：严格口径 **{pct(strictcarry['total_return'])}**、公告日期近似口径 **{pct(approxcarry['total_return'])}**；详细风险与仓位见 `report.json` 的 `continuous`。

佣金、印花税与滑点同时加倍后，近似口径现行版复测收益为 **{pct(stress['total_return'])}**，最大回撤 **{pct(stress['max_drawdown'])}**。这是费用敏感性，不是统计显著性证明。复测段未用于参数选择，但部分历史行情及旧策略结果在此前研究中已看过，因此不称为真正未知数据或前瞻试验。

## 6. 当前决定及下一步优先级

**保留运行参数，研究候选不晋级。**本次代码增加完整归因、整手失败记录、候选止盈规则及分段选择流程；修正缺首日报价时基准不建仓的回放缺陷。

接下来先补原始披露版本的财务档案，再扩大多年份/不同市场环境验证。质量池还应结合行业地位、订单与回款、资本配置复核；这些不能从本次短样本收益推出。对当前规则继续积累前瞻成交，重点观察折价修复率、等待时间、未完成亏损周期和实际可交易股票数。

## 执行假设与复现

前一收盘信号、下一交易日开盘成交；100股整手、T+1、前日成交量1%参与上限、涨跌停方向近似、佣金万三且最低5元、卖出印花税万五、单边滑点万五。分红按20%税率及30日支付延迟简化。缺少逐笔订单簿、真实排队、实际分红到账及投资者税率；成本模型不是券商账单。市值上涨可使实际权重暂时高于目标上限，整手和8%调仓容忍带也影响实际仓位。

[交易所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/trade/universal/c/c_20260424_10816492.shtml)及[印花税减半通知](https://www.szse.cn/disclosure/notice/general/t20230827_602970.html)用于核对基本交易约束；具体成交仍为上述简化模型。

```bash
.venv311/bin/python -m quantit.research.cn_quality_annual --manifest research/cn-quality-one-year-2026-10-25/source-manifest.json
.venv/bin/python -m pytest tests/test_cn_quality_annual.py tests/test_cn_book.py tests/test_research_costs.py -q
```

运行会重建同口径研究结果，保留公告近似与严格面板的隔离。原始财务与行情路径由冻结快照清单定位；没有重新下载后替换原研究证据。
'''
(out/'REPORT.md').write_text(text)
print('Wrote report and chart')
