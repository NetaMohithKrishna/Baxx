"""Interactive in-terminal modal popups for Baxx CLI REPL sessions."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import shutil
import sys
import textwrap
from typing import Any, Callable


def is_interactive_terminal(baxx: Any = None) -> bool:
    """Return True when Baxx is running inside an interactive terminal (not Web UI or piped script)."""
    if getattr(baxx, "_in_web_ui", False):
        return False
    if getattr(baxx, "_force_terminal_popups", False):
        return True
    if getattr(baxx, "quiet_telemetry", False):
        return False
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        return False


def _flush_stale_input() -> None:
    """Discard accidental buffered bytes (e.g. extra newlines) before reading a popup choice."""
    try:
        import termios

        if sys.stdin.isatty():
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
        logger.debug("Fallback skipped in core/terminal_popup.py: %s", exc)


def _render_popup_box(
    title: str,
    body_lines: list[str],
    actions: list[str] | None = None,
    *,
    tone: str = "warn",
) -> str:
    """Format a bordered modal box sized cleanly for the current terminal width."""
    cols = shutil.get_terminal_size((80, 24)).columns
    inner_w = max(48, min(cols - 4, 76))
    use_color = False
    try:
        use_color = bool(sys.stdout.isatty())
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
        use_color = False

    color_code = ""
    reset = "\033[0m" if use_color else ""
    if use_color:
        color_code = {
            "warn": "\033[33m",    # amber
            "danger": "\033[31m",  # red
            "info": "\033[36m",    # cyan
        }.get(tone, "\033[36m")

    hdr_label = f" {title.strip()} "
    if len(hdr_label) > inner_w - 2:
        hdr_label = hdr_label[: max(8, inner_w - 5)] + "... "
    top_fill = max(1, inner_w - len(hdr_label) - 1)
    top = f"{color_code}╭─{hdr_label}{'─' * top_fill}╮{reset}"
    mid = f"{color_code}├{'─' * inner_w}┤{reset}"
    bot = f"{color_code}╰{'─' * inner_w}╯{reset}"

    rows = [top]
    for raw in body_lines:
        wrapped = textwrap.wrap(str(raw or ""), width=max(20, inner_w - 2)) or [""]
        for ln in wrapped:
            rows.append(f"{color_code}│{reset} {ln.ljust(inner_w - 2)} {color_code}│{reset}")
    if actions:
        rows.append(mid)
        for act in actions:
            wrapped = textwrap.wrap(str(act or ""), width=max(20, inner_w - 2)) or [""]
            for ln in wrapped:
                rows.append(f"{color_code}│{reset} {ln.ljust(inner_w - 2)} {color_code}│{reset}")
    rows.append(bot)
    return "\n" + "\n".join(rows)


def _handle_api_recovery_popup(baxx: Any, item: dict[str, Any], reader: Callable[[str], str]) -> None:
    from core.turn_handler import drop_blocked_task

    route = str(item.get("route") or "api").upper()
    reason = str(item.get("reason") or "API or search backend could not complete this task.")
    needed = str(item.get("needed") or "a direct URL, API key in Vault, or narrower keywords")

    print(
        _render_popup_box(
            f"[!] API / Search Unavailable ({route})",
            [
                f"Issue  : {reason}",
                f"Option : Provide {needed}.",
            ],
            [
                "[r] Retry   [i] Enter URL / keywords   [a] API & Vault status",
                "[d] Drop task (record feedback)        [Enter] Close popup",
            ],
            tone="warn",
        )
    )
    _flush_stale_input()
    try:
        choice = str(reader("Popup choice [r/i/a/d/Enter]: ") or "").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return

    low = choice.lower()
    if not low or low in ("c", "close", "dismiss", "q"):
        print("Popup closed (you can configure `/api` or `/vault`, then type `retry` or `drop`).\n")
        return

    if low in ("d", "drop", "skip", "not possible"):
        dropped, msg = drop_blocked_task(baxx, user_trigger="drop (terminal popup)")
        if dropped:
            print(f"\nBaxx: {msg}\n")
            baxx._record_turn("(popup: Drop paused task)", msg)
        return

    if low in ("r", "retry"):
        print()
        baxx.handle("retry")
        return

    if low in ("i", "input", "url"):
        try:
            extra = str(reader("Enter direct https:// URL or narrower keywords: ") or "").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if extra:
            print()
            baxx.handle(extra)
        return

    if low in ("a", "api", "vault", "status"):
        wm = getattr(baxx, "web_api_manager", None)
        sv = getattr(baxx, "secret_vault", None)
        enabled_search = []
        if wm is not None:
            enabled_search = [
                a["name"]
                for a in wm.list_apis()
                if a.get("enabled") and a.get("kind") in ("search", "research")
            ]
        v_state = "UNLOCKED" if (sv is not None and sv.is_unlocked()) else "LOCKED"
        print(f"\n  Vault: {v_state} | Enabled search/research APIs: {', '.join(enabled_search[:8]) or 'none'}")
        print("  Run `/api list` or `/vault unlock` then type `retry`.\n")
        return

    # Convenience: if user pasted a URL or keywords directly at the popup prompt, treat it as input
    if choice.startswith("http") or len(choice.split()) >= 2:
        print()
        baxx.handle(choice)


def _handle_captcha_popup(baxx: Any, cap: dict[str, Any], reader: Callable[[str], str]) -> None:
    url = str(cap.get("url") or "").strip()
    title = str(cap.get("title") or "").strip()
    engine = str(cap.get("engine") or "browser").strip()
    reason = str(cap.get("reason") or "CAPTCHA / bot verification or login required").strip()
    last_prompt = baxx.conversation.last_user_message() if getattr(baxx, "conversation", None) else ""

    lines = [
        f"Target : {url or '(unknown URL)'}" + (f" — {title}" if title else ""),
        f"Reason : {reason}",
        f"Engine : {engine} (isolated BAXX AI PROFILE)",
        "Cookies are encrypted per account in SecretVault after manual sign-in.",
    ]
    print(
        _render_popup_box(
            "[!] Human Verification / Login Required",
            lines,
            ["[o] Open Baxx browser   [r] Retry after solving   [s/Enter] Skip"],
            tone="danger",
        )
    )
    _flush_stale_input()
    try:
        choice = str(reader("Verification choice [o/r/s]: ") or "").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return

    bm = getattr(baxx, "browser_manager", None)
    if choice in ("o", "open") and bm is not None and url:
        if callable(getattr(bm, "open_captcha_in_ai_profile", None)):
            res = bm.open_captcha_in_ai_profile(url)
        elif callable(getattr(bm, "open_login_session", None)):
            res = bm.open_login_session(url)
        else:
            res = {"note": f"Run `/browser login {url}` to sign in manually."}
        print(" ", res.get("note") or res)
        try:
            choice = str(reader("Press [r] once done to retry, or [s/Enter] to skip: ") or "").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return

    if choice in ("r", "retry", "c", "continue"):
        if bm is not None and callable(getattr(bm, "complete_captcha_session", None)):
            try:
                bm.complete_captcha_session()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/terminal_popup.py: %s", exc)
        if last_prompt:
            print()
            baxx.handle(last_prompt)
    else:
        if bm is not None and callable(getattr(bm, "complete_captcha_session", None)):
            try:
                bm.complete_captcha_session()
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
                logger.debug("Fallback skipped in core/terminal_popup.py: %s", exc)


def _handle_curiosity_popup(baxx: Any, item: dict[str, Any], reader: Callable[[str], str]) -> None:
    adp = getattr(baxx, "adaptive", None)
    topic = str(item.get("topic") or "curiosity").strip()
    question = str(item.get("question") or "").strip()
    reason = str(item.get("reason") or "").strip()
    if adp is None or not question:
        return

    body_lines = [question]
    if reason:
        body_lines.append(f"Why: {reason}")
    print(
        _render_popup_box(
            f"[?] Baxx is Curious ({topic.replace('_', ' ')})",
            body_lines,
            ["Type answer (saved separately) | [s] Skip | [m] Mute topic | [o] Curiosity off"],
            tone="info",
        )
    )
    _flush_stale_input()
    try:
        ans = str(reader("Your answer [s/m/o/Enter to skip]: ") or "").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        adp.curiosity.dismiss_dialog(topic=topic)
        return

    low = ans.lower()
    if not ans or low in ("s", "skip", "later"):
        adp.curiosity.dismiss_dialog(topic=topic)
        print("Skipped.\n")
        return

    if low in ("m", "mute", "never"):
        adp.curiosity.dismiss_dialog(topic=topic, mute=True)
        print(f"Muted topic '{topic}' (re-enable anytime with `/curiosity unmute {topic}`).\n")
        return

    if low in ("o", "off", "disable"):
        adp.curiosity.set_enabled(False)
        print("Curiosity popups disabled (re-enable anytime with `/curiosity on`).\n")
        return

    try:
        res = adp.curiosity.submit_dialog_answer(
            ans,
            topic=topic,
            persona=getattr(baxx, "persona", None),
            memory=getattr(baxx, "memory", None),
        )
        if res.get("saved"):
            print("Saved preference outside chat history.\n")
    except PermissionError as exc:
        print(f"Not saved: {exc}\n")


def handle_cli_popups(baxx: Any, *, input_fn: Callable[[str], str] | None = None) -> bool:
    """Present any pending recovery, CAPTCHA, or curiosity modal popups inside interactive CLI."""
    if not is_interactive_terminal(baxx):
        return False

    reader = input_fn or input
    shown = False

    pop_api = getattr(baxx, "_pending_api_recovery_popup", None)
    if isinstance(pop_api, dict) and pop_api.get("original_prompt"):
        baxx._pending_api_recovery_popup = None
        _handle_api_recovery_popup(baxx, pop_api, reader)
        shown = True

    pop_cap = getattr(baxx, "_pending_captcha_challenge", None)
    if isinstance(pop_cap, dict) and pop_cap.get("url"):
        baxx._pending_captcha_challenge = None
        _handle_captcha_popup(baxx, pop_cap, reader)
        shown = True

    pop_cur = getattr(baxx, "_pending_curiosity_popup", None)
    if isinstance(pop_cur, dict) and pop_cur.get("question"):
        baxx._pending_curiosity_popup = None
        _handle_curiosity_popup(baxx, pop_cur, reader)
        shown = True

    return shown
