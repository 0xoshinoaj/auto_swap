#!/usr/bin/env python3
"""
OKX DEX Swap 測試腳本（獨立於 0x / main.py 監控）

使用方式：
  # 只報價（不送單）
  python3 test_okx_swap.py --chain eth --token 0xdAC17F958D2ee523a2206206994597C13D831ec7

  # 賣出錢包全部該代幣餘額
  python3 test_okx_swap.py --chain eth --token 0x... --execute

  # 指定 wei 數量
  python3 test_okx_swap.py --chain base --token 0x... --amount-wei 1000000 --execute

依賴 .env：
  PRIVATE_KEY
  OKX_API_KEY / OKX_SECRET_KEY / OKX_PASSPHRASE
  （RPC 優先讀 chains.local.toml，否則 --rpc）
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from dotenv import load_dotenv
from web3 import Web3

import config
from chain_settings import load_local_settings
from okx_swap_executor import OkxSwapExecutor
from utils.rpc_profiles import load_chain_profiles

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)
load_dotenv()

# 簡短別名 → rpc.toml 的 chain key
CHAIN_ALIASES = {
    "eth": "eth_mainnet",
    "ethereum": "eth_mainnet",
    "bsc": "bsc_mainnet",
    "bnb": "bsc_mainnet",
    "base": "base_mainnet",
    "op": "op_mainnet",
    "optimism": "op_mainnet",
    "polygon": "polygon_mainnet",
    "matic": "polygon_mainnet",
}


def resolve_chain(alias: str):
    profiles = load_chain_profiles()
    settings = load_local_settings()
    key = CHAIN_ALIASES.get(alias.lower(), alias.lower())
    if key not in profiles:
        raise SystemExit(
            f"未知鏈 '{alias}'。可用: {', '.join(CHAIN_ALIASES)} 或 rpc.toml 的 key"
        )
    profile = profiles[key]
    local = settings.chains.get(key)
    rpc_url = (local.rpc_url if local and local.rpc_url else None) or (
        profile.urls[0] if profile.urls else ""
    )
    if not rpc_url:
        raise SystemExit(f"{key} 沒有可用 RPC，請在 main.py RPC 設定或傳 --rpc")
    return key, profile, rpc_url


def parse_args():
    p = argparse.ArgumentParser(description="OKX DEX swap 測試（不影響 0x 路徑）")
    p.add_argument("--chain", required=True, help="eth / bsc / base / op / polygon")
    p.add_argument("--token", required=True, help="要賣出的 ERC20 地址")
    p.add_argument(
        "--to",
        default="",
        help="買入代幣（預設 OKX 原生 Gas 佔位 0xEeee…；WETH 請自行傳入）",
    )
    p.add_argument(
        "--amount-wei",
        default="",
        help="賣出數量（最小單位）。省略則用錢包全部餘額",
    )
    p.add_argument("--rpc", default="", help="覆寫 RPC URL")
    p.add_argument(
        "--slippage",
        type=float,
        default=None,
        help=f"滑點 %%（預設 config.SWAP_SLIPPAGE={config.SWAP_SLIPPAGE}）",
    )
    p.add_argument(
        "--execute",
        action="store_true",
        help="真正送出授權與 swap（預設只報價）",
    )
    return p.parse_args()


async def main():
    args = parse_args()
    key, profile, rpc_url = resolve_chain(args.chain)
    if args.rpc:
        rpc_url = args.rpc

    token_in = Web3.to_checksum_address(args.token)
    # OKX 預設買原生 Gas（0xEeee…）；若要 WETH 請顯式 --to
    token_out = (
        Web3.to_checksum_address(args.to)
        if args.to
        else getattr(config, "OKX_NATIVE_TOKEN", "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE")
    )

    executor = OkxSwapExecutor(
        chain_id=profile.chain_id,
        rpc_url=rpc_url,
        slippage_percent=args.slippage,
        poa=bool(profile.poa),
    )

    # 餘額
    erc20 = executor.w3.eth.contract(
        address=token_in,
        abi=[
            {
                "constant": True,
                "inputs": [{"name": "_owner", "type": "address"}],
                "name": "balanceOf",
                "outputs": [{"name": "balance", "type": "uint256"}],
                "type": "function",
            },
            {
                "constant": True,
                "inputs": [],
                "name": "decimals",
                "outputs": [{"name": "", "type": "uint8"}],
                "type": "function",
            },
            {
                "constant": True,
                "inputs": [],
                "name": "symbol",
                "outputs": [{"name": "", "type": "string"}],
                "type": "function",
            },
        ],
    )
    bal = int(erc20.functions.balanceOf(executor.address).call())
    try:
        decimals = int(erc20.functions.decimals().call())
        symbol = erc20.functions.symbol().call()
    except Exception:
        decimals, symbol = 18, "?"

    if args.amount_wei:
        amount = int(args.amount_wei)
    else:
        amount = bal

    logger.info("=" * 60)
    logger.info("OKX Swap 測試")
    logger.info("=" * 60)
    logger.info(f"鏈: {profile.name} ({key}) chainId={profile.chain_id}")
    logger.info(f"RPC: {rpc_url}")
    logger.info(f"錢包: {executor.address}")
    logger.info(f"賣出: {symbol} {token_in}")
    logger.info(f"買入: {token_out}")
    logger.info(f"餘額: {bal} wei (~{bal / (10 ** decimals):.8f} {symbol})")
    logger.info(f"本次數量: {amount} wei")
    logger.info(f"模式: {'執行交換' if args.execute else '只報價'}")

    if amount <= 0:
        logger.error("餘額 / 數量為 0，結束")
        sys.exit(1)
    if amount > bal:
        logger.error("指定數量大於餘額")
        sys.exit(1)

    if not args.execute:
        quote = await executor.get_swap(token_in, token_out, amount, with_approve=True)
        if not quote:
            sys.exit(1)
        rr = quote.get("routerResult") or {}
        tx = quote.get("tx") or {}
        logger.info("--- routerResult ---")
        logger.info(f"toTokenAmount: {rr.get('toTokenAmount')}")
        logger.info(f"priceImpactPercent: {rr.get('priceImpactPercent')}")
        logger.info(f"tradeFee(USD): {rr.get('tradeFee')}")
        logger.info(f"tx.to: {tx.get('to')}")
        logger.info(f"minReceiveAmount: {tx.get('minReceiveAmount')}")
        logger.info("提示: 加上 --execute 才會真正送單")
        return

    tx_hash = await executor.execute_swap(token_in, token_out, amount)
    if tx_hash:
        logger.info(f"✅ 完成: {tx_hash}")
        if profile.explorer_tx_url:
            logger.info(profile.explorer_tx_url.format(tx_hash=tx_hash))
    else:
        logger.error("❌ 交換失敗")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
