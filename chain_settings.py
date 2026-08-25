"""
本地鏈設定：讀寫 chains.local.toml，預設來自 utils/rpc.toml。
交易參數預設來自 config.py，可覆寫於 [trade] 段。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib

import config as app_config
from utils.rpc_profiles import (
    DEFAULT_RPC_TOML_PATH,
    ChainProfile,
    load_chain_profiles,
)

LOCAL_SETTINGS_PATH = Path(__file__).resolve().parent / "chains.local.toml"

DEFAULT_INTERVAL_PRIVATE = 10
DEFAULT_INTERVAL_PUBLIC = 45

# 鎖定 config.py 載入時的預設（避免 apply_trade_to_config 後無法還原）
_CFG_SWAP_SLIPPAGE = float(app_config.SWAP_SLIPPAGE)
_CFG_MIN_LIQUIDITY = float(app_config.MIN_LIQUIDITY)
_CFG_GAS_MULTIPLIER = float(app_config.GAS_MULTIPLIER)
_CFG_MAX_GAS_PRICE = float(app_config.MAX_GAS_PRICE)
_CFG_SAFE_MODE = bool(app_config.SAFE_MODE)
_CFG_DUPLICATE_CHECK_BLOCKS = int(app_config.DUPLICATE_CHECK_BLOCKS)
_CFG_TX_CONFIRMATION_TIMEOUT = int(app_config.TX_CONFIRMATION_TIMEOUT)
_CFG_SWAP_RETRY_ROUNDS = int(getattr(app_config, "SWAP_RETRY_ROUNDS", 3))


@dataclass
class TradeSettings:
    """auto_swap / SwapExecutor 交易參數（本地可覆寫 config.py）。"""

    swap_slippage: float = _CFG_SWAP_SLIPPAGE
    min_liquidity: float = _CFG_MIN_LIQUIDITY
    gas_multiplier: float = _CFG_GAS_MULTIPLIER
    max_gas_price: float = _CFG_MAX_GAS_PRICE
    safe_mode: bool = _CFG_SAFE_MODE
    duplicate_check_blocks: int = _CFG_DUPLICATE_CHECK_BLOCKS
    tx_confirmation_timeout: int = _CFG_TX_CONFIRMATION_TIMEOUT
    swap_retry_rounds: int = _CFG_SWAP_RETRY_ROUNDS


def default_trade_settings() -> TradeSettings:
    return TradeSettings(
        swap_slippage=_CFG_SWAP_SLIPPAGE,
        min_liquidity=_CFG_MIN_LIQUIDITY,
        gas_multiplier=_CFG_GAS_MULTIPLIER,
        max_gas_price=_CFG_MAX_GAS_PRICE,
        safe_mode=_CFG_SAFE_MODE,
        duplicate_check_blocks=_CFG_DUPLICATE_CHECK_BLOCKS,
        tx_confirmation_timeout=_CFG_TX_CONFIRMATION_TIMEOUT,
        swap_retry_rounds=_CFG_SWAP_RETRY_ROUNDS,
    )


def apply_trade_to_config(trade: TradeSettings) -> None:
    """把本地交易設定寫回 config 模組，供 Config / SwapExecutor 讀取。"""
    app_config.SWAP_SLIPPAGE = float(trade.swap_slippage)
    app_config.MIN_LIQUIDITY = float(trade.min_liquidity)
    app_config.GAS_MULTIPLIER = float(trade.gas_multiplier)
    app_config.MAX_GAS_PRICE = float(trade.max_gas_price)
    app_config.SAFE_MODE = bool(trade.safe_mode)
    app_config.DUPLICATE_CHECK_BLOCKS = int(trade.duplicate_check_blocks)
    app_config.TX_CONFIRMATION_TIMEOUT = int(trade.tx_confirmation_timeout)
    app_config.SWAP_RETRY_ROUNDS = int(trade.swap_retry_rounds)


def _parse_trade_section(raw: dict) -> TradeSettings:
    base = default_trade_settings()
    section = raw.get("trade") or {}
    if not isinstance(section, dict):
        return base

    if "swap_slippage" in section:
        base.swap_slippage = float(section["swap_slippage"])
    if "min_liquidity" in section:
        base.min_liquidity = float(section["min_liquidity"])
    if "gas_multiplier" in section:
        base.gas_multiplier = float(section["gas_multiplier"])
    if "max_gas_price" in section:
        base.max_gas_price = float(section["max_gas_price"])
    if "safe_mode" in section:
        base.safe_mode = bool(section["safe_mode"])
    if "duplicate_check_blocks" in section:
        base.duplicate_check_blocks = int(section["duplicate_check_blocks"])
    if "tx_confirmation_timeout" in section:
        base.tx_confirmation_timeout = int(section["tx_confirmation_timeout"])
    if "swap_retry_rounds" in section:
        base.swap_retry_rounds = int(section["swap_retry_rounds"])
    return base


@dataclass
class ChainLocalConfig:
    key: str
    rpc_url: str
    rpc_type: str = "public"  # private | public
    ws_url: str = ""
    enabled: bool = False

    def interval(self, private_s: int, public_s: int) -> int:
        return private_s if self.rpc_type == "private" else public_s


@dataclass
class LocalSettings:
    monitor_interval_private: int = DEFAULT_INTERVAL_PRIVATE
    monitor_interval_public: int = DEFAULT_INTERVAL_PUBLIC
    trade: TradeSettings = field(default_factory=default_trade_settings)
    chains: Dict[str, ChainLocalConfig] = field(default_factory=dict)

    def get_chain(self, key: str) -> Optional[ChainLocalConfig]:
        return self.chains.get(key)


def local_settings_exists(path: Path = LOCAL_SETTINGS_PATH) -> bool:
    return path.is_file()


def is_url_in_public_list(url: str, profile: ChainProfile) -> bool:
    u = (url or "").strip().rstrip("/")
    for candidate in profile.urls:
        if candidate.strip().rstrip("/") == u:
            return True
    return False


def build_default_local_settings(
    rpc_toml: str = DEFAULT_RPC_TOML_PATH,
) -> LocalSettings:
    profiles = load_chain_profiles(rpc_toml)
    chains: Dict[str, ChainLocalConfig] = {}
    for key, profile in profiles.items():
        default_url = profile.urls[0] if profile.urls else ""
        chains[key] = ChainLocalConfig(
            key=key,
            rpc_url=default_url,
            rpc_type="public",
            ws_url="",
            enabled=False,
        )
    return LocalSettings(
        monitor_interval_private=DEFAULT_INTERVAL_PRIVATE,
        monitor_interval_public=DEFAULT_INTERVAL_PUBLIC,
        trade=default_trade_settings(),
        chains=chains,
    )


def load_local_settings(path: Path = LOCAL_SETTINGS_PATH) -> LocalSettings:
    if not path.is_file():
        return build_default_local_settings()

    with open(path, "rb") as f:
        raw = tomllib.load(f)

    settings = build_default_local_settings()
    settings.monitor_interval_private = int(
        raw.get("monitor_interval_private", DEFAULT_INTERVAL_PRIVATE)
    )
    settings.monitor_interval_public = int(
        raw.get("monitor_interval_public", DEFAULT_INTERVAL_PUBLIC)
    )
    settings.trade = _parse_trade_section(raw)

    for key, val in (raw.get("chains") or {}).items():
        if key not in settings.chains:
            settings.chains[key] = ChainLocalConfig(
                key=key,
                rpc_url=str(val.get("rpc_url", "")).strip(),
                rpc_type=str(val.get("rpc_type", "public")).strip() or "public",
                ws_url=str(val.get("ws_url", "") or "").strip(),
                enabled=bool(val.get("enabled", False)),
            )
            continue
        base = settings.chains[key]
        base.rpc_url = str(val.get("rpc_url", base.rpc_url)).strip() or base.rpc_url
        base.rpc_type = str(val.get("rpc_type", base.rpc_type)).strip() or "public"
        if base.rpc_type not in ("private", "public"):
            base.rpc_type = "public"
        base.ws_url = str(val.get("ws_url", base.ws_url) or "").strip()
        base.enabled = bool(val.get("enabled", base.enabled))

    return settings


def _escape_toml_str(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _toml_bool(v: bool) -> str:
    return "true" if v else "false"


def save_local_settings(
    settings: LocalSettings, path: Path = LOCAL_SETTINGS_PATH
) -> None:
    t = settings.trade
    lines: List[str] = [
        "# 本地鏈設定（由 main.py 產生，勿提交 git）",
        f"monitor_interval_private = {int(settings.monitor_interval_private)}",
        f"monitor_interval_public = {int(settings.monitor_interval_public)}",
        "",
        "[trade]",
        f"swap_slippage = {float(t.swap_slippage)}",
        f"min_liquidity = {float(t.min_liquidity)}",
        f"gas_multiplier = {float(t.gas_multiplier)}",
        f"max_gas_price = {float(t.max_gas_price)}",
        f"safe_mode = {_toml_bool(bool(t.safe_mode))}",
        f"duplicate_check_blocks = {int(t.duplicate_check_blocks)}",
        f"tx_confirmation_timeout = {int(t.tx_confirmation_timeout)}",
        f"swap_retry_rounds = {int(t.swap_retry_rounds)}",
        "",
    ]
    for key in sorted(settings.chains.keys()):
        c = settings.chains[key]
        lines.append(f"[chains.{key}]")
        lines.append(f'rpc_url = "{_escape_toml_str(c.rpc_url)}"')
        lines.append(f'rpc_type = "{_escape_toml_str(c.rpc_type)}"')
        lines.append(f'ws_url = "{_escape_toml_str(c.ws_url)}"')
        lines.append(f"enabled = {_toml_bool(bool(c.enabled))}")
        lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")


def sync_with_profiles(
    settings: LocalSettings, rpc_toml: str = DEFAULT_RPC_TOML_PATH
) -> LocalSettings:
    """確保 settings 含有 rpc.toml 全部鏈；不覆蓋既有 rpc_url。"""
    profiles = load_chain_profiles(rpc_toml)
    for key, profile in profiles.items():
        if key not in settings.chains:
            default_url = profile.urls[0] if profile.urls else ""
            settings.chains[key] = ChainLocalConfig(
                key=key,
                rpc_url=default_url,
                rpc_type="public",
                enabled=False,
            )
    return settings
