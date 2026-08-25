#!/usr/bin/env python3
"""
OKX DEX Aggregator Swap 執行器（獨立於 0x 路徑）

API: GET https://web3.okx.com/api/v6/dex/aggregator/swap
文件: https://web3.okx.com/zh-hant/onchainos/dev-docs/trade/dex-swap

所需 .env:
  PRIVATE_KEY
  OKX_API_KEY（或 OKX_ACCESS_KEY）
  OKX_SECRET_KEY（或 OKX_API_SECRET）
  OKX_PASSPHRASE（或 OKX_ACCESS_PASSPHRASE）
  可選 OKX_PROJECT_ID → OK-ACCESS-PROJECT
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import aiohttp
from dotenv import load_dotenv
from web3 import Web3

import config
from swap_executor import get_raw_transaction

logger = logging.getLogger(__name__)
load_dotenv()

OKX_BASE = "https://web3.okx.com"
OKX_SWAP_PATH = "/api/v6/dex/aggregator/swap"


def _env_first(*keys: str) -> str:
    for k in keys:
        v = (os.getenv(k) or "").strip()
        if v:
            return v
    return ""


class OkxSwapExecutor:
    """透過 OKX OnchainOS DEX Aggregator 執行 EVM swap（不影響 0x SwapExecutor）。"""

    def __init__(
        self,
        chain_id: int,
        rpc_url: str,
        private_key: Optional[str] = None,
        slippage_percent: Optional[float] = None,
        poa: bool = False,
    ):
        self.chain_id = int(chain_id)
        self.chain_index = str(self.chain_id)
        self.rpc_url = rpc_url
        self.private_key = private_key or os.getenv("PRIVATE_KEY", "").strip()
        self.slippage_percent = float(
            slippage_percent
            if slippage_percent is not None
            else getattr(config, "SWAP_SLIPPAGE", 5.0)
        )

        self.api_key = _env_first("OKX_API_KEY", "OKX_ACCESS_KEY")
        self.secret_key = _env_first("OKX_SECRET_KEY", "OKX_API_SECRET", "OKX_ACCESS_SECRET")
        self.passphrase = _env_first("OKX_PASSPHRASE", "OKX_ACCESS_PASSPHRASE")
        self.project_id = _env_first("OKX_PROJECT_ID", "OKX_ACCESS_PROJECT")

        if not self.private_key:
            raise ValueError("缺少 PRIVATE_KEY")
        if not self.rpc_url:
            raise ValueError("缺少 rpc_url")
        if not self.api_key or not self.secret_key or not self.passphrase:
            raise ValueError(
                "缺少 OKX API 憑證：請在 .env 設定 OKX_API_KEY / OKX_SECRET_KEY / OKX_PASSPHRASE"
            )

        self.w3 = Web3(Web3.HTTPProvider(self.rpc_url, request_kwargs={"timeout": 30}))
        if poa:
            try:
                from utils.web3_compat import inject_poa

                inject_poa(self.w3)
            except Exception:
                pass
        self.account = self.w3.eth.account.from_key(self.private_key)
        self.address = self.account.address
        self.gas_multiplier = float(getattr(config, "GAS_MULTIPLIER", 1.2))
        self.tx_timeout = int(getattr(config, "TX_CONFIRMATION_TIMEOUT", 300))

        logger.info("✅ OkxSwapExecutor 初始化")
        logger.info(f"   錢包: {self.address}")
        logger.info(f"   鏈 ID / chainIndex: {self.chain_id}")

    # ---------- 認證 ----------
    @staticmethod
    def _timestamp() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def _sign(self, timestamp: str, method: str, request_path: str, body: str = "") -> str:
        prehash = f"{timestamp}{method.upper()}{request_path}{body}"
        digest = hmac.new(
            self.secret_key.encode("utf-8"),
            prehash.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return base64.b64encode(digest).decode("utf-8")

    def _headers(self, method: str, request_path: str, body: str = "") -> Dict[str, str]:
        ts = self._timestamp()
        headers = {
            "OK-ACCESS-KEY": self.api_key,
            "OK-ACCESS-SIGN": self._sign(ts, method, request_path, body),
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self.passphrase,
            "Content-Type": "application/json",
        }
        if self.project_id:
            headers["OK-ACCESS-PROJECT"] = self.project_id
        return headers

    # ---------- Gas / nonce（與 0x 執行器相同策略） ----------
    def _get_pending_nonce(self) -> int:
        return self.w3.eth.get_transaction_count(self.address, "pending")

    def _build_fee_params(self, okx_tx: Optional[Dict] = None) -> Dict[str, Any]:
        multiplier = self.gas_multiplier
        # 優先用本機 EIP-1559；OKX 回傳的 gasPrice 僅作 fallback 參考
        try:
            latest = self.w3.eth.get_block("latest")
            base_fee = latest.get("baseFeePerGas") if latest else None
            if base_fee is not None:
                try:
                    tip = int(self.w3.eth.max_priority_fee)
                except Exception:
                    tip = int(self.w3.to_wei(0.05, "gwei"))
                okx_tip = okx_tx.get("maxPriorityFeePerGas") if okx_tx else None
                if okx_tip:
                    tip = max(tip, int(okx_tip))
                tip = max(tip, int(self.w3.to_wei(0.01, "gwei")))
                max_priority = int(tip * multiplier)
                max_fee = int((int(base_fee) * 2 + tip) * multiplier)
                if max_fee < max_priority:
                    max_fee = max_priority
                return {
                    "type": 2,
                    "maxFeePerGas": max_fee,
                    "maxPriorityFeePerGas": max_priority,
                }
        except Exception as e:
            logger.debug(f"EIP-1559 估價失敗: {e}")

        gas_price = None
        if okx_tx and okx_tx.get("gasPrice"):
            gas_price = int(okx_tx["gasPrice"])
        if not gas_price:
            gas_price = int(self.w3.eth.gas_price)
        return {"gasPrice": int(gas_price * multiplier)}

    # ---------- 授權 ----------
    async def check_allowance(self, token_address: str, spender: str) -> int:
        contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(token_address),
            abi=[
                {
                    "constant": True,
                    "inputs": [
                        {"name": "_owner", "type": "address"},
                        {"name": "_spender", "type": "address"},
                    ],
                    "name": "allowance",
                    "outputs": [{"name": "", "type": "uint256"}],
                    "type": "function",
                }
            ],
        )
        return int(
            contract.functions.allowance(
                self.address, Web3.to_checksum_address(spender)
            ).call()
        )

    async def approve_token(self, token_address: str, spender: str, amount: int) -> Optional[str]:
        logger.info(f"💰 [OKX] 授權代幣 → {spender}")
        contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(token_address),
            abi=[
                {
                    "constant": False,
                    "inputs": [
                        {"name": "_spender", "type": "address"},
                        {"name": "_value", "type": "uint256"},
                    ],
                    "name": "approve",
                    "outputs": [{"name": "", "type": "bool"}],
                    "type": "function",
                }
            ],
        )
        tx = contract.functions.approve(
            Web3.to_checksum_address(spender), amount
        ).build_transaction(
            {
                "from": self.address,
                "nonce": self._get_pending_nonce(),
                "gas": 120000,
                "chainId": self.chain_id,
                **self._build_fee_params(),
            }
        )
        signed = self.w3.eth.account.sign_transaction(tx, self.private_key)
        tx_hash = self.w3.eth.send_raw_transaction(get_raw_transaction(signed))
        from utils.web3_compat import to_hex0x

        tx_hex = to_hex0x(tx_hash)
        logger.info(f"   ✅ 授權已發送: {tx_hex}")
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=self.tx_timeout)
        if receipt.get("status") != 1:
            logger.error(f"   ❌ 授權 reverted: {tx_hex}")
            return None
        logger.info("   ✅ 授權確認")
        return tx_hex

    @staticmethod
    def _parse_approve_spender(tx_obj: Dict) -> Optional[str]:
        """從 OKX signatureData 解析 approveContract（優先於 router to）。"""
        for item in tx_obj.get("signatureData") or []:
            try:
                if isinstance(item, str):
                    obj = json.loads(item)
                elif isinstance(item, dict):
                    obj = item
                else:
                    continue
                spender = obj.get("approveContract") or obj.get("spender")
                if spender:
                    return Web3.to_checksum_address(spender)
            except Exception:
                continue
        return None

    # ---------- Swap API ----------
    async def get_swap(
        self,
        token_in: str,
        token_out: str,
        amount: int,
        *,
        with_approve: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """呼叫 OKX /dex/aggregator/swap，回傳 data[0]（含 routerResult + tx）。"""
        token_in = Web3.to_checksum_address(token_in)
        token_out = Web3.to_checksum_address(token_out)
        params = {
            "chainIndex": self.chain_index,
            "amount": str(amount),
            "fromTokenAddress": token_in,
            "toTokenAddress": token_out,
            "slippagePercent": str(self.slippage_percent),
            "userWalletAddress": self.address,
            "swapMode": "exactIn",
        }
        if with_approve:
            params["approveTransaction"] = "true"
            params["approveAmount"] = str(amount)

        query = urlencode(params)
        request_path = f"{OKX_SWAP_PATH}?{query}"
        url = f"{OKX_BASE}{request_path}"
        headers = self._headers("GET", request_path)

        logger.info("🔍 [OKX] 獲取 swap 報價...")
        logger.info(
            f"   chainIndex={self.chain_index} amount={amount} "
            f"from={token_in} to={token_out} slippage={self.slippage_percent}%"
        )

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)
                ) as resp:
                    raw = await resp.text()
                    if resp.status != 200:
                        logger.error(f"   ❌ HTTP {resp.status}: {raw[:500]}")
                        return None
                    payload = json.loads(raw)
        except Exception as e:
            logger.error(f"   ❌ OKX 請求失敗: {e}")
            return None

        if str(payload.get("code")) != "0":
            logger.error(
                f"   ❌ OKX code={payload.get('code')} msg={payload.get('msg')} body={raw[:500]}"
            )
            return None

        data = payload.get("data") or []
        if not data:
            logger.error(f"   ❌ OKX data 為空: {raw[:500]}")
            return None

        item = data[0]
        rr = item.get("routerResult") or {}
        tx = item.get("tx") or {}
        logger.info(
            f"   ✅ OKX 報價: fromAmount={rr.get('fromTokenAmount')} "
            f"toAmount={rr.get('toTokenAmount')} "
            f"impact={rr.get('priceImpactPercent')}% "
            f"router={tx.get('to')}"
        )
        if rr.get("toToken"):
            logger.info(
                f"   toToken={rr['toToken'].get('tokenSymbol')} "
                f"honeyPot={rr['toToken'].get('isHoneyPot')}"
            )
        return item

    def _decode_revert_reason(self, data) -> str:
        """盡力解讀 revert 字串。"""
        try:
            if data is None:
                return ""
            if hasattr(data, "hex"):
                raw = data.hex()
            else:
                raw = str(data)
            if raw.startswith("0x"):
                raw = raw[2:]
            # Error(string) = 08c379a0 + offset + len + utf8
            if raw.startswith("08c379a0") and len(raw) >= 8 + 64 * 2:
                length = int(raw[8 + 64 : 8 + 128], 16)
                text_hex = raw[8 + 128 : 8 + 128 + length * 2]
                return bytes.fromhex(text_hex).decode("utf-8", errors="replace")
            return raw[:120]
        except Exception:
            return ""

    def _simulate_or_explain(self, tx_dict: Dict[str, Any]) -> Optional[str]:
        """送單前 eth_call；失敗則回傳原因字串。"""
        try:
            call_tx = {
                "from": tx_dict["from"],
                "to": tx_dict["to"],
                "data": tx_dict["data"],
                "value": tx_dict.get("value", 0),
            }
            self.w3.eth.call(call_tx)
            return None
        except Exception as e:
            msg = str(e)
            # web3 常把 reason 放在 exception args
            reason = ""
            if getattr(e, "args", None):
                for a in e.args:
                    if isinstance(a, str) and a:
                        reason = a
                        break
                    if isinstance(a, dict) and a.get("message"):
                        reason = a["message"]
                        break
            if "ERR_MATH_APPROX" in msg or "ERR_MATH_APPROX" in reason:
                return (
                    "ERR_MATH_APPROX（常見於金額過小數／Curve 類池子精度；"
                    "建議提高賣出金額後再試）"
                )
            return reason or msg

    async def execute_swap(
        self, token_in: str, token_out: str, amount_in: int
    ) -> Optional[str]:
        """報價 → 授權（若需要）→ 送單 → 等待確認。"""
        try:
            logger.info("🔄 [OKX] 開始執行交換")
            swap = await self.get_swap(token_in, token_out, amount_in, with_approve=True)
            if not swap:
                return None

            tx_obj = swap.get("tx") or {}
            if not tx_obj.get("to") or not tx_obj.get("data"):
                logger.error("❌ OKX 回應缺少 tx.to / tx.data")
                logger.error(f"   tx keys: {list(tx_obj.keys())}")
                return None

            spender = self._parse_approve_spender(tx_obj) or tx_obj.get("to")
            if spender:
                allowance = await self.check_allowance(token_in, spender)
                if allowance < amount_in:
                    logger.info(f"   需要授權 spender={spender}")
                    if not await self.approve_token(token_in, spender, amount_in * 2):
                        return None
                    # 授權後重新取最新 calldata
                    swap = await self.get_swap(
                        token_in, token_out, amount_in, with_approve=False
                    )
                    if not swap:
                        return None
                    tx_obj = swap.get("tx") or {}
                    if not tx_obj.get("to") or not tx_obj.get("data"):
                        logger.error("❌ 重新報價後缺少 tx")
                        return None
                else:
                    logger.info("   ✅ 授權額度足夠")

            # 送單前再拉一次最新報價，降低過期 calldata / 滑點 revert
            swap = await self.get_swap(token_in, token_out, amount_in, with_approve=False)
            if not swap:
                return None
            tx_obj = swap.get("tx") or {}
            if not tx_obj.get("to") or not tx_obj.get("data"):
                logger.error("❌ 送單前刷新報價失敗")
                return None

            quoted_gas = int(tx_obj.get("gas") or 500000)
            gas_limit = max(int(quoted_gas * 1.25), quoted_gas + 50000)
            tx_dict = {
                "to": Web3.to_checksum_address(tx_obj["to"]),
                "from": self.address,
                "data": tx_obj.get("data", "0x"),
                "value": int(tx_obj.get("value", 0) or 0),
                "gas": gas_limit,
                "nonce": self._get_pending_nonce(),
                "chainId": self.chain_id,
                **self._build_fee_params(tx_obj),
            }

            sim_err = self._simulate_or_explain(tx_dict)
            if sim_err:
                logger.error(f"❌ [OKX] 送單前模擬失敗: {sim_err}")
                return None

            signed = self.w3.eth.account.sign_transaction(tx_dict, self.private_key)
            logger.info("📤 [OKX] 發送交換交易...")
            tx_hash = self.w3.eth.send_raw_transaction(get_raw_transaction(signed))
            from utils.web3_compat import to_hex0x

            tx_hex = to_hex0x(tx_hash)
            logger.info(f"   ✅ 已發送: {tx_hex}")
            logger.info(f"⏳ 等待確認（最多 {self.tx_timeout}s）...")
            receipt = self.w3.eth.wait_for_transaction_receipt(
                tx_hash, timeout=self.tx_timeout
            )
            if receipt["status"] == 1:
                logger.info("🎉 [OKX] 交換成功！")
                logger.info(f"   區塊: {receipt['blockNumber']} gasUsed={receipt['gasUsed']}")
                return tx_hex
            logger.error(f"❌ [OKX] 交易 reverted: {tx_hex}")
            # 嘗試還原原因
            try:
                self.w3.eth.call(
                    {
                        "from": tx_dict["from"],
                        "to": tx_dict["to"],
                        "data": tx_dict["data"],
                        "value": tx_dict.get("value", 0),
                    },
                    receipt["blockNumber"] - 1,
                )
            except Exception as e:
                logger.error(f"   revert 原因: {e}")
            logger.error(
                f"   gasUsed={receipt['gasUsed']}/{tx_dict['gas']} "
                f"(非 OOG 表示合約邏輯失敗，常見小額 ERR_MATH_APPROX)"
            )
            return None
        except Exception as e:
            logger.error(f"❌ [OKX] 執行失敗: {e}", exc_info=True)
            return None
