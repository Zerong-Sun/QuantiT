import json,pathlib
p=pathlib.Path('reports/2026-10-24');d=json.loads((p/'reviewed-data.json').read_text());live=json.loads((p/'evidence/live-portfolio.json').read_text())
for x in d['live']:
 b=next(z for z in live['books'] if z['market_id']==x['id']);x['valuation_complete']=b['valuation_complete'];x['unpriced_symbols']=b['unpriced_symbols'];x['invested_pct']=b['invested']/b['equity']*100 if b['valuation_complete'] else None
(p/'reviewed-data.json').write_text(json.dumps(d,ensure_ascii=False,indent=2))
qs={}
for key in ['markets','strategies','themes','ic','ff','macro','live','daily']:
 rows=d[key]
 if key=='ic':rows=[{**{k:v for k,v in r.items() if not isinstance(v,dict)},**{f'{period}_{k}':v for period in ['week','month','previous_week','previous_month'] for k,v in r[period].items()}} for r in rows]
 if key=='strategies':rows=[{**r,'error':json.dumps(r['error'],ensure_ascii=False) if r['error'] else None} for r in rows]
 if key=='live':rows=[{**r,'recovery':json.dumps(r['recovery'],ensure_ascii=False),'unpriced_symbols':', '.join(r['unpriced_symbols'])} for r in rows]
 paths={'markets':['evidence/prices.json'],'strategies':['evidence/history-report.json','evidence/ledger-details.json'],'daily':['evidence/history-report.json'],'themes':['quantit/features/regime.py','quantit/features/cn_regime.py','quantit/policy/data/hstech_regimes.yaml','quantit/policy/data/cn_etf_regimes.yaml'],'ic':['evidence/observatory-series.json'],'ff':['evidence/observatory-series.json'],'macro':['evidence/observatory-series.json'],'live':['evidence/live-portfolio.json','evidence/runner-summary.json']}
 definition={'markets':'近周为10月16日收盘至10月23日收盘，近月为9月23日至10月23日；价格收益=期末/期初-1。10年美债变化=(收益率百分点之差)×100，单位bp。指数ETF不含现金分红。','strategies':'同一独立模拟账户净值期末/期初-1；仓位=(净值-现金-应收分红)/净值。仓位变化为百分点。区间最大回撤从9月23日收盘净值起算。','daily':'各策略9月23日净值设为100，按本币净值归一化，不合并币种。','themes':'按项目当前公式复算10月22/15和9月22日信号：0.35×需求+0.35×政策+0.30×国际，范围[-2,2]。宏观输入滞后一个日历日。使用已执行行情快照；不是独立存档的原始信号。','ic':'IC为日横截面Spearman相关，按已成熟标签日等权平均。只统计窗口内有效点；近月样本不完整，不同horizon不可直接比较；不是收益率。前月窗口8月23日至9月23日。','ff':'官方月度因子收益；最新2026年8月，与7月比较，不能代表滚动近月/近周。','macro':'最新统计期与上个统计期比较；不是近周/近月市场变化，不代表公布时点或超预期。','live':'10月24日运行账户快照；valuation_complete=false时不展示仓位比率；API的自然周/月盈亏未用于本报告滚动收益。'}[key]
 qs[key]={'rows':rows,'source':{'label':{'markets':'冻结行情快照','strategies':'11个隔离逐日模拟账本','daily':'逐日净值','themes':'主题策略公式复算','ic':'冻结实验 Rank IC','ff':'French 官方五因子','macro':'本地宏观观察缓存','live':'当前运行账户只读 API'}[key], 'files':paths[key],'executedAt':d['created_at'],'filters':['截止2026-10-23；运行状态截至2026-10-24'],'metricDefinitions':[{'label':'统计口径','definition':definition,'componentIds':['summary',key,key+'-analysis','returns-chart','strategy-detail','methods']}], 'caveats':[definition], 'evidenceFlow':[{'title':'读取与复算','detail':'运行 scripts/prepare_market_report.py --as-of 2026-10-24 --output reports/2026-10-24；原始快照及校验和见 evidence/。仅只读访问源账本。'}]},'methods':[{'language':'text','code':definition}]}
snapshot={'surface':'report','title':'市场普遍回落，策略仍以持仓应对','generatedAt':d['created_at'],'status':'reviewed','buildStatus':'creating','filters':[],'report':{'asOf':'2026-10-23'},'queries':qs}
(p/'snapshot.json').write_text(json.dumps(snapshot,ensure_ascii=False,indent=2))
