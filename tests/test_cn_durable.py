from datetime import datetime
from types import SimpleNamespace
import json
import pandas as pd
import pytest

from quantit.strategy.cn_durable import CNDurableSwingStrategy,live_execution_context,DEFAULTS
from quantit.data.cn_durable import audit_opinion,build_durable_panel
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
from tests.test_cn_quality_swing import frame,context,SYMBOL


def durable_frame(price=100.,tier='A'):
    return frame(price).assign(quality_tier=tier,risk_ok=True,risk_unknown_only=False,risk_reason='checked')


def test_pool_identity_and_size():
    assert 100<=len(DURABLE_CANDIDATES)<=200
    assert len({s[:6] for s in DURABLE_CANDIDATES})==len(DURABLE_CANDIDATES)
    assert {'000756.SZ','002241.SZ','603000.SS','603888.SS'}<=DURABLE_CANDIDATES.keys()
    assert all(m['rationale'] and m['disclosure_url'] for m in DURABLE_CANDIDATES.values())


@pytest.mark.parametrize('tier,weight',[('A',.048),('B',.032)])
def test_name_budget_applies_to_first_and_later_tranches(tier,weight):
    f=durable_frame(tier=tier);s=CNDurableSwingStrategy(universe=[SYMBOL])
    s.set_execution_context({'equity':1e6,'positions':{}})
    assert s.evaluate({SYMBOL:f},f.index[0],{})[0][SYMBOL]==pytest.approx(weight)
    f['close']=91.;f['signal_close']=91.
    s.set_execution_context(context(price=91.))
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:weight})[0][SYMBOL]==pytest.approx(weight+weight/.4*.35)


def test_missing_risk_evidence_freezes_but_confirmed_risk_exits():
    f=durable_frame().assign(quality_ok=False,risk_ok=False,risk_unknown_only=True)
    s=CNDurableSwingStrategy(universe=[SYMBOL]);s.set_execution_context(context())
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})[0][SYMBOL]==.06
    s.set_execution_context({'equity':1e6,'positions':{}})
    assert s.evaluate({SYMBOL:f},f.index[0],{})[0].get(SYMBOL,0)==0
    f['risk_unknown_only']=False;s.set_execution_context(context())
    assert s.evaluate({SYMBOL:f},f.index[0],{SYMBOL:.06})[0][SYMBOL]==0


def test_actual_cost_accounts_for_fees_and_partial_sales():
    trades=[SimpleNamespace(id=i,symbol=SYMBOL,side=side,quantity=q,price=p,commission=fee,timestamp=datetime(2025,1,i))
        for i,side,q,p,fee in [(1,'buy',100,100.,5.),(2,'buy',100,90.,5.),(3,'sell',100,110.,5.)]]
    position=SimpleNamespace(symbol=SYMBOL,quantity=100,avg_cost=95.,lots=[])
    result=live_execution_context([position],trades,{SYMBOL:91.},1e6)['positions'][SYMBOL]
    assert result['average_cost']==pytest.approx(95.05)
    assert result['buy_count']==2 and result['first_price']==100
    position.quantity=200
    assert live_execution_context([position],trades,{SYMBOL:91.},1e6)['positions'][SYMBOL]['buy_count']==3


@pytest.mark.parametrize('text,expected',[
    ('标准无保留意见','standard'),('出具无保留意见的审计报告','standard'),
    ('非标准审计意见提示 □适用 ☑不适用','standard'),
    ('非标准审计意见提示 □适用 ？不适用','standard'),
    ('非标准审计意见提示 ☑适用 □不适用','nonstandard'),
    ('出具了保留意见，去年是标准无保留意见','nonstandard'),('', 'unknown')])
def test_audit_parser(text,expected):
    assert audit_opinion(text)==expected


def test_risk_events_are_available_only_after_publication(monkeypatch):
    f=frame(n=300);f.index=pd.bdate_range('2025-01-01',periods=300)
    f=f.assign(quality_tier='A',quality_reason='pass',annual_last_year=2024)
    monkeypatch.setattr('quantit.data.cn_durable.durable_events',lambda *a:None)
    monkeypatch.setattr('quantit.data.cn_durable.build_panel',lambda *a:f)
    audits=[{'notice_date':'2025-04-25','opinion':'standard','title':'2024年报'}]
    notices=[{'notice_date':'2025-11-03','title':'关于收到行政处罚决定书的公告'}]
    pledges=[{'TRADE_DATE':'2025-10-24','PLEDGE_RATIO':0}]
    p=build_durable_panel(f,[],'industrial',notices,audits,pledges)
    assert p.loc['2025-10-24','risk_ok']==False
    assert p.loc['2025-10-27','risk_ok']==True
    assert p.loc['2025-11-03','risk_ok']==True
    assert p.loc['2025-11-04','risk_ok']==False
    assert p.loc['2025-11-04','risk_unknown_only']==False


