"""web3 相容輔助：POA middleware 在不同 web3 版本名稱不同。"""

from __future__ import annotations

from typing import Any


def get_poa_middleware() -> Any:
    """
    web3.py v6 早期：geth_poa_middleware
    web3.py 較新：ExtraDataToPOAMiddleware
    """
    try:
        from web3.middleware import ExtraDataToPOAMiddleware
        return ExtraDataToPOAMiddleware
    except ImportError:
        from web3.middleware import geth_poa_middleware
        return geth_poa_middleware


def inject_poa(w3) -> None:
    """若尚未注入，則注入 POA middleware。"""
    try:
        w3.middleware_onion.inject(get_poa_middleware(), layer=0)
    except Exception:
        # 可能已注入或不支援；忽略
        pass
