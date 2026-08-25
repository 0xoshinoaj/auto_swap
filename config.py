"""
配置文件 - 可調整參數集中管理
隱私資訊（私鑰、RPC、API Key）請放在 .env
"""

# ==================== 交易參數 ====================
SWAP_SLIPPAGE = 5.0          # 0x 滑點容忍度 (%)
MIN_LIQUIDITY = 3000         # 最小流動性 (USD)
GAS_MULTIPLIER = 1.3         # Gas 倍數（提高上鏈成功率）
MAX_GAS_PRICE = 500          # Gas 價格上限 (gwei)
MONITOR_INTERVAL = 10        # 輪詢間隔 (秒)
SAFE_MODE = True             # 安全模式
SWAP_RETRY_ROUNDS = 3        # 交換失敗後，後續監控輪次重試次數

# ==================== 日誌 ====================
LOG_DEBUG = False

# ==================== 重複檢測 ====================
# 同一代幣在多少個區塊內不重複處理
DUPLICATE_CHECK_BLOCKS = 3

# ==================== Wrapped Native ====================
WRAPPED_NATIVE_TOKENS = {
    1: "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",      # WETH Ethereum
    10: "0x4200000000000000000000000000000000000006",     # WETH Optimism
    56: "0xbb4CdB9CBd36B01bD1cbaEBF2De08d9173bc095c",     # WBNB BSC
    137: "0x0d500B1d8E8eF31E21C99d1Db9A6444d3ADf1270",    # WMATIC Polygon
    8453: "0x4200000000000000000000000000000000000006",    # WETH Base
}

# OKX DEX 用原生 Gas Token 佔位地址（比 WETH 更常被支援）
OKX_NATIVE_TOKEN = "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE"

# ==================== 黑白名單 ====================
DEFAULT_WHITELIST_TOKENS = []  # 空 = 允許全部
DEFAULT_BLACKLIST_TOKENS = [
    "0x0000000000000000000000000000000000000000",
]

# ==================== 功能開關 ====================
ENABLE_WEBSOCKET = False

# ==================== 交易確認 ====================
TX_CONFIRMATION_TIMEOUT = 300  # 秒
