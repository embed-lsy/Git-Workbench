"""User-facing text in two languages.

The source strings in the code are Chinese; they are also the translation keys. The English
table in `translations` maps them to English. Missing translations fall back to the Chinese
source, so an untranslated string stays readable instead of breaking the interface.

The language is read once from the same settings store the profile uses and is resolved when
`tr` is called for the first time; `set_language` overrides it for tests and embedded callers.
Changing the setting in the UI takes effect after a restart.
"""

from __future__ import annotations

import os
from threading import RLock

from .translations import ENGLISH

AUTO = "auto"
ZH = "zh"
EN = "en"
LANGUAGES = (AUTO, ZH, EN)
LANGUAGE_SETTING = "app/language"

_lock = RLock()
_language: str | None = None  # the resolved language; None until first use


def _settings():
    """The settings store the profile uses, or None when Qt is not available."""
    try:
        from PySide6.QtCore import QSettings
    except ImportError:
        return None
    custom = os.environ.get("GIT_WORKBENCH_SETTINGS", "")
    return QSettings(custom, QSettings.Format.IniFormat) if custom else QSettings("GitWorkbench", "GitWorkbench")


def _system_language() -> str:
    """The language of the operating system UI: Chinese or, for everything else, English."""
    try:
        from PySide6.QtCore import QLocale

        if QLocale.system().name().lower().startswith("zh"):
            return ZH
    except ImportError:
        pass
    try:
        import ctypes

        if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04:  # primary language: Chinese
            return ZH
    except (AttributeError, OSError):
        pass
    return EN


def _stored_preference() -> str:
    settings = _settings()
    if settings is None:
        return AUTO
    return settings.value(LANGUAGE_SETTING, AUTO, type=str)


def set_language(preference: str) -> None:
    """Resolves a preference (`auto`, `zh` or `en`) and stores it as the active language."""
    global _language
    resolved = _system_language() if preference == AUTO else preference
    if resolved not in (ZH, EN):
        resolved = ZH  # unknown values stay readable
    with _lock:
        _language = resolved


def language() -> str:
    """The active language, resolving the stored preference on first use."""
    global _language
    if _language is None:
        with _lock:
            if _language is None:
                set_language(_stored_preference())
    return _language


def tr(text: str, /, *fields, **named) -> str:
    """Translates a Chinese source string into the active language and formats its placeholders."""
    if text.__class__ is not str:
        return str(text).format(*fields, **named)
    if language() == EN:
        text = ENGLISH.get(text, text)
    if fields or named:
        return text.format(*fields, **named)
    return text
