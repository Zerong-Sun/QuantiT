"""Read-only evidence snapshot for rolling QuantiT reports; no trading writes."""
from __future__ import annotations
import argparse, hashlib, json, sqlite3, sys
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import requests
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from quantit.paper.history_data import load_bundle, adjusted
from quantit.features.regime import compute_theme_scores, demand_score, international_score
from quantit.features.cn_regime import compute_cn_etf_scores, cn_demand_score
from quantit.data.macro import DEFAULT_MACRO_SYMBOLS
from quantit.markets.hk import all_hstech_symbols, HSTECH_THEMES
from quantit.markets.cn import CN_ETF_THEMES
from quantit.paper.recovery import BOOK_SYMBOLS
from quantit.policy.calendar import PolicyCalendar
from quantit.observatory.catalog import SERIES

ap=argparse.ArgumentParser(); ap.add_argument('--as-of',required=True); ap.add_argument('--output',type=Path,required=True);a=ap.parse_args()
out=a.output
if (out/'reviewed-data.json').exists():
    raise FileExistsError('Preserve existing reports; use a new dated/revision directory.')
out.mkdir(parents=True,exist_ok=True);ev=out/'evidence';ev.mkdir(exist_ok=True)
root=Path.home()/'.quantit/history/2026-07-01'; obs=Path.home()/'.quantit/observatory/series'
history=json.loads((root/'report.json').read_text())
end=min(pd.Timestamp(a.as_of)-pd.Timedelta(days=1),min(pd.Timestamp(s['last_day']) for s in history['strategies']))
week=end-pd.Timedelta(days=7);month=end-pd.DateOffset(months=1);prior=month-pd.DateOffset(months=1)
fmt=lambda t:pd.Timestamp(t).strftime('%Y-%m-%d')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
write(ev/'history-report.json',history)
strategies=[];daily=[];details={}
for s in history['strategies']:
 ds=[x for x in s['days'] if x['day']<=fmt(end)];last=ds[-1]
 def at(t):return max((x for x in ds if x['day']<=fmt(t)),key=lambda x:x['day'])
 w,m=at(week),at(month)
 inv=lambda x:(x['equity']-x['cash']-x['receivable'])/x['equity']*100
 c=sqlite3.connect(f'file:{root}/books/{s["id"]}.db?mode=ro',uri=True)
 d=json.loads(c.execute('select detail from recovery_days where day=?',(last['day'],)).fetchone()[0]);c.close();details[s['id']]=d
 positions=d['positions'];assert abs(sum(p['value'] for p in positions)+last['cash']+last['receivable']-last['equity'])<.02
 selected=[x for x in ds if m['day']<=x['day']<=last['day']]; nav=pd.Series([x['equity'] for x in selected]);dd=float((nav/nav.cummax()-1).min()*100)
 row=dict(id=s['id'],name=s['name'],currency=s['currency'],date=last['day'],week_base=w['day'],month_base=m['day'],week_return=(last['equity']/w['equity']-1)*100,month_return=(last['equity']/m['equity']-1)*100,invested=inv(last),week_invested_change=inv(last)-inv(w),month_invested_change=inv(last)-inv(m),month_drawdown=dd,status=s['status'],estimated_days=sum(x['status']=='estimated' for x in selected if x['day']>m['day']),last_estimated=last['status']=='estimated',signal_through=last['signal_through'],top_positions='、'.join(f'{p["symbol"]} {p["value"]/last["equity"]:.1%}' for p in sorted(positions,key=lambda p:p['value'],reverse=True)[:3]),holdings=len(positions),error=s.get('error'))
 strategies.append(row)
 for x in selected:daily.append(dict(strategy=s['id'],name=s['name'],date=x['day'],nav=x['equity']/m['equity']*100,invested=inv(x),estimated=x['status']=='estimated'))
write(ev/'ledger-details.json',details)
# Use each venue's last successfully executed feed, not a later failed feed.
feed_us=Path(details['us']['feed']);feed_asia=Path(details['cn']['feed'])
manifest,frames=load_bundle(feed_asia);mu,fu=load_bundle(feed_us)
markets=[];price_rows=[]
for symbol,name,venue in [('SPY','标普500 ETF','US'),('^IXIC','纳斯达克综合','US'),('2800.HK','恒生指数 ETF','HK'),('3033.HK','恒生科技 ETF','HK'),('510300.SS','沪深300 ETF','CN'),('DX-Y.NYB','美元指数','US'),('^TNX','美国10年国债收益率','US'),('CNY=X','美元兑人民币','US')]:
 f=(fu if venue=='US' else frames).get(symbol)
 if f is None:continue
 sr=f['close'].dropna();sr=sr[(sr.index<=end)&(sr>0)];latest=sr.iloc[-1]
 bases=[sr.loc[:t].iloc[-1] for t in [week,month]]
 special=symbol=='^TNX';unit='bp' if special else '%'
 changes=[float((latest-b)*100 if special else (latest/b-1)*100) for b in bases]
 markets.append(dict(symbol=symbol,name=name,date=fmt(sr.index[-1]),close=float(latest),week=changes[0],month=changes[1],unit=unit,week_base=fmt(sr.loc[:week].index[-1]),month_base=fmt(sr.loc[:month].index[-1]),source='Yahoo / verified local feed',warning='ETF 为指数代理，价格收益不含现金分红' if 'ETF' in name else ''))
 for dt,val in sr.loc[month:end].items():price_rows.append(dict(symbol=symbol,date=fmt(dt),close=float(val)))
