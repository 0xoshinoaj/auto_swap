"""web3 相容輔助（web3.py v7+ / hexbytes 1.x）。"""

from __future__ import annotations

from typing import Any


def get_poa_middleware() -> Any:
    """
    web3.py v7：ExtraDataToPOAMiddleware（class）
    web3.py v6：ExtraDataToPOAMiddleware 或 geth_poa_middleware
    """
    try:
        from web3.middleware import ExtraDataToPOAMiddleware

        return ExtraDataToPOAMiddleware
    except ImportError:
        from web3.middleware import geth_poa_middleware

        return geth_poa_middleware


def inject_poa(w3) -> None:
    """若尚未注入，則注入 POA middleware（BSC / Polygon 等）。"""
    mw = get_poa_middleware()
    try:
        w3.middleware_onion.inject(mw, layer=0)
    except ValueError:
        # v7：重複名稱會 raise；已注入則略過
        pass
    except Exception:
        pass


def to_hex0x(value: Any) -> str:
    """
    Bytes / HexBytes / int / str → 統一 0x 前綴 hex。
    hexbytes>=1 的 .hex() 不再帶 0x，訂閱 topics / 比對時請用此函式。
    """
    if value is None:
        return "0x"
    if isinstance(value, str):
        return value if value.startswith(("0x", "0X")) else "0x" + value
    try:
        from web3 import Web3

        return Web3.to_hex(value)
    except Exception:
        h = value.hex() if hasattr(value, "hex") else str(value)
        return h if str(h).startswith(("0x", "0X")) else "0x" + str(h)


def get_raw_transaction(signed_tx: Any):
    """兼容 eth-account / web3：raw_transaction（v7）/ rawTransaction（舊）/ raw / tuple。"""
    for attr in ("raw_transaction", "rawTransaction", "raw"):
        if hasattr(signed_tx, attr):
            return getattr(signed_tx, attr)
    if isinstance(signed_tx, tuple) and len(signed_tx) > 0:
        return signed_tx[0]
    raise AttributeError("無法從 SignedTransaction 取得原始交易數據")
