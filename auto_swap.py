"""
自動賣幣機器人 - 安全第一版本
目的：自動將收到的代幣換成原生 Gas Token (ETH/BNB 等)
特性：WebSocket + 輪詢混合監聽、多層安全檢查、低延遲

使用方式:
    python3 auto_swap.py
"""

import os
import logging
from web3 import Web3
from web3.contract import Contract
from dotenv import load_dotenv
from typing import Dict, List, Optional, Set, Tuple
import asyncio
from decimal import Decimal
import aiohttp
import time
import config
from swap_executor import SwapExecutor
import json
try:
    import websockets
except ImportError:
    websockets = None

# 配置日誌
def setup_logging():
    """根據配置設置日誌級別"""
    log_debug = getattr(config, 'LOG_DEBUG', False)
    
    if log_debug:
        # 詳細模式：顯示 DEBUG 及以上所有信息
        level = logging.DEBUG
        format_str = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    else:
        # 簡約模式：只顯示 INFO 及以上
        level = logging.INFO
        format_str = '%(message)s'
    
    logging.basicConfig(
        level=level,
        format=format_str,
        force=True  # 強制覆蓋已有配置
    )

setup_logging()
logger = logging.getLogger(__name__)

# ==================== 日誌輔助函數 ====================
def log_debug(msg: str):
    """僅在 DEBUG 模式下輸出"""
    if config.LOG_DEBUG:
        logger.info(msg)
    else:
        logger.debug(msg)

# ==================== 配置管理 ====================
class Config:
    """配置管理類 — 可注入 rpc / chain / interval（供 main.py 多鏈使用）"""
    def __init__(
        self,
        rpc_url: Optional[str] = None,
        chain_id: Optional[int] = None,
        wss_url: Optional[str] = None,
        monitor_interval: Optional[int] = None,
        private_key: Optional[str] = None,
        chain_label: str = "",
        poa: bool = False,
        rpc_fallbacks: Optional[List[str]] = None,
    ):
        load_dotenv()
        self.private_key = private_key or os.getenv('PRIVATE_KEY')
        self.rpc_url = rpc_url or os.getenv('RPC_URL')
        self.wss_url = wss_url if wss_url is not None else os.getenv('WS_RPC_URL', '')
        self.chain_label = chain_label
        self.poa = poa
        self.rpc_fallbacks = list(rpc_fallbacks or [])

        if not self.rpc_url:
            raise ValueError("❌ 缺少 RPC_URL（請用 main.py 設定鏈，或在 .env 填 RPC_URL）")
        if not self.private_key:
            raise ValueError("❌ 缺少 PRIVATE_KEY")

        if chain_id is not None:
            self.chain_id = int(chain_id)
        else:
            try:
                w3 = Web3(Web3.HTTPProvider(self.rpc_url))
                self.chain_id = w3.eth.chain_id
                logger.info(f"✅ 从 RPC 自动获取 Chain ID: {self.chain_id}")
            except Exception:
                self.chain_id = int(os.getenv('CHAIN_ID', '8453'))
                logger.warning(f"⚠️ 无法从 RPC 获取 Chain ID，使用配置值: {self.chain_id}")

        self.min_liquidity_usd = config.MIN_LIQUIDITY
        self.max_gas_price_gwei = config.MAX_GAS_PRICE
        self.monitor_interval = (
            monitor_interval if monitor_interval is not None else config.MONITOR_INTERVAL
        )
        self.safe_mode = config.SAFE_MODE
        self.DUPLICATE_CHECK_BLOCKS = config.DUPLICATE_CHECK_BLOCKS
        self.swap_retry_rounds = int(getattr(config, "SWAP_RETRY_ROUNDS", 3))

        self.blacklist_tokens = set(
            addr.lower() for addr in config.DEFAULT_BLACKLIST_TOKENS
        )
        self.whitelist_tokens = set(
            addr.lower() for addr in config.DEFAULT_WHITELIST_TOKENS
        )

    def log_prefix(self) -> str:
        return f"[{self.chain_label}] " if self.chain_label else ""


