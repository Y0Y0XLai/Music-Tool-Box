"""Atomic persistence for persistent GD download queue & history (`tasks.json`)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .config import get_app_root
from .models import AudioQualityInfo, GDQueueItem, GDTrack


def _quality_to_dict(quality: AudioQualityInfo | None) -> dict[str, Any] | None:
    if quality is None:
        return None
    return {
        "is_flac": bool(quality.is_flac),
        "bits_per_sample": quality.bits_per_sample,
        "sample_rate_hz": quality.sample_rate_hz,
        "channels": quality.channels,
        "duration_sec": quality.duration_sec,
        "total_bytes": quality.total_bytes,
        "reported_br": quality.reported_br,
        "extension": quality.extension,
        "mime_type": quality.mime_type,
    }


def _dict_to_quality(data: Any) -> AudioQualityInfo | None:
    if not isinstance(data, dict):
        return None
    return AudioQualityInfo(
        is_flac=bool(data.get("is_flac", False)),
        bits_per_sample=data.get("bits_per_sample"),
        sample_rate_hz=data.get("sample_rate_hz"),
        channels=data.get("channels"),
        duration_sec=data.get("duration_sec"),
        total_bytes=data.get("total_bytes"),
        reported_br=data.get("reported_br"),
        extension=str(data.get("extension") or ".flac"),
        mime_type=str(data.get("mime_type") or ""),
    )


def _track_to_dict(track: GDTrack) -> dict[str, Any]:
    return {
        "id": track.id,
        "name": track.name,
        "artists": list(track.artists),
        "album": track.album,
        "pic_id": track.pic_id,
        "lyric_id": track.lyric_id,
        "source": track.source,
        "match_score": float(track.match_score),
        "is_variant_penalized": bool(track.is_variant_penalized),
        "quality": _quality_to_dict(track.quality),
    }


def _dict_to_track(data: Any) -> GDTrack | None:
    if not isinstance(data, dict):
        return None
    tid = str(data.get("id") or "").strip()
    name = str(data.get("name") or "").strip()
    source = str(data.get("source") or "").strip()
    if not tid or not source:
        return None
    raw_artists = data.get("artists")
    artists = [str(a) for a in raw_artists if isinstance(a, str)] if isinstance(raw_artists, list) else []
    try:
        score = float(data.get("match_score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    return GDTrack(
        id=tid,
        name=name,
        artists=artists,
        album=str(data.get("album") or ""),
        pic_id=str(data.get("pic_id") or ""),
        lyric_id=str(data.get("lyric_id") or ""),
        source=source,
        match_score=score,
        is_variant_penalized=bool(data.get("is_variant_penalized", False)),
        audio_url="",  # Remote URLs carry expiry tokens and must be re-resolved on retry.
        quality=_dict_to_quality(data.get("quality")),
    )


def queue_item_to_dict(item: GDQueueItem) -> dict[str, Any]:
    """Serialize a GDQueueItem into a JSON-compatible dictionary."""
    return {
        "task_id": item.task_id,
        "track": _track_to_dict(item.track),
        "candidates": [_track_to_dict(c) for c in item.candidates],
        "status": item.status,
        "error": item.error,
        "output_path": str(item.output_path) if item.output_path is not None else None,
        "progress": max(0, min(100, int(item.progress))),
        "downloaded_bytes": max(0, int(item.downloaded_bytes)),
        "total_bytes": max(0, int(item.total_bytes)),
        "created_at": item.created_at,
        "quality_text": item.quality_text,
    }


def _dict_to_queue_item(data: Any) -> GDQueueItem | None:
    if not isinstance(data, dict):
        return None
    track = _dict_to_track(data.get("track"))
    if track is None:
        return None
    raw_cands = data.get("candidates")
    candidates: list[GDTrack] = []
    if isinstance(raw_cands, list):
        for raw_c in raw_cands:
            parsed = _dict_to_track(raw_c)
            if parsed is not None:
                candidates.append(parsed)
    if not candidates:
        candidates = [track]

    status = str(data.get("status") or "待下載")
    progress = int(data.get("progress") or 0)
    downloaded = int(data.get("downloaded_bytes") or 0)
    if status.startswith("處理中") or status.startswith("下載中"):
        status = "待下載"
        progress = 0
        downloaded = 0

    out_raw = data.get("output_path")
    out_path = Path(out_raw) if isinstance(out_raw, str) and out_raw.strip() else None

    kwargs: dict[str, Any] = {
        "track": track,
        "candidates": candidates,
        "status": status,
        "error": str(data.get("error") or ""),
        "output_path": out_path,
        "progress": max(0, min(100, progress)),
        "downloaded_bytes": max(0, downloaded),
        "total_bytes": max(0, int(data.get("total_bytes") or 0)),
        "speed_bps": 0.0,
        "quality_text": str(data.get("quality_text") or ""),
    }
    if isinstance(data.get("task_id"), str) and data["task_id"].strip():
        kwargs["task_id"] = data["task_id"].strip()
    if isinstance(data.get("created_at"), str) and data["created_at"].strip():
        kwargs["created_at"] = data["created_at"].strip()
    return GDQueueItem(**kwargs)


def load_task_queue(path: Path | None = None) -> list[GDQueueItem]:
    """Load persisted GD task items from JSON, returning [] cleanly if missing or malformed."""
    target = path or (get_app_root() / "tasks.json")
    if not target.is_file():
        return []
    try:
        raw = target.read_text(encoding="utf-8")
        payload = json.loads(raw)
    except Exception:
        return []
    if not isinstance(payload, list):
        return []
    items: list[GDQueueItem] = []
    for entry in payload:
        parsed = _dict_to_queue_item(entry)
        if parsed is not None:
            items.append(parsed)
    return items


def save_task_queue(items: list[GDQueueItem], path: Path | None = None) -> Path:
    """Atomically persist GDQueueItem list as UTF-8 JSON."""
    target = path or (get_app_root() / "tasks.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    data = [queue_item_to_dict(it) for it in items]
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".mtb_tasks_", suffix=".json", dir=target.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target)
        return target
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
