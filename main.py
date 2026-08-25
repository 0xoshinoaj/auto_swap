#!/usr/bin/env python3
"""
互動式入口：單鏈 / 多鏈自動賣幣監控
使用方式:
    python3 main.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Dict, List, Optional, Tuple

from dotenv import load_dotenv
from eth_account import Account
from web3 import Web3

from auto_swap import run_bot, setup_logging
from chain_settings import (
    ChainLocalConfig,
    LocalSettings,
    apply_trade_to_config,
    default_trade_settings,
    is_url_in_public_list,
    load_local_settings,
    local_settings_exists,
    save_local_settings,
    sync_with_profiles,
)
from utils.console import (
    print_error,
    print_info,
    print_letter_option,
    print_separator,
    print_success,
    print_title,
    print_warn,
    prompt,
    prompt_choice,
)
from utils.rpc_profiles import (
    ChainProfile,
    load_chain_profiles,
    make_web3,
)

load_dotenv()
setup_logging()


def require_env() -> Tuple[str, str]:
    pk = os.getenv("PRIVATE_KEY", "").strip()
    zx = os.getenv("ZX_API_KEY", "").strip()
    if not pk:
        print_error("缺少 .env 的 PRIVATE_KEY")
        sys.exit(1)
    if not zx:
        print_error("缺少 .env 的 ZX_API_KEY（0x API Key）")
        sys.exit(1)
    try:
        Account.from_key(pk)
    except Exception as e:
        print_error(f"PRIVATE_KEY 無效: {e}")
        sys.exit(1)
    return pk, zx


def wallet_address(private_key: str) -> str:
    return Account.from_key(private_key).address


def ordered_keys(settings: LocalSettings, profiles: Dict[str, ChainProfile]) -> List[str]:
    keys = [k for k in profiles.keys() if k in settings.chains]
    for k in settings.chains:
        if k not in keys:
            keys.append(k)
    return keys


def configure_one_chain(
    key: str,
    chain_cfg: ChainLocalConfig,
    profile: Optional[ChainProfile],
    *,
    allow_skip_keep: bool = True,
) -> None:
    name = profile.name if profile else key
    print_separator()
    print_info(f"設定鏈: {name} ({key})")
    if profile and profile.urls:
        print(f"  公開預設 RPC: {profile.urls[0]}")
        print(f"  其他候選: {', '.join(profile.urls[1:3])}" + (" ..." if len(profile.urls) > 3 else ""))
    print(f"  目前: {chain_cfg.rpc_url or '(未設定)'} [{chain_cfg.rpc_type}]")

    print("  選項:")
    print("    1) 使用公開預設 RPC（低頻監控）")
    print("    2) 輸入私人付費 RPC URL（建議）")
    if allow_skip_keep:
        print("    3) 保持目前設定")
    choice = prompt_choice(
        "請選擇",
        {"1", "2", "3"} if allow_skip_keep else {"1", "2"},
        default="2",
    )

    if choice == "3":
        return
    if choice == "1":
        if not profile or not profile.urls:
            print_warn("沒有公開預設可用，請改選私人 RPC")
            choice = "2"
        else:
            chain_cfg.rpc_url = profile.urls[0]
            chain_cfg.rpc_type = "public"
            print_warn("已選公開 RPC：此鏈將使用較低監控頻率，易受 429 限制")
            return

    # private / custom URL
    while True:
        url = prompt("輸入 RPC URL", chain_cfg.rpc_url)
        if not url.startswith("http"):
            print_warn("URL 需以 http:// 或 https:// 開頭")
            continue
        chain_cfg.rpc_url = url
        break

    rpc_type = "private"
    if profile and is_url_in_public_list(url, profile):
        print_warn("此 URL 看起來是公開節點清單內的位址")
        rpc_type = prompt_choice("標示為 private 或 public", {"private", "public"}, "public")
    else:
        rpc_type = prompt_choice("標示為 private 或 public", {"private", "public"}, "private")
    chain_cfg.rpc_type = rpc_type

    ws = prompt("可選 WebSocket URL（可留空）", chain_cfg.ws_url)
    chain_cfg.ws_url = ws


def first_run_wizard(settings: LocalSettings, profiles: Dict[str, ChainProfile]) -> LocalSettings:
    print_title("首次設定 — 各鏈 RPC")
    print("建議使用私人付費 RPC，避免高頻輪詢被 rate-limit。")
    print("若使用公開 RPC，該鏈會自動降為較低監控頻率。")
    print()
    for key in ordered_keys(settings, profiles):
        configure_one_chain(key, settings.chains[key], profiles.get(key), allow_skip_keep=False)

    print_separator()
    settings.monitor_interval_private = int(
        prompt("私人 RPC 監控間隔（秒）", str(settings.monitor_interval_private))
    )
    settings.monitor_interval_public = int(
        prompt("公開 RPC 監控間隔（秒）", str(settings.monitor_interval_public))
    )
    save_local_settings(settings)
    print_success("已儲存設定到 chains.local.toml")
    return settings


def _prompt_float(label: str, current: float) -> float:
    raw = prompt(label, str(current))
    return float(raw)


def _prompt_int(label: str, current: int) -> int:
    raw = prompt(label, str(current))
    return int(raw)


def _prompt_bool(label: str, current: bool) -> bool:
    default = "y" if current else "n"
    raw = prompt(f"{label} (y/n)", default).strip().lower()
    if raw in ("y", "yes", "1", "true"):
        return True
    if raw in ("n", "no", "0", "false"):
        return False
    print_warn("無效輸入，保持原值")
    return current


def trade_settings_menu(settings: LocalSettings) -> LocalSettings:
    """編輯 auto_swap 交易參數，寫入 chains.local.toml [trade]。"""

    def _print_safe_mode_help() -> None:
        print("      開啟：黑白名單檢測 + Gas 超上限則跳過（非蜜罐/貔貅掃描）")
        print("      關閉：略過上述驗證；Gas 過高仍嘗試賣出（風險較高）")

    while True:
        t = settings.trade
        print_title("交易設定")
        print(f"  1) 滑點容忍度 (%): {t.swap_slippage}")
        print(f"  2) 最小流動性 (USD): {t.min_liquidity}")
        print(f"  3) Gas 倍數: {t.gas_multiplier}")
        print(f"  4) Gas 價格上限 (gwei): {t.max_gas_price}")
        print(f"  5) 安全模式: {'開啟' if t.safe_mode else '關閉'}")
        _print_safe_mode_help()
        print(f"  6) 重複檢測區塊數: {t.duplicate_check_blocks}")
        print(f"  7) 交易確認逾時 (秒): {t.tx_confirmation_timeout}")
        print(f"  8) 交換失敗重試輪數: {t.swap_retry_rounds}")
        print("      └ 失敗後於後續監控輪次再試；0=不重試")
        print_letter_option("a", "一次編輯全部")
        print_letter_option("r", "還原為 config.py 預設")
        print_letter_option("b", "返回主選單")
        choice = prompt("請選擇").lower()

        if choice == "b":
            save_local_settings(settings)
            apply_trade_to_config(settings.trade)
            return settings

        if choice == "r":
            settings.trade = default_trade_settings()
            save_local_settings(settings)
            apply_trade_to_config(settings.trade)
            print_success("已還原為 config.py 預設並儲存")
            continue

        try:
            if choice == "a":
                t.swap_slippage = _prompt_float("滑點容忍度 (%)", t.swap_slippage)
                t.min_liquidity = _prompt_float("最小流動性 (USD)", t.min_liquidity)
                t.gas_multiplier = _prompt_float("Gas 倍數", t.gas_multiplier)
                t.max_gas_price = _prompt_float("Gas 價格上限 (gwei)", t.max_gas_price)
                _print_safe_mode_help()
                t.safe_mode = _prompt_bool("安全模式", t.safe_mode)
                t.duplicate_check_blocks = _prompt_int(
                    "重複檢測區塊數", t.duplicate_check_blocks
                )
                t.tx_confirmation_timeout = _prompt_int(
                    "交易確認逾時 (秒)", t.tx_confirmation_timeout
                )
                t.swap_retry_rounds = _prompt_int(
                    "交換失敗重試輪數（0=不重試）", t.swap_retry_rounds
                )
            elif choice == "1":
                t.swap_slippage = _prompt_float("滑點容忍度 (%)", t.swap_slippage)
            elif choice == "2":
                t.min_liquidity = _prompt_float("最小流動性 (USD)", t.min_liquidity)
            elif choice == "3":
                t.gas_multiplier = _prompt_float("Gas 倍數", t.gas_multiplier)
            elif choice == "4":
                t.max_gas_price = _prompt_float("Gas 價格上限 (gwei)", t.max_gas_price)
            elif choice == "5":
                _print_safe_mode_help()
                t.safe_mode = _prompt_bool("安全模式", t.safe_mode)
            elif choice == "6":
                t.duplicate_check_blocks = _prompt_int(
                    "重複檢測區塊數", t.duplicate_check_blocks
                )
            elif choice == "7":
                t.tx_confirmation_timeout = _prompt_int(
                    "交易確認逾時 (秒)", t.tx_confirmation_timeout
                )
            elif choice == "8":
                t.swap_retry_rounds = _prompt_int(
                    "交換失敗重試輪數（0=不重試）", t.swap_retry_rounds
                )
            else:
                print_warn("無效選項")
                continue
        except ValueError:
            print_warn("數值格式錯誤，未變更")
            continue

        save_local_settings(settings)
        apply_trade_to_config(settings.trade)
        print_success("交易設定已儲存")


def settings_menu(settings: LocalSettings, profiles: Dict[str, ChainProfile]) -> LocalSettings:
    while True:
        print_title("RPC 設定")
        keys = ordered_keys(settings, profiles)
        for i, key in enumerate(keys, 1):
            c = settings.chains[key]
            name = profiles[key].name if key in profiles else key
            print(f"  {i}) {name}")
            print(f"      RPC: {c.rpc_url}")
            print(f"      類型: {c.rpc_type} | 間隔: {c.interval(settings.monitor_interval_private, settings.monitor_interval_public)}s")
        print_letter_option(
            "i",
            f"修改監控間隔（private={settings.monitor_interval_private}s / public={settings.monitor_interval_public}s）",
        )
        print_letter_option("p", "測試挑一條公開預設健康 RPC 寫入該鏈")
        print_letter_option("b", "返回主選單")
        choice = prompt("請選擇").lower()
        if choice == "b":
            save_local_settings(settings)
            return settings
        if choice == "i":
            settings.monitor_interval_private = int(
                prompt("私人 RPC 間隔（秒）", str(settings.monitor_interval_private))
            )
            settings.monitor_interval_public = int(
                prompt("公開 RPC 間隔（秒）", str(settings.monitor_interval_public))
            )
            save_local_settings(settings)
            print_success("間隔已更新")
            continue
        if choice == "p":
            # 用 pick_first_healthy 可選，這裡簡化：讓使用者選鏈後寫入公開預設
            for i, key in enumerate(keys, 1):
                name = profiles[key].name if key in profiles else key
                print(f"  {i}) {name}")
            idx = prompt("要套用公開預設的鏈編號")
            if not idx.isdigit() or not (1 <= int(idx) <= len(keys)):
                print_warn("無效編號")
                continue
            key = keys[int(idx) - 1]
            profile = profiles.get(key)
            if not profile or not profile.urls:
                print_warn("無公開預設")
                continue
            settings.chains[key].rpc_url = profile.urls[0]
            settings.chains[key].rpc_type = "public"
            save_local_settings(settings)
            print_warn(f"{key} 已改為公開預設，將使用低頻監控")
            continue
        if choice.isdigit() and 1 <= int(choice) <= len(keys):
            key = keys[int(choice) - 1]
            configure_one_chain(
                key, settings.chains[key], profiles.get(key), allow_skip_keep=True
            )
            save_local_settings(settings)
            print_success("已更新")
            continue
        print_warn("無效選項")


def select_single_chain(
    settings: LocalSettings, profiles: Dict[str, ChainProfile]
) -> Optional[List[str]]:
    print_title("單鏈監控 — 選擇鏈")
    keys = ordered_keys(settings, profiles)
    for i, key in enumerate(keys, 1):
        name = profiles[key].name if key in profiles else key
        c = settings.chains[key]
        print(f"  {i}) {name} [{c.rpc_type}]")
    print_letter_option("b", "返回")
    choice = prompt("請選擇編號").lower()
    if choice == "b":
        return None
    if not choice.isdigit() or not (1 <= int(choice) <= len(keys)):
        print_warn("無效編號")
        return None
    return [keys[int(choice) - 1]]


def select_multi_chains(
    settings: LocalSettings, profiles: Dict[str, ChainProfile]
) -> Optional[List[str]]:
    print_title("多鏈監控 — 勾選鏈")
    keys = ordered_keys(settings, profiles)
    selected = {k: False for k in keys}
    # 預設勾選 settings.enabled
    for k in keys:
        selected[k] = bool(settings.chains[k].enabled)

    while True:
        print_separator()
        for i, key in enumerate(keys, 1):
            name = profiles[key].name if key in profiles else key
            mark = "x" if selected[key] else " "
            c = settings.chains[key]
            print(f"  {i}) [{mark}] {name} ({c.rpc_type})")
        print_letter_option("a", "全選 / 全不選")
        print_letter_option("d", "完成勾選並執行")
        print_letter_option("b", "返回")
        choice = prompt("輸入編號切換勾選").lower()
        if choice == "b":
            return None
        if choice == "d":
            picked = [k for k, v in selected.items() if v]
            if not picked:
                print_warn("至少勾選一條鏈")
                continue
            for k in keys:
                settings.chains[k].enabled = selected[k]
            save_local_settings(settings)
            return picked
        if choice == "a":
            all_on = all(selected.values())
            for k in keys:
                selected[k] = not all_on
            continue
        if choice.isdigit() and 1 <= int(choice) <= len(keys):
            key = keys[int(choice) - 1]
            selected[key] = not selected[key]
            continue
        print_warn("無效選項")


def fetch_native_balance(
    private_key: str, rpc_url: str, profile: Optional[ChainProfile]
) -> str:
    try:
        if profile:
            w3 = make_web3(rpc_url, profile, timeout_seconds=8.0)
        else:
            w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 8}))
        if not w3.is_connected():
            return "連線失敗"
        addr = Account.from_key(private_key).address
        bal = w3.eth.get_balance(addr)
        eth = float(w3.from_wei(bal, "ether"))
        symbol = profile.native_symbol if profile else "NATIVE"
        return f"{eth:.6f} {symbol}"
    except Exception as e:
        return f"讀取失敗 ({e})"


def show_dashboard(
    private_key: str,
    mode: str,
    chain_keys: List[str],
    settings: LocalSettings,
    profiles: Dict[str, ChainProfile],
) -> str:
    """回傳 'go' 或 'settings'"""
    addr = wallet_address(private_key)
    t = settings.trade
    print_title("啟動前確認")
    print(f"  錢包地址: {addr}")
    print(f"  模式: {'單鏈' if mode == 'single' else '多鏈'}監控")
    print(
        f"  交易: 滑點 {t.swap_slippage}% | 最小流動性 ${t.min_liquidity:g} | "
        f"安全模式 {'開' if t.safe_mode else '關'} | 重試 {t.swap_retry_rounds} 輪"
    )
    print_separator()
    print("  監控鏈 / RPC / 頻率 / Native 餘額:")
    for key in chain_keys:
        c = settings.chains[key]
        profile = profiles.get(key)
        name = profile.name if profile else key
        interval = c.interval(
            settings.monitor_interval_private, settings.monitor_interval_public
        )
        bal = fetch_native_balance(private_key, c.rpc_url, profile)
        tag = "私人" if c.rpc_type == "private" else "公開"
        print(f"  • {name}")
        print(f"      RPC[{tag}]: {c.rpc_url}")
        print(f"      監控間隔: {interval}s")
        print(f"      Native: {bal}")
        if c.rpc_type == "public":
            print_warn("      公開 RPC 可能被 rate-limit（429）")
    print_separator()
    print("  Enter / 任意鍵（非 s）= 開始監控")
    print("  s = 進入 RPC 設置")
    choice = input("請確認: ").strip().lower()
    if choice == "s":
        return "settings"
    return "go"


async def start_monitors(
    private_key: str,
    chain_keys: List[str],
    settings: LocalSettings,
    profiles: Dict[str, ChainProfile],
) -> None:
    apply_trade_to_config(settings.trade)
    tasks = []
    for key in chain_keys:
        c = settings.chains[key]
        profile = profiles.get(key)
        if not c.rpc_url:
            print_error(f"{key} 未設定 RPC，跳過")
            continue
        if not config_has_wrapped(profile.chain_id if profile else None):
            print_warn(f"{key}: 未設定 Wrapped Native，swap 可能失敗")
        interval = c.interval(
            settings.monitor_interval_private, settings.monitor_interval_public
        )
        label = profile.name if profile else key
        chain_id = profile.chain_id if profile else 0
        poa = bool(profile.poa) if profile else False
        print_success(f"啟動 {label}（{interval}s / {c.rpc_type}）")
        tasks.append(
            run_bot(
                rpc_url=c.rpc_url,
                chain_id=chain_id,
                monitor_interval=interval,
                wss_url=c.ws_url or "",
                chain_label=label,
                private_key=private_key,
                poa=poa,
                rpc_fallbacks=list(profile.urls) if profile else None,
            )
        )
    if not tasks:
        print_error("沒有可啟動的鏈")
        return
    print_info("監控運行中，Ctrl+C 結束")
    await asyncio.gather(*tasks)


def config_has_wrapped(chain_id: Optional[int]) -> bool:
    import config as app_config
    if chain_id is None:
        return False
    return chain_id in app_config.WRAPPED_NATIVE_TOKENS


def main_menu() -> None:
    private_key, _ = require_env()
    profiles = load_chain_profiles()
    settings = load_local_settings()
    settings = sync_with_profiles(settings)
    apply_trade_to_config(settings.trade)

    if not local_settings_exists():
        settings = first_run_wizard(settings, profiles)

    while True:
        print_title("Auto Swap 主選單")
        print("  1) 單鏈監控")
        print("  2) 多鏈監控")
        print("  3) 交易設定")
        print("  4) RPC 設定")
        print_letter_option("q", "離開")
        choice = prompt("請選擇").lower()

        if choice == "q":
            print_info("再見")
            return
        if choice == "3":
            settings = trade_settings_menu(settings)
            continue
        if choice == "4":
            settings = settings_menu(settings, profiles)
            continue

        if choice == "1":
            picked = select_single_chain(settings, profiles)
            mode = "single"
        elif choice == "2":
            picked = select_multi_chains(settings, profiles)
            mode = "multi"
        else:
            print_warn("無效選項")
            continue

        if not picked:
            continue

        while True:
            action = show_dashboard(private_key, mode, picked, settings, profiles)
            if action == "settings":
                settings = settings_menu(settings, profiles)
                continue
            break

        try:
            asyncio.run(start_monitors(private_key, picked, settings, profiles))
        except KeyboardInterrupt:
            print()
            print_warn("已停止監控")
        return


if __name__ == "__main__":
    try:
        main_menu()
    except KeyboardInterrupt:
        print()
        print_warn("已取消")
