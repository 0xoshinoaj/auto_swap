# Changelog

本專案版本與變更紀錄。日期以當地時間為準。

## [1.4.1] - 2026-08-25

### 變更
- 依賴升級：**web3 6.11 → 7.16**（`eth-account` 0.13、`eth-utils` 5.x），避免新環境 `pkg_resources` / 舊 setuptools 相容問題
- `utils/web3_compat.py`：統一 `to_hex0x`、`get_raw_transaction`（v7 `raw_transaction`；hexbytes 1.x 的 `.hex()` 無 `0x`）
- 監控／送單 log 與 WebSocket topic 改用 `to_hex0x`，避免訂閱／去重失效

### 安裝注意
```bash
pip install -r requirements.txt
# 若由舊 venv 升級，建議重建虛擬環境後再裝
```

## [1.4.0] - 2026-08-25

### 新增
- **OKX DEX 備援路徑**（與 0x 並行、互不影響）：
  - `main_okx.py` / `auto_swap_okx.py` / `okx_swap_executor.py` / `test_okx_swap.py`
  - 監控與選單邏輯同 `main.py`，交換改走 OKX Aggregator（買入 `OKX_NATIVE_TOKEN` = `0xEeeee…`）
- `.env` 可選：`OKX_API_KEY` / `OKX_SECRET_KEY` / `OKX_PASSPHRASE`（見 `.env.example`）
- OKX 送單前刷新報價 + `eth_call` 模擬；revert 時印出原因（如 `ERR_MATH_APPROX`）

### 變更 / 修復
- 修正 Ethereum WETH 地址打字錯誤（`…0e8e4…` → 正確 checksum `0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2`）

### 使用建議
- **預設仍走 `python3 main.py`（0x）**
- 當 0x 回 `liquidityAvailable: false` 或長期找不到路由時，可改 `python3 main_okx.py`（需先設定 OKX API）
- ETH 主網極小額（約數美元）可能 gas 偏高、或觸發 `ERR_MATH_APPROX`；大額／L2 較划算

### 已知問題與建議（實測）

| 現象 | 原因判斷 | 建議 |
|------|----------|------|
| 0x `liquidityAvailable: False` | 0x 當下無可用路由 | 改走 `main_okx.py`；或加大金額／稍後重試 |
| OKX `ERR_MATH_APPROX` revert | 常見於極小額／Curve 類路徑精度 | 提高賣出金額；送單前模擬已會擋下部分失敗 |
| OKX 多跳路徑 gas 高（數十萬 gas） | 聚合器拆單跨多池 | 小額在 ETH 主網不划算；可改 L2 或提高單筆金額 |
| 公開 RPC 429 / getLogs 被擋 | 公開節點限流 | 改用私人付費 RPC |

## [1.3.0] - 2026-08-25

### 新增
- 主選單拆分：**交易設定** / **RPC 設定**；交易參數持久化於 `chains.local.toml` `[trade]`
- 交換失敗後依監控輪次重試（`SWAP_RETRY_ROUNDS`，預設 3；可在交易設定調整）
- 0x 報價失敗診斷 log（`liquidityAvailable`、`zid`、`issues` 等）
- 字母選單項（`a)` `b)` `q)` 等）黃色提示；多鏈 `d) 完成勾選並執行`
- 安全模式選單說明（黑白名單 + Gas 上限；非蜜罐掃描）

### 變更 / 修復
- 監控：`scan_recent_blocks` 恢復；Transfer topics 過濾收款地址；getLogs lookback 上限 25
- getLogs 全失敗時改走 receipt 掃描備援
- `sellAmount` 改讀鏈上 wei，避免 Decimal/float 來回誤差
- 0x 滑點改送 `slippageBps`（v2）
- BSC 預設 RPC 改 `bsc.blockrazor.xyz`；移除不適合監控的 PublicNode 等節點（見 `utils/rpc.toml`）

### 已知問題與建議（實測）

| 現象 | 原因判斷 | 建議 |
|------|----------|------|
| 0x 回 `liquidityAvailable: False`，無 `buyAmount` | 0x 聚合當下找不到可成交路由（≠ DexScreener 池子深度） | 加大測試金額重試；手動用 Uniswap/1inch 對照；**可改走 OKX 備援（1.4.0）** |
| 公開 RPC 429 / `-32701` / usage limit | 公開節點限流或禁止無 address 的 getLogs | **改用私人付費 RPC**；公開僅低頻（45s）備援 |
| BSC `1rpc` 額度用盡 | 免費額度 | 使用 `bsc.blockrazor.xyz` 或私人節點 |
| 失敗後同一筆 Transfer 不重賣 | 設計為只對新轉入事件觸發 | 已加「失敗後 N 輪重試」；重啟不會自動掃既有餘額（可另做啟動補掃） |
| Ctrl+C 偶發 `Task exception was never retrieved` | asyncio 取消多鏈 task 時的噪音 | 不影響資金；之後可再優雅關閉 |

## [1.2.0] - 2026-08-25

### 新增
- 互動式入口 `main.py`：首次 RPC 精靈、單鏈/多鏈選單、設置頁、啟動前儀表板
- `chain_settings.py` + 本地 `chains.local.toml`（gitignore）持久化各鏈 RPC 與公私類型
- 公開 RPC 使用較低監控頻率；私人 RPC 可用較高頻率
- 多鏈並行監控（`asyncio.gather`）
- 預設 RPC 清單來自 `utils/rpc.toml` / `utils/rpc_profiles.py`

### 變更
- `.env` 正式只需 `PRIVATE_KEY` + `ZX_API_KEY`；鏈 RPC 改由 `main.py` 管理
- `auto_swap.py` / `swap_executor.py` 支援注入 `rpc_url`、`chain_id`、監控間隔、POA middleware
- `config.py` 補上 Optimism Wrapped Native

## [1.1.0] - 2026-08-25

### 精簡
- 移除未接線的 `aggregators/`（1inch / 0x 模組草稿 / Uniswap / OKX）
- 移除 `swap_executor_backup.py`、`swap_executor_okx.py`、`test_okx_swap.py`
- 精簡 `config.py`、`requirements.txt`、`.env.example`，只保留 0x 路徑所需項目
- 清理 `auto_swap.py` / `sniper_sell.py` 未使用設定與死邏輯

### 修復 / 強化
- `swap_executor.py`：跨鏈送單改為優先 EIP-1559，並套用 `GAS_MULTIPLIER`
- 授權後使用 pending nonce，並重新向 0x 取報價再送 swap
- 拉長交易確認等待（`TX_CONFIRMATION_TIMEOUT`）
- `auto_swap.py`：監控層直接略過目標 Gas Token（如 WETH），不再當成「發現新代幣」
- 移除誤導性的「交易已發送: \<待確認\>」假訊息

### 文件
- 重寫 `README.md`，對齊實際架構（僅 0x Swap API）
- 新增本 `CHANGELOG.md`

## [1.0.0] - 2025-10-29

### 新增
- 初版自動賣幣與流動性狙擊功能
- `auto_swap.py` / `sniper_sell.py` / `swap_executor.py`
- DexScreener 流動性檢查、WebSocket / 輪詢監控
- README 與基本設定檔
