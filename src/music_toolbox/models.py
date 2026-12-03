"""Core data models for Music Tool Box."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any


class DownloadCancelledError(Exception):
    """Raised when a user cancels an in-progress download."""


class FileConflictPolicy(Enum):
    """Output strategy when a destination audio file already exists on disk."""

    OVERWRITE = "overwrite"
    SKIP = "skip"
    RENAME = "rename"

    @property
    def label(self) -> str:
        match self:
            case FileConflictPolicy.OVERWRITE:
                return "覆寫同名檔案"
            case FileConflictPolicy.SKIP:
                return "跳過已存在檔案"
            case FileConflictPolicy.RENAME:
                return "自動編號改名，例如 (2)"


class CloseBehavior(Enum):
    """Action taken when the user clicks the main window close button."""

    ASK = "ask"
    MINIMIZE_TO_TRAY = "tray"
    EXIT = "exit"

    @property
    def label(self) -> str:
        match self:
            case CloseBehavior.ASK:
                return "每次詢問"
            case CloseBehavior.MINIMIZE_TO_TRAY:
                return "縮小至系統匣"
            case CloseBehavior.EXIT:
                return "直接退出"


class LyricsStyle(Enum):
    """Output lyric format styles supported by LDDC conversion and plain-text stripping."""

    ENHANCED_LRC = "enhanced_lrc"
    VERBATIM_LRC = "verbatim_lrc"
    LINE_LRC = "line_lrc"
    PLAIN_TEXT = "plain_text"

    @property
    def label(self) -> str:
        match self:
            case LyricsStyle.ENHANCED_LRC:
                return "增強型逐字 ([mm:ss]<mm:ss>字) · 相容度：中（逐字播放器）"
            case LyricsStyle.VERBATIM_LRC:
                return "方括弧逐字 ([mm:ss]字[mm:ss]) · 相容度：低（少數逐字引擎）"
            case LyricsStyle.LINE_LRC:
                return "逐行 LRC ([mm:ss]整行) · 相容度：高（通用同步播放器）"
            case LyricsStyle.PLAIN_TEXT:
                return "純文字（無時間戳）· 相容度：最高（內建播放器／靜態）"

    @property
    def short_label(self) -> str:
        """Compact label with compatibility level for MainWindow inline selector."""
        match self:
            case LyricsStyle.ENHANCED_LRC:
                return "增強型逐字 · 相容度：中"
            case LyricsStyle.VERBATIM_LRC:
                return "方括弧逐字 · 相容度：低"
            case LyricsStyle.LINE_LRC:
                return "逐行 LRC · 相容度：高"
            case LyricsStyle.PLAIN_TEXT:
                return "純文字（無時間戳）· 相容度：最高"


@dataclass(slots=True)
class AudioQualityInfo:
    """Measured or parsed technical metadata for a remote or local audio stream."""

    is_flac: bool = False
    bits_per_sample: int | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None
    duration_sec: float | None = None
    total_bytes: int | None = None
    reported_br: int | None = None
    extension: str = ".flac"
    mime_type: str = ""

    @property
    def is_24bit_lossless(self) -> bool:
        """Return True only when the stream is verified 24-bit FLAC."""
        return self.is_flac and self.bits_per_sample == 24

    def quality_label(self) -> str:
        """Format a concise human-readable quality badge."""
        parts: list[str] = []
        if self.is_flac:
            if self.bits_per_sample:
                parts.append(f"{self.bits_per_sample}-bit FLAC")
            else:
                parts.append("FLAC")
        elif self.extension:
            parts.append(self.extension.lstrip(".").upper())
        else:
            parts.append("未知格式")

        if self.sample_rate_hz:
            khz = self.sample_rate_hz / 1000.0
            parts.append(f"{khz:g} kHz")

        if self.total_bytes:
            mib = self.total_bytes / (1024 * 1024)
            parts.append(f"{mib:.1f} MiB")
        elif self.reported_br and self.reported_br > 0:
            parts.append(f"{self.reported_br} kbps")

        return " · ".join(parts)


@dataclass(slots=True)
class GDTrack:
    """Track candidate returned by GD Studio API."""

    id: str
    name: str
    artists: list[str]
    album: str
    pic_id: str
    lyric_id: str
    source: str
    match_score: float = 0.0
    is_variant_penalized: bool = False
    audio_url: str = ""
    quality: AudioQualityInfo | None = None

    @property
    def artist_str(self) -> str:
        """Return slash-delimited artist string."""
        return " / ".join(a for a in self.artists if a)

    @property
    def source_label(self) -> str:
        """Human-readable GD source name."""
        return {"joox": "JOOX", "netease": "網易雲"}.get(self.source, self.source)


@dataclass(slots=True)
class CoverArt:
    """Validated cover art payload ready for preview and container embedding."""

    data: bytes
    mime: str
    width: int
    height: int
    source_url: str = ""


@dataclass(slots=True)
class LyricResult:
    """Fetched lyric payload with provenance metadata."""

    text: str
    source_label: str
    is_verbatim: bool
    raw_source: str
    match_score: float = 0.0
    track_summary: str = ""
    censor_count: int = 0
    uncensored_from: str = ""
    short_source: str = ""
    raw_lyrics: Any = None
    raw_text: str = ""
    offset_ms: int = 0

    def display_label(self) -> str:
        """Build a concise, untruncated candidate label prefixed with verbatim/line type."""
        src_name = self.short_source or self.raw_source or self.source_label
        if self.is_verbatim:
            if self.censor_count > 0 and self.uncensored_from:
                head = f"[逐字 · 含*遮蔽({self.censor_count})] {src_name}（已部分還原）"
            elif self.censor_count > 0:
                head = f"[逐字 · 含*遮蔽({self.censor_count})] {src_name}"
            elif self.uncensored_from:
                head = f"[逐字] {src_name}（已還原*）"
            else:
                head = f"[逐字] {src_name}"
        else:
            if self.censor_count > 0:
                head = f"[逐行 · 含*遮蔽({self.censor_count})] {src_name}"
            else:
                head = f"[逐行] {src_name}"
        return f"{head} · {self.track_summary}" if self.track_summary else head


@dataclass(slots=True)
class BatchItem:
    """One local audio entry inside a batch folder completion queue."""

    audio_path: Path
    checked: bool = True
    status: str = "待處理"
    error: str = ""
    bundle: TrackBundle | None = None
    edited_title: str = ""
    edited_artist: str = ""
    edited_album: str = ""
    edited_lyrics: str = ""
    edited_cover: CoverArt | None = None
    edited_track_number: str = ""
    edited_year: str = ""
    edited_album_artist: str = ""
    output_path: Path | None = None


@dataclass(slots=True)
class GDQueueItem:
    """One GD track queued for batch high-res download and tag embedding."""

    track: GDTrack
    candidates: list[GDTrack] = field(default_factory=list)
    status: str = "待下載"
    error: str = ""
    output_path: Path | None = None
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    progress: int = 0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M"))
    quality_text: str = ""


@dataclass(slots=True)
class TrackBundle:
    """Resolved track metadata, audio probe, cover art, and lyric candidates."""

    selected_track: GDTrack
    probed_counterparts: list[GDTrack] = field(default_factory=list)
    local_audio_path: Path | None = None
    local_quality: AudioQualityInfo | None = None
    cover: CoverArt | None = None
    lyrics: LyricResult | None = None
    lyric_candidates: list[LyricResult] = field(default_factory=list)
    selection_note: str = ""
    original_meta: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class AppSettings:
    """User-configurable runtime preferences."""

    output_dir: str = field(default_factory=lambda: str(Path.cwd() / "output"))
    strict_24bit_only: bool = False
    lyrics_style: LyricsStyle = LyricsStyle.ENHANCED_LRC
    lrc_ms_digits: int = 3
    gd_min_interval_sec: float = 1.2
    local_overwrite_in_place: bool = False
    preserve_original_cover: bool = False
    theme_mode: str = "system"  # "system" | "light" | "dark"
    adaptive_accent: bool = True
    theme_preset: str = "default"  # "default" | "oled" | "graphite" | "midnight_blue" | "nord" | "warm_light"
    accent_color: str = ""  # "" = follow preset default, or "#RRGGBB"
    file_conflict_policy: FileConflictPolicy = FileConflictPolicy.OVERWRITE
    close_behavior: CloseBehavior = CloseBehavior.ASK
    minimize_to_tray: bool = False
    notify_on_complete: bool = True
    sidebar_visible: bool = True
    export_sidecar_lrc: bool = False
    filename_template: str = "{artist} - {title}"
    auto_open_output_on_complete: bool = False
    ui_font_size: int = 12
    window_width: int = 1280
    window_height: int = 820
    window_maximized: bool = False
    inspector_width: int = 520
    search_history: list[str] = field(default_factory=list)
    github_repo: str = ""
    check_update_on_startup: bool = False
    skipped_update_version: str = ""
