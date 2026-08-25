"""終端輸出工具：統一顏色與訊息格式。"""

import sys

COLOR_RESET = "\033[0m"
COLOR_RED = "\033[91m"
COLOR_YELLOW = "\033[93m"
COLOR_GREEN = "\033[92m"
COLOR_CYAN = "\033[96m"
COLOR_BOLD = "\033[1m"


def color_text(text: str, color: str) -> str:
    """套用 ANSI 顏色。"""
    return f"{color}{text}{COLOR_RESET}"


def print_success(text: str) -> None:
    print(color_text(f"✅ {text}", COLOR_GREEN))


def print_warn(text: str) -> None:
    print(color_text(f"⚠️ {text}", COLOR_YELLOW))


def print_error(text: str, to_stderr: bool = False) -> None:
    message = color_text(f"❌ {text}", COLOR_RED)
    if to_stderr:
        print(message, file=sys.stderr)
        return
    print(message)


def print_info(text: str) -> None:
    print(color_text(text, COLOR_CYAN))


def print_title(text: str) -> None:
    print()
    print(color_text("=" * 60, COLOR_CYAN))
    print(color_text(f"  {text}", COLOR_BOLD + COLOR_CYAN))
    print(color_text("=" * 60, COLOR_CYAN))
    print()


def print_letter_option(key: str, text: str) -> None:
    """印出字母選項，僅 key) 用黃色提示。例：i) 修改監控間隔"""
    label = color_text(f"{key})", COLOR_YELLOW)
    print(f"  {label} {text}")


def print_separator() -> None:
    print(color_text("-" * 60, COLOR_CYAN))


def prompt(text: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    raw = input(f"{text}{suffix}: ").strip()
    return raw if raw else default


def prompt_choice(text: str, allowed: set, default: str = "") -> str:
    while True:
        value = prompt(text, default).lower()
        if value in allowed:
            return value
        print_warn(f"請輸入以下之一: {', '.join(sorted(allowed))}")
