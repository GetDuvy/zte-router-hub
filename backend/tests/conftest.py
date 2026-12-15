"""Shared pytest fixtures for ZTE Router Hub verification tests."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def repo_root() -> Path:
    """Return the repository root path."""
    return Path(__file__).resolve().parents[2]


@pytest.fixture
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Provide an isolated ZTE_DATA_DIR per test so repo data/ is untouched."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ZTE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ZTE_DISABLE_DOTENV", "1")
    return data_dir


@pytest.fixture
def mock_env(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Enable ZTE_MOCK=true with an isolated data directory."""
    monkeypatch.setenv("ZTE_MOCK", "true")
    monkeypatch.setenv("ZTE_POLL_INTERVAL", "10")
    return isolated_data_dir
