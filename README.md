# Web3 自動賣幣機器人

監控指定錢包收到的代幣，自動換成該鏈 Gas Token。  
**預設路由為 0x**（正式入口 `main.py`）；若 0x 找不到可成交路由，可改走獨立的 **OKX DEX** 備援（`main_okx.py`）。  
沒有轉帳到其他地址的功能。

## 快速開始（0x，建議日常使用）

```bash
python3 -m venv venv1
source venv1/bin/activate
pip install -U pip
pip install -r requirements.txt
cp .env.example .env   # 填入 PRIVATE_KEY / ZX_API_KEY
python3 main.py
```

需要 **Python 3.9+**（建議 3.10+）。依賴以 **web3.py 7.x** 為準；若從舊版升級請重建 venv 後再 `pip install -r requirements.txt`。

首次執行會引導設定各鏈 RPC（**強烈建議私人付費節點**；公開 RPC 會強制較低監控頻率，且易 429）。

## 何時改走 OKX

| 情況 | 建議 |
|------|------|
| 日常監控、多數代幣 | `python3 main.py`（0x） |
| 0x 報價 `liquidityAvailable: false`、長期無路由 | `python3 main_okx.py`（需 OKX API 三件套） |
| 只想測報價／手動執行一筆 | `test_swap.py`（0x）或 `test_okx_swap.py`（OKX） |

OKX 與 0x **程式分離**，互不影響；選單／監控／重試邏輯相同，只換交換執行器。

```bash
# .env 另填 OKX_API_KEY / OKX_SECRET_KEY / OKX_PASSPHRASE
python3 main_okx.py
# 或單筆測試：
python3 test_okx_swap.py --chain eth --token 0x...
python3 test_okx_swap.py --chain eth --token 0x... --execute
```

申請說明見 [OKX OnchainOS](https://web3.okx.com/zh-hant/onchainos/dev-docs/home/api-access-and-usage)。

## 主選單（main.py / main_okx.py 相同結構）

1. **單鏈監控** — 選一條鏈後啟動  
2. **多鏈監控** — 勾選多條鏈，並行監控轉入  
3. **交易設定** — 滑點、最小流動性、Gas、安全模式、失敗重試輪數等（`chains.local.toml` `[trade]`）  
4. **RPC 設定** — 各鏈 RPC、公私類型、監控間隔  

啟動前儀表板會顯示：錢包、交易摘要（含重試輪數）、各鏈 Native 餘額、RPC、頻率。  
Enter 開始；`s` 進入 RPC 設置。

## 環境變數（.env）

| 變數 | 說明 |
|------|------|
| `PRIVATE_KEY` | 錢包私鑰（必填） |
| `ZX_API_KEY` | 0x API Key（[dashboard.0x.org](https://dashboard.0x.org/)，`main.py` 必填） |
| `OKX_API_KEY` / `OKX_SECRET_KEY` / `OKX_PASSPHRASE` | OKX DEX（僅 `main_okx.py` / `test_okx_swap.py` 需要） |

鏈 RPC 與交易覆寫存在本地 `chains.local.toml`（gitignore）；公開候選來自 `utils/rpc.toml`。  
交易參數預設在 `config.py`，可用主選單覆寫。

## 架構

```
預設：main.py → auto_swap.py → swap_executor.py → 0x API
備援：main_okx.py → auto_swap_okx.py → okx_swap_executor.py → OKX DEX
```

監控：輪詢 `eth_getLogs`（Transfer `to` = 本錢包）；公開 RPC 失敗時可改 receipt 掃描。  
OKX 買入目標為原生佔位 `0xEeeee…`（`config.OKX_NATIVE_TOKEN`）；0x 路徑仍主要走各鏈 Wrapped Native。

## 支援鏈

Ethereum / BSC / Base / Optimism / Polygon（見 `utils/rpc.toml`）。

## 已知問題與建議

詳見 [CHANGELOG.md](./CHANGELOG.md)（1.3.0 / 1.4.0）：

1. **0x 回 `liquidityAvailable: False`** — 當下無路由；可重試、加大金額，或改走 **OKX**。  
2. **公開 RPC 不穩** — 改私人付費節點；BSC 預設 `bsc.blockrazor.xyz`。  
3. **只對「新轉入」觸發**；失敗後依設定重試 N 輪；重啟不會自動掃舊餘額。  
4. **OKX 小額／多跳** — ETH 主網極小額可能 `ERR_MATH_APPROX` 或 gas 相對金額過高。

0x 失敗時請看 log 中的 `── 0x 報價診斷 ──`；OKX 失敗會印模擬／revert 原因。

## 其他可執行檔

| 檔案 | 用途 |
|------|------|
| `main.py` | **預設入口**：0x 路由，互動式單/多鏈監控 |
| `main_okx.py` | **備援入口**：OKX 路由（0x 走不通時） |
| `auto_swap.py` / `auto_swap_okx.py` | 各路由監控核心 |
| `swap_executor.py` / `okx_swap_executor.py` | 0x / OKX 交換執行 |
| `test_swap.py` / `test_okx_swap.py` | 單筆報價／交換測試 |
| `sniper_sell.py` | 指定代幣狙擊（獨立，未接主選單） |

## 版本

見 [CHANGELOG.md](./CHANGELOG.md)（目前 **1.4.1**）。

## 免責

僅供學習研究，使用風險自負。
