"""Persistent news and policy archive for the desk workbench."""

from quantit.news_policy.store import NewsPolicyStore, default_db_path

__all__ = ["NewsPolicyStore", "default_db_path"]
