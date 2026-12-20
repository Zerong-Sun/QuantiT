"""Install the user-requested broad-pool paper strategy without rewriting history."""
from pathlib import Path
from datetime import datetime,timezone
import fcntl,json,shutil,sqlite3,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from quantit.data.cn_quality import atomic_json
from quantit.data.cn_durable import load_snapshot,data_root,VERSION
from quantit.data.cn_durable_pool import DURABLE_CANDIDATES
from quantit.strategy.cn_durable import DEFAULTS
from quantit.research.params import active_params_path,load_active_params,write_active_params
from quantit.paper.history import history_contract


def backup_db(source,dest):
    if source.exists():
        with sqlite3.connect(source) as src,sqlite3.connect(dest) as target:src.backup(target)


def migrate():
    panels,manifest=load_snapshot()
    if set(panels)!=set(DURABLE_CANDIDATES):raise SystemExit('Complete 172-name snapshot required')
    report=Path('research/cn-durable-pool-2026-10-25/comparison.csv')
    if not report.exists():raise SystemExit('Backtest comparison required before installation')
    active=active_params_path();payload=dict(load_active_params(active))
    if payload.get('manual_replacements',{}).get('cn_quality_book',{}).get('version')==VERSION:
        print('Already installed');return
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup=data_root()/'activation-backups'/stamp;backup.mkdir(parents=True)
    shutil.copy2(active,backup/'active_params.yaml')
    backup_db(Path.home()/'.quantit/paper.db',backup/'paper.db')
    history=Path.home()/'.quantit/history/2026-07-01'
    transition={'book':'cn','version':VERSION,'effective_from':'2026-10-26','previous':'quality-value-v1',
        'reason':'Explicit user request: rebuild broad durable-business pool and replace strategy',
        'prior_ledger_replayed':False,'balances_reset':False,'backup':str(backup),
        'source_snapshot':manifest['snapshot'],'research_status':'retrospective_exploratory_not_unbiased_OOS'}
    if (history/'protocol.json').exists():
        with (history/'.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            old=json.loads((history/'protocol.json').read_text())
            history_backup=history/'version-backups'/stamp;history_backup.mkdir(parents=True)
            for name in ('protocol.json','parameters.yaml','report.json','cn.json','strategy-transitions.json'):
                if (history/name).exists():shutil.copy2(history/name,history_backup/name)
            backup_db(history/'books/cn.db',history_backup/'cn.db')
            frozen=history/'parameters.yaml';hp=dict(load_active_params(frozen))
            hp['strategies']={**hp.get('strategies',{}),'cn_quality_book':dict(DEFAULTS)}
            write_active_params(hp,frozen)
            transitions=[*old.get('strategy_transitions',[]),transition]
            atomic_json(history/'strategy-transitions.json',transitions)
            atomic_json(history/'protocol.json',history_contract(history,old['start'],old['signal_strategies'],frozen))
            for name in ('report.json','cn.json'):
                p=history/name
                if not p.exists():continue
                r=json.loads(p.read_text());r['strategy_transitions']=transitions
                for book in r.get('strategies',[r]):
                    if book.get('id')=='cn':
                        book['strategy_transitions']=transitions;book['name']='A股质量（含策略版本切换）'
                atomic_json(p,r)
    previous=payload.get('strategies',{}).get('cn_quality_book',{})
    payload['strategies']={**payload.get('strategies',{}),'cn_quality_book':dict(DEFAULTS)}
    payload['cn_primary']='cn_quality_book'
    payload['manual_replacements']={**payload.get('manual_replacements',{}),'cn_quality_book':{
        **transition,'installed_at':stamp,'previous_parameters':previous,'validation':'exploratory_replay_and_engine_tests'}}
    write_active_params(payload,active)
    atomic_json(data_root()/'activation.json',payload['manual_replacements']['cn_quality_book'])
    print(json.dumps(payload['manual_replacements']['cn_quality_book'],ensure_ascii=False,indent=2))

if __name__=='__main__':migrate()