# ==================== Web3 連接管理 ====================
class Web3Manager:
    """Web3 連接和錢包管理"""
    def __init__(self, config: Config):
        self.config = config
        self.w3 = Web3(Web3.HTTPProvider(config.rpc_url))
        if getattr(config, 'poa', False):
            try:
                from utils.web3_compat import inject_poa
                inject_poa(self.w3)
            except Exception:
                pass
        self.account = self.w3.eth.account.from_key(config.private_key)
        self.address = self.account.address
        logger.info(f"{config.log_prefix()}✅ Web3 連接成功: {self.address}")
        
    def get_balance(self, token_address: Optional[str] = None) -> Decimal:
        """獲取餘額 (原生幣或 ERC20)"""
        if token_address is None:
            balance = self.w3.eth.get_balance(self.address)
            return Decimal(self.w3.from_wei(balance, 'ether'))
        else:
            contract = self.w3.eth.contract(
                address=Web3.to_checksum_address(token_address),
                abi=self._get_erc20_abi()
            )
            balance = contract.functions.balanceOf(self.address).call()
            decimals = contract.functions.decimals().call()
            return Decimal(balance) / Decimal(10 ** decimals)

    def get_balance_wei(self, token_address: str) -> int:
        """ERC20 餘額（最小單位 wei），避免 Decimal/float 來回造成 sellAmount 誤差。"""
        contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(token_address),
            abi=self._get_erc20_abi(),
        )
        return int(contract.functions.balanceOf(self.address).call())
    
    def _get_erc20_abi(self) -> List:
        """基本 ERC20 ABI"""
        return [
            {
                "constant": True,
                "inputs": [{"name": "_owner", "type": "address"}],
                "name": "balanceOf",
                "outputs": [{"name": "balance", "type": "uint256"}],
                "type": "function"
            },
            {
                "constant": True,
                "inputs": [],
                "name": "decimals",
                "outputs": [{"name": "", "type": "uint8"}],
                "type": "function"
            },
            {
                "constant": True,
                "inputs": [],
                "name": "totalSupply",
                "outputs": [{"name": "", "type": "uint256"}],
                "type": "function"
            },
            {
                "constant": False,
                "inputs": [
                    {"name": "_spender", "type": "address"},
                    {"name": "_value", "type": "uint256"}
                ],
                "name": "approve",
                "outputs": [{"name": "", "type": "bool"}],
                "type": "function"
            }
        ]
    
    def get_contract(self, token_address: str) -> Contract:
        """獲取合約實例"""
        return self.w3.eth.contract(
            address=Web3.to_checksum_address(token_address),
            abi=self._get_erc20_abi()
        )

# ==================== 安全檢查器 ====================
class SecurityChecker:
    """代幣安全檢查模組"""
    def __init__(self, config: Config, w3_manager: Web3Manager):
        self.config = config
        self.w3_manager = w3_manager
        self.checked_tokens: Dict[str, Dict] = {}  # 緩存檢查結果
        
    def is_in_whitelist(self, token_address: str) -> bool:
        """檢查是否在白名單中"""
        token_addr = token_address.lower()
        if not self.config.whitelist_tokens:
            return True  # 如果沒有白名單，則所有代幣通過
        return token_addr in self.config.whitelist_tokens
    
    def is_in_blacklist(self, token_address: str) -> bool:
        """檢查是否在黑名單中"""
        token_addr = token_address.lower()
        return token_addr in self.config.blacklist_tokens
    
    async def validate_token(self, token_address: str) -> Tuple[bool, str]:
        """
        全面驗證代幣安全性
        返回: (是否安全, 原因)
        """
        token_addr = token_address.lower()
        
        # 1. 檢查黑名單
        if self.is_in_blacklist(token_address):
            logger.warning(f"🚫 代幣在黑名單中: {token_address}")
            return False, "Token in blacklist"
        
        # 2. 檢查白名單（如果白名單存在）
        if not self.is_in_whitelist(token_address):
            logger.warning(f"🚫 代幣不在白名單中: {token_address}")
            return False, "Token not in whitelist"
        
        # 3. 檢查合約有效性
        if not self.w3_manager.w3.is_address(token_address):
            logger.error(f"❌ 無效地址: {token_address}")
            return False, "Invalid token address"
        
        try:
            # 4. 嘗試讀取基本信息（檢查合約是否有效）
            contract = self.w3_manager.get_contract(token_address)
            decimals = contract.functions.decimals().call()
            total_supply = contract.functions.totalSupply().call()
            
            if total_supply == 0:
                logger.warning(f"⚠️  代幣供應量為 0: {token_address}")
                return False, "Zero total supply"
            
            logger.info(f"✅ 代幣有效: {token_address} (decimals={decimals})")
            return True, "Token valid"
            
        except Exception as e:
            logger.error(f"❌ 驗證代幣失敗 {token_address}: {str(e)}")
            return False, f"Contract error: {str(e)}"
    
    async def check_gas_price(self) -> Tuple[bool, float]:
        """
        檢查當前 Gas 價格是否在可接受範圍
        返回: (是否接受, gas價格 gwei)
        """
        try:
            gas_price_wei = self.w3_manager.w3.eth.gas_price
            gas_price_gwei = self.w3_manager.w3.from_wei(gas_price_wei, 'gwei')
            
            if gas_price_gwei > self.config.max_gas_price_gwei:
                logger.warning(f"⚠️  Gas 價格過高: {gas_price_gwei} gwei (上限: {self.config.max_gas_price_gwei})")
                return False, gas_price_gwei
            
            logger.info(f"✅ Gas 價格正常: {gas_price_gwei} gwei")
            return True, gas_price_gwei
            
        except Exception as e:
            logger.error(f"❌ 無法獲取 Gas 價格: {str(e)}")
            return False, 0.0

