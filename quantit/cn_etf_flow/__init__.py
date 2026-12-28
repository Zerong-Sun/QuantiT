"""Read-only T+1 monitor for A-share broad-base ETF institutional flow.

Rules and thresholds follow XH-Mushi/national-team-etf-monitor, ported with the
author's permission. This package only observes end-of-day share changes. It
does not trade, write paper accounts, or promote parameters.
"""

from quantit.cn_etf_flow.store import CnEtfFlowStore, default_db_path

__all__ = ["CnEtfFlowStore", "default_db_path"]
