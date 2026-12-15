from concurrent.futures import ProcessPoolExecutor
import pandas as pd,json
from scripts.research_cn_durable import ROOT,run
from quantit.data.cn_quality import atomic_json
CASES=[('strict','healthcare_cap',{'aggregate_healthcare':True},252,1),
    ('strict','healthcare_double_cost',{'aggregate_healthcare':True},252,2),
    ('strict','healthcare_stop20',{'aggregate_healthcare':True,'stop_loss':.20},252,1),
    ('strict','baseline_replay_check',{'aggregate_healthcare':False},252,1)]
if __name__=='__main__':
    atomic_json(ROOT/'final-contract.json',{'cases':CASES,'reason':'Shared 25% healthcare exposure budget, since pharma and medical are correlated; policy correction, not highest-return selection',
        'production_case':'healthcare_cap','other_cases':'sensitivity only'})
    with ProcessPoolExecutor(3) as ex:rows=list(ex.map(run,CASES))
    original=json.loads((ROOT/'runs/strict-base/summary.json').read_text())
    assert abs(rows[-1]['total_return']-original['total_return'])<1e-10
    pd.DataFrame(rows[:-1]).to_csv(ROOT/'final-comparison.csv',index=False)