# ==================== 代幣監控 ====================
class TokenMonitor:
    """
    監控錢包收到的新代幣
    使用 WebSocket + 輪詢混合方案
    """
    def __init__(self, config: Config, w3_manager: Web3Manager):
        self.config = config
        self.w3_manager = w3_manager
        self.known_tokens: Set[str] = set()
        self.processed_events: Set[Tuple[str, str]] = set()  # (token_address, tx_hash) 組合，防止同一轉入事件重複處理
        self.token_last_block: Dict[str, int] = {}  # 記錄代幣最後一次出現的區塊（用於區塊冷卻檢查）
        self.last_block_scanned = 0
        self.ws_connected = False
        # 注意：參數名 config 會遮蔽模組 import config，故直接從模組取值
        import config as app_config
        self.wrapped_native_token = app_config.WRAPPED_NATIVE_TOKENS.get(
            self.config.chain_id, ""
        ).lower()
        self.scan_count = 0

    def _format_monitor_status(self) -> str:
        """單行監控狀態（掃描次數 + 更新時間）"""
        from datetime import datetime
        prefix = self.config.log_prefix()
        updated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return (
            f"{prefix}🖥️ 監控中 | 第 {self.scan_count} 次掃描 | "
            f"更新時間 {updated} | 已追蹤 {len(self.known_tokens)} 個代幣"
        )

    def _collect_transfer_tokens(
        self, logs, my_address_l: str, new_tokens: List[str], prefix: str
    ) -> None:
        """從 Transfer logs 抽出轉入本錢包的代幣。"""
        for log in logs:
            tx_hash = log["transactionHash"].hex()
            if not tx_hash.startswith("0x"):
                tx_hash = "0x" + tx_hash

            if (log["address"].lower(), tx_hash) in self.processed_events:
                continue

            if len(log["topics"]) < 3:
                continue

            to_raw = log["topics"][2]
            to_hex = to_raw.hex() if hasattr(to_raw, "hex") else str(to_raw)
            to_address = "0x" + to_hex[-40:].lower()
            if to_address != my_address_l:
                continue

            token_address = log["address"].lower()
            block_number = log["blockNumber"]

            if self.wrapped_native_token and token_address == self.wrapped_native_token:
                continue

            if token_address in self.token_last_block:
                last_block = self.token_last_block[token_address]
                if block_number - last_block < self.config.DUPLICATE_CHECK_BLOCKS:
                    continue

            if token_address not in self.known_tokens:
                self.known_tokens.add(token_address)

            self.token_last_block[token_address] = block_number
            self.processed_events.add((token_address, tx_hash))
            new_tokens.append(Web3.to_checksum_address(token_address))
            logger.info(
                f"{prefix}🔍 發現新代幣: {token_address} (區塊 {block_number})"
            )

    def _scan_via_receipts(
        self,
        w3: Web3,
        start_block: int,
        end_block: int,
        event_topic: str,
        my_address_l: str,
    ) -> list:
        """getLogs 被擋時：逐塊讀 receipt，過濾轉入本錢包的 Transfer。較慢但相容公開 RPC。"""
        # 公開 RPC 負擔大，最多掃最近幾塊
        start_block = max(start_block, end_block - 5)
        matched = []
        for bn in range(start_block, end_block + 1):
            block = w3.eth.get_block(bn, full_transactions=False)
            for tx_hash in block.transactions:
                try:
                    receipt = w3.eth.get_transaction_receipt(tx_hash)
                except Exception:
                    continue
                for log in receipt.logs:
                    if len(log.get("topics") or []) < 3:
                        continue
                    t0 = log["topics"][0]
                    t0_hex = t0.hex() if hasattr(t0, "hex") else str(t0)
                    if not t0_hex.startswith("0x"):
                        t0_hex = "0x" + t0_hex
                    if t0_hex.lower() != event_topic.lower():
                        continue
                    to_raw = log["topics"][2]
                    to_hex = to_raw.hex() if hasattr(to_raw, "hex") else str(to_raw)
                    to_address = "0x" + to_hex[-40:].lower()
                    if to_address == my_address_l:
                        matched.append(log)
        return matched

    async def scan_recent_blocks(self, num_blocks: int = 100) -> List[str]:
        """掃描最近的 N 個區塊找尋「轉入本錢包」的 Transfer 事件"""
        new_tokens = []
        prefix = self.config.log_prefix()

        try:
            current_block = self.w3_manager.w3.eth.block_number
            # 限制掃描範圍：多數公開 RPC 限制 getLogs 區塊區間（常為 25）
            lookback = max(3, min(int(num_blocks), 25))
            start_block = max(current_block - lookback, self.last_block_scanned + 1)
            if start_block > current_block:
                return new_tokens

            # Transfer(address indexed from, address indexed to, uint256 value)
            event_signature = Web3.keccak(text="Transfer(address,address,uint256)")
            event_topic = Web3.to_hex(event_signature)

            my_address = Web3.to_checksum_address(self.w3_manager.address)
            # topics[2] = to，需 32-byte padded
            to_topic = "0x" + my_address.lower().replace("0x", "").zfill(64)
            my_address_l = my_address.lower()

            # 必須帶入收款地址 topics：多數公開 RPC 禁止「全鏈無條件 getLogs」
            filter_params = {
                "fromBlock": start_block,
                "toBlock": current_block,
                "topics": [event_topic, None, to_topic],
            }

            logs = None
            last_err = None
            candidate_urls = [self.config.rpc_url] + [
                u for u in getattr(self.config, "rpc_fallbacks", []) or []
                if u and u != self.config.rpc_url
            ]
            for url in candidate_urls:
                try:
                    if url == self.config.rpc_url:
                        w3 = self.w3_manager.w3
                    else:
                        w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 20}))
                        if getattr(self.config, "poa", False):
                            from utils.web3_compat import inject_poa
                            inject_poa(w3)
                    logs = w3.eth.get_logs(filter_params)
                    if url != self.config.rpc_url:
                        logger.warning(f"{prefix}⚠️ 主 RPC 不支援 getLogs，改用備援: {url}")
                    break
                except Exception as e:
                    last_err = e
                    continue

            if logs is None:
                # 最後手段：用主連線掃 receipt（不依賴 eth_getLogs）
                logger.warning(
                    f"{prefix}⚠️ 所有 RPC 的 getLogs 皆失敗，改用 receipt 掃描"
                    f"（較慢；建議換私人 RPC）: {last_err}"
                )
                logs = self._scan_via_receipts(
                    self.w3_manager.w3,
                    start_block,
                    current_block,
                    event_topic,
                    my_address_l,
                )

            self._collect_transfer_tokens(logs, my_address_l, new_tokens, prefix)
            self.last_block_scanned = current_block

        except Exception as e:
            msg = str(e)
            logger.error(f"{prefix}❌ 掃描區塊失敗: {msg}")
            if "address" in msg.lower() or "-32701" in msg or "dedicated full node" in msg.lower():
                logger.error(
                    f"{prefix}   提示：公開 RPC 常限制 getLogs；請在 main.py 設置改用私人付費 RPC"
                )

        return new_tokens

    async def monitor_loop_polling(self, callback, on_round_end=None):
        """輪詢模式監控（備用方案）"""
        prefix = self.config.log_prefix()
        logger.info(f"{prefix}🖥️ 啟動輪詢監控...")
        retry_count = 0
        max_retries = 5

        while True:
            try:
                self.scan_count += 1

                # 掃描最近區塊找新代幣
                new_tokens = await self.scan_recent_blocks(
                    num_blocks=self.config.monitor_interval
                )

                # 每次掃描都更新一行狀態，方便確認還在跑、最近更新時間
                logger.info(self._format_monitor_status())

                if new_tokens:
                    logger.info(f"\n{'='*60}")
                    logger.info(f"{prefix}🎉 發現 {len(new_tokens)} 個新代幣！")
                    logger.info(f"{'='*60}\n")

                    for token in new_tokens:
                        try:
                            logger.info(f"{prefix}⚡ 正在處理: {token}")
                            await callback(token)
                        except Exception as e:
                            logger.error(f"{prefix}❌ 處理代幣失敗 {token}: {str(e)}")

                if on_round_end:
                    await on_round_end()

                retry_count = 0
                await asyncio.sleep(self.config.monitor_interval)

            except Exception as e:
                retry_count += 1
                logger.error(f"{prefix}❌ 輪詢出錯 (重試 {retry_count}/{max_retries}): {str(e)}")

                if retry_count >= max_retries:
                    logger.error(f"{prefix}❌ 輪詢失敗次數過多，重啟...")
                    retry_count = 0
                    await asyncio.sleep(10)
                else:
                    await asyncio.sleep(5)
    
    async def monitor_loop_websocket(self, callback):
        """WebSocket 模式監控（實時監聽）"""
        if not websockets:
            logger.warning("⚠️  websockets 庫未安裝，降級為輪詢模式")
            await self.monitor_loop_polling(callback)
            return
        
        if not self.config.wss_url:
            logger.warning("⚠️  WSS_URL 未配置，降級為輪詢模式")
            await self.monitor_loop_polling(callback)
            return
        
        logger.info("📡 啟動 WebSocket 監控...")
        retry_count = 0
        max_retries = 5
        heartbeat_interval = 30
        last_heartbeat = 0
        
        while True:
            try:
                async with websockets.connect(self.config.wss_url) as ws:
                    self.ws_connected = True
                    logger.info("✅ WebSocket 連接成功")
                    retry_count = 0
                    
                    # 訂閱 Transfer 事件
                    event_signature = Web3.keccak(text="Transfer(address,address,uint256)").hex()
                    my_address = Web3.to_checksum_address(self.w3_manager.address)
                    
                    # 構建訂閱請求
                    subscribe_msg = {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "eth_subscribe",
                        "params": [
                            "logs",
                            {
                                "topics": [event_signature],  # Transfer 事件簽名
                                "address": None  # 監聽所有合約的 Transfer
                            }
                        ]
                    }
                    
                    await ws.send(json.dumps(subscribe_msg))
                    subscription_id = None
                    
                    # 接收消息
                    while True:
                        try:
                            message = await asyncio.wait_for(ws.recv(), timeout=60)
                            data = json.loads(message)
                            
                            # 處理訂閱確認
                            if data.get("method") == "eth_subscription" and data.get("params"):
                                result = data["params"].get("result")
                                if result and isinstance(result, dict):
                                    log_data = result
                                    
                                    # 檢查是否發送到我們的地址
                                    if len(log_data.get('topics', [])) >= 3:
                                        to_address = log_data['topics'][2]
                                        # 補全為 checksum 地址
                                        to_address_str = '0x' + to_address[-40:].lower()
                                        
                                        if to_address_str.lower() == my_address.lower():
                                            token_address = log_data['address'].lower()
                                            tx_hash = log_data.get('transactionHash', '')
                                            block_number = int(log_data.get('blockNumber', '0x0'), 16)

                                            # 跳過目標 Gas Token（例如 WETH/WBNB），避免無意義地重複提示
                                            if self.wrapped_native_token and token_address == self.wrapped_native_token:
                                                continue
                                            
                                            # 防重複檢查
                                            if (token_address, tx_hash) in self.processed_events:
                                                continue
                                            
                                            # 檢查冷卻期
                                            if token_address in self.token_last_block:
                                                last_block = self.token_last_block[token_address]
                                                if block_number - last_block < self.config.DUPLICATE_CHECK_BLOCKS:
                                                    log_debug(f"⏭️ 代幣 {token_address} 最近已檢測過，跳過")
                                                    continue
                                            
                                            # 新代幣或冷卻期已過的重新轉入
                                            if token_address not in self.known_tokens:
                                                self.known_tokens.add(token_address)
                                            
                                            self.token_last_block[token_address] = block_number
                                            self.processed_events.add((token_address, tx_hash))
                                            
                                            logger.info(f"\n{'='*60}")
                                            logger.info(f"🎉 發現新代幣！")
                                            logger.info(f"{'='*60}\n")
                                            logger.info(f"⚡ 正在處理: {Web3.to_checksum_address(token_address)}")
                                            
                                            try:
                                                await callback(Web3.to_checksum_address(token_address))
                                            except Exception as e:
                                                logger.error(f"❌ 處理代幣失敗: {str(e)}")
                            
                            # 心跳
                            current_time = time.time()
                            if current_time - last_heartbeat >= heartbeat_interval:
                                self.scan_count += 1
                                logger.info(self._format_monitor_status())
                                last_heartbeat = current_time
                                
                        except asyncio.TimeoutError:
                            # 心跳超時，保持連接
                            current_time = time.time()
                            if current_time - last_heartbeat >= heartbeat_interval:
                                self.scan_count += 1
                                logger.info(self._format_monitor_status())
                                last_heartbeat = current_time
                            continue
                        except Exception as e:
                            log_debug(f"⚠️  WebSocket 消息處理出錯: {str(e)}")
                            break
                    
            except Exception as e:
                retry_count += 1
                self.ws_connected = False
                logger.error(f"❌ WebSocket 連接失敗 (重試 {retry_count}/{max_retries}): {str(e)}")
                
                if retry_count >= max_retries:
                    logger.error("❌ WebSocket 失敗次數過多，降級為輪詢模式...")
                    await self.monitor_loop_polling(callback)
                    return
                else:
                    await asyncio.sleep(5)
    
    async def start_monitoring(self, callback, on_round_end=None):
        """啟動監控"""
        logger.info("🚀 開始監控代幣...")
        
        # 根據配置選擇監控方式
        if config.ENABLE_WEBSOCKET:
            await self.monitor_loop_websocket(callback)
        else:
            await self.monitor_loop_polling(callback, on_round_end=on_round_end)