write(ev/'prices.json',price_rows)
# Recompute rule factors using the frozen formula, adjusted signal frames, and one-calendar-day macro lag.
sf={s:adjusted(f) for s,f in frames.items()}
macros=pd.concat([sf[s]['close'].rename(n) for n,s in DEFAULT_MACRO_SYMBOLS.items() if s in sf],axis=1).sort_index();macros.index+=pd.Timedelta(days=1);macros=macros.ffill()
hkf={s:sf[s] for s in all_hstech_symbols() if s in sf};cnf={s:sf[s] for s in BOOK_SYMBOLS['cn_etf'] if s in sf}
intl=international_score(macros)
themes=[];names={'platforms':'平台互联网','hardware':'硬件','semis':'半导体','ev':'新能源车','healthcare':'医药','defense':'军工'}
for venue,fs,ts,cal,sc,dem in [('HK',hkf,HSTECH_THEMES,PolicyCalendar.load_default(),compute_theme_scores,demand_score),('CN',cnf,CN_ETF_THEMES,PolicyCalendar.load_cn(),compute_cn_etf_scores,cn_demand_score)]:
 score=sc(fs,macros); demand=dem(fs,ts,macros);policy=cal.series(score.index)
 dates=[end-pd.Timedelta(days=1),week-pd.Timedelta(days=1),month-pd.Timedelta(days=1)]
 for t in ts:
  vals=[float(score[t].loc[:dt].dropna().iloc[-1]) for dt in dates]
  pvals=[float(policy[t].loc[:dt].iloc[-1]) for dt in dates]
  themes.append(dict(market=venue,theme=names[t],id=t,signal_date=fmt(dates[0]),score=vals[0],week_change=vals[0]-vals[1],month_change=vals[0]-vals[2],demand=float(demand[t].loc[:dates[0]].dropna().iloc[-1]),policy=pvals[0],policy_week_change=pvals[0]-pvals[1],policy_month_change=pvals[0]-pvals[2],international=float(intl.loc[:dates[0]].dropna().iloc[-1])))
series={p.stem:json.loads(p.read_text()) for p in obs.glob('*.json')};write(ev/'observatory-series.json',series)
ics=[];ff=[];macro=[]
for k,d in series.items():
 observations=[x for x in d['observations'] if x['value'] is not None and x['date']<=fmt(end)]
 if not observations:continue
 sr=pd.Series({pd.Timestamp(x['date']):x['value'] for x in observations}).sort_index();last=sr.iloc[-1];prev=sr.iloc[-2]
 if k.startswith('local_'):
  ranges=[sr[(sr.index>lo)&(sr.index<=hi)] for lo,hi in [(week,end),(month,end),(prior,month),(week-pd.Timedelta(days=7),week)]]
  stats=lambda x:dict(mean=float(x.mean()) if len(x) else None,n=len(x),first=fmt(x.index[0]) if len(x) else None,last=fmt(x.index[-1]) if len(x) else None)
  ics.append(dict(id=k,name=SERIES[k]['name'],latest_date=fmt(sr.index[-1]),latest=float(last),week=stats(ranges[0]),month=stats(ranges[1]),previous_month=stats(ranges[2]),previous_week=stats(ranges[3]),horizon=d['evidence']['horizon_sessions']))
 elif k.startswith('ff_'):
  ff.append(dict(id=k,name=SERIES[k]['name'],date=fmt(sr.index[-1]),previous_date=fmt(sr.index[-2]),value=float(last),previous=float(prev),change=float(last-prev),source=SERIES[k]['source_url']))
 else:macro.append(dict(id=k,name=SERIES[k]['name'],date=fmt(sr.index[-1]),previous_date=fmt(sr.index[-2]),value=float(last),previous=float(prev),change=float(last-prev),unit=SERIES[k]['unit'],source=SERIES[k]['source_url'],note=SERIES[k]['note']))
runner=requests.get('http://127.0.0.1:8000/api/v1/runner',timeout=15).json()
live=[]
for k in ['us','us_book','hk','hk_theme','cn','cn_etf','cl']:
 acts=[x for x in runner['actions'] if x['market_id']==k]
 live.append(dict(id=k,state=runner['books'].get(k,{}).get('state','未自动运行'),auto=k in runner['auto_books'],cash=runner['cash'].get(k),last_action=acts[0]['time'] if acts else None,rationale=acts[0]['rationale'] if acts else None,recovery=runner['recovery'].get(k,{}),recent_rejected=sum(x['status']=='rejected' for x in acts)))
write(ev/'runner-summary.json',live)
portfolio=requests.get('http://127.0.0.1:8000/api/v1/portfolio',timeout=35).json()
write(ev/'live-portfolio.json',portfolio)
for row in live:
    book=next((b for b in portfolio['books'] if b['market_id']==row['id']),None)
    row['valuation_complete']=bool(book and book['valuation_complete'])
    row['unpriced_symbols']=book['unpriced_symbols'] if book else []
    row['invested_pct']=book['invested']/book['equity']*100 if row['valuation_complete'] and book['equity'] else None
review=dict(as_of=a.as_of,cutoff=fmt(end),week_base=fmt(week),month_base=fmt(month),created_at=datetime.now(timezone.utc).isoformat(),strategies=strategies,daily=daily,markets=markets,themes=themes,ic=ics,ff=ff,macro=macro,live=live,feeds=[str(feed_us),str(feed_asia)],history_updated_at=history['updated_at'])
write(out/'reviewed-data.json',review)
write(ev/'manifest.json',dict(files=[dict(file=str(p.relative_to(out)),sha256=sha(p)) for p in sorted(ev.glob('*.json')) if p.name!='manifest.json'],feed_manifests=[dict(path=str(p/'manifest.json'),sha256=sha(p/'manifest.json')) for p in [feed_us,feed_asia]],script_sha256=sha(Path(__file__))))
for key in ['markets','themes','ic','live']:
 print(key,json.dumps(review[key],ensure_ascii=False))
