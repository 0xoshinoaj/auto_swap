# Web3 自動賣幣機器人

監控指定錢包收到的代幣，透過 **0x Swap API** 自動換成該鏈 Gas Token（WETH / WBNB / WMATIC 等）。  
正式入口為互動式 `main.py`（單鏈 / 多鏈並行）。沒有轉帳到其他地址的功能。

## 快速開始

```bash
python3 -m venv venv1
source venv1/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 填入 PRIVATE_KEY / ZX_API_KEY
python3 main.py
```

首次執行會引導設定各鏈 RPC（**強烈建議私人付費節點**；公開 RPC 會強制較低監控頻率，且易 429）。

## 主選單

1. **單鏈監控** — 選一條鏈後啟動  
2. **多鏈監控** — 勾選多條鏈，並行監控轉入  
3. **交易設定** — 滑點、最小流動性、Gas、安全模式、失敗重試輪數等（`chains.local.toml` `[trade]`）  
4. **RPC 設定** — 各鏈 RPC、公私類型、監控間隔  

啟動前儀表板會顯示：錢包、交易摘要（含重試輪數）、各鏈 Native 餘額、RPC、頻率。  
Enter 開始；`s` 進入 RPC 設置。

## 環境變數（.env）

| 變數 | 說明 |
|------|------|
| `PRIVATE_KEY` | 錢包私鑰 |
| `ZX_API_KEY` | 0x API Key（[dashboard.0x.org](https://dashboard.0x.org/)） |

鏈 RPC 與交易覆寫存在本地 `chains.local.toml`（gitignore）；公開候選來自 `utils/rpc.toml`。  
交易參數預設在 `config.py`，可用主選單覆寫。

## 架構

```
main.py（選鏈 / 交易與 RPC 設定）
   ↓
auto_swap.run_bot × N（可並行；失敗可 N 輪重試）
   ↓
swap_executor.py → 0x API → 簽名送鏈
```

監控：輪詢 `eth_getLogs`（Transfer `to` = 本錢包）；公開 RPC 失敗時可改 receipt 掃描。

## 支援鏈

Ethereum / BSC / Base / Optimism / Polygon（見 `utils/rpc.toml`）。

## 已知問題與建議

實測常見狀況（詳見 [CHANGELOG.md](./CHANGELOG.md) 1.3.0）：

1. **0x 回 `liquidityAvailable: False`**  
   - 意義：0x 聚合**當下**找不到可成交路由（與 DexScreener「池子很大」不是同一件事）。  
   - 建議：稍後重試／加大金額；用 Uniswap、1inch 手動對照；必要時加第二聚合器或改報價買 native ETH。

2. **公開 RPC 不穩（429、getLogs 被擋、額度用盡）**  
   - 建議：各鏈改私人付費 RPC；公開僅作低頻備援。BSC 預設已改較可用的 `bsc.blockrazor.xyz`。

3. **只對「新轉入」觸發；失敗後會依設定重試 N 輪**  
   - 重啟程式不會自動把錢包裡舊餘額再賣一遍（尚未做啟動補掃）。

失敗時請看 log 中的 `── 0x 報價診斷 ──`（含 `zid`、`liquidityAvailable`）。

## 其他可執行檔

| 檔案 | 用途 |
|------|------|
| `main.py` | **建議入口**：互動式單/多鏈監控 |
| `auto_swap.py` | 舊式直接啟動（需 .env RPC，或由 main 呼叫） |
| `sniper_sell.py` | 指定代幣狙擊（獨立執行，未接主選單） |
| `test_swap.py` | 測試 0x 報價 / 交換 |

## 版本

見 [CHANGELOG.md](./CHANGELOG.md)（目前 **1.3.0**）。

## 免責

僅供學習研究，使用風險自負。