# ==================== 流動性檢查 ====================
class LiquidityChecker:
    """檢查代幣是否有足夠的流動性"""
    def __init__(self, config: Config, w3_manager: Web3Manager):
        self.config = config
        self.w3_manager = w3_manager
        
    async def check_liquidity_dexscreener(self, token_address: str) -> Dict:
        """使用 DexScreener API 檢查流動性"""
        try:
            # 邊界情況檢查：零地址不應該被查詢
            if token_address.lower() == '0x0000000000000000000000000000000000000000':
                logger.warning(f"⚠️ 零地址不是有效代幣: {token_address}")
                return {'has_liquidity': False, 'liquidity_usd': 0}
            
            # 邊界情況檢查：地址長度必須正確
            if not token_address.startswith('0x') or len(token_address) != 42:
                logger.warning(f"⚠️ 無效地址長度: {token_address}")
                return {'has_liquidity': False, 'liquidity_usd': 0}
            
            async with aiohttp.ClientSession() as session:
                url = f"https://api.dexscreener.com/latest/dex/tokens/{token_address}"
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        pairs = data.get('pairs', [])
                        
                        if not pairs:
                            return {'has_liquidity': False, 'liquidity_usd': 0}
                        
                        # 使用流動性最高的交易對
                        best_pair = max(pairs, key=lambda x: float(x.get('liquidity', {}).get('usd', 0)))
                        liquidity_usd = float(best_pair.get('liquidity', {}).get('usd', 0))
                        
                        return {
                            'has_liquidity': liquidity_usd > 0,
                            'liquidity_usd': liquidity_usd,
                            'best_pair': best_pair.get('pairAddress'),
                            'dex': best_pair.get('dexId'),
                            'price_usd': float(best_pair.get('priceUsd', 0))
                        }
        except Exception as e:
            logger.error(f"❌ DexScreener API 錯誤: {str(e)}")
        
        return {'has_liquidity': False, 'liquidity_usd': 0}
        
    async def check_liquidity(self, token_address: str) -> Dict:
        """檢查代幣流動性"""
        result = await self.check_liquidity_dexscreener(token_address)
        
        log_debug(f"💧 流動性檢查: {token_address}")
        log_debug(f"   - 流動性 USD: ${result['liquidity_usd']:.2f}")
        log_debug(f"   - DEX: {result.get('dex', 'N/A')}")
        
        return result
    
    def is_tradeable(self, liquidity_info: Dict) -> bool:
        """判斷是否可交易"""
        return (
            liquidity_info['has_liquidity'] and 
            liquidity_info['liquidity_usd'] >= self.config.min_liquidity_usd
        )

