"""Offline report embeds aggregates only and never writes to the source."""
import json
import sqlite3

import pytest

from scripts import hk_matrix_report as report


def test_readonly_and_no_overwrite(tmp_path):
    db = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        report.snapshot(db)
    assert not db.exists()
    with pytest.raises(ValueError):
        report.render(db, db)


def test_optional_pricing_and_embedded_data(tmp_path):
    db = tmp_path / "study.sqlite3"
    with sqlite3.connect(db) as con:
        con.executescript("""
        CREATE TABLE release AS SELECT 'HK-Matrix-1' version, '2026-12-11' cutoff,
            'HKD' currency, '</script><script>danger()</script>' plan, 'abc' lock_sha;
        CREATE TABLE matrix AS SELECT 'momentum:5:5:full' model, 'rule' family,
            'validation' split, .0025 cost, .12 net, .11 annual, -.04 dd, .9 sharpe, .06 ew, .07 matched;
        INSERT INTO matrix SELECT model, family, 'review', cost, net, annual, dd, sharpe, ew, matched FROM matrix;
        INSERT INTO matrix SELECT model, family, 'train', cost, net, annual, dd, sharpe, ew, matched FROM matrix LIMIT 1;
        INSERT INTO matrix SELECT model, family, split, .005, .09, annual, dd, sharpe, .05, matched FROM matrix;
        CREATE TABLE nav AS SELECT 'momentum:5:5:full' model, '2026-12-11' day, 1120000 equity,
            'review' split, .0025 cost;
        CREATE TABLE search AS SELECT 1 models;
        CREATE TABLE hkex_coverage AS SELECT 'ALL' symbol;
        CREATE TABLE wheel_summary(model);
        CREATE TABLE hkex_summary(model);
        CREATE TABLE decisions(model);
        CREATE TABLE leverage(multiple);
        CREATE TABLE trades AS SELECT 'do_not_export' detail;
        """)
    source = db.read_bytes()
    out = tmp_path / "review.html"
    report.render(db, out)
    html = out.read_text()
    assert "do_not_export" not in html and "<script>danger()" not in html
    data = json.loads(html.split('type="application/json">')[1].split("</script>")[0])
    assert "pricing" not in data
    assert data["nav"]["momentum:5:5:full"] == [1.12]
    assert data["matrix"]["momentum:5:5:full"]["review"][-2:] == [.09, .05]
    with pytest.raises(FileExistsError):
        report.render(db, out)
    assert db.read_bytes() == source


def test_call_supplement_verified_separately_and_never_overwritten(tmp_path):
    from contextlib import closing
    from scripts import hk_call_study as study, project_status

    path = tmp_path / study.NAME
    study.publish(path)
    with pytest.raises(FileExistsError):
        study.publish(path)
    info = project_status.inspect(tmp_path, study.NAME, "call_release", "aa_cutoff")
    assert info["latest"] == "2026-12-17" and info["hkex_cutoff"] == "2026-12-11"
    assert info["comparisons"] == {"aa": 12, "hkex": 36}
    with closing(sqlite3.connect(path)) as db:
        data = study.verify(db)
        for r in data["hkex"]:
            assert r["matched"] == r["n"] + r["no_entry"]
            assert r["n"] == r["stop"] + r["trail"] + r["limit"]
        for r in data["aa"]:
            assert r["call_closed"] == r["stop"] + r["trail"] + r["limit"] + r["fixed3"]
        db.execute("UPDATE aa SET call_closed = 0 WHERE policy = 'call_flex10'")
        db.commit()
        with pytest.raises(AssertionError):
            study.verify(db)
