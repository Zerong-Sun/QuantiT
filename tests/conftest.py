import pytest

from quantit.research.params import clear_params_cache


@pytest.fixture(autouse=True)
def _isolate_promoted_params(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANTIT_ACTIVE_PARAMS", str(tmp_path / "active_params.yaml"))
    monkeypatch.setenv("QUANTIT_RESEARCH_DIR", str(tmp_path / "research"))
    monkeypatch.setenv("QUANTIT_CN_QUALITY_DIR", str(tmp_path / "cn_quality"))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY_DB", str(tmp_path / "news_policy.sqlite3"))
    monkeypatch.setenv("QUANTIT_NEWS_POLICY", "0")
    monkeypatch.setenv("QUANTIT_SPECIAL_SITUATIONS_DB", str(tmp_path / "special_situations.sqlite3"))
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_DB", str(tmp_path / "fundamentals.sqlite3"))
    monkeypatch.setenv("QUANTIT_FUNDAMENTALS_EXPORT_DIR", str(tmp_path / "fundamentals_exports"))
    clear_params_cache()
    yield
    clear_params_cache()
