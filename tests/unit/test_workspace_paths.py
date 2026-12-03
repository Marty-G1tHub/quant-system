from __future__ import annotations

from pathlib import Path

from quant_system.workspace_paths import (
    WORKSPACE_ROOT_ENV,
    FTSHARE_KEY_FILE_ENV,
    default_ftshare_key_file,
    default_main_db,
    logs_dir,
    project_root,
    staging_dir,
    workspace_root,
)


def test_project_root_is_repo() -> None:
    root = project_root()
    assert (root / "pyproject.toml").is_file()
    assert (root / "src" / "quant_system").is_dir()


def test_default_workspace_is_parent_of_repo() -> None:
    assert workspace_root() == project_root().parent


def test_default_layout_paths() -> None:
    ws = workspace_root()
    assert staging_dir() == ws / "staging"
    assert logs_dir() == ws / "logs"
    assert default_main_db() == project_root() / "data" / "quant_system.db"
    assert default_ftshare_key_file() == ws / "secrets" / "ftshare_api_key"


def test_workspace_root_env_override(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv(WORKSPACE_ROOT_ENV, str(tmp_path))
    assert workspace_root() == tmp_path.resolve()
    assert staging_dir() == tmp_path.resolve() / "staging"
    assert logs_dir() == tmp_path.resolve() / "logs"


def test_ftshare_key_file_env_override(monkeypatch, tmp_path: Path) -> None:
    custom = tmp_path / "keys" / "ftshare"
    monkeypatch.setenv(FTSHARE_KEY_FILE_ENV, str(custom))
    assert default_ftshare_key_file() == custom.resolve()
