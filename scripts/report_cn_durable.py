"""Render the complete expanded-pool decision record, including losing variations."""
from pathlib import Path
import json,collections
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
from quantit.data.cn_quality import atomic_json
ROOT=Path('research/cn-durable-pool-2026-10-25')

def pct(x):return f'{x*100:.2f}%'

def main():
    pool=pd.read_json(ROOT/'strict/pool.json')
    results=pd.read_csv(ROOT/'comparison.csv')
    for f in ['refinements.csv','final-comparison.csv','final-vintage.csv']:
        if (ROOT/f).exists():results=pd.concat([results,pd.read_csv(ROOT/f)],ignore_index=True)
    results.to_csv(ROOT/'all-comparisons.csv',index=False)
    final=results[results['case']=='healthcare_cap'].iloc[0] if 'healthcare_cap' in set(results['case']) else results[(results['case']=='base') & (results['mode']=='strict')].iloc[0]
    qualified=pool[pool.qualified];pool.to_csv(ROOT/'all-172-candidates.csv',index=False,encoding='utf-8-sig');qualified.to_csv(ROOT/'eligible-current.csv',index=False,encoding='utf-8-sig')
    groups=pool.groupby('sector_name').agg(candidates=('symbol','size'),eligible=('qualified','sum')).sort_values('candidates',ascending=False)
    curves={}
    for key,label in [('strict-base','扩池初版'),('strict-healthcare_cap','当前模拟规则'),('strict-robust_channel','稳健分位区间（探索）')]:
        p=ROOT/'runs'/key/'equity.csv'
        if p.exists():curves[label]=pd.read_csv(p,index_col=0,parse_dates=True).equity/1e6
    old=Path('research/cn-quality-one-year-2026-10-25/comparators/market/equity.csv')
    curves['沪深300ETF 95%持有参考']=pd.read_csv(old,index_col=0,parse_dates=True).equity/1e6
    font_manager.fontManager.addfont('/System/Library/Fonts/PingFang.ttc');plt.rcParams['font.family']='PingFang SC';plt.rcParams['axes.unicode_minus']=False
    fig,axs=plt.subplots(2,1,figsize=(11,7),sharex=True,gridspec_kw={'height_ratios':[2,1]})
    for label,series in curves.items():
        axs[0].plot(series.index,series,label=label,lw=1.7);axs[1].plot(series.index,(series/series.cummax()-1)*100,lw=1.4)
    axs[0].set_title('经营韧性波段：2025-10-24 至 2026-10-23（探索性回看）',loc='left',fontsize=15)
    axs[0].set_ylabel('净值（起点 1）');axs[0].legend(fontsize=9);axs[1].set_ylabel('组合回撤 %')
    for ax in axs:ax.grid(alpha=.2);ax.spines[['top','right']].set_visible(False)
    fig.text(.08,.01,'今日选池与历史财报版本不完整存在偏差；ETF参考仓位更高，不能直接据此宣称超额收益。',fontsize=9,color='#555555');fig.tight_layout(rect=(0,.03,1,1));fig.savefig(ROOT/'comparison.png',dpi=160);plt.close(fig)
    lines=['# A股经营韧性波段：扩池、操作规则与检验','',
        f'候选池固定为 {len(pool)} 家、{len(groups)} 个业务行业。截至行情日2026-10-23，{int(pool.financial_quality_ok.sum())} 家通过经营财务检查，{len(qualified)} 家同时通过已定义的风险证据与新鲜度门槛。其余是待核查或未通过，不是已证明风险很大。候选数量不是持仓数量。',
        '',f'当前模拟规则的一年回看收益 **{pct(final.total_return)}**，组合最大回撤 **{pct(abs(final.max_drawdown))}**，平均股票仓位 **{pct(final.average_exposure)}**，实际交易 **{int(final.traded_names)}** 只。该测试尚不能证明策略能持续赚钱。',
        '', '## 1. 什么叫质量；哪些证据还不完整',
        '质量定义为经营韧性，不等同于低波动或每年高速增长，也不承诺股价必然恢复。每家公司都有业务存在依据与需要持续观察的风险因素，详见完整候选清单。品牌、客户认证、规模或公共服务需求只构成研究理由，尚未逐家证实“冠军/隐形冠军”。',
        '', '- 五个连续且在当时已知的年度：至少四年扣非盈利、最近两年均盈利；不允许缺近年年报时用更早五年替代。',
        '- 五年ROE中位数一般至少4%，公用事业5%，银行8%；最新净资产与扣非利润为正。最新扣非同比下降超过50%或收入下降超过25%阻挡准入。',
        '- 非银行至少四年经营现金流为正，五年每股经营现金流/每股收益合计比值≥0.65（这是每股口径代理指标，股本变化可能影响可比性）；负债率≤70%，公用事业≤80%。',
        '- 银行另查不良率≤2%、拨备覆盖≥150%、核心一级资本≥10%。',
        '- 最近可用年报摘要披露无保留审计意见；最近一年公告标题未命中调查、处罚、重大诉讼、逾期等红旗；已取得且未过期的总股本质押比例低于30%。命中标题先暂停，不能据此断言公司违法或风险尚未解除。',
        '- 质押数据缺失或陈旧不是零质押。当前数据覆盖不足导致部分公司只能观察；主要股东年报表也不能自动证明全部股份的实时质押比例。',
        '- 只做了财务、年报审计、公告标题、质押的自动筛查；未完成所有公司全文公告、担保、关联交易、客户依赖及治理事项的全面尽调。',
        '', '## 2. 具体操作',
        '每天用已完成交易日的数据判断，不预设一年必须出现两次波段。回测按下一交易日开盘成交；模拟盘按下一可交易时段的延迟报价成交，二者成交价可能不同。',
        '', '1. 首买：此前252个交易日的高低区间振幅≥25%，现价较高点回落≥15%，区间位置≤25%；现价不低于5日均线且3日收益为正。财务与风险证据必须同时合格。',
        '2. 建仓预算分40%/35%/25%三笔。第二、三笔价格分别不高于首次实际买入价的92%/84%，距上次成交至少5自然日，且仍在区间下半部。最多三次真实买入；未成交不推进阶段。',
        '3. A档单股预算上限12%；B档8%。A档另要求ROE中位数≥10%、五年扣非均正、非银行现金转化代理≥0.8。行业风险预算25%，总仓位90%，留现金、不加杠杆。医药制造与医疗器械/服务共用医疗健康25%预算。上涨造成超限会减仓。',
        '4. 从含买入手续费的实际持仓均价计算浮盈。到12%/22%/32%卖出本轮兑现基准数量的三分之一；也可在区间位置达到65%/85%/98%且对应浮盈至少6%/10%/14%时兑现。开始卖出后不再补仓。',
        '5. 单只股票浮亏15%触发全部退出；曾浮盈15%后从本轮价格高点回落8%退出；经营门槛或明确风险失效退出。只有风险证据缺失时暂停新增，保留价格退出。最长持有365自然日，退出后冷却20自然日。',
        '6. 模拟盘每30分钟检查一次运行条件，并以最新可用报价复核成本止损。T+1、跌停、跳空和延迟报价意味着15%是触发线，不能保证损失不超过20%。平台另保留账户净值低于初始本金80%后暂停新买入的公共保护，不能把它误说成你的单股浮亏要求。',
        '', '## 3. 候选规模与当前准入', '', '|业务行业|研究候选|当前准入|','|---|---:|---:|']
    for name,r in groups.iterrows():lines.append(f'|{name}|{int(r.candidates)}|{int(r.eligible)}|')
    lines+=['','完整名单见 [all-172-candidates.csv](all-172-candidates.csv)，当前准入名单见 [eligible-current.csv](eligible-current.csv)。页面可按行业、公司/代码和准入状态筛选。','', '你提到的几家公司：','']
    for s in ['000756.SZ','002241.SZ','603000.SS','603888.SS','600900.SS','601398.SS']:
        r=pool[pool.symbol==s].iloc[0];lines.append(f'- **{r.actual_name}（{s[:6]}）**：'+('当前准入通过，'+str(r.tier)+'档；' if r.qualified else '观察/待核查；')+str(r.reason)+f'。252日区间振幅{pct(r.range_amplitude)}，位置{pct(r.range_position)}；准入通过仍不等于当前可以买。')
    lines+=['','歌尔不是因消费电子行业身份被排除；客户集中与产品周期需继续观察。新华制药、人民网、新华网当前的证据缺口不能表述成已经发现重大经营风险，也不能补写成“质押为零”。','', '## 4. 一年测试与全部变化',
        '2025-10-24至2026-10-23；初始100万元；按下一交易日开盘成交，100股一手、T+1、上一日成交量1%参与率、涨跌停方向限制代理，买卖佣金各万三/最低5元、滑点各万五、股票卖出印花税万五。现金收益按零，分红按统一20%税后与30天应收简化。实际分红税及到账日有差异。',
        '', '|规则|数据口径|收益|组合最大回撤|平均仓位|最差单股收盘浮盈亏|成交次数|','|---|---|---:|---:|---:|---:|---:|']
    labels={'base':'扩池初版','stop10':'10%成本止损','stop20':'20%成本止损','double_cost':'双倍成本','short_channel':'126日区间','long_channel':'504日区间','no_add':'禁止后续加仓','valuation_check':'另加估值检查','price_only_control':'纯价格对照（统一12%单股上限）','stable_floor':'下沿/中期趋势保护','deeper_entry':'更深回落与40%振幅','robust_channel':'10/90分位区间','healthcare_cap':'当前规则：医疗健康共用25%预算','healthcare_double_cost':'当前规则：双倍成本','healthcare_stop20':'当前规则：20%止损敏感性','healthcare_vintage_sensitivity':'当前规则：公告日近似敏感性'}
    for _,r in results.iterrows():lines.append(f'|{labels.get(r["case"],r["case"])}|{r["mode"]}|{pct(r.total_return)}|{pct(abs(r.max_drawdown))}|{pct(r.average_exposure)}|{pct(r.worst_position_float)}|{int(r.fills)}|')
    lines+=['','strict使用公告/供应商更新时间中较晚日期加一天；announcement_approximate按公告日加一天使用当前财务值，存在修订信息回流。后者不能当成真实历史可得业绩。','',
        '首次扩池-7.44%后才设计趋势保护、深回落与分位区间三项试验，属于同一年数据上的后验探索。医疗健康共用预算是相关风险暴露修正；保留默认15%止损，不按该年最高收益参数自动选冠军。',
        '', '沪深300ETF 95%持有参考同期为-10.70%，最大回撤18.09%；其平均仓位92.78%，显著高于多数波段规则，不能因波段规则跌得少就宣称取得超额收益。旧24只质量估值规则同期严格口径约-0.48%；扩池也没有胜过它。',
        '', '![净值与回撤](comparison.png)', '', '## 5. 为什么扩池仍会亏钱',
        '首版损益逐笔核对至-74,387.93元。医药制造约亏35,909元，医疗器械/服务约亏15,499元，酒类约亏13,831元；三类合计拖累明显。具体股票与损益见 attribution.csv。扩大池子让更多处于下跌过程中的股票同时符合“低于过去高点”的条件，短期反弹未必代表区间恢复。',
        '', '“高低差40%—50%”描述的是回看范围，并不说明先出现可买低点、再出现可卖高点，更不说明两者可实时识别。业务继续盈利与短期股价修复是两个不同判断。三次加仓会提高反弹收益，也会放大区间下移时的损失；因此没有无限补仓。',
        '', '此前“四个例子”的价格策略正收益，不能外推到172家受财务与风险门槛约束的池子。样本、仓位、可用日期均不同。当前结果只能支持继续小规模模拟观察，尚不能支持“稳定盈利”的结论。',
        '', '## 6. 检验边界与复现',
        '- 候选清单在本次收益测试前固定，但来自今天，仍有选择/存活偏差。',
        '- 没有完整的逐公告历史财报版本；严格更新时间法也只是保守代理，不是完整点时数据库。严格规则本次首次实际买入为2026-03-27，此前大量财报版本不可用形成现金等待，不能解释成准确躲过跌势。',
        '- 公告风险覆盖2025-10-24起的测试区间，年报摘要按披露日后可用，质押周数据保守推迟3自然日。没有用今天风险结果直接覆盖整年。',
        '- 不报告五年“完整风险筛选收益”：更早的价格只用于区间计算，更早风险证据未补齐。',
        '- 所有变体都披露，包括亏损；没有未触碰的独立未来样本。',
        '', '代码：scripts/build_cn_durable_pool.py 构建证据；scripts/research_cn_durable.py 主比较；scripts/refine_cn_durable.py 后验试验；scripts/report_cn_durable.py 生成本记录。原始来源、日期与哈希见 sources/ 和 manifest.json；逐笔交易、拒单、决策、持仓与净值见 runs/。',
        '', '已授权更新对象是本地A股质量模拟策略。历史交易、余额和其他市场策略保留；版本切换边界为2026-10-26，旧账本收益不能归到新规则。自动刷新只在完整快照生成后切换，证据过期时暂停新增风险。']
    (ROOT/'REPORT.md').write_text('\n'.join(lines)+'\n')
    atomic_json(ROOT/'report-summary.json',{'candidates':len(pool),'financial_pass':int(pool.financial_quality_ok.sum()),'eligible':len(qualified),'industries':len(groups),'final_result':final.to_dict(),'rows':results.to_dict('records')})
    print('REPORT WRITTEN',len(pool),len(qualified))

if __name__=='__main__':main()
