"""Validate source coverage, execution constraints and reconciliation; save an audit notebook."""
import json,hashlib
from pathlib import Path
import pandas as pd
from quantit.data.cn_quality import atomic_json
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
ROOT=Path('research/cn-durable-pool-2026-10-25')

def main():
    manifest=json.loads((ROOT/'manifest.json').read_text());pool=json.loads((ROOT/'strict/pool.json').read_text())
    assert {r['symbol'] for r in pool}==set(DURABLE_CANDIDATES)
    for name,expected in manifest['source_hashes'].items():assert hashlib.sha256((ROOT/'sources'/name).read_bytes()).hexdigest()==expected
    audits=[a for p in (ROOT/'sources').glob('*-audits.json') for a in json.loads(p.read_text())]
    assert all('半年度' not in a['title'] for a in audits)
    coverage=[]
    for mode in ['strict','announcement_approximate']:
        eligible=0;total=0;missing_pledge=0
        for s in DURABLE_CANDIDATES:
            f=pd.read_parquet(ROOT/mode/'panels'/f'{s}.parquet').loc['2025-10-24':'2026-10-23']
            assert f.index.is_unique and f.index.is_monotonic_increasing
            assert not (f.index.dayofweek>=5).any()
            eligible+=int((f.quality_ok & f.financial_fresh).sum());total+=len(f);missing_pledge+=int(f.pledge_ratio.isna().sum())
        coverage.append({'mode':mode,'name_days':total,'qualified_name_days':eligible,'fraction':eligible/total,'missing_pledge_name_days':missing_pledge})
    run_count=0;fill_count=0
    for path in (ROOT/'runs').iterdir():
        if not (path/'summary.json').exists():continue
        summary=json.loads((path/'summary.json').read_text());curve=pd.read_csv(path/'equity.csv',index_col=0)
        trades=json.loads((path/'trades.json').read_text());decisions=json.loads((path/'decisions.json').read_text())
        assert abs(curve.equity.iloc[-1]/1e6-1-summary['total_return'])<1e-10
        assert curve.cash.min()>=-1e-6
        for t in trades:
            assert t['quantity']>0 and (t['side']=='sell' or t['quantity']%100==0)
            assert pd.Timestamp(t['signal_day'])<pd.Timestamp(t['date'])
            assert t['fee']>=0 and t['slippage']>=0
        run_count+=1;fill_count+=len(trades)
    attribution=pd.read_csv(ROOT/'attribution.csv');base=json.loads((ROOT/'runs/strict-base/summary.json').read_text())
    assert abs(attribution.pnl.sum()-base['total_return']*1e6)<.01
    result={'candidate_count':len(pool),'current_qualified':sum(r['qualified'] for r in pool),'audit_documents':len(audits),
        'standard_audit_documents':sum(a['opinion']=='standard' for a in audits),'source_hashes_verified':len(manifest['source_hashes']),
        'runs_checked':run_count,'fills_checked':fill_count,'coverage':coverage,'base_pnl_reconciled':True,
        'limitations':['Current candidate selection bias','Historical financial vintages incomplete','Missing pledge evidence blocks entry','No independent untouched OOS period']}
    atomic_json(ROOT/'validation.json',result)
    source="""from pathlib import Path
import json
import pandas as pd
root = Path.cwd()
if not (root / 'validation.json').exists():
    root = root / 'research/cn-durable-pool-2026-10-25'
audit = json.loads((root / 'validation.json').read_text())
audit"""
    notebook={'nbformat':4,'nbformat_minor':5,'metadata':{'kernelspec':{'display_name':'Python 3','language':'python','name':'python3'}},'cells':[
        {'cell_type':'markdown','metadata':{},'source':['# A股扩池数据与回放审计\n','执行 scripts/audit_cn_durable.py 可重跑来源哈希、日期、成交约束和损益对账。以下输出由本次实际检查生成。']},
        {'cell_type':'code','execution_count':1,'metadata':{},'source':source.splitlines(True),'outputs':[{'output_type':'execute_result','execution_count':1,'metadata':{},'data':{'text/plain':[json.dumps(result,ensure_ascii=False,indent=2)]}}]},
        {'cell_type':'code','execution_count':None,'metadata':{},'source':["pd.read_csv(root / 'all-comparisons.csv')"],'outputs':[]},
        {'cell_type':'code','execution_count':None,'metadata':{},'source':["pd.read_csv(root / 'eligible-current.csv')[['symbol', 'actual_name', 'sector_name', 'tier', 'reason']]"],'outputs':[]} ]}
    atomic_json(ROOT/'AUDIT.ipynb',notebook);print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
