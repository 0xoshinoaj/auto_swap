#!/usr/bin/env python3
"""
OKX 路由版自動賣幣監控（獨立於 auto_swap / 0x）

複用 auto_swap 的監控、安全檢查、流動性與重試邏輯；
交換改走 OkxSwapExecutor（買入 OKX 原生 Gas 佔位 0xEeee…）。

啟動：
  python3 main_okx.py
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Optional

from web3 import Web3

import config
from auto_swap import (
    AutoSellBot,
    Config,
    LiquidityChecker,
    SecurityChecker,
    TokenMonitor,
    Web3Manager,
    logger,
    setup_logging,
)
from okx_swap_executor import OkxSwapExecutor

setup_logging()


class OkxAutoSellBot(AutoSellBot):
    """與 AutoSellBot 相同監控流程，swap 改 OKX。"""

    def __init__(self, bot_config: Optional[Config] = None):
        # 刻意不呼叫 super().__init__：避免強制建立需要 ZX_API_KEY 的 SwapExecutor
        self.config = bot_config or Config()
        self.w3_manager = Web3Manager(self.config)
        self.security_checker = SecurityChecker(self.config, self.w3_manager)
        self.monitor = TokenMonitor(self.config, self.w3_manager)
        self.liquidity_checker = LiquidityChecker(self.config, self.w3_manager)
        self.swap_executor = OkxSwapExecutor(
            chain_id=self.config.chain_id,
            rpc_url=self.config.rpc_url,
            private_key=self.config.private_key,
            slippage_percent=float(getattr(config, "SWAP_SLIPPAGE", 5.0)),
            poa=getattr(self.config, "poa", False),
        )
        self.retry_queue: Dict[str, Dict[str, int]] = {}
        prefix = self.config.log_prefix()
        logger.info(f"{prefix}🤖 OKX Bot 初始化完成")
        logger.info(f"{prefix}   - 錢包: {self.w3_manager.address}")
        logger.info(f"{prefix}   - 鏈 ID: {self.config.chain_id}")
        logger.info(f"{prefix}   - 最小流動性: ${self.config.min_liquidity_usd}")
        logger.info(f"{prefix}   - 監控間隔: {self.config.monitor_interval}s")
        logger.info(f"{prefix}   - 安全模式: {'✅ 啟用' if self.config.safe_mode else '❌ 禁用'}")
        logger.info(f"{prefix}   - 交換失敗重試輪數: {self.config.swap_retry_rounds}")
        logger.info(f"{prefix}   - 路由: OKX DEX → {self._get_wrapped_native_token()}")

    def _get_wrapped_native_token(self) -> str:
        """OKX 買入目標：原生 Gas 佔位地址。"""
        return getattr(
            config,
            "OKX_NATIVE_TOKEN",
            "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE",
        )


async def run_bot_okx(
    rpc_url: str,
    chain_id: int,
    monitor_interval: int,
    wss_url: str = "",
    chain_label: str = "",
    private_key: Optional[str] = None,
    poa: bool = False,
    rpc_fallbacks: Optional[List[str]] = None,
) -> None:
    bot_config = Config(
        rpc_url=rpc_url,
        chain_id=chain_id,
        wss_url=wss_url or "",
        monitor_interval=monitor_interval,
        private_key=private_key,
        chain_label=chain_label,
        poa=poa,
        rpc_fallbacks=rpc_fallbacks,
    )
    bot = OkxAutoSellBot(bot_config)
    await bot.run()


if __name__ == "__main__":
    logging.getLogger().info("請使用: python3 main_okx.py")