def test_runner_new_mode_persists_and_cannot_repeat_first_tranche(monkeypatch):
    from tests.test_runner import _registry
    from quantit.paper.broker import PaperBroker
    from quantit.paper.db import create_session
    from quantit.paper.runner import PaperRunner
    from quantit.paper.models import StrategyState
    from quantit.data.cn_durable import VERSION
    f=durable_frame(60.);last=f.index[-1]
    monkeypatch.setattr('quantit.data.cn_durable.load_snapshot',lambda:({SYMBOL:f},{'fetched_at':str(last.date())}))
    monkeypatch.setattr('quantit.paper.runner.strategy_params',lambda sid:DEFAULTS)
    broker=PaperBroker(create_session('sqlite:///:memory:'),registry=_registry({SYMBOL:f}),now=lambda:last.to_pydatetime().replace(hour=9))
    broker.ensure_accounts();runner=PaperRunner(broker,us_watch=(),hk_warrants=())
    orders=runner.tick(markets=('cn',),force=True)
    assert len([o for o in orders if o['side']=='buy' and o['status']=='filled'])==1
    assert broker.session.get(StrategyState,('cn',VERSION)) is not None
    quantity=broker.get_position('cn',SYMBOL).quantity
    PaperRunner(broker,us_watch=(),hk_warrants=()).tick(markets=('cn',),force=True)
    assert broker.get_position('cn',SYMBOL).quantity==quantity


def test_healthcare_businesses_share_one_risk_budget():
    names=['600436.SS','000513.SZ','600763.SS']
    f=durable_frame();s=CNDurableSwingStrategy(universe=names)
    position=context(count=3)['positions'][SYMBOL]
    s.set_execution_context({'equity':1e6,'positions':{name:dict(position) for name in names}})
    targets,_,_=s.evaluate({name:f for name in names},f.index[0],{name:.12 for name in names})
    assert sum(targets.values())==pytest.approx(.25)


def test_old_known_annual_window_is_not_a_current_quality_certificate():
    from quantit.data.cn_durable import annual_window_freshness
    p=pd.DataFrame({'annual_last_year':[2023.,2023.,2024.],'quality_ok':True,
        'financial_quality_ok':True,'risk_unknown_only':False,'quality_reason':'pass'},
        index=pd.to_datetime(['2025-04-30','2025-05-01','2025-05-02']))
    q=annual_window_freshness(p)
    assert q.quality_ok.tolist()==[True,False,True]


def test_pool_preview_uses_exact_snapshot_row_without_loading_price_history(tmp_path,monkeypatch):
    from quantit.api.cn_quality import _durable_snapshot_uncached
    from quantit.data.cn_quality import atomic_json
    f=durable_frame().assign(report_date=pd.Timestamp('2026-06-30'),quality_reason='pass')
    f.index=pd.bdate_range(end=pd.Timestamp("2026-12-15"),periods=len(f))
    last=f.index[-1]
    atomic_json(tmp_path/'current.json',{'snapshot':'preview','symbols':[SYMBOL]})
    atomic_json(tmp_path/'snapshots/preview/pool.json',[{'symbol':SYMBOL,'price_date':str(last.date()),
        'actual_name':'美的集团','current_row':json.loads(f.tail(1).to_json(orient='records',date_format='iso'))[0]}])
    monkeypatch.setattr('quantit.data.cn_durable.data_root',lambda:tmp_path)
    monkeypatch.setattr('quantit.data.cn_durable.load_snapshot',lambda:pytest.fail('Preview must not reload long history'))
    before=_durable_snapshot_uncached(as_of=pd.Timestamp("2026-12-15 14:59",tz="Asia/Shanghai"))
    assert next(r for r in before["rows"] if r["symbol"]==SYMBOL)["quality_reason"]=="证据缺失"
    result=_durable_snapshot_uncached(as_of=pd.Timestamp("2026-12-15 15:00",tz="Asia/Shanghai"))
    row=next(r for r in result['rows'] if r['symbol']==SYMBOL)
    assert row['quality_ok'] and row['quality_tier']=='A'
    assert row['target']==pytest.approx(.048)
    assert 'current_row' not in row
