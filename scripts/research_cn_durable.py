"""Prespecified expanded-universe comparisons; never select/promote the best return."""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import json
import pandas as pd
from quantit.data.cn_quality import atomic_json
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
from quantit.strategy.cn_durable import CNDurableSwingStrategy,DEFAULTS
from quantit.research.cn_quality import replay
from quantit.research.cn_quality_annual import save_result
from quantit.research.cn_quality_swing import range_features,RangeSwingStrategy

ROOT=Path('research/cn-durable-pool-2026-10-25')
START,END='2025-10-24','2026-10-23'
CASES=[('strict','base',{},252,1),('announcement_approximate','base',{},252,1),
    ('strict','stop10',{'stop_loss':.10},252,1),('strict','stop20',{'stop_loss':.20},252,1),
    ('strict','double_cost',{},252,2),('strict','short_channel',{},126,1),('strict','long_channel',{},504,1),
    ('strict','no_add',{'add_mode':'none'},252,1),('strict','valuation_check',{'hybrid':True},252,1),
    ('strict','price_only_control',{},252,1)]


# Preserve the original 15-sector experiment after the later shared-risk correction.
CASES=[(m,l,{'aggregate_healthcare':False,**p},w,c) for m,l,p,w,c in CASES]

def run(case):
    mode,label,params,window,cost=case
    frames={s:pd.read_parquet(ROOT/mode/'panels'/f'{s}.parquet') for s in DURABLE_CANDIDATES}
    if window!=252:frames={s:range_features(f,window) for s,f in frames.items()}
    if label=='robust_channel':
        for f in frames.values():
            history=f.signal_close.shift(1).rolling(window,min_periods=window)
            low,high=history.quantile(.1),history.quantile(.9)
            f['range_low'],f['range_high']=low,high
            f['range_position']=(f.signal_close-low)/(high-low)
            f['range_amplitude']=high/low-1
            f['range_drop']=1-f.signal_close/high
    # Features already use full past history; execution needs only the requested period.
    frames={s:f.loc[START:END] for s,f in frames.items()}
    cls=CNDurableSwingStrategy
    if label=='price_only_control':
        cls=RangeSwingStrategy
        params={**{k:v for k,v in DEFAULTS.items() if k!='strategy_mode'},**params,'require_quality':False,
            'universe':list(DURABLE_CANDIDATES),'metadata':DURABLE_CANDIDATES}
        params.pop('aggregate_healthcare',None)
    result=replay(frames,START,END,params=params,strategy_class=cls,record_details=True,cost_multiplier=cost)
    dest=ROOT/'runs'/f'{mode}-{label}';save_result(dest,result)
    positions=pd.DataFrame(result['daily_positions'])
    summary={**result['metrics'],'mode':mode,'case':label,'stop':params.get('stop_loss',.15),'window':window,'cost':cost,
        'traded_names':len({t['symbol'] for t in result['trades']}),
        'worst_position_float':float(positions.floating_return.min()) if not positions.empty else 0,
        'path':str(dest)}
    atomic_json(dest/'summary.json',summary);print(json.dumps(summary),flush=True)
    return summary


if __name__=='__main__':
    atomic_json(ROOT/'experiment-contract.json',{'start':START,'end':END,'cases':CASES,'default_parameters':DEFAULTS,
        'candidate_count':len(DURABLE_CANDIDATES),'selected_before_performance':True,
        'status':'Retrospective exploratory, current selection and financial vintage bias; no untouched OOS test',
        'execution':'next-session open, 100-share lots, T+1, directional price-limit proxy, 1% previous volume, fees/slippage, dividends',
        'risk':'15% actual weighted-cost loss trigger per name, not guaranteed maximum loss or portfolio drawdown'})
    with ProcessPoolExecutor(max_workers=3) as ex:rows=list(ex.map(run,CASES))
    pd.DataFrame(rows).to_csv(ROOT/'comparison.csv',index=False)
