#!/usr/bin/env python3
"""
Swap 執行器 - 透過 0x Protocol API 執行代幣交換
"""

import logging
import os
from typing import Optional, Dict, Any

import aiohttp
from dotenv import load_dotenv
from web3 import Web3

import config

logger = logging.getLogger(__name__)
load_dotenv()


def log_debug(msg: str):
    if getattr(config, 'LOG_DEBUG', False):
        logger.info(msg)
    else:
        logger.debug(msg)


def get_raw_transaction(signed_tx):
    """兼容 web3.py v5 / v6 的 raw tx 欄位"""
    if hasattr(signed_tx, 'raw'):
        return signed_tx.raw
    if hasattr(signed_tx, 'rawTransaction'):
        return signed_tx.rawTransaction
    if isinstance(signed_tx, tuple) and len(signed_tx) > 0:
        return signed_tx[0]
    raise AttributeError("無法從 SignedTransaction 取得原始交易數據")


class SwapExecutor:
    """使用 0x Protocol 執行 Swap"""

    def __init__(
        self,
        chain_id: int = 8453,
        slippage_percentage: float = None,
        log_level: str = "INFO",
        rpc_url: Optional[str] = None,
        private_key: Optional[str] = None,
        poa: bool = False,
    ):
        self.private_key = private_key or os.getenv('PRIVATE_KEY')
        self.rpc_url = rpc_url or os.getenv('RPC_URL')
        self.chain_id = chain_id
        self.zx_api_key = os.getenv('ZX_API_KEY')
        self.slippage_percentage = slippage_percentage or config.SWAP_SLIPPAGE

        if not self.private_key or not self.rpc_url:
            raise ValueError("❌ 缺少 PRIVATE_KEY 或 RPC_URL")
        if not self.zx_api_key:
            raise ValueError("❌ 缺少 ZX_API_KEY (0x API Key)")

        self.w3 = Web3(Web3.HTTPProvider(self.rpc_url))
        if poa:
            try:
                from utils.web3_compat import inject_poa
                inject_poa(self.w3)
            except Exception:
                pass
        self.account = self.w3.eth.account.from_key(self.private_key)
        self.address = self.account.address
        self.gas_multiplier = float(getattr(config, 'GAS_MULTIPLIER', 1.2))
        self.tx_timeout = int(getattr(config, 'TX_CONFIRMATION_TIMEOUT', 300))

        logging.basicConfig(level=getattr(logging, log_level))
        logger.info(f"✅ SwapExecutor 初始化")
        logger.info(f"   錢包: {self.address}")
        logger.info(f"   鏈 ID: {self.chain_id}")

    def _get_pending_nonce(self) -> int:
        return self.w3.eth.get_transaction_count(self.address, 'pending')

    def _build_fee_params(self) -> Dict[str, Any]:
        """EIP-1559 優先，否則 fallback legacy gasPrice"""
        multiplier = self.gas_multiplier
        try:
            latest = self.w3.eth.get_block('latest')
            base_fee = latest.get('baseFeePerGas') if latest else None
            if base_fee is not None:
                try:
                    tip = int(self.w3.eth.max_priority_fee)
                except Exception:
                    tip = int(self.w3.to_wei(0.05, 'gwei'))

                min_tip = int(self.w3.to_wei(0.01, 'gwei'))
                tip = max(tip, min_tip)
                max_priority = int(tip * multiplier)
                max_fee = int((int(base_fee) * 2 + tip) * multiplier)
                if max_fee < max_priority:
                    max_fee = max_priority

                log_debug(
                    f"   Gas(EIP-1559): maxFee={max_fee}, tip={max_priority}, multiplier={multiplier}"
                )
                return {
                    'type': 2,
                    'maxFeePerGas': max_fee,
                    'maxPriorityFeePerGas': max_priority,
                }
        except Exception as e:
            log_debug(f"   EIP-1559 估價失敗，改用 legacy: {e}")

        gas_price = int(int(self.w3.eth.gas_price) * multiplier)
        log_debug(f"   Gas(legacy): gasPrice={gas_price}, multiplier={multiplier}")
        return {'gasPrice': gas_price}

    def _resolve_allowance_target(self, swap_data: Dict) -> Optional[str]:
        target = swap_data.get('allowanceTarget')
        if not target:
            issues = swap_data.get('issues') or {}
            allowance = issues.get('allowance') or {}
            target = allowance.get('spender')
        if not target:
            tx = swap_data.get('transaction') or {}
            target = tx.get('to')
        return target

    def _slippage_bps(self) -> int:
        """config 滑點是百分比（如 5.0）→ 0x v2 用 bps（500）。"""
        pct = float(self.slippage_percentage)
        return max(0, int(round(pct * 100)))

    def _log_quote_diagnostics(self, data: Dict, *, sell_amount: int) -> None:
        """報價異常時印出關鍵欄位，方便排查。"""
        issues = data.get("issues") or {}
        tx = data.get("transaction") or {}
        logger.error("   ── 0x 報價診斷 ──")
        logger.error(f"   liquidityAvailable: {data.get('liquidityAvailable')}")
        logger.error(f"   buyAmount: {data.get('buyAmount')}")
        logger.error(f"   sellAmount(req/resp): {sell_amount} / {data.get('sellAmount')}")
        logger.error(f"   allowanceTarget: {data.get('allowanceTarget')}")
        logger.error(f"   transaction.to: {tx.get('to')}")
        logger.error(f"   issues.allowance: {issues.get('allowance')}")
        logger.error(f"   issues.balance: {issues.get('balance')}")
        logger.error(f"   issues.simulationIncomplete: {issues.get('simulationIncomplete')}")
        logger.error(f"   zid: {data.get('zid')}")
        keys = sorted(data.keys()) if isinstance(data, dict) else []
        logger.error(f"   response keys: {keys}")

    def _quote_is_usable(self, data: Dict) -> bool:
        if not data:
            return False
        if data.get("liquidityAvailable") is False:
            return False
        if not data.get("buyAmount"):
            return False
        if not self._resolve_allowance_target(data):
            return False
        tx = data.get("transaction") or {}
        if not tx.get("to") or not tx.get("data"):
            return False
        return True

    async def get_0x_quote(self, token_in: str, token_out: str, amount: int) -> Optional[Dict]:
        """向 0x 取得報價 / 交易資料"""
        logger.info(f"🔍 獲取 0x 報價...")
        try:
            token_in = Web3.to_checksum_address(token_in)
            token_out = Web3.to_checksum_address(token_out)
            slippage_bps = self._slippage_bps()
            log_debug(
                f"   quote params: chainId={self.chain_id} sell={token_in} "
                f"buy={token_out} amount={amount} slippageBps={slippage_bps} taker={self.address}"
            )

            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://api.0x.org/swap/allowance-holder/quote",
                    params={
                        "chainId": str(self.chain_id),
                        "sellToken": token_in,
                        "buyToken": token_out,
                        "sellAmount": str(amount),
                        "taker": Web3.to_checksum_address(self.address),
                        "slippageBps": str(slippage_bps),
                    },
                    headers={
                        "0x-api-key": self.zx_api_key,
                        "0x-version": "v2",
                        "Accept": "application/json",
                    },
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    raw_text = await resp.text()
                    if resp.status != 200:
                        logger.error(f"   ❌ 報價失敗: HTTP {resp.status}")
                        logger.error(f"   body: {raw_text[:800]}")
                        return None
                    import json
                    try:
                        data = json.loads(raw_text)
                    except Exception:
                        logger.error(f"   ❌ 報價 JSON 解析失敗: {raw_text[:400]}")
                        return None

                    if not isinstance(data, dict):
                        logger.error(f"   ❌ 報價回應不是物件: {raw_text[:400]}")
                        return None

                    buy_amt = data.get("buyAmount")
                    liq = data.get("liquidityAvailable")
                    logger.info(
                        f"   ✅ 報價回應: buyAmount={buy_amt} liquidityAvailable={liq}"
                    )
                    if not self._quote_is_usable(data):
                        self._log_quote_diagnostics(data, sell_amount=amount)
                        return None
                    return data
        except Exception as e:
            logger.error(f"   ❌ 報價錯誤: {str(e)}")
            return None

    async def check_allowance(self, token_address: str, spender: str) -> int:
        try:
            contract = self.w3.eth.contract(
                address=Web3.to_checksum_address(token_address),
                abi=[{
                    "constant": True,
                    "inputs": [
                        {"name": "_owner", "type": "address"},
                        {"name": "_spender", "type": "address"},
                    ],
                    "name": "allowance",
                    "outputs": [{"name": "", "type": "uint256"}],
                    "type": "function",
                }],
            )
            return contract.functions.allowance(
                self.address, Web3.to_checksum_address(spender)
            ).call()
        except Exception as e:
            logger.error(f"   ❌ 檢查授權失敗: {str(e)}")
            return 0

    async def approve_token(self, token_address: str, spender: str, amount: int) -> Optional[str]:
        logger.info(f"💰 授權代幣...")
        try:
            contract = self.w3.eth.contract(
                address=Web3.to_checksum_address(token_address),
                abi=[{
                    "constant": False,
                    "inputs": [
                        {"name": "_spender", "type": "address"},
                        {"name": "_value", "type": "uint256"},
                    ],
                    "name": "approve",
                    "outputs": [{"name": "", "type": "bool"}],
                    "type": "function",
                }],
            )
            tx = contract.functions.approve(
                Web3.to_checksum_address(spender), amount
            ).build_transaction({
                'from': self.address,
                'nonce': self._get_pending_nonce(),
                'gas': 120000,
                'chainId': self.chain_id,
                **self._build_fee_params(),
            })
            signed_tx = self.w3.eth.account.sign_transaction(tx, self.private_key)
            tx_hash = self.w3.eth.send_raw_transaction(get_raw_transaction(signed_tx))
            logger.info(f"   ✅ 授權交易已發送: {tx_hash.hex()}")

            receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=self.tx_timeout)
            if receipt.get('status') != 1:
                logger.error(f"   ❌ 授權交易被 Reverted: {tx_hash.hex()}")
                return None
            logger.info(f"   ✅ 授權確認")
            return tx_hash.hex()
        except Exception as e:
            logger.error(f"   ❌ 授權失敗: {str(e)}")
            return None

    async def execute_swap(self, token_in: str, token_out: str, amount_in: int) -> Optional[str]:
        """執行完整交換：報價 → 授權 → 送單 → 等待確認"""
        try:
            logger.info(f"🔄 開始執行交換")
            log_debug(f"   賣出: {amount_in} wei")
            log_debug(f"   從: {token_in}")
            log_debug(f"   到: {token_out}")

            swap_data = await self.get_0x_quote(token_in, token_out, amount_in)
            if not swap_data:
                logger.error("❌ 無法獲取可用的交換報價（見上方 0x 診斷）")
                return None

            allowance_target = self._resolve_allowance_target(swap_data)
            if not allowance_target:
                logger.error("❌ 無法取得授權目標地址")
                self._log_quote_diagnostics(swap_data, sell_amount=amount_in)
                return None

            current_allowance = await self.check_allowance(token_in, allowance_target)
            if current_allowance < amount_in:
                logger.info(f"   需要授權，執行授權交易...")
                if not await self.approve_token(token_in, allowance_target, amount_in * 2):
                    logger.error("❌ 授權失敗，中止交換")
                    return None
                logger.info("   🔄 授權完成，重新取得最新報價...")
                swap_data = await self.get_0x_quote(token_in, token_out, amount_in)
                if not swap_data:
                    logger.error("❌ 重新報價失敗")
                    return None
            else:
                log_debug(f"   ✅ 已有足夠授權")

            tx_data = swap_data.get('transaction', {})
            if not tx_data.get('to') or not tx_data.get('data'):
                logger.error("❌ 交換資料缺少 to/data")
                return None

            quoted_gas = int(tx_data.get('gas') or 500000)
            gas_limit = max(int(quoted_gas * 1.25), quoted_gas + 50000)
            tx_dict = {
                'to': Web3.to_checksum_address(tx_data['to']),
                'from': self.address,
                'data': tx_data.get('data', '0x'),
                'value': int(tx_data.get('value', 0) or 0),
                'gas': gas_limit,
                'nonce': self._get_pending_nonce(),
                'chainId': self.chain_id,
                **self._build_fee_params(),
            }

            signed_tx = self.w3.eth.account.sign_transaction(tx_dict, self.private_key)
            logger.info(f"📤 發送交換交易...")
            tx_hash = self.w3.eth.send_raw_transaction(get_raw_transaction(signed_tx))
            logger.info(f"   ✅ 交易已發送: {tx_hash.hex()}")

            logger.info(f"⏳ 等待交易確認（最多 {self.tx_timeout}s）...")
            receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=self.tx_timeout)
            if receipt['status'] == 1:
                logger.info(f"🎉 交換成功！")
                logger.info(f"   區塊: {receipt['blockNumber']}")
                logger.info(f"   Gas 使用: {receipt['gasUsed']}")
                return tx_hash.hex()

            logger.error(f"❌ 交換失敗 - 交易被 Reverted")
            logger.error(f"   交易哈希: {tx_hash.hex()}")
            return None
        except Exception as e:
            logger.error(f"❌ 執行交換失敗: {str(e)}", exc_info=True)
            return None
