"""GD Studio public API client with rate limiting, TTL caching, and cover upgrading."""

from __future__ import annotations

import threading
import time
import unicodedata
from collections import OrderedDict, deque
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Sequence

import httpx
from PIL import Image

from .audio_probe import probe_remote_audio
from .matcher import score_gd_candidate
from .models import (
    GD_SOURCE_CATALOG,
    GD_VALID_BRS,
    CoverArt,
    DownloadCancelledError,
    GDTrack,
    normalize_gd_source_id,
)

GD_API_URL = "https://music-api.gdstudio.xyz/api.php"
_DEAD_URL_STATUS_CODES = (403, 404, 410)
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class RateLimiter:
    """Thread-safe spacing and sliding 5-minute window limiter for GD Studio API."""

    def __init__(
        self,
        min_interval_sec: float = 1.2,
        max_per_window: int = 45,
        window_sec: float = 300.0,
    ) -> None:
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self.max_per_window = max(1, int(max_per_window))
        self.window_sec = max(1.0, float(window_sec))
        self._lock = threading.Lock()
        self._timestamps: deque[float] = deque()
        self._last_request_at = 0.0

    @staticmethod
    def _sleep_cancellable(
        duration: float,
        cancel_event: threading.Event | None,
    ) -> None:
        deadline = time.monotonic() + max(0.0, duration)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError("已取消")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.2))

    def acquire(
        self,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Block until both minimum spacing and 5-minute window limits allow a request."""
        last_notified = 0.0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError("已取消")
            wait_for = 0.0
            window_wait = 0.0
            with self._lock:
                now = time.monotonic()
                cutoff = now - self.window_sec
                while self._timestamps and self._timestamps[0] <= cutoff:
                    self._timestamps.popleft()

                if len(self._timestamps) >= self.max_per_window:
                    window_wait = self._timestamps[0] + self.window_sec - now + 0.05
                    wait_for = max(wait_for, window_wait)

                since_last = now - self._last_request_at
                if self._last_request_at > 0 and since_last < self.min_interval_sec:
                    wait_for = max(wait_for, self.min_interval_sec - since_last)

                if wait_for <= 0:
                    self._last_request_at = now
                    self._timestamps.append(now)
                    return

            if wait_cb is not None and window_wait > 2.0:
                now_m = time.monotonic()
                if now_m - last_notified >= 1.0:
                    last_notified = now_m
                    wait_cb(wait_for)

            self._sleep_cancellable(min(wait_for, 1.0), cancel_event)


class GDClient:
    """Client for GD Studio's official public music API (default joox & netease, plus custom sources)."""

    SUPPORTED_SOURCES = ("joox", "netease")
    KNOWN_SOURCES = tuple(sid for sid, _, _ in GD_SOURCE_CATALOG)

    def __init__(
        self,
        min_interval_sec: float = 1.2,
        cache_ttl_sec: float = 900.0,
        url_cache_ttl_sec: float = 180.0,
        api_client: httpx.Client | None = None,
        cdn_client: httpx.Client | None = None,
        max_cache_entries: int = 256,
        max_cover_entries: int = 32,
    ) -> None:
        self.rate_limiter = RateLimiter(min_interval_sec=min_interval_sec)
        self.cache_ttl_sec = cache_ttl_sec
        self.url_cache_ttl_sec = min(float(cache_ttl_sec), max(1.0, float(url_cache_ttl_sec)))
        self._max_cache_entries = max(16, int(max_cache_entries))
        self._max_cover_entries = max(4, int(max_cover_entries))
        self._cache_lock = threading.Lock()
        self._cache: OrderedDict[tuple[Any, ...], tuple[float, Any]] = OrderedDict()
        self._cover_cache: OrderedDict[tuple[Any, ...], tuple[float, CoverArt]] = OrderedDict()
        self._owns_api = api_client is None
        self._owns_cdn = cdn_client is None
        pool_limits = httpx.Limits(
            max_connections=20,
            max_keepalive_connections=10,
            keepalive_expiry=60.0,
        )
        self.api_client = api_client or httpx.Client(
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"User-Agent": DEFAULT_UA},
            follow_redirects=True,
            limits=pool_limits,
            http2=True,
        )
        self.cdn_client = cdn_client or httpx.Client(
            timeout=httpx.Timeout(30.0, connect=10.0),
            headers={"User-Agent": DEFAULT_UA},
            follow_redirects=True,
            limits=pool_limits,
            http2=True,
        )

    def set_min_interval(self, min_interval_sec: float) -> None:
        self.rate_limiter.min_interval_sec = max(0.0, float(min_interval_sec))

    def close(self) -> None:
        if self._owns_api:
            self.api_client.close()
        if self._owns_cdn:
            self.cdn_client.close()

    def _cache_store_for(self, key: tuple[Any, ...]) -> tuple[OrderedDict[tuple[Any, ...], tuple[float, Any]], int]:
        if key and key[0] == "cover":
            return self._cover_cache, self._max_cover_entries
        return self._cache, self._max_cache_entries

    def _cache_get(self, key: tuple[Any, ...]) -> Any | None:
        now = time.monotonic()
        store, _ = self._cache_store_for(key)
        with self._cache_lock:
            entry = store.get(key)
            if entry is None:
                return None
            expires_at, val = entry
            if now > expires_at:
                store.pop(key, None)
                return None
            store.move_to_end(key)
            return val

    def _cache_set(
        self,
        key: tuple[Any, ...],
        value: Any,
        *,
        ttl_sec: float | None = None,
    ) -> None:
        now = time.monotonic()
        effective_ttl = self.cache_ttl_sec if ttl_sec is None else float(ttl_sec)
        store, cap = self._cache_store_for(key)
        with self._cache_lock:
            store[key] = (now + effective_ttl, value)
            store.move_to_end(key)
            if len(store) > cap:
                expired = [k for k, (exp, _) in store.items() if now > exp]
                for k in expired:
                    store.pop(k, None)
                while len(store) > cap:
                    store.popitem(last=False)

    def _cache_delete(self, key: tuple[Any, ...]) -> None:
        store, _ = self._cache_store_for(key)
        with self._cache_lock:
            store.pop(key, None)

    def invalidate_track_audio_cache(
        self,
        source: str,
        track_id: str,
        br: int | None = None,
    ) -> None:
        """Drop cached signed audio URL and probe results for a track (all bitrates when `br` is None)."""
        target_brs = (int(br),) if br is not None else GD_VALID_BRS
        with self._cache_lock:
            for b in target_brs:
                self._cache.pop(("probe", source, track_id, b), None)
                url_params = {"types": "url", "source": source, "id": track_id, "br": b}
                url_key = ("json", tuple(sorted((k, str(v)) for k, v in url_params.items())))
                self._cache.pop(url_key, None)

    def _request_json_with_meta(
        self,
        params: dict[str, Any],
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
        *,
        ttl_sec: float | None = None,
        bypass_cache: bool = False,
    ) -> tuple[Any, bool]:
        cache_key = ("json", tuple(sorted((k, str(v)) for k, v in params.items())))
        if not bypass_cache:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached, True

        backoffs = (2.0, 5.0, 10.0)
        last_exc: Exception | None = None
        for attempt in range(len(backoffs) + 1):
            self.rate_limiter.acquire(cancel_event=cancel_event, wait_cb=wait_cb)
            # Re-check cache in case a concurrent caller populated the same key while waiting
            if not bypass_cache:
                cached = self._cache_get(cache_key)
                if cached is not None:
                    return cached, True
            try:
                resp = self.api_client.get(GD_API_URL, params=params)
                if resp.status_code == 503 and attempt < len(backoffs):
                    RateLimiter._sleep_cancellable(backoffs[attempt], cancel_event)
                    continue
                resp.raise_for_status()
                data = resp.json()
                self._cache_set(cache_key, data, ttl_sec=ttl_sec)
                return data, False
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < len(backoffs):
                    RateLimiter._sleep_cancellable(backoffs[attempt], cancel_event)
                    continue
                raise
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code == 503 and attempt < len(backoffs):
                    RateLimiter._sleep_cancellable(backoffs[attempt], cancel_event)
                    continue
                raise

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("GD API request failed unexpectedly")

    def _request_json(
        self,
        params: dict[str, Any],
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
        *,
        ttl_sec: float | None = None,
        bypass_cache: bool = False,
    ) -> Any:
        data, _ = self._request_json_with_meta(
            params,
            cancel_event=cancel_event,
            wait_cb=wait_cb,
            ttl_sec=ttl_sec,
            bypass_cache=bypass_cache,
        )
        return data

    def search(
        self,
        keyword: str,
        source: str = "netease",
        count: int = 10,
        page: int = 1,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> list[GDTrack]:
        """Search songs on a single GD source (e.g. `joox`, `netease`, `bilibili`, `qobuz`)."""
        clean_kw = unicodedata.normalize("NFC", keyword).strip()
        if not clean_kw:
            return []
        clean_source = normalize_gd_source_id(source)
        if not clean_source:
            raise ValueError(f"不支援的 GD 音源代碼: {source}")

        data = self._request_json(
            {
                "types": "search",
                "source": clean_source,
                "name": clean_kw,
                "count": count,
                "pages": page,
            },
            cancel_event=cancel_event,
            wait_cb=wait_cb,
        )
        if not isinstance(data, list):
            return []

        tracks: list[GDTrack] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            artists_raw = item.get("artist") or []
            if isinstance(artists_raw, str):
                artists = [unicodedata.normalize("NFC", artists_raw).strip()]
            elif isinstance(artists_raw, list):
                artists = [
                    unicodedata.normalize("NFC", str(a)).strip()
                    for a in artists_raw
                    if str(a).strip()
                ]
            else:
                artists = []

            tracks.append(
                GDTrack(
                    id=str(item.get("id") or ""),
                    name=unicodedata.normalize("NFC", str(item.get("name") or "")),
                    artists=artists,
                    album=unicodedata.normalize("NFC", str(item.get("album") or "")),
                    pic_id=str(item.get("pic_id") or ""),
                    lyric_id=str(item.get("lyric_id") or item.get("id") or ""),
                    source=str(item.get("source") or clean_source),
                )
            )
        return tracks

    def search_sources(
        self,
        keyword: str,
        sources: Sequence[str],
        count: int = 8,
        expected_artist: str | None = None,
        expected_title: str | None = None,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> list[GDTrack]:
        """Search across an ordered list of GD sources, score candidates, and rank studio matches first."""
        ordered: list[str] = []
        seen: set[str] = set()
        for src in sources:
            sid = normalize_gd_source_id(src)
            if sid and sid not in seen:
                seen.add(sid)
                ordered.append(sid)
        if not ordered:
            ordered = list(self.SUPPORTED_SOURCES)

        combined: list[GDTrack] = []
        errors: list[Exception] = []

        for source in ordered:
            try:
                combined.extend(
                    self.search(
                        keyword,
                        source=source,
                        count=count,
                        page=1,
                        cancel_event=cancel_event,
                        wait_cb=wait_cb,
                    )
                )
            except DownloadCancelledError:
                raise
            except Exception as exc:
                errors.append(exc)

        if not combined and errors:
            raise errors[0]

        for track in combined:
            score, penalized = score_gd_candidate(
                keyword,
                track,
                expected_artist=expected_artist,
                expected_title=expected_title,
            )
            track.match_score = score
            track.is_variant_penalized = penalized

        priority = {src: idx for idx, src in enumerate(ordered)}
        combined.sort(
            key=lambda t: (
                -t.match_score,
                1 if t.is_variant_penalized else 0,
                priority.get(t.source, len(ordered)),
            )
        )
        return combined

    def search_both(
        self,
        keyword: str,
        count: int = 8,
        expected_artist: str | None = None,
        expected_title: str | None = None,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> list[GDTrack]:
        """Search both joox and netease, score candidates accurately, and rank studio matches first."""
        return self.search_sources(
            keyword,
            self.SUPPORTED_SOURCES,
            count=count,
            expected_artist=expected_artist,
            expected_title=expected_title,
            cancel_event=cancel_event,
            wait_cb=wait_cb,
        )

    def search_fast_for_local(
        self,
        keyword: str,
        count: int = 8,
        expected_artist: str | None = None,
        expected_title: str | None = None,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> list[GDTrack]:
        """Query netease first; if top match >= 98.0 (unpenalized), skip joox to save batch quota."""
        combined: list[GDTrack] = []
        errors: list[Exception] = []

        try:
            ne_tracks = self.search(
                keyword,
                source="netease",
                count=count,
                page=1,
                cancel_event=cancel_event,
                wait_cb=wait_cb,
            )
            for track in ne_tracks:
                score, penalized = score_gd_candidate(
                    keyword,
                    track,
                    expected_artist=expected_artist,
                    expected_title=expected_title,
                )
                track.match_score = score
                track.is_variant_penalized = penalized
            ne_tracks.sort(key=lambda t: (-t.match_score, 1 if t.is_variant_penalized else 0))
            if ne_tracks and ne_tracks[0].match_score >= 98.0 and not ne_tracks[0].is_variant_penalized:
                return ne_tracks
            combined.extend(ne_tracks)
        except DownloadCancelledError:
            raise
        except Exception as exc:
            errors.append(exc)

        try:
            jx_tracks = self.search(
                keyword,
                source="joox",
                count=count,
                page=1,
                cancel_event=cancel_event,
                wait_cb=wait_cb,
            )
            for track in jx_tracks:
                score, penalized = score_gd_candidate(
                    keyword,
                    track,
                    expected_artist=expected_artist,
                    expected_title=expected_title,
                )
                track.match_score = score
                track.is_variant_penalized = penalized
            combined.extend(jx_tracks)
        except DownloadCancelledError:
            raise
        except Exception as exc:
            errors.append(exc)

        if not combined and errors:
            raise errors[0]

        combined.sort(
            key=lambda t: (
                -t.match_score,
                1 if t.is_variant_penalized else 0,
                0 if t.source == "joox" else 1,
            )
        )
        return combined

    def _get_audio_url_internal(
        self,
        source: str,
        track_id: str,
        br: int = 999,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
        *,
        bypass_cache: bool = False,
    ) -> tuple[str, int, int, bool]:
        data, was_cached = self._request_json_with_meta(
            {
                "types": "url",
                "source": source,
                "id": track_id,
                "br": br,
            },
            cancel_event=cancel_event,
            wait_cb=wait_cb,
            ttl_sec=self.url_cache_ttl_sec,
            bypass_cache=bypass_cache,
        )
        if not isinstance(data, dict):
            return "", -1, 0, was_cached
        url = str(data.get("url") or "").strip()
        try:
            actual_br = int(data.get("br") or -1)
        except (TypeError, ValueError):
            actual_br = -1
        try:
            size = int(data.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if not url or actual_br == -1:
            return "", -1, 0, was_cached
        return url, actual_br, size, was_cached

    def get_audio_url(
        self,
        source: str,
        track_id: str,
        br: int = 999,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
        *,
        bypass_cache: bool = False,
    ) -> tuple[str, int, int]:
        """Fetch direct stream URL, reported bitrate, and reported byte size from GD API."""
        url, actual_br, size, _ = self._get_audio_url_internal(
            source,
            track_id,
            br=br,
            cancel_event=cancel_event,
            wait_cb=wait_cb,
            bypass_cache=bypass_cache,
        )
        return url, actual_br, size

    @staticmethod
    def _fallback_brs_for(source: str, requested_br: int) -> tuple[int, ...]:
        lower = [b for b in GD_VALID_BRS if b < requested_br]
        # JOOX maps br=740 identically to br=999 (F000...flac), so skip 740 to avoid a duplicate dead call
        if source == "joox" and requested_br == 999:
            lower = [b for b in lower if b != 740]
        return tuple(lower)

    def probe_track_audio(
        self,
        track: GDTrack,
        br: int = 999,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> GDTrack:
        """Resolve audio URL and verify real stream quality, downgrading cleanly on dead CDN links."""
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("已取消")
        cache_key = ("probe", track.source, track.id, br)
        cached = self._cache_get(cache_key)
        if cached is not None:
            url, quality = cached
            return replace(track, audio_url=url, quality=quality)

        def _probe_tier(req_br: int, failed_paths: set[str]) -> tuple[str, Any, bool]:
            """Return (url, quality, should_try_lower_tier)."""
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError("已取消")
            try:
                url, actual_br, size, was_cached = self._get_audio_url_internal(
                    track.source,
                    track.id,
                    br=req_br,
                    cancel_event=cancel_event,
                    wait_cb=wait_cb,
                )
            except DownloadCancelledError:
                raise
            except (httpx.HTTPError, ValueError):
                return "", None, False

            if not url:
                return "", None, False
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError("已取消")

            url_path = url.split("?", 1)[0]
            if url_path in failed_paths:
                return "", None, True

            try:
                quality = probe_remote_audio(
                    self.cdn_client,
                    url,
                    reported_br=actual_br,
                    reported_size=size,
                )
                return url, quality, False
            except DownloadCancelledError:
                raise
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in _DEAD_URL_STATUS_CODES:
                    self.invalidate_track_audio_cache(track.source, track.id, br=req_br)
                    if was_cached:
                        try:
                            fresh_url, fresh_br, fresh_size, _ = self._get_audio_url_internal(
                                track.source,
                                track.id,
                                br=req_br,
                                cancel_event=cancel_event,
                                wait_cb=wait_cb,
                                bypass_cache=True,
                            )
                        except DownloadCancelledError:
                            raise
                        except (httpx.HTTPError, ValueError):
                            fresh_url, fresh_br, fresh_size = "", -1, 0
                        if fresh_url and fresh_url != url:
                            try:
                                quality = probe_remote_audio(
                                    self.cdn_client,
                                    fresh_url,
                                    reported_br=fresh_br,
                                    reported_size=fresh_size,
                                )
                                return fresh_url, quality, False
                            except DownloadCancelledError:
                                raise
                            except httpx.HTTPStatusError as exc2:
                                if exc2.response.status_code in _DEAD_URL_STATUS_CODES:
                                    self.invalidate_track_audio_cache(track.source, track.id, br=req_br)
                                    failed_paths.add(fresh_url.split("?", 1)[0])
                                    failed_paths.add(url_path)
                                    return "", None, True
                                return "", None, False
                            except (httpx.HTTPError, ValueError):
                                return "", None, False
                    failed_paths.add(url_path)
                    return "", None, True
                return "", None, False
            except (httpx.HTTPError, ValueError):
                return "", None, False

        failed_paths: set[str] = set()
        url, quality, try_lower = _probe_tier(br, failed_paths)
        downgraded = False
        if not url and try_lower:
            for fb_br in self._fallback_brs_for(track.source, br):
                url, quality, try_lower = _probe_tier(fb_br, failed_paths)
                if url and quality is not None:
                    downgraded = True
                    break
                if not try_lower:
                    break

        if not url or quality is None:
            return replace(track, audio_url="", quality=None)

        if downgraded:
            quality = replace(quality, downgraded_from_br=br)

        self._cache_set(cache_key, (url, quality), ttl_sec=self.url_cache_ttl_sec)
        return replace(track, audio_url=url, quality=quality)

    def download_audio(
        self,
        url: str,
        dest_path: Path,
        progress_cb: Callable[[int, int | None], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        """Stream-download remote audio to `dest_path` with progress and cancellation support."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = dest_path.with_name(dest_path.name + ".part")
        downloaded = 0

        try:
            with self.cdn_client.stream("GET", url, follow_redirects=True) as resp:
                resp.raise_for_status()
                cl_raw = resp.headers.get("Content-Length", "")
                total_bytes = int(cl_raw) if cl_raw.isdigit() else None
                if progress_cb:
                    progress_cb(0, total_bytes)

                with part_path.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelledError("已取消下載")
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb:
                            progress_cb(downloaded, total_bytes)

            part_path.replace(dest_path)
            return dest_path
        except Exception:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _upgrade_cover_url(source: str, url: str) -> str | None:
        if not url:
            return None
        if source == "netease" and "?param=" in url:
            return url.split("?param=", 1)[0]
        if source == "joox" and (url.endswith("/500") or url.endswith("/300")):
            return url.rsplit("/", 1)[0] + "/1000"
        if source == "qobuz" and url.endswith("_230.jpg"):
            return url[:-8] + "_600.jpg"
        return None

    def _download_valid_cover(self, url: str) -> CoverArt | None:
        try:
            resp = self.cdn_client.get(url, follow_redirects=True)
            resp.raise_for_status()
            raw = resp.content
            if not raw:
                return None
            with Image.open(BytesIO(raw)) as img:
                img.verify()
            with Image.open(BytesIO(raw)) as img:
                width, height = img.size
                fmt = (img.format or "JPEG").upper()
            mime = {
                "JPEG": "image/jpeg",
                "JPG": "image/jpeg",
                "PNG": "image/png",
                "WEBP": "image/webp",
                "GIF": "image/gif",
            }.get(fmt, "image/jpeg")
            return CoverArt(data=raw, mime=mime, width=width, height=height, source_url=url)
        except Exception:
            return None

    def get_best_cover(
        self,
        source: str,
        pic_id: str,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> CoverArt | None:
        """Fetch cover URL via GD API and upgrade to full-resolution cover when available."""
        if not pic_id:
            return None
        cache_key = ("cover", source, pic_id)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        try:
            data = self._request_json(
                {
                    "types": "pic",
                    "source": source,
                    "id": pic_id,
                    "size": 500,
                },
                cancel_event=cancel_event,
                wait_cb=wait_cb,
            )
        except DownloadCancelledError:
            raise
        except (httpx.HTTPError, ValueError):
            return None
        base_url = str(data.get("url") or "").strip() if isinstance(data, dict) else ""
        if not base_url:
            return None

        upgraded_url = self._upgrade_cover_url(source, base_url)
        art: CoverArt | None = None
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("已取消")
        if upgraded_url:
            art = self._download_valid_cover(upgraded_url)
        if art is None:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError("已取消")
            art = self._download_valid_cover(base_url)

        if art is not None:
            self._cache_set(cache_key, art)
        return art

    def get_original_lyric(
        self,
        source: str,
        lyric_id: str,
        cancel_event: threading.Event | None = None,
        wait_cb: Callable[[float], None] | None = None,
    ) -> str:
        """Fetch GD fallback lyric keeping ONLY original `lyric` and discarding `tlyric`."""
        if not lyric_id:
            return ""
        try:
            data = self._request_json(
                {
                    "types": "lyric",
                    "source": source,
                    "id": lyric_id,
                },
                cancel_event=cancel_event,
                wait_cb=wait_cb,
            )
        except DownloadCancelledError:
            raise
        except (httpx.HTTPError, ValueError):
            return ""
        if not isinstance(data, dict):
            return ""
        return str(data.get("lyric") or "").strip()
