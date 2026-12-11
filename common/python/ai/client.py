from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ai.groq_client import ask_groq_text, ask_groq_vision
from ai.ollama_client import ask_ollama, ask_ollama_text
from ai.deepseek_client import ask_deepseek_text
from ai.mimo_client import ask_mimo_text, ask_mimo_vision
from ai.custom_client import ask_custom_text, ask_custom_vision


from utils.logging import get_logger

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

LOGGER = get_logger("blinky.ai.client")


SUPPORTED_PROVIDERS = (
    "groq",
    "openrouter",
    "nanogpt",
    "gemini",
    "mimo",
    "deepseek",
    "custom",
    "ollama",
)


def _is_provider_configured(provider: str) -> bool:
    p = provider.strip().lower()
    if p == "groq":
        return bool(os.getenv("GROQ_API_KEY", "").strip())
    if p == "openrouter":
        return bool((os.getenv("OPENROUTER_API_KEY") or os.getenv("CUSTOM_API_KEY") or "").strip())
    if p == "nanogpt":
        return bool((os.getenv("NANOGPT_API_KEY") or os.getenv("CUSTOM_API_KEY") or "").strip())
    if p == "gemini":
        return bool((os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip())
    if p == "mimo":
        return bool(os.getenv("MIMO_API_KEY", "").strip())
    if p == "deepseek":
        return bool(os.getenv("DEEPSEEK_API_KEY", "").strip())
    if p == "custom":
        return bool(os.getenv("BLINKY_CUSTOM_URL", "").strip() or os.getenv("CUSTOM_API_KEY", "").strip())
    if p == "ollama":
        return True
    return False


def _parse_provider_order_env() -> list[str]:
    raw = os.getenv("BLINKY_PROVIDER_ORDER", "").strip()
    if not raw:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw.split(","):
        p = item.strip().lower()
        if p in SUPPORTED_PROVIDERS and p not in seen:
            seen.add(p)
            ordered.append(p)
    return ordered


def _resolve_provider() -> str:
    provider = os.getenv("BLINKY_AI_PROVIDER", "").strip().lower()
    if provider:
        return provider
    if not (os.getenv("GROQ_API_KEY") or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except Exception:
            pass
    for ordered_provider in _parse_provider_order_env():
        if _is_provider_configured(ordered_provider):
            return ordered_provider
    if os.getenv("GROQ_API_KEY"):
        return "groq"
    if os.getenv("OPENROUTER_API_KEY"):
        return "openrouter"
    if os.getenv("NANOGPT_API_KEY"):
        return "nanogpt"
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
        return "gemini"
    if os.getenv("MIMO_API_KEY"):
        return "mimo"
    if os.getenv("DEEPSEEK_API_KEY"):
        return "deepseek"
    return "ollama"


def get_provider_chain() -> list[str]:
    """Return the ordered list of providers to try (primary first, then fallbacks)."""
    primary = _resolve_provider()
    configured_order = _parse_provider_order_env()

    if configured_order:
        chain: list[str] = []
        if primary in SUPPORTED_PROVIDERS:
            chain.append(primary)
        for p in configured_order:
            if p not in chain and _is_provider_configured(p):
                chain.append(p)
        return chain

    if primary not in SUPPORTED_PROVIDERS:
        return []

    chain = [primary]
    # Backward-compatible automatic fallbacks when user hasn't customized BLINKY_PROVIDER_ORDER
    if primary == "groq":
        if _is_provider_configured("gemini"):
            chain.append("gemini")
        if _is_provider_configured("deepseek"):
            chain.append("deepseek")
    return chain


def _call_vision_provider(provider: str, prompt: str, screenshot_path: Path) -> dict[str, Any]:
    if provider == "groq":
        return ask_groq_vision(prompt=prompt, screenshot_path=screenshot_path)
    if provider == "gemini":
        from ai.gemini_client import ask_gemini_vision
        if _parse_provider_order_env():
            return ask_gemini_vision(
                prompt=prompt,
                image_input=screenshot_path,
                allow_groq_fallback=False,
            )
        return ask_gemini_vision(prompt=prompt, image_input=screenshot_path)
    if provider == "mimo":
        return ask_mimo_vision(prompt=prompt, screenshot_path=screenshot_path)
    if provider == "deepseek":
        return ask_deepseek_text(prompt, max_tokens=1024)
    if provider in ("custom", "openrouter", "nanogpt"):
        return ask_custom_vision(prompt, screenshot_path, provider_override=provider)
    if provider == "ollama":
        return ask_ollama(prompt)
    raise RuntimeError(
        "Unsupported BLINKY_AI_PROVIDER. Use 'ollama', 'groq', 'gemini', 'openrouter', 'nanogpt', 'deepseek', 'mimo', or 'custom'."
    )


def _call_text_provider(provider: str, prompt: str, max_tokens: int) -> dict[str, Any]:
    if provider == "groq":
        return ask_groq_text(prompt, max_tokens)
    if provider == "gemini":
        from ai.gemini_client import ask_gemini_text
        from ai.groq_client import _parse_json
        res = ask_gemini_text(prompt, max_tokens)
        text = str(res.get("text", "")).strip()
        return _parse_json(text)
    if provider == "mimo":
        return ask_mimo_text(prompt, max_tokens)
    if provider == "deepseek":
        return ask_deepseek_text(prompt, max_tokens=max_tokens)
    if provider in ("custom", "openrouter", "nanogpt"):
        return ask_custom_text(prompt, max_tokens=max_tokens, provider_override=provider)
    if provider == "ollama":
        return ask_ollama_text(prompt, max_tokens)
    raise RuntimeError(
        "Unsupported BLINKY_AI_PROVIDER. Use 'ollama', 'groq', 'gemini', 'openrouter', 'nanogpt', 'deepseek', 'mimo', or 'custom'."
    )


def ask_model(prompt: str, screenshot_path: Path) -> dict[str, Any]:
    chain = get_provider_chain()
    if not chain:
        raise RuntimeError(
            "Unsupported BLINKY_AI_PROVIDER. Use 'ollama', 'groq', 'gemini', 'openrouter', 'nanogpt', 'deepseek', 'mimo', or 'custom'."
        )

    # Without a custom BLINKY_PROVIDER_ORDER, legacy vision order skipped deepseek (text-only)
    if not _parse_provider_order_env():
        vision_chain = [p for p in chain if p != "deepseek" or chain[0] == "deepseek"]
    else:
        vision_chain = chain

    primary_err: Exception | None = None
    for idx, provider in enumerate(vision_chain):
        try:
            return _call_vision_provider(provider, prompt, screenshot_path)
        except Exception as exc:
            if primary_err is None:
                primary_err = exc
            if idx + 1 < len(vision_chain):
                LOGGER.warning(
                    "Provider '%s' vision failed (%s); falling back to '%s'...",
                    provider,
                    exc,
                    vision_chain[idx + 1],
                )
            else:
                LOGGER.warning("Provider '%s' vision failed (%s); no more fallbacks.", provider, exc)

    if primary_err is not None:
        raise primary_err

    raise RuntimeError(
        "Unsupported BLINKY_AI_PROVIDER. Use 'ollama', 'groq', 'gemini', 'openrouter', 'nanogpt', 'deepseek', 'mimo', or 'custom'."
    )


def ask_text_model(prompt: str, max_tokens: int = 300) -> dict[str, Any]:
    chain = get_provider_chain()
    if not chain:
        raise RuntimeError(
            "Unsupported BLINKY_AI_PROVIDER. Use 'ollama', 'groq', 'gemini', 'openrouter', 'nanogpt', 'deepseek', 'mimo', or 'custom'."
        )

    primary_err: Exception | None = None
    for idx, provider in enumerate(chain):
        try:
            return _call_text_provider(provider, prompt, max_tokens)
        except Exception as exc:
            if primary_err is None:
                primary_err = exc
            if idx + 1 < len(chain):
                LOGGER.warning(
                    "Provider '%s' text failed (%s); falling back to '%s'...",
                    provider,
                    exc,
                    chain[idx + 1],
                )
            else:
                LOGGER.warning("Provider '%s' text failed (%s); no more fallbacks.", provider, exc)

    if primary_err is not None:
        raise primary_err

    raise RuntimeError(
        "Unsupported BLINKY_AI_PROVIDER. Use 'ollama', 'groq', 'gemini', 'openrouter', 'nanogpt', 'deepseek', 'mimo', or 'custom'."
    )


def get_provider_label() -> str:
    provider = _resolve_provider()
    return provider.capitalize()


def has_vision_capability() -> bool:
    for provider in get_provider_chain():
        if provider in ("custom", "openrouter", "nanogpt"):
            from ai.custom_client import has_vision_capability as _custom_vision
            if _custom_vision(provider_override=provider):
                return True
        elif provider in ("groq", "mimo", "gemini"):
            return True
    return bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
