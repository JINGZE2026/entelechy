"""P3-D4: Internationalization (i18n) support.

Provides locale-aware text rendering, plural rules, date/number
formatting, and translation catalog management for Entelechy.

Design:
- I18nManager: Main i18n controller
- TranslationCatalog: Key-value translation storage
- PluralRules: CLDR-based plural rule engine
- LocaleDetector: Auto-detect user locale
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Locale
# ---------------------------------------------------------------------------

class Locale(str, Enum):
    """Supported locales."""
    EN_US = "en-US"
    EN_GB = "en-GB"
    ZH_CN = "zh-CN"
    ZH_TW = "zh-TW"
    JA_JP = "ja-JP"
    KO_KR = "ko-KR"
    FR_FR = "fr-FR"
    DE_DE = "de-DE"
    ES_ES = "es-ES"
    PT_BR = "pt-BR"
    RU_RU = "ru-RU"
    AR_SA = "ar-SA"


# ---------------------------------------------------------------------------
# Plural rules (simplified CLDR)
# ---------------------------------------------------------------------------

class PluralCategory(str, Enum):
    """CLDR plural categories."""
    ZERO = "zero"
    ONE = "one"
    TWO = "two"
    FEW = "few"
    MANY = "many"
    OTHER = "other"


def _plural_rule_en(n: float) -> PluralCategory:
    """English plural rule."""
    if n == 1:
        return PluralCategory.ONE
    return PluralCategory.OTHER


def _plural_rule_zh(n: float) -> PluralCategory:
    """Chinese plural rule (no plural distinction)."""
    return PluralCategory.OTHER


def _plural_rule_ja(n: float) -> PluralCategory:
    """Japanese plural rule (no plural distinction)."""
    return PluralCategory.OTHER


def _plural_rule_fr(n: float) -> PluralCategory:
    """French plural rule."""
    if 0 <= n < 2:
        return PluralCategory.ONE
    return PluralCategory.OTHER


def _plural_rule_ru(n: float) -> PluralCategory:
    """Russian plural rule."""
    n_abs = abs(int(n))
    n_mod10 = n_abs % 10
    n_mod100 = n_abs % 100
    if n_mod10 == 1 and n_mod100 != 11:
        return PluralCategory.ONE
    if 2 <= n_mod10 <= 4 and n_mod100 not in (12, 13, 14):
        return PluralCategory.FEW
    if n_mod10 == 0 or (5 <= n_mod10 <= 9) or (11 <= n_mod100 <= 14):
        return PluralCategory.MANY
    return PluralCategory.OTHER


def _plural_rule_ar(n: float) -> PluralCategory:
    """Arabic plural rule."""
    n_abs = abs(int(n))
    if n_abs == 0:
        return PluralCategory.ZERO
    if n_abs == 1:
        return PluralCategory.ONE
    if n_abs == 2:
        return PluralCategory.TWO
    if 3 <= n_abs % 100 <= 10:
        return PluralCategory.FEW
    if 11 <= n_abs % 100 <= 99:
        return PluralCategory.MANY
    return PluralCategory.OTHER


def _plural_rule_de(n: float) -> PluralCategory:
    """German plural rule."""
    if n == 1:
        return PluralCategory.ONE
    return PluralCategory.OTHER


def _plural_rule_es(n: float) -> PluralCategory:
    """Spanish plural rule."""
    if n == 1:
        return PluralCategory.ONE
    return PluralCategory.OTHER


def _plural_rule_pt(n: float) -> PluralCategory:
    """Portuguese plural rule."""
    if 0 <= n < 2:
        return PluralCategory.ONE
    return PluralCategory.OTHER


def _plural_rule_ko(n: float) -> PluralCategory:
    """Korean plural rule (no plural distinction)."""
    return PluralCategory.OTHER


_PLURAL_RULES: dict[str, Any] = {
    "en": _plural_rule_en,
    "zh": _plural_rule_zh,
    "ja": _plural_rule_ja,
    "ko": _plural_rule_ko,
    "fr": _plural_rule_fr,
    "de": _plural_rule_de,
    "es": _plural_rule_es,
    "pt": _plural_rule_pt,
    "ru": _plural_rule_ru,
    "ar": _plural_rule_ar,
}


def get_plural_category(locale: str, n: float) -> PluralCategory:
    """Get the plural category for a number in a given locale."""
    lang = locale.split("-")[0].lower()
    rule_fn = _PLURAL_RULES.get(lang, _plural_rule_en)
    return rule_fn(n)


# ---------------------------------------------------------------------------
# Translation catalog
# ---------------------------------------------------------------------------

class TranslationCatalog:
    """Key-value translation storage with interpolation support.

    Supports:
    - Simple key-value: {"hello": "你好"}
    - Interpolation: {"greeting": "Hello, {name}!"}
    - Plural variants: {"items_count": {"one": "{count} item", "other": "{count} items"}}
    """

    def __init__(self, locale: str = "en-US") -> None:
        self.locale = locale
        self._translations: dict[str, Any] = {}

    def add(self, key: str, value: Any) -> None:
        """Add a translation entry."""
        self._translations[key] = value

    def add_many(self, entries: dict[str, Any]) -> None:
        """Add multiple translation entries."""
        self._translations.update(entries)

    def get(self, key: str, default: str = "") -> Any:
        """Get a translation by key."""
        return self._translations.get(key, default or key)

    def translate(self, key: str, **kwargs: Any) -> str:
        """Translate a key with interpolation.

        Handles:
        - Simple string values with {var} interpolation
        - Plural dict values: picks the right plural form
        """
        value = self._translations.get(key)
        if value is None:
            return key

        # Handle plural dicts
        if isinstance(value, dict):
            count = kwargs.get("count", 1)
            category = get_plural_category(self.locale, count)
            # Try exact category, fall back to "other"
            template = value.get(category.value, value.get(PluralCategory.OTHER.value, ""))
            if not template:
                # Fallback to first available
                template = next(iter(value.values()), "")
            return self._interpolate(template, **kwargs)

        # Simple string with interpolation
        return self._interpolate(str(value), **kwargs)

    def _interpolate(self, template: str, **kwargs: Any) -> str:
        """Interpolate {key} placeholders in template."""
        def replacer(match: re.Match) -> str:
            var_name = match.group(1)
            if var_name in kwargs:
                return str(kwargs[var_name])
            return match.group(0)

        return re.sub(r'\{(\w+)\}', replacer, template)

    def has(self, key: str) -> bool:
        """Check if a key exists."""
        return key in self._translations

    @property
    def key_count(self) -> int:
        return len(self._translations)

    def to_dict(self) -> dict[str, Any]:
        return dict(self._translations)

    def load_from_dict(self, data: dict[str, Any]) -> None:
        """Load translations from a dictionary."""
        self._translations.update(data)

    def load_from_json(self, json_str: str) -> None:
        """Load translations from a JSON string."""
        self._translations.update(json.loads(json_str))


# ---------------------------------------------------------------------------
# Locale detector
# ---------------------------------------------------------------------------

class LocaleDetector:
    """Auto-detect user locale from environment and preferences."""

    # Language to default locale mapping
    _LANG_TO_LOCALE: dict[str, str] = {
        "en": "en-US",
        "zh": "zh-CN",
        "ja": "ja-JP",
        "ko": "ko-KR",
        "fr": "fr-FR",
        "de": "de-DE",
        "es": "es-ES",
        "pt": "pt-BR",
        "ru": "ru-RU",
        "ar": "ar-SA",
    }

    @classmethod
    def detect(cls) -> str:
        """Detect locale from environment variables.

        Checks in order: LANG, LC_ALL, LC_MESSAGES, LANGUAGE
        """
        for env_var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
            val = os.environ.get(env_var, "")
            if val:
                locale = cls._parse_env(val)
                if locale:
                    return locale
        return "en-US"

    @classmethod
    def detect_from_text(cls, text: str) -> str:
        """Detect locale from text content using Unicode ranges.

        Heuristic based on character analysis.
        """
        cjk_count = 0
        hiragana_count = 0
        hangul_count = 0
        cyrillic_count = 0
        arabic_count = 0
        total = max(len(text), 1)

        for ch in text:
            cp = ord(ch)
            if 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF:
                cjk_count += 1
            elif 0x3040 <= cp <= 0x309F or 0x30A0 <= cp <= 0x30FF:
                hiragana_count += 1
            elif 0xAC00 <= cp <= 0xD7AF:
                hangul_count += 1
            elif 0x0400 <= cp <= 0x04FF:
                cyrillic_count += 1
            elif 0x0600 <= cp <= 0x06FF:
                arabic_count += 1

        scores = {
            "zh-CN": cjk_count / total,
            "ja-JP": hiragana_count / total,
            "ko-KR": hangul_count / total,
            "ru-RU": cyrillic_count / total,
            "ar-SA": arabic_count / total,
        }

        best_locale = max(scores, key=scores.get)
        if scores[best_locale] > 0.05:
            return best_locale
        return "en-US"

    @classmethod
    def _parse_env(cls, env_val: str) -> str | None:
        """Parse locale from environment variable value."""
        # Examples: zh_CN.UTF-8, en_US.utf8, C, C.UTF-8
        val = env_val.split(":")[0]  # LANGUAGE can be colon-separated
        val = val.split(".")[0]      # Strip encoding

        if val in ("C", "POSIX"):
            return "en-US"

        # Convert zh_CN → zh-CN
        parts = val.replace("_", "-").split("-")
        if len(parts) >= 2:
            lang = parts[0].lower()
            region = parts[1].upper()
            return f"{lang}-{region}"

        if val.lower() in cls._LANG_TO_LOCALE:
            return cls._LANG_TO_LOCALE[val.lower()]

        return None


# ---------------------------------------------------------------------------
# Number and date formatting
# ---------------------------------------------------------------------------

# Decimal separators by locale
_DECIMAL_SEP: dict[str, str] = {
    "en": ".", "zh": ".", "ja": ".", "ko": ".",
    "fr": ",", "de": ",", "es": ",", "pt": ",",
    "ru": ",", "ar": ".",
}

_THOUSAND_SEP: dict[str, str] = {
    "en": ",", "zh": ",", "ja": ",", "ko": ",",
    "fr": " ", "de": ".", "es": ".", "pt": ".",
    "ru": " ", "ar": ",",
}

_CURRENCY_SYMBOLS: dict[str, str] = {
    "en-US": "$", "en-GB": "£", "zh-CN": "¥", "zh-TW": "NT$",
    "ja-JP": "¥", "ko-KR": "₩", "fr-FR": "€", "de-DE": "€",
    "es-ES": "€", "pt-BR": "R$", "ru-RU": "₽", "ar-SA": "﷼",
}


def format_number(locale: str, value: float, decimals: int = 2) -> str:
    """Format a number according to locale conventions."""
    lang = locale.split("-")[0].lower()
    dec_sep = _DECIMAL_SEP.get(lang, ".")
    thou_sep = _THOUSAND_SEP.get(lang, ",")

    # Format with fixed decimals
    formatted = f"{value:,.{decimals}f}"
    # Standard format uses comma for thousands and dot for decimal
    if dec_sep == ",":
        # Replace: first comma→temp, dots→commas, temp→dots
        # Actually easier: strip standard formatting and rebuild
        parts = formatted.split(".")
        int_part = parts[0].replace(",", thou_sep)
        dec_part = parts[1] if len(parts) > 1 else ""
        if dec_part:
            return f"{int_part}{dec_sep}{dec_part}"
        return int_part
    else:
        return formatted.replace(",", thou_sep) if thou_sep != "," else formatted


def format_currency(locale: str, value: float, currency: str = "") -> str:
    """Format a number as currency."""
    symbol = _CURRENCY_SYMBOLS.get(locale, currency or "$")
    num_str = format_number(locale, value, 2)
    # Most locales: symbol before number
    # JA, KO, ZH: symbol before but no space
    return f"{symbol}{num_str}"


def format_relative_time(locale: str, seconds: float) -> str:
    """Format a duration as a human-readable relative time string.

    Returns English strings; for localized output, use translate().
    """
    if seconds < 0:
        return "just now"
    if seconds < 60:
        return f"{int(seconds)} seconds ago"
    if seconds < 3600:
        minutes = int(seconds / 60)
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    if seconds < 86400:
        hours = int(seconds / 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = int(seconds / 86400)
    return f"{days} day{'s' if days != 1 else ''} ago"


# ---------------------------------------------------------------------------
# I18nManager
# ---------------------------------------------------------------------------

class I18nManager:
    """Main i18n controller.

    Manages translation catalogs for multiple locales and provides
    translation, formatting, and locale detection.

    Usage:
        i18n = I18nManager(default_locale="zh-CN")
        i18n.add_translations("zh-CN", {"hello": "你好", "items": {"one": "{count}项", "other": "{count}项"}})
        i18n.add_translations("en-US", {"hello": "Hello", "items": {"one": "{count} item", "other": "{count} items"}})
        i18n.t("hello")          # → "你好"
        i18n.t("items", count=5) # → "5项"
    """

    def __init__(self, default_locale: str = "en-US") -> None:
        self.default_locale = default_locale
        self._current_locale = default_locale
        self._catalogs: dict[str, TranslationCatalog] = {}
        self._fallback_locale = "en-US"
        self._ensure_catalog(default_locale)
        self._ensure_catalog(self._fallback_locale)

    def _ensure_catalog(self, locale: str) -> TranslationCatalog:
        if locale not in self._catalogs:
            self._catalogs[locale] = TranslationCatalog(locale)
        return self._catalogs[locale]

    @property
    def current_locale(self) -> str:
        return self._current_locale

    @current_locale.setter
    def current_locale(self, locale: str) -> None:
        self._current_locale = locale
        self._ensure_catalog(locale)

    def add_translations(self, locale: str, entries: dict[str, Any]) -> None:
        """Add translations for a locale."""
        catalog = self._ensure_catalog(locale)
        catalog.add_many(entries)

    def t(self, key: str, locale: str = "", **kwargs: Any) -> str:
        """Translate a key in the current or specified locale."""
        target_locale = locale or self._current_locale
        catalog = self._catalogs.get(target_locale)
        if catalog and catalog.has(key):
            return catalog.translate(key, **kwargs)

        # Fallback to fallback locale
        fallback = self._catalogs.get(self._fallback_locale)
        if fallback and fallback.has(key):
            return fallback.translate(key, **kwargs)

        return key

    def detect_locale(self) -> str:
        """Auto-detect and set locale from environment."""
        detected = LocaleDetector.detect()
        self._current_locale = detected
        self._ensure_catalog(detected)
        return detected

    def detect_locale_from_text(self, text: str) -> str:
        """Detect locale from text and set as current."""
        detected = LocaleDetector.detect_from_text(text)
        self._current_locale = detected
        self._ensure_catalog(detected)
        return detected

    def format_number(self, value: float, decimals: int = 2, locale: str = "") -> str:
        """Format a number in the current or specified locale."""
        return format_number(locale or self._current_locale, value, decimals)

    def format_currency(self, value: float, currency: str = "", locale: str = "") -> str:
        """Format a currency value."""
        return format_currency(locale or self._current_locale, value, currency)

    def format_relative_time(self, seconds: float, locale: str = "") -> str:
        """Format relative time."""
        return format_relative_time(locale or self._current_locale, seconds)

    def plural_category(self, n: float, locale: str = "") -> PluralCategory:
        """Get plural category for a number."""
        return get_plural_category(locale or self._current_locale, n)

    def supported_locales(self) -> list[str]:
        """List locales that have translations."""
        return list(self._catalogs.keys())

    def get_catalog(self, locale: str = "") -> TranslationCatalog | None:
        """Get the catalog for a locale."""
        return self._catalogs.get(locale or self._current_locale)

    def get_stats(self) -> dict[str, Any]:
        """Get i18n statistics."""
        return {
            "current_locale": self._current_locale,
            "default_locale": self.default_locale,
            "fallback_locale": self._fallback_locale,
            "supported_locales": self.supported_locales(),
            "total_keys": {
                loc: cat.key_count for loc, cat in self._catalogs.items()
            },
        }
