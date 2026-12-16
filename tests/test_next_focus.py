import json

import pandas as pd
import pytest

from quantit.research.focus_ledger import progress
from scripts.next_master import regime
from scripts.run_master_lab import market_inputs
from scripts.update_focus import enrich


def test_real_transitions_only():
    months = list(map(str,pd.period_range("2026-12", periods=13,freq="M")))
    history = [dict(month=m, dates=[m+"-17",n+"-17"]) for m,n in zip(months,months[1:])]
    assert progress(months,history)["ready"]
    assert not progress(months,history[:-1])["ready"]
    assert progress(months[:1],[])["completed"]==0
    with pytest.raises(ValueError):
        progress(months,history[1:])
    with pytest.raises(ValueError):
        progress(months[1:],history)
    history[1]["dates"][0]="2027-01-18"
    with pytest.raises(ValueError):
        progress(months,history)


def test_lagged_regime_and_missing_breadth():
    x=pd.DataFrame({"a":[.1,.1,.1,-.8],"b":[None]*4})
    assert regime(x).iloc[3]
    assert regime(x).iloc[:3].isna().all()
    assert market_inputs(x,1)[2].iloc[1]==1
    assert market_inputs(x,None)[2].iloc[1]==.5
    assert market_inputs(x,0)[0].eq(0).all()
    with pytest.raises(ValueError):
        market_inputs(x,-1)


def test_comparisons_are_reconciled_and_idempotent(tmp_path):
    item={"id":"master_hk","variants":[{"id":"original"}]}
    run=dict(id="trial",annual=0,base=0,stress=0,stressBase=0,
             series=[dict(date="2026-01",net=0,base=0,stress=0,stressBase=0)])
    path=tmp_path/"next_master.json"
    path.write_text(json.dumps(dict(variants=[run],notes=[])))
    enrich(item,tmp_path)
    enrich(item,tmp_path)
    assert len(item["variants"])==2
    run["annual"]=.1
    path.write_text(json.dumps(dict(variants=[run],notes=[])))
    with pytest.raises(ValueError):
        enrich(item,tmp_path)


def test_drop_ineligible_but_do_not_sell_missing_open():
    from scripts.build_focus import decisions
    month = pd.Period("2027-01",freq="M")
    scores = pd.DataFrame([[None]+list(range(20))],index=[month],dtype=float)
    tradable = pd.DataFrame(True,index=[month],columns=scores.columns)
    book = decisions(scores,tradable,month,{0:1.})
    assert 0 not in book["holdings"] and 0 not in book["baseline"]
    tradable.iloc[0,0]=False
    with pytest.raises(ValueError,match="unavailable"):
        decisions(scores,tradable,month,{0:1.})
