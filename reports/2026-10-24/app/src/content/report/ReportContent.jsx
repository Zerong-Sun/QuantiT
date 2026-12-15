import React from 'react';
import { DataComponent, EvidenceChart, ReportSection, RichNarrative, useDataApp } from '../../data-app-public.jsx';
import './report.css';
const n=(v,p=2)=>v==null?'—':Number(v).toFixed(p);
const signed=(v,p=2)=>v==null?'—':`${v>0?'+':''}${n(v,p)}`;
const pct=v=>`${signed(v)}%`;
const attitudes={us:'偏多，近周降低风险敞口',us_book:'模拟规则积极持仓',hk:'偏多但明显减仓',hk_theme:'继续做多科技，未切防守',cn:'偏多，近月显著加仓',cn_etf:'几乎满仓，继续行业轮动',alpha158_lgbm_h1:'高仓位选股，不提供择时判断',alpha158_lgbm_h5:'高仓位选股，不提供择时判断',alpha158_lgbm_h10:'选股为主，近周仓位下降',momentum_20:'高仓位追随相对强势股',momentum_60:'高仓位追随中期强势股'};
function Table({rows,columns,label}){return <div className="review-table-scroll" tabIndex="0" aria-label={label}><table className="review-table" data-reviewed-rows><thead><tr>{columns.map(c=><th key={c[0]} className={c[3]?'num':''}>{c[1]}</th>)}</tr></thead><tbody>{rows.map((r,i)=><tr key={r.id||r.symbol||i}>{columns.map(c=><td key={c[0]} className={c[3]?'num':''}>{c[2]?c[2](r):r[c[0]]}</td>)}</tr>)}</tbody></table></div>}
export function ReportContent(){
 const {snapshot,appTitle,visible,canEdit,mode,setAppTitle}=useDataApp();
 const q=id=>snapshot.queries[id].rows;
 const previews={
 'https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3.html':{title:'Fama/French 五因子定义',summary:'官方页面的月收益覆盖截至2026年8月；说明规模、价值、盈利和投资多空组合的定义。',source:'Kenneth R. French Data Library',approvedForReport:true},
 'https://fred.stlouisfed.org/series/GS10':{title:'美国10年期国债收益率（月均）',summary:'FRED 将GS10定义为营业日收益率的月均值；2026年9月4.99%，8月4.68%。',source:'FRED',approvedForReport:true}
 };
 const text=(id,value)=> <RichNarrative id={id} value={value} sourcePreviews={previews} label="编辑分析文字" />;
 const section=(id,title,body,children)=>visible(id)&&<ReportSection id={id} title={title} queryId={id} showHeading={false}>{text(`${id}:body`,`## ${title}\n\n${body}`)}{children}</ReportSection>;
 const strategies=q('strategies');
 const shortNames={us:'美股质量',us_book:'美股 MA/RSI',hk:'港股质量',hk_theme:'港股科技',cn:'A股质量',cn_etf:'行业 ETF'};
 const chartRows=strategies.slice(0,6).flatMap(r=>[{策略:shortNames[r.id],区间:'最近一周','收益(%)':r.week_return},{策略:shortNames[r.id],区间:'最近一个月','收益(%)':r.month_return}]);
 return <article className="report-content market-review" aria-label="QuantiT 市场与策略分析报告">
 <header className="report-hero">
 {text('report:issue','QUANTIT · 市场与策略观察 / 2026.10.24')}
 <h1 data-data-app-title contentEditable={canEdit&&mode==='edit'} suppressContentEditableWarning onBlur={e=>canEdit&&mode==='edit'&&setAppTitle(e.currentTarget.textContent.trim()||appTitle)}>{appTitle}</h1>
 {text('report:period','最近一周：10 月 16 日收盘 → 10 月 23 日收盘；最近一个月：9 月 23 日收盘 → 10 月 23 日收盘。以下收益及仓位来自独立历史模拟账户；当前运行账户状态另列。')}
 </header>
 {visible('summary')&&<ReportSection id="summary" title="核心结论" queryId="strategies" queryIds={['strategies','markets','themes','ic']} sourceRowsByQuery={{strategies:q('strategies'),markets:q('markets'),themes:q('themes'),ic:q('ic')}} showHeading={false}>
 {text('summary:body','## 先看结论\n\n- **市场整体偏弱，港股科技承压最重。** 标普 500 ETF 近月跌 1.02%，恒生科技 ETF 跌 11.26%，沪深 300 ETF 跌 8.98%。美股质量、MA/RSI 和 A 股质量模拟策略仍分别取得 +1.55%、+2.95%、+1.19%。\n- **仓位没有一致转向防守。** 港股质量近周仓位下降 7.5 个百分点至 78.9%；A 股质量近月从 49.2% 升至 89.4%；行业 ETF 近月跌 9.54%，仍持仓 99.9%。收益受损与主动避险是两件事。\n- **因子信号有分化，最新有效性证据不足。** A 股军工主题分数最高，半导体近月改善最多；本地 1 日标签因子在最近一周只有 10 月 19 日一个有效 IC 点，不能据此确认整周反转。')}
 </ReportSection>}
 {section('markets','1. 最近一周与一个月：美股相对抗跌，港股与 A 股承压','港股科技跌幅大于恒生宽基；美股科技也弱于标普宽基。美元指数近月小幅走强，但人民币对美元升值、美国长债收益率下降，宏观市场变量并非同向收紧。下表是价格变化，不含 ETF 现金分红；港股采用最后成功执行的行情快照，后续下载存在 OHLC 异常，读数暂供参考。',
 <Table label="市场区间变化" rows={q('markets')} columns={[
 ['name','市场 / 指标'],['symbol','代码'],['close','10/23 收盘',r=>n(r.close,r.symbol==='CNY=X'||r.symbol==='^TNX'?4:r.symbol.endsWith('.HK')||r.symbol.endsWith('.SS')?3:2)+(r.symbol==='^TNX'?'%':''),true],['week','近一周',r=>`${signed(r.week)}${r.unit}`,true],['month','近一个月',r=>`${signed(r.month)}${r.unit}`,true]
 ]}/>)}
 {visible('returns-chart')&&<EvidenceChart id="returns-chart" title="六个规则策略的模拟收益（%）" queryId="strategies" rows={chartRows} sourceRows={strategies.slice(0,6)} spec={{type:'horizontalBar',x:'策略',y:'收益(%)',series:'区间',stackable:false,valueDecimals:2}} height={390}/>}
 {section('strategies','2. 每个策略如何表达市场态度','“态度”是对规则、持仓和仓位变化的解读，不是预测涨跌概率。仓位按股票／ETF 市值占净值计算，排除现金和应收分红；变化单位为百分点。11 个账户分别计价，不把不同币种的资金相加。带 * 的策略保留已有账本，但最新续算受数据质量检查阻断。',
 <>
 <Table label="11个策略收益和仓位" rows={strategies} columns={[
 ['name','策略',r=><span>{r.name}{r.status==='blocked'?' *':''}</span>],['week_return','周收益',r=>pct(r.week_return),true],['month_return','月收益',r=>pct(r.month_return),true],['invested','仓位',r=>n(r.invested,1)+'%',true],['week_invested_change','周变动',r=>signed(r.week_invested_change,1),true],['month_invested_change','月变动',r=>signed(r.month_invested_change,1),true],['attitude','态度解读',r=>attitudes[r.id]]
 ]}/>
 {text('strategies:interpretation','**质量策略与行业轮动明显分化。** A 股质量当前只持有长江电力、美的集团、招商银行，分别约占净值 34.4%、32.8%、22.2%，主要是在少数质量股中承担风险，不能解读成全面看多 A 股。港股质量仍有 78.9% 仓位，属于减仓而非退出市场。\n\n**高仓位不等于高置信度看涨。** 五个研究策略按排名选股，约每五个 A 股交易日调仓，代码目标配置为每个入选标的分配约 98% 账户权益 / top-K，并没有市场转弱即空仓的总开关。实际仓位还受价格变化、旧持仓、应收分红和执行约束影响。它们近月均亏损，其中 5 日模型为 −14.78%；不能把这种高仓位称作“模型一致看多”。')}
 <details className="review-details"><summary>查看集中度、区间回撤与估值完整性</summary>
 <Table label="策略持仓和回撤" rows={strategies} columns={[
 ['name','策略'],['month_drawdown','月内最大回撤',r=>pct(r.month_drawdown),true],['holdings','持仓数',null,true],['estimated_days','月内估值日',null,true],['top_positions','前三持仓 / 净值占比']
 ]}/>
 {text('strategy-detail:note','港股科技月内 1 天存在缺价估值；1 日模型月内 16 天存在缺价估值，10 月 23 日仍包含 601059.SS 的旧价估值。其余列为账本记录，不能消除固定股票池、历史修订数据和模拟成交的偏差。')}
 </details>
 </>)}
 {section('themes','3. 交易因子：军工居前，半导体改善；国际分数仍为负','按交易规则复算 10 月 22 日信号，与 10 月 15 日、9 月 22 日比较，匹配下一交易日开盘执行的时序。分数范围为 −2 至 +2，变化是分数差，不是收益率。综合分数 = 35% 量价需求 + 35% 政策日历 + 30% 国际市场。',
 <>
 <Table label="主题因子变化" rows={q('themes')} columns={[
 ['market','市场',r=>r.market==='HK'?'港股':'A股'],['theme','主题'],['score','综合分数',r=>signed(r.score,3),true],['week_change','周变化',r=>signed(r.week_change,3),true],['month_change','月变化',r=>signed(r.month_change,3),true],['demand','需求',r=>signed(r.demand,3),true],['policy','政策',r=>signed(r.policy,0),true]
 ]}/>
 {text('themes:interpretation','**A 股：继续选行业，没有触发降仓。** 军工综合分数 +0.690 最高，半导体近月上升 +0.292，医药当前 +0.292，新能源车仍为 −0.114。轮动规则只有在“最强主题”也低于 −0.5 时才降低总仓位，因此局部转弱仍可能保持几乎满仓。\n\n**港股：平台与硬件相对靠前，半导体与新能源车仍受压。** 硬件 +0.075、平台 +0.071；半导体虽改善至 −0.799，仍是最低分。国际共同分数为 −0.395，对每个主题约拖累 0.118 分；它基于 60 日变化的标准化值，不等同于表中一周或一个月的涨跌。\n\n政策分数在三个比较时点完全相同，来自项目预设日历，不是最近新闻情绪评分；主题分数改善不能表述为“本周政策转暖”。')}
 </>)}
 {section('ic','4. 研究因子：近月有效样本改善，近周数据不足','Rank IC 衡量预测排序与随后实际收益排序的相关性，正值表示排序方向较一致，既不是策略收益率，也不是胜率。以下仅使用已经成熟的标签。不同预测周期的有效日期不同，近月栏是窗口内可用样本均值，不能当作完整月度结论。',
 <>
 <Table label="本地因子有效性" rows={q('ic')} columns={[
 ['name','因子',r=>r.name.replace(' · 样本外 Rank IC','')],['latest_date','最新有效日'],['week_mean','近周 IC / 点数',r=>`${signed(r.week_mean,3)} / ${r.week_n}`,true],['month_mean','近月 IC / 点数',r=>`${signed(r.month_mean,3)} / ${r.month_n}`,true],['previous_month_mean','前月 IC / 点数',r=>`${signed(r.previous_month_mean,3)} / ${r.previous_month_n}`,true]
 ]}/>
 {text('ic:interpretation','1 日模型近月可用样本均值为 +0.132，前月为 +0.053；20 日和 60 日动量分别由 −0.056、+0.001 升至 +0.095、+0.185。这些描述受样本覆盖不同影响，不代表统计显著改善。10 日模型近月只有 3 个有效点，不足以稳定判断变化。\n\n最近一周，1 日模型、20 日动量、60 日动量唯一有效日（10 月 19 日）的 IC 分别为 −0.016、−0.113、−0.288；5 日和 10 日模型没有可用点。不能据此宣布因子已经失效。这里的 IC 来自冻结研究实验，逐日模拟组合使用七月前冻结模型与独立执行流程，两者不构成可直接对账的收益归因。')}
 </>)}
 {section('ff','5. 美国风格因子：只能看到 8 月，不能代替近期变化','官方五因子截至 2026 年 8 月，缺少本报告滚动窗口的收益。8 月价值、盈利、保守投资因子均为负，表示其多空组合当月落后于相应另一侧；这只描述 8 月的风格表现。',
 <details className="review-details"><summary>查看最新已公布的五因子月收益</summary>
 <Table label="Fama French月度因子" rows={q('ff')} columns={[
 ['name','因子'],['previous','7 月收益',r=>pct(r.previous),true],['value','8 月收益',r=>pct(r.value),true],['change','变化（百分点）',r=>signed(r.change),true]
 ]}/>
 {text('ff:source','来源：[Kenneth R. French 官方定义与覆盖期](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3.html)。2026 年 10 月 24 日核对官方页面，覆盖期与本地缓存一致。')}
 </details>)}
 {section('macro','6. 宏观背景：美国通胀抬升、就业放缓，中国景气回到临界值附近','这是最新已公布统计期与上期的比较，并非滚动近周／近月变动。美国 9 月 CPI 同比约 3.74%，高于 8 月的 3.40%；新增非农由 13.3 万降至 2.9 万。中国制造业 PMI 由 49.8 升至 50.1，M2 同比由 7.5% 降至 7.2%。这些数据提供背景，本报告没有建立它们导致市场下跌的因果证据。',
 <details className="review-details"><summary>查看宏观数据与统计口径</summary>
 <Table label="宏观数据" rows={q('macro').filter(r=>['us_payroll','us_unemployment','us_cpi','us_core_cpi','us_treasury10','cn_pmi','cn_m2','cn_ppi'].includes(r.id))} columns={[
 ['name','指标'],['date','最新统计期'],['previous','上期',r=>n(r.previous),true],['value','本期',r=>n(r.value),true],['unit','单位']
 ]}/>
 {text('macro:source','美国长债 9 月月均收益率从 4.68% 升至 4.99%，而本报告 9/23–10/23 的日收盘收益率下降 12.6bp，二者区间和采样不同，并不矛盾。[FRED GS10](https://fred.stlouisfed.org/series/GS10) 为月均数据；其余来源可在数据来源面板查看。宏观历史为当前修订值，未接入一致预期或发布时点版本。')}
 </details>)}
 {section('live','7. 当前账户：策略观点与执行状态要一起看','历史模拟表有完整的滚动比较，但当前运行账户还有恢复阻塞和报价缺口，不能把上面的收益当作正在运行账户的实际盈亏。以下为 10 月 24 日只读快照；“已评估”只表示运行器状态，不保证每笔委托成交。',
 <>
 <Table label="当前运行状态" rows={q('live')} columns={[
 ['id','账户',r=>shortNames[r.id]||'CL 研究账户'],['state','运行状态',r=>r.state==='evaluated'?'已评估':r.state==='blocked'?'阻塞':r.state],['invested_pct','可确认仓位',r=>r.invested_pct==null?'报价不全':n(r.invested_pct,1)+'%',true],['note','需关注',r=>({us:'部分股票缺价；最新订单动量 +19.76%，目标90%',us_book:'默认不自动运行；历史期权缺价，恢复阻塞',hk:'14567.HK 历史报价缺失，恢复阻塞',hk_theme:'保持高仓位；最新可见调仓按10/22信号',cn:'最新订单动量 +0.75%，目标90%',cn_etf:'两只ETF缺价；近期动作中4笔拒单',cl:'持仓为零、现金100万元；未纳入11策略历史'})[r.id]]
 ]}/>
 {text('live:next','**下一次判断前最值得跟踪的三件事：** 港股质量的减仓是否持续；行业 ETF 在下跌中仍接近满仓，是否符合原本的风险承受要求；本地 IC 补齐成熟标签后，10 月 19 日的负值是否延续。若要依据模型比较来调整资金，应先排查续算缺价和运行账户拒单，使信号、执行与估值能够相互核对。')}
 </>)}
 {visible('methods')&&<ReportSection id="methods" title="数据与方法" queryId="strategies" showHeading={false}>
 {text('methods:body','## 数据与方法\n\n报告截止 2026 年 10 月 23 日，按最新完整交易日向前一周／一个日历月，不是上个自然周或上个自然月。期间收益以 10/16、9/23 收盘净值为基准；模拟已计入执行规则中的费用、滑点和应收分红，不含期权与认股证。仓位变化既包含交易也包含价格漂移，不能全部等同于主动买卖。\n\n历史账本截至 10/23，但最新导出将港股科技和五个研究策略标为 blocked：前者遇到港股 ETF OHLC 异常，后者缺少 000063.SZ、002920.SZ 行情；本报告保留已有成功记录并明确标记，不将其视为已通过最新续算检查。规则因子使用最后成功执行快照重新计算，政策日历与当前规则相同，不是逐日存档信号；也不是实盘券商成交证明。\n\n每张表和图都附带来源入口。完整数值、原始账本摘要、行情区间、因子快照与复算脚本一并保存在本期报告目录。后续报告以新的日期目录归档，保留本期快照。')}
 </ReportSection>}
 </article>
}
