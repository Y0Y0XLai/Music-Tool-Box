"""Dynamic accent QSS overlay decoupling and compact media badge formatters."""

from __future__ import annotations

from functools import lru_cache

from ..models import AudioQualityInfo
from .theme import accent_fg_hex, build_app_qss, resolve_theme_palette


@lru_cache(maxsize=12)
def get_static_base_qss(
    *,
    is_dark: bool,
    preset: str = "default",
    base_font_px: int = 12,
) -> str:
    """Build and cache the heavy structural base QSS independent of cover-adaptive accent color."""
    base_pal = resolve_theme_palette(is_dark=is_dark, preset=preset)
    return build_app_qss(
        is_dark=is_dark,
        accent_hex=base_pal.accent,
        preset=preset,
        base_font_px=base_font_px,
    )


def build_accent_overlay_qss(*, accent_hex: str, is_dark: bool) -> str:
    """Build a lightweight (~1 KB) dynamic accent override stylesheet for fast track switching."""
    fg = accent_fg_hex(accent_hex)
    tint = "rgba(255, 255, 255, 0.14)" if is_dark else "rgba(0, 0, 0, 0.08)"
    return (
        f"QPushButton#PrimaryButton {{ background: {accent_hex}; color: {fg}; border-color: {accent_hex}; }}\n"
        f"QPushButton#PrimaryButton:hover {{ background: {accent_hex}; border-color: {fg}; }}\n"
        f"QPushButton#ModePillBtn:checked {{ background: {accent_hex}; color: {fg}; border-color: {accent_hex}; }}\n"
        f"QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {accent_hex}; }}\n"
        f"QProgressBar::chunk {{ background: {accent_hex}; }}\n"
        f"QSlider::sub-page:horizontal {{ background: {accent_hex}; }}\n"
        f"QSlider::handle:horizontal {{ border-color: {accent_hex}; }}\n"
        f"QTableWidget::item:selected {{ background: {tint}; }}\n"
    )


def compose_fast_theme_qss(
    *,
    is_dark: bool,
    accent_hex: str,
    preset: str = "default",
    base_font_px: int = 12,
) -> str:
    """Combine cached static structural QSS with a lightweight dynamic accent layer."""
    base = get_static_base_qss(is_dark=is_dark, preset=preset, base_font_px=base_font_px)
    overlay = build_accent_overlay_qss(accent_hex=accent_hex, is_dark=is_dark)
    return f"{base}\n/* Dynamic Accent Overlay */\n{overlay}"


def format_cover_badge_text(
    width: int,
    height: int,
    *,
    is_original: bool = True,
    transcoded: bool = False,
) -> str:
    """Format a compact cover corner badge such as ``原圖 3000×3000`` or ``轉檔 2048×2048``."""
    if width <= 0 or height <= 0:
        return ""
    prefix = "轉檔" if transcoded else ("原圖" if is_original else "封面")
    return f"{prefix} {width}×{height}"


def format_audio_badge_text(quality: AudioQualityInfo | None) -> str:
    """Format a compact audio quality badge such as ``真 24-bit``, ``FLAC``, or ``320K``."""
    if quality is None:
        return ""
    if quality.is_24bit_lossless:
        return "真 24-bit"
    if quality.is_flac:
        return "FLAC"
    if quality.reported_br:
        return f"{quality.reported_br}K"
    return (quality.extension or "").lstrip(".").upper()
