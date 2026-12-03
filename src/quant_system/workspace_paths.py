"""Resolve local workspace paths without hardcoding a machine absolute path.

The Git repo root is this project (``proj/`` on the original machine, or a
clone of ``quant-system``).  Local data that must not be committed — staging
SQLite files, backups, logs, secrets — lives in a *workspace* directory.

Default layout (original machine)::

    <workspace>/                 # QUANT_WORKSPACE_ROOT, default: parent of repo
      proj/                      # this repository
      staging/
      logs/
      backups/
      secrets/
      venv-linux/

Set ``QUANT_WORKSPACE_ROOT`` when the clone is not a ``proj/`` child of the
data workspace.  Paths are resolved at call/import time from the environment
of the current process.
"""

from __future__ import annotations

import os
from pathlib import Path

WORKSPACE_ROOT_ENV = "QUANT_WORKSPACE_ROOT"
FTSHARE_KEY_FILE_ENV = "FTSHARE_API_KEY_FILE"
FTSHARE_KEY_ENV = "FTSHARE_API_KEY"


def project_root() -> Path:
    """Return the Git repository root (directory with pyproject.toml and src/quant_system)."""
    here = Path(__file__).resolve()
    for cand in here.parents:
        if (cand / "pyproject.toml").is_file() and (cand / "src" / "quant_system").is_dir():
            return cand
    # src/quant_system/workspace_paths.py → parents[2] is the repo root
    return here.parents[2]


def workspace_root() -> Path:
    """Return the data workspace root.

    If ``QUANT_WORKSPACE_ROOT`` is set, use it.  Otherwise default to the
    parent of the repository root, which on the original machine is
    equivalent to ``Path(__file__).resolve().parents[2]`` for files in
    ``scripts/`` (``.../stock-bot``).
    """
    raw = os.environ.get(WORKSPACE_ROOT_ENV, "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return project_root().parent


def staging_dir() -> Path:
    return workspace_root() / "staging"


def logs_dir() -> Path:
    return workspace_root() / "logs"


def backups_dir() -> Path:
    return workspace_root() / "backups"


def secrets_dir() -> Path:
    return workspace_root() / "secrets"


def default_main_db() -> Path:
    """Main SQLite database inside the repository working tree (not committed)."""
    return project_root() / "data" / "quant_system.db"


def default_ftshare_key_file() -> Path:
    raw = os.environ.get(FTSHARE_KEY_FILE_ENV, "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return secrets_dir() / "ftshare_api_key"
