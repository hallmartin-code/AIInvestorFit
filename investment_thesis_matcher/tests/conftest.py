"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path
from typing import List

import pytest

from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher
from investment_thesis_matcher.config import AppConfig
from investment_thesis_matcher.loaders import (
    load_example_batch,
    load_example_investor,
    load_example_startup,
)
from investment_thesis_matcher.models.investor import InvestorProfile
from investment_thesis_matcher.models.startup import StartupProfile


@pytest.fixture(autouse=True)
def _no_live_api_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hard guard: the suite must never spend money, send mail or need a network.

    Every test runs with both API keys removed, so anything that reaches for
    Claude or Resend takes the "not configured" path. Tests that exercise those
    integrations inject a fake client or transport explicitly instead.
    """
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("ITM_LLM_ENABLED", "false")
    monkeypatch.setenv("ITM_EMAIL_ENABLED", "false")
    from investment_thesis_matcher.llm import client as llm_client

    llm_client.reset_client()
    yield
    llm_client.reset_client()


@pytest.fixture()
def config(tmp_path: Path) -> AppConfig:
    """A config that writes everything into the test's temp directory."""
    return AppConfig().with_overrides(
        {"output_dir": tmp_path / "out", "database_path": tmp_path / "db.sqlite3"}
    )


@pytest.fixture()
def investor() -> InvestorProfile:
    return load_example_investor()


@pytest.fixture()
def startup() -> StartupProfile:
    return load_example_startup()


@pytest.fixture()
def batch() -> List[StartupProfile]:
    return load_example_batch()


@pytest.fixture()
def matcher(config: AppConfig) -> ThesisMatcher:
    return ThesisMatcher(config)
