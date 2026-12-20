"""Additional hypotheses declared after seeing the first expanded-pool loss."""
from concurrent.futures import ProcessPoolExecutor
import pandas as pd
from scripts.research_cn_durable import ROOT,run
from quantit.data.cn_quality import atomic_json
CASES=[('strict','stable_floor',{'regime_guard':True},252,1),
    ('strict','deeper_entry',{'minimum_amplitude':.4,'minimum_drop':.25,'entry_position':.15},252,1),
    ('strict','robust_channel',{},252,1)]
CASES=[(m,l,{'aggregate_healthcare':False,**p},w,c) for m,l,p,w,c in CASES]
if __name__=='__main__':
    atomic_json(ROOT/'refinement-contract.json',{'cases':CASES,
        'observed_before_design':'Strict base return -7.44%, max drawdown 11.54%',
        'hypotheses':['Avoid persistently declining floors','Match requested 40%-50% swing amplitude with deeper entry','Avoid a one-off peak defining cheapness'],
        'status':'Post-baseline exploratory; same year reused, no OOS claim, no automatic winning-parameter promotion'})
    with ProcessPoolExecutor(3) as ex:rows=list(ex.map(run,CASES))
    pd.DataFrame(rows).to_csv(ROOT/'refinements.csv',index=False)
