"""Offline T+1 ETF flow rules, archive, CLI and API. No exchange calls."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantit.cn_etf_flow.catalog import CORE_ETFS, ETF_MAP, INDEX_GROUPS, MANAGERS, THRESHOLDS
from quantit.cn_etf_flow.classify import (
    annotate_cooldown,
    build_panel,
    classify_day,
    dedupe_events,
    is_major_buy,
    rolling_zscore,
)
from quantit.cn_etf_flow.service import snapshot, sync_flow
from quantit.cn_etf_flow.sources import (
    FlowSourceError,
    date_chunks,
    fetch_sse_day,
    import_akshare,
    parse_em_hist,
    parse_index_hist,
    parse_sse_rows,
    parse_szse_frame,
)
from quantit.cn_etf_flow.store import CnEtfFlowStore
from quantit.cn_etf_flow import sources

HISTORY = [4, 0, 8, 2, 6, 1, 5, 3, 7, 0, 4, 2, 6, 1, 5, 3, 8, 0, 4, 2, 6, 1, 5, 3]
FOUR = ["510300", "510330", "510500", "159919"]
HUAXIA = ["510330", "510050", "159845", "588000"]


def _expected_z(values, index, window=60, min_periods=20):
    prev = values[max(0, index - window):index]
    if len(prev) < min_periods:
        return 0.0
    mean = sum(prev) / len(prev)
    var = sum((item - mean) ** 2 for item in prev) / (len(prev) - 1)
    if var == 0:
        return 0.0
    return (values[index] - mean) / var ** 0.5


def _frames(history, spike, *, sync_codes=FOUR, last_close=99.0):
    flows = [0.0, *history, spike]
    dates = pd.bdate_range("2024-01-02", periods=len(flows)).strftime("%Y-%m-%d").tolist()
    running = {item["code"]: 1.0e10 for item in CORE_ETFS}
    shares, prices = [], []
    width = max(len(sync_codes), 1)
    for day, total in zip(dates, flows):
        each = total / width
        for item in CORE_ETFS:
            delta = each if item["code"] in sync_codes else 0.0
            running[item["code"]] += delta * 1e8
            shares.append({"date": day, "code": item["code"], "shares": running[item["code"]]})
            prices.append({"date": day, "code": item["code"], "close": 1.0, "amount": 1.0e12})
    closes = [100.0] * (len(dates) - 1) + [last_close]
    index = pd.DataFrame({"date": dates, "close": closes})
    return pd.DataFrame(shares), pd.DataFrame(prices), index


def _day(**overrides):
    base = {
        "total_flow_yi": 0.0,
        "flow_zscore": 0.0,
        "buy_mgr_cnt": 0,
        "buy_etf_cnt": 0,
        "sell_mgr_cnt": 0,
        "sell_etf_cnt": 0,
        "max_buy_yi": 0.0,
        "max_sell_yi": 0.0,
        "hs300_ret1": 0.0,
        "hs300_ret20": 0.0,
    }
    base.update(overrides)
    return base


def test_universe_covers_five_managers_and_six_index_groups():
    assert len(CORE_ETFS) == 10
    assert len(MANAGERS) == 5
    assert len(INDEX_GROUPS) == 6
    groups = {}
    for item in CORE_ETFS:
        groups.setdefault(item["index_group"], 0)
        groups[item["index_group"]] += 1
    assert groups == {"沪深300": 4, "上证50": 1, "中证500": 1, "中证1000": 2, "科创50": 1, "创业板指": 1}
    assert THRESHOLDS.min_sync_managers == 3
    assert THRESHOLDS.min_sync_etfs == 4
    assert THRESHOLDS.cooldown_days == 5
    assert THRESHOLDS.zscore_window == 60


def test_dual_thresholds_and_sync_denoising():
    synced = _day(total_flow_yi=40, flow_zscore=2.1, buy_mgr_cnt=3, buy_etf_cnt=3, hs300_ret1=-0.4)
    assert classify_day(synced) == "defense"
    assert classify_day({**synced, "hs300_ret1": 0.2}) == "accumulation"
    assert classify_day(_day(total_flow_yi=40, flow_zscore=1.2, buy_mgr_cnt=5, buy_etf_cnt=8, hs300_ret1=-1)) == "rotation"
    assert classify_day(_day(total_flow_yi=90, flow_zscore=1.6, buy_mgr_cnt=3, buy_etf_cnt=3, hs300_ret1=-0.2)) == "defense"
    assert classify_day(_day(total_flow_yi=90, flow_zscore=1.4, buy_mgr_cnt=5, buy_etf_cnt=8)) == "rotation"
    assert classify_day(_day(total_flow_yi=25, flow_zscore=4, buy_mgr_cnt=5, buy_etf_cnt=8)) == "rotation"
    assert classify_day(_day(total_flow_yi=10, flow_zscore=4, buy_mgr_cnt=5, buy_etf_cnt=8, max_buy_yi=10)) == "normal"
    assert classify_day(_day(total_flow_yi=40, flow_zscore=0, buy_mgr_cnt=5, buy_etf_cnt=8, hs300_ret1=-1)) == "rotation"
    assert not is_major_buy(_day(total_flow_yi=40, flow_zscore=3, buy_mgr_cnt=2, buy_etf_cnt=3))
    assert classify_day(_day(total_flow_yi=40, flow_zscore=3, buy_mgr_cnt=1, buy_etf_cnt=4, hs300_ret1=-1)) == "defense"
    assert classify_day(_day(total_flow_yi=40, flow_zscore=3, buy_mgr_cnt=2, buy_etf_cnt=3, hs300_ret1=-1)) == "rotation"

    sell = _day(total_flow_yi=-40, flow_zscore=-2.2, sell_mgr_cnt=3, sell_etf_cnt=3, hs300_ret1=0.4, hs300_ret20=-1)
    assert classify_day(sell) == "reduction"
    assert classify_day({**sell, "hs300_ret1": -0.4, "hs300_ret20": -1}) == "rotation"
    assert classify_day(_day(total_flow_yi=-90, flow_zscore=-1.6, sell_mgr_cnt=4, sell_etf_cnt=4, hs300_ret1=0.1)) == "reduction"
    assert classify_day(_day(total_flow_yi=-90, flow_zscore=-1.4, sell_mgr_cnt=5, sell_etf_cnt=8, hs300_ret1=1)) == "rotation"
    assert classify_day(_day(total_flow_yi=-40, flow_zscore=-3, sell_mgr_cnt=2, sell_etf_cnt=2, hs300_ret1=1)) == "rotation"
    assert classify_day(_day(total_flow_yi=1, max_buy_yi=8, max_sell_yi=-8)) == "rotation"
    assert classify_day(_day(total_flow_yi=1, max_buy_yi=8, max_sell_yi=-7.9)) == "normal"


def test_zscore_uses_prior_window_and_zero_variance_is_not_an_extreme():
    flat = [0.0] * 25 + [40.0]
    assert rolling_zscore(flat)[-1] == 0.0
    assert rolling_zscore(flat)[19] == 0.0
    varied = [float(item) for item in HISTORY]
    scores = rolling_zscore(varied)
    assert scores[19] == 0.0
    assert scores[20] == pytest.approx(_expected_z(varied, 20))
    assert scores[-1] == pytest.approx(_expected_z(varied, len(varied) - 1))


def test_cooldown_keeps_only_events_more_than_five_sessions_apart():
    calendar = [f"2024-01-{day:02d}" for day in range(1, 21)]
    flagged = [calendar[0], calendar[5], calendar[6], calendar[12]]
    assert dedupe_events(flagged, calendar, cooldown=5) == [calendar[0], calendar[6], calendar[12]]
    days = []
    for index, day in enumerate(calendar):
        code = "defense" if day in flagged else "normal"
        days.append({
            "trade_date": day,
            "behavior_code": code,
            "behavior": "防守托底型" if code == "defense" else "常规平静日",
        })
    marked = {row["trade_date"]: row for row in annotate_cooldown(days)}
    assert marked[calendar[0]]["event_kept"] and not marked[calendar[0]]["cooldown_active"]
    assert marked[calendar[5]]["cooldown_active"] and not marked[calendar[5]]["event_kept"]
    assert marked[calendar[6]]["event_kept"]
    assert marked[calendar[1]]["event_kept"] is False and marked[calendar[1]]["cooldown_active"] is False


def test_panel_sync_counts_split_and_gap():
    shares, prices, index = _frames(HISTORY, 40, last_close=99)
    days, flows, adjustments = build_panel(shares, prices, index)
    last = days[-1]
    assert last["behavior_code"] == "defense"
    assert last["buy_mgr_cnt"] == 4
    assert last["buy_etf_cnt"] == 4
    assert last["total_flow_yi"] == pytest.approx(40)
    assert last["flow_zscore"] > THRESHOLDS.buy_min_zscore
    assert last["event_kept"] is True
    assert adjustments == []

    huaxia, prices_h, index_h = _frames(HISTORY, 40, sync_codes=HUAXIA, last_close=99)
    huaxia_day = build_panel(huaxia, prices_h, index_h)[0][-1]
    assert huaxia_day["buy_mgr_cnt"] == 1
    assert huaxia_day["buy_etf_cnt"] == 4
    assert huaxia_day["behavior_code"] == "defense"

    narrow = build_panel(*_frames(HISTORY, 40, sync_codes=["510300", "510330"], last_close=99))[0][-1]
    assert narrow["buy_mgr_cnt"] == 2
    assert narrow["buy_etf_cnt"] == 2
    assert narrow["behavior_code"] == "rotation"

    rising = build_panel(*_frames(HISTORY, -40, last_close=101))[0][-1]
    assert rising["behavior_code"] == "reduction"
    assert rising["sell_mgr_cnt"] == 4

    split_shares = pd.DataFrame([
        {"date": "2024-02-01", "code": "510310", "shares": 1.0e9},
        {"date": "2024-02-02", "code": "510310", "shares": 2.0e9},
    ])
    split_prices = pd.DataFrame([
        {"date": "2024-02-01", "code": "510310", "close": 2.0, "amount": 1.0e6},
        {"date": "2024-02-02", "code": "510310", "close": 1.0, "amount": 1.0e6},
    ])
    split_index = pd.DataFrame({"date": ["2024-02-01", "2024-02-02"], "close": [100.0, 100.0]})
    split_days, split_flows, split_actions = build_panel(split_shares, split_prices, split_index)
    assert split_actions[0]["code"] == "510310"
    assert split_days[-1]["total_flow_yi"] == 0
    assert split_flows[-1]["flow_yi"] == 0

    gap_shares = pd.DataFrame([
        {"date": "2024-03-01", "code": "510300", "shares": 1.0e10},
        {"date": "2024-03-20", "code": "510300", "shares": 1.5e10},
    ])
    gap_prices = pd.DataFrame([
        {"date": "2024-03-01", "code": "510300", "close": 1.0, "amount": 1.0e12},
        {"date": "2024-03-20", "code": "510300", "close": 1.0, "amount": 1.0e12},
    ])
    gap_index = pd.DataFrame({"date": ["2024-03-01", "2024-03-20"], "close": [100.0, 100.0]})
    gap_days, _, _ = build_panel(gap_shares, gap_prices, gap_index)
    assert gap_days[-1]["total_flow_yi"] == 0


def test_store_roundtrip_and_failed_sync_keeps_previous(tmp_path, monkeypatch):
    monkeypatch.setattr(sources.time, "sleep", lambda *_: None)
    store = CnEtfFlowStore(tmp_path / "flow.sqlite3")
    assert snapshot(store)["flows_known"] is False
    assert "不会补造" in snapshot(store)["empty_reason"]
    result = sync_flow(store, frames=_frames(HISTORY, 40, last_close=99))
    assert result["status"] == "ok"
    assert result["latest"]["behavior_code"] == "defense"
    reopened = CnEtfFlowStore(tmp_path / "flow.sqlite3")
    assert reopened.latest_day()["trade_date"] == result["latest"]["trade_date"]
    assert len(reopened.read_shares()) == 10 * (len(HISTORY) + 2)

    def boom(*_args, **_kwargs):
        raise FlowSourceError("行情源不可用：timeout。不补造资金流。")

    monkeypatch.setattr("quantit.cn_etf_flow.service.fetch_bundle", boom)
    failed = sync_flow(reopened)
    assert failed["status"] == "unavailable"
    assert "不补造" in failed["error"]
    assert failed["latest"]["behavior_code"] == "defense"
    assert reopened.latest_day()["behavior_code"] == "defense"

    empty = pd.DataFrame(columns=["date", "code", "shares"])
    prices = pd.DataFrame(columns=["date", "code", "close", "amount"])
    index = pd.DataFrame(columns=["date", "close"])
    blank = sync_flow(CnEtfFlowStore(tmp_path / "blank.sqlite3"), frames=(empty, prices, index))
    assert blank["status"] == "unavailable"
    assert blank["latest"] is None


def test_missing_akshare_and_source_parsers(monkeypatch):
    monkeypatch.setattr(sources.time, "sleep", lambda *_: None)

    def missing(name, *args, **kwargs):
        if name == "akshare":
            raise ImportError("no module")
        return sources.importlib.import_module(name, *args, **kwargs)

    monkeypatch.setattr(sources.importlib, "import_module", missing)
    with pytest.raises(FlowSourceError, match="不补造"):
        import_akshare()

    rows = parse_sse_rows([
        {"SEC_CODE": "510300", "TOT_VOL": 123.5, "STAT_DATE": "20240301"},
        {"SEC_CODE": "999999", "TOT_VOL": 1, "STAT_DATE": "20240301"},
    ], "2024-03-01")
    assert rows == [{"date": "2024-03-01", "code": "510300", "shares": 1_235_000.0}]

    sz = parse_szse_frame(pd.DataFrame({
        "日期": ["2024-03-01"],
        "基金代码": ["159919"],
        "基金份额": ["2000000"],
    }))
    assert sz.iloc[0]["shares"] == 2_000_000
    with pytest.raises(FlowSourceError, match="不补造"):
        parse_szse_frame(pd.DataFrame({"日期": ["2024-03-01"]}))

    price = parse_em_hist(pd.DataFrame({"日期": ["2024-03-01"], "收盘": [1.2], "成交额": [3e8]}), "510300")
    assert price.iloc[0]["code"] == "510300"
    index = parse_index_hist(pd.DataFrame({"日期": ["20240301"], "收盘": [3000]}))
    assert index.iloc[0]["date"] == "2024-03-01"
    assert date_chunks("2024-01-01", "2024-01-10", span=150) == [("2024-01-01", "2024-01-10")]
    assert date_chunks("2024-01-01", "2024-07-01", span=150)[-1][1] == "2024-07-01"

    def down(_day):
        raise TimeoutError("down")

    with pytest.raises(FlowSourceError, match="不补造"):
        fetch_sse_day("2024-03-01", get=down)
    calls = {"n": 0}

    def flaky(_day):
        calls["n"] += 1
        if calls["n"] < 2:
            raise TimeoutError("down")
        return {"result": [{"SEC_CODE": "510050", "TOT_VOL": 2, "STAT_DATE": "2024-03-01"}]}

    assert fetch_sse_day("2024-03-01", get=flaky)[0]["shares"] == 20_000


def test_cli_status_events_and_missing_source(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QUANTIT_CN_ETF_FLOW_DB", str(tmp_path / "cli.sqlite3"))
    frames = _frames(HISTORY, 40, last_close=99)
    monkeypatch.setattr("quantit.cn_etf_flow.service.fetch_bundle", lambda *_a, **_k: frames)
    from quantit.cli import main

    monkeypatch.setattr("sys.argv", ["quantit", "cn-etf-flow", "sync"])
    main()
    synced = capsys.readouterr().out
    assert "status=ok" in synced
    assert "防守托底型" in synced
    assert "不触发模拟或实盘交易" in synced

    monkeypatch.setattr("sys.argv", ["quantit", "cn-etf-flow", "status"])
    main()
    status = capsys.readouterr().out
    assert "510300" in status and "沪深300ETF华泰柏瑞" in status
    assert "XH-Mushi/national-team-etf-monitor" in status

    monkeypatch.setattr("sys.argv", ["quantit", "cn-etf-flow", "events"])
    main()
    assert "kept" in capsys.readouterr().out

    monkeypatch.setattr("sys.argv", ["quantit", "cn-etf-flow"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2

    monkeypatch.setenv("QUANTIT_CN_ETF_FLOW_DB", str(tmp_path / "empty.sqlite3"))

    def boom(*_a, **_k):
        raise FlowSourceError("未安装 akshare。不补造资金流。")

    monkeypatch.setattr("quantit.cn_etf_flow.service.fetch_bundle", boom)
    monkeypatch.setattr("sys.argv", ["quantit", "cn-etf-flow", "sync"])
    main()
    denied = capsys.readouterr().out
    assert "不补造" in denied
    assert "防守托底" not in denied


def test_api_empty_sync_and_validation(tmp_path, monkeypatch):
    store = CnEtfFlowStore(tmp_path / "api.sqlite3")
    app = FastAPI()
    from quantit.api.cn_etf_flow import attach_cn_etf_flow_routes

    attach_cn_etf_flow_routes(app, store)
    client = TestClient(app)
    empty = client.get("/api/v1/cn-etf-flow")
    assert empty.status_code == 200
    body = empty.json()
    assert body["latest"] is None and body["flows_known"] is False
    assert len(body["etfs"]) == 10
    assert all(row["flow_yi"] is None for row in body["etfs"])
    assert "不会补造" in body["empty_reason"]
    assert "不写晋级参数" in body["note"]
    assert client.get("/api/v1/cn-etf-flow?limit=0").status_code == 422
    assert client.get("/api/v1/cn-etf-flow?limit=201").status_code == 422

    frames = _frames(HISTORY, 40, last_close=99)
    monkeypatch.setattr("quantit.cn_etf_flow.service.fetch_bundle", lambda *_a, **_k: frames)
    synced = client.post("/api/v1/cn-etf-flow/sync")
    assert synced.status_code == 200
    payload = synced.json()
    assert payload["latest"]["behavior_code"] == "defense"
    assert payload["latest"]["buy_mgr_cnt"] == 4
    assert payload["etfs"][0]["code"] == "510300"
    assert any(row["sync_flag"] for row in payload["etfs"])
    events = client.get("/api/v1/cn-etf-flow/events").json()["events"]
    assert events[0]["behavior_code"] == "defense"
    assert "PaperBroker" not in Path("quantit/cn_etf_flow").joinpath("service.py").read_text()
    assert ETF_MAP["159915"]["index_group"] == "创业板指"


def test_project_status_reads_sidecar_without_creating_it(tmp_path):
    from scripts import project_status

    assert project_status.cn_etf_flow(tmp_path) == {
        "present": False, "rows": 0, "latest": None, "behavior": None,
    }
    store = CnEtfFlowStore(tmp_path / "cn_etf_flow" / "cn_etf_flow.sqlite3")
    sync_flow(store, frames=_frames(HISTORY, 40, last_close=99))
    found = project_status.cn_etf_flow(tmp_path)
    assert found["present"] is True
    assert found["rows"] > 0
    assert found["behavior"] == "防守托底型"
    text = Path("quantit/api/app.py").read_text()
    assert "attach_cn_etf_flow_routes(app)" in text