# ==================== 主要業務邏輯 ====================
class AutoSellBot:
    """自動賣幣機器人主類"""
    def __init__(self, bot_config: Optional[Config] = None):
        self.config = bot_config or Config()
        self.w3_manager = Web3Manager(self.config)
        self.security_checker = SecurityChecker(self.config, self.w3_manager)
        self.monitor = TokenMonitor(self.config, self.w3_manager)
        self.liquidity_checker = LiquidityChecker(self.config, self.w3_manager)
        self.swap_executor = SwapExecutor(
            chain_id=self.config.chain_id,
            rpc_url=self.config.rpc_url,
            private_key=self.config.private_key,
            poa=getattr(self.config, 'poa', False),
        )
        # token_lower -> {"left": 剩餘輪數, "eligible_after": 從此 scan_count 之後才可重試}
        self.retry_queue: Dict[str, Dict[str, int]] = {}
        prefix = self.config.log_prefix()
        logger.info(f"{prefix}🤖 Bot 初始化完成")
        logger.info(f"{prefix}   - 錢包: {self.w3_manager.address}")
        logger.info(f"{prefix}   - 鏈 ID: {self.config.chain_id}")
        logger.info(f"{prefix}   - 最小流動性: ${self.config.min_liquidity_usd}")
        logger.info(f"{prefix}   - 監控間隔: {self.config.monitor_interval}s")
        logger.info(f"{prefix}   - 安全模式: {'✅ 啟用' if self.config.safe_mode else '❌ 禁用'}")
        logger.info(f"{prefix}   - 交換失敗重試輪數: {self.config.swap_retry_rounds}")
    
    def _get_wrapped_native_token(self) -> str:
        """獲取原生幣的 Wrapped 版本地址"""
        wrapped = config.WRAPPED_NATIVE_TOKENS.get(self.config.chain_id)
        if not wrapped:
            logger.warning(f"⚠️ 未知的鏈 ID: {self.config.chain_id}，使用預設 WETH")
            wrapped = config.WRAPPED_NATIVE_TOKENS[1]
        return wrapped

    def _schedule_retry(self, token_address: str) -> None:
        key = token_address.lower()
        rounds = max(0, int(self.config.swap_retry_rounds))
        if rounds <= 0:
            return
        if key not in self.retry_queue:
            # 本輪剛失敗 → 下一輪掃描才重試
            self.retry_queue[key] = {
                "left": rounds,
                "eligible_after": int(self.monitor.scan_count),
            }
            prefix = self.config.log_prefix()
            logger.info(
                f"{prefix}🔁 已排入重試佇列: {token_address}（後續最多 {rounds} 輪）"
            )

    async def on_new_token(self, token_address: str) -> None:
        """新發現代幣：處理後依結果決定是否排入重試。"""
        ok = await self.process_token(token_address)
        if ok:
            self.retry_queue.pop(token_address.lower(), None)
        else:
            self._schedule_retry(token_address)

    async def process_retry_queue(self) -> None:
        """每輪掃描結束後：對「已到下一輪」的失敗代幣再試一次。"""
        if not self.retry_queue:
            return
        prefix = self.config.log_prefix()
        scan_n = int(self.monitor.scan_count)
        for key, meta in list(self.retry_queue.items()):
            left = int(meta.get("left", 0))
            eligible_after = int(meta.get("eligible_after", 0))
            if scan_n <= eligible_after:
                continue
            token = Web3.to_checksum_address(key)
            logger.info(f"{prefix}🔁 重試交換: {token}（剩餘 {left} 輪）")
            try:
                ok = await self.process_token(token)
            except Exception as e:
                logger.error(f"{prefix}❌ 重試處理失敗 {token}: {e}")
                ok = False
            if ok:
                self.retry_queue.pop(key, None)
                logger.info(f"{prefix}✅ 重試成功，移出佇列: {token}")
                continue
            remaining = left - 1
            if remaining <= 0:
                self.retry_queue.pop(key, None)
                logger.warning(f"{prefix}⏹️ 重試次數用盡，放棄: {token}")
            else:
                self.retry_queue[key] = {
                    "left": remaining,
                    "eligible_after": scan_n,  # 再下一輪才試
                }
    
    async def process_token(self, token_address: str) -> bool:
        """
        處理單個代幣的完整流程 - 直接交換成原生 Gas Token。
        回傳 True=完成/無需再試；False=失敗、可排入後續輪次重試。
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"🔍 開始處理代幣: {token_address}")
        logger.info(f"{'='*60}")
        
        try:
            # 0. 檢查是否是目標 Gas Token（跳過自己）
            native_token = self._get_wrapped_native_token()
            if token_address.lower() == native_token.lower():
                log_debug(f"   ⏭️  代幣本身就是目標 Gas Token，跳過")
                return True
            
            # 1. 安全驗證
            if self.config.safe_mode:
                log_debug("▶ 步驟 1/4: 安全驗證中...")
                is_safe, reason = await self.security_checker.validate_token(token_address)
                if not is_safe:
                    logger.warning(f"   🚫 代幣驗證失敗: {reason}")
                    return False
                logger.info(f"▶ 步驟 1/4: 安全驗證中...")
                logger.info(f"   ✅ 代幣驗證通過")
            
            # 2. 檢查餘額（獲取全部代幣）
            log_debug("▶ 步驟 2/4: 檢查餘額...")
            balance = self.w3_manager.get_balance(token_address)
            if balance <= 0:
                logger.warning(f"   ❌ 餘額為 0，跳過")
                return True  # 已無幣，不必重試
            
            logger.info("▶ 步驟 2/4: 檢查餘額...")
            logger.info(f"   ✅ 代幣餘額: {balance}")
            
            # 3. 檢查 Gas 價格
            log_debug("▶ 步驟 3/4: 檢查 Gas 價格...")
            gas_ok, gas_price = await self.security_checker.check_gas_price()
            if not gas_ok and self.config.safe_mode:
                logger.warning(f"   ⚠️  Gas 價格過高: {gas_price} gwei，跳過交換")
                return False
            logger.info("▶ 步驟 3/4: 檢查 Gas 價格...")
            logger.info(f"   ✅ Gas 價格: {gas_price:.2f} gwei")
            
            # 4. 檢查流動性
            log_debug("▶ 步驟 4/4: 檢查流動性...")
            liquidity_info = await self.liquidity_checker.check_liquidity(token_address)
            if not self.liquidity_checker.is_tradeable(liquidity_info):
                logger.warning(f"   ❌ 流動性不足: ${liquidity_info['liquidity_usd']:.2f}")
                return False
            
            logger.info("▶ 步驟 4/4: 檢查流動性...")
            logger.info(f"   ✅ 流動性充足: ${liquidity_info['liquidity_usd']:,.2f}")
            
            # 5. 執行交換: 代幣 → 原生 Gas Token (WETH/WBNB 等)
            log_debug("▶ 步驟 5/4: 執行交換...")
            native_token = self._get_wrapped_native_token()

            amount_wei = self.w3_manager.get_balance_wei(token_address)
            if amount_wei <= 0:
                logger.warning(f"   ❌ 餘額為 0（wei），跳過")
                return True

            log_debug(f"   準備交換:")
            log_debug(f"     從: {token_address}")
            log_debug(f"     到: {native_token}")
            log_debug(f"     數量: {balance} 個代幣 ({amount_wei} wei)")

            logger.info("▶ 步驟 5/4: 執行交換...")
            logger.info(f"   sellAmount(wei): {amount_wei}")

            # 調用 SwapExecutor 執行交換
            tx_hash = await self.swap_executor.execute_swap(
                token_in=token_address,
                token_out=native_token,
                amount_in=amount_wei
            )
            
            if tx_hash:
                logger.info(f"   ✅ 交換完成: {tx_hash}")
                return True
            logger.warning(f"   ⚠️  交換失敗")
            return False
                
        except Exception as e:
            logger.error(f"❌ 處理失敗: {str(e)}", exc_info=True)
            return False
    
    async def run(self):
        """啟動機器人"""
        prefix = self.config.log_prefix()
        logger.info(f"{prefix}🚀 啟動自動賣幣機器人...")
        await self.monitor.start_monitoring(
            self.on_new_token,
            on_round_end=self.process_retry_queue,
        )


async def run_bot(
    rpc_url: str,
    chain_id: int,
    monitor_interval: int,
    wss_url: str = "",
    chain_label: str = "",
    private_key: Optional[str] = None,
    poa: bool = False,
    rpc_fallbacks: Optional[List[str]] = None,
) -> None:
    """供 main.py 呼叫：以指定鏈設定啟動監控。"""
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
    bot = AutoSellBot(bot_config)
    await bot.run()


# ==================== 主程序 ====================
async def main():
    logger.info("提示：建議使用 python3 main.py 進行互動式單鏈/多鏈監控")
    bot = AutoSellBot()
    await bot.run()

if __name__ == "__main__":
    asyncio.run(main())
