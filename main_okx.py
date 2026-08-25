#!/usr/bin/env python3
"""
OKX 路由版互動入口（獨立於 main.py / 0x）

  python3 main_okx.py

選單與 RPC／交易設定與 main.py 共用 chains.local.toml；
監控啟動後走 auto_swap_okx.run_bot_okx。
"""

from __future__ import annotations

import asyncio
import os
import sys
from typing import List

from dotenv import load_dotenv

import main as main_0x
from auto_swap_okx import run_bot_okx, setup_logging
from chain_settings import (
    apply_trade_to_config,
    load_local_settings,
    local_settings_exists,
    sync_with_profiles,
)
from utils.console import (
    print_error,
    print_info,
    print_success,
    print_title,
    print_warn,
    prompt,
    print_letter_option,
)
from utils.rpc_profiles import load_chain_profiles

load_dotenv()
setup_logging()


def require_env_okx():
    pk = os.getenv("PRIVATE_KEY", "").strip()
    if not pk:
        print_error("缺少 .env 的 PRIVATE_KEY")
        sys.exit(1)
    key = (os.getenv("OKX_API_KEY") or os.getenv("OKX_ACCESS_KEY") or "").strip()
    secret = (
        os.getenv("OKX_SECRET_KEY")
        or os.getenv("OKX_API_SECRET")
        or os.getenv("OKX_ACCESS_SECRET")
        or ""
    ).strip()
    phrase = (
        os.getenv("OKX_PASSPHRASE") or os.getenv("OKX_ACCESS_PASSPHRASE") or ""
    ).strip()
    if not key or not secret or not phrase:
        print_error(
            "缺少 OKX 憑證：請在 .env 設定 OKX_API_KEY / OKX_SECRET_KEY / OKX_PASSPHRASE"
        )
        sys.exit(1)
    try:
        from eth_account import Account

        Account.from_key(pk)
    except Exception as e:
        print_error(f"PRIVATE_KEY 無效: {e}")
        sys.exit(1)
    return pk


async def start_monitors_okx(
    private_key: str,
    chain_keys: List[str],
    settings,
    profiles,
) -> None:
    apply_trade_to_config(settings.trade)
    tasks = []
    for key in chain_keys:
        c = settings.chains[key]
        profile = profiles.get(key)
        if not c.rpc_url:
            print_error(f"{key} 未設定 RPC，跳過")
            continue
        interval = c.interval(
            settings.monitor_interval_private, settings.monitor_interval_public
        )
        label = profile.name if profile else key
        chain_id = profile.chain_id if profile else 0
        poa = bool(profile.poa) if profile else False
        print_success(f"[OKX] 啟動 {label}（{interval}s / {c.rpc_type}）")
        tasks.append(
            run_bot_okx(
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
    print_info("OKX 監控運行中，Ctrl+C 結束")
    await asyncio.gather(*tasks)


def main_menu_okx() -> None:
    private_key = require_env_okx()
    profiles = load_chain_profiles()
    settings = load_local_settings()
    settings = sync_with_profiles(settings)
    apply_trade_to_config(settings.trade)

    if not local_settings_exists():
        settings = main_0x.first_run_wizard(settings, profiles)

    while True:
        print_title("Auto Swap（OKX 路由）主選單")
        print("  ※ 監控邏輯同 main.py，交換走 OKX DEX（非 0x）")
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
            settings = main_0x.trade_settings_menu(settings)
            continue
        if choice == "4":
            settings = main_0x.settings_menu(settings, profiles)
            continue

        if choice == "1":
            picked = main_0x.select_single_chain(settings, profiles)
            mode = "single"
        elif choice == "2":
            picked = main_0x.select_multi_chains(settings, profiles)
            mode = "multi"
        else:
            print_warn("無效選項")
            continue

        if not picked:
            continue

        while True:
            action = main_0x.show_dashboard(
                private_key, mode, picked, settings, profiles
            )
            if action == "settings":
                settings = main_0x.settings_menu(settings, profiles)
                continue
            break

        # 儀表板補一行路由說明
        print_info("路由: OKX DEX → 原生 Gas (0xEeee…)")

        try:
            asyncio.run(
                start_monitors_okx(private_key, picked, settings, profiles)
            )
        except KeyboardInterrupt:
            print()
            print_warn("已停止監控")
        return


if __name__ == "__main__":
    try:
        main_menu_okx()
    except KeyboardInterrupt:
        print()
        print_warn("已取消")
