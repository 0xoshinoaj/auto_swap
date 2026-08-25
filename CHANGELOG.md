# Changelog

本專案版本與變更紀錄。日期以當地時間為準。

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
| 0x 回 `liquidityAvailable: False`，無 `buyAmount` | 0x 聚合當下找不到可成交路由（≠ DexScreener 池子深度） | 加大測試金額重試；手動用 Uniswap/1inch 對照；長期可加第二聚合器或改買 native ETH（`0xEeee…`）備援 |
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
