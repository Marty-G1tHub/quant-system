"""pytest 全局配置：公网数据源冒烟测试默认跳过，避免离线/受限网络下 CI 误报失败。

运行方式：
    pytest --run-network            # 显式执行 @pytest.mark.network 测试
    QUANT_RUN_NETWORK=1 pytest      # 同上（适合 CI 里的定时任务）
"""

from __future__ import annotations

import os

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-network",
        action="store_true",
        default=False,
        help="同时运行依赖公网数据源的 network 测试",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-network") or os.environ.get("QUANT_RUN_NETWORK") == "1":
        return
    skip_network = pytest.mark.skip(
        reason="需要公网数据源；使用 --run-network 或 QUANT_RUN_NETWORK=1 启用"
    )
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip_network)
