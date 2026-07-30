"""
Downloads a session recording from a URL to local disk.

Supported today:
  - Direct video file URLs (.mp4, .mov, .mkv, ...)
  - Google Drive share links (public or shared-with-service-account files)
  - Generic fallback via yt-dlp (covers many hosts, but NOT auth-gated
    Zoom/Teams links — see notes below)

Explicitly NOT implemented as scraping, on purpose:
  - Zoom Cloud Recordings: Zoom recording links require an OAuth server-to-
    server app and the `/meetings/{id}/recordings` API. Scraping the share
    link is fragile and breaks Zoom's ToS. Use `download_from_zoom_api()`
    once you've registered an app — the interface is stubbed below.
  - Microsoft Teams: same story, via Microsoft Graph's
    `/me/onlineMeetings/{id}/recordings` endpoint. Stubbed below.

Both stubs raise NotImplementedError with instructions so this fails loudly
instead of silently trying (and breaking on) a scraper.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import urlparse

import requests

from .config import settings
from .schemas import SourceType

logger = logging.getLogger(__name__)


class DownloadError(Exception):
    pass


def detect_source_type(url: str) -> SourceType:
    host = urlparse(url).netloc.lower()

    if "drive.google.com" in host:
        return SourceType.GOOGLE_DRIVE
    # Zoom's own site (zoom.us share links) vs. a company's S3 bucket that
    # happens to store Zoom cloud recordings (e.g. "*-zoom-recordings.s3...
    # amazonaws.com", common with Zoom's BYOS / bring-your-own-storage
    # feature) are NOT the same thing. Only the former needs the OAuth API
    # path — the latter is just a normal pre-signed S3 URL.
    if "zoom.us" in host:
        return SourceType.ZOOM
    if "sharepoint.com" in host or "stream.microsoft.com" in host or "teams.microsoft.com" in host:
        return SourceType.MICROSOFT_TEAMS
    if "dropbox.com" in host:
        return SourceType.DROPBOX
    if re.search(r"\.(mp4|mov|mkv|webm|m4a|wav)$", urlparse(url).path.lower()):
        return SourceType.DIRECT_MP4
    return SourceType.GENERIC


def _check_s3_presigned_expiry(url: str) -> None:
    """
    If this looks like an S3 pre-signed URL (X-Amz-Date + X-Amz-Expires in
    the query string), verify it hasn't expired *before* spending time on a
    download that will just come back as a 403. Fails loudly with a clear
    message instead of a raw S3 XML error buried in a stack trace.
    """
    from datetime import datetime, timedelta, timezone
    from urllib.parse import parse_qs

    qs = parse_qs(urlparse(url).query)
    amz_date = qs.get("X-Amz-Date", [None])[0]
    amz_expires = qs.get("X-Amz-Expires", [None])[0]
    if not amz_date or not amz_expires:
        return  # not a presigned URL (or a format we don't recognize) — skip

    try:
        signed_at = datetime.strptime(amz_date, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        expires_at = signed_at + timedelta(seconds=int(amz_expires))
    except (ValueError, TypeError):
        return  # unrecognized date format — let the actual request surface any error

    now = datetime.now(timezone.utc)
    if now >= expires_at:
        raise DownloadError(
            f"This S3 pre-signed URL expired at {expires_at.isoformat()} "
            f"(signed {amz_date}, valid for {int(amz_expires) // 86400}d). "
            "Re-fetch a fresh URL from the source before retrying — presigned "
            "links can't be renewed after the fact."
        )
    remaining = expires_at - now
    if remaining < timedelta(hours=1):
        logger.warning("S3 presigned URL expires soon (%s remaining) — download it now.", remaining)


class SessionDownloader:
    def __init__(self):
        settings.ensure_dirs()

    def download(self, url: str, session_id: str) -> tuple[Path, SourceType]:
        """
        Download the recording for `url` and return (local_path, source_type).
        Raises DownloadError on failure.
        """
        source_type = detect_source_type(url)
        dest_dir = settings.RAW_VIDEO_DIR
        logger.info("Downloading session %s from %s (%s)", session_id, url, source_type)

        try:
            if source_type == SourceType.DIRECT_MP4:
                path = self._download_direct(url, dest_dir, session_id)
            elif source_type == SourceType.GOOGLE_DRIVE:
                path = self._download_google_drive(url, dest_dir, session_id)
            elif source_type == SourceType.ZOOM:
                path = self._download_from_zoom_api(url, dest_dir, session_id)
            elif source_type == SourceType.MICROSOFT_TEAMS:
                path = self._download_from_teams_api(url, dest_dir, session_id)
            else:
                path = self._download_generic(url, dest_dir, session_id)
        except DownloadError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise DownloadError(f"Failed to download {url}: {exc}") from exc

        return path, source_type

    # ------------------------------------------------------------------
    # Direct file URL
    # ------------------------------------------------------------------
    def _download_direct(self, url: str, dest_dir: Path, session_id: str) -> Path:
        _check_s3_presigned_expiry(url)

        ext = Path(urlparse(url).path).suffix or ".mp4"
        dest = dest_dir / f"{session_id}{ext}"

        with requests.get(url, stream=True, timeout=settings.DOWNLOAD_TIMEOUT_SECONDS) as r:
            r.raise_for_status()

            # A 403/expired presigned URL, or a bucket returning an access-
            # denied page, still comes back as HTTP 200-shaped XML/HTML in
            # some misconfigured setups. Refuse to save that as a .mp4.
            content_type = r.headers.get("content-type", "")
            if content_type and not any(t in content_type for t in ("video/", "application/octet-stream", "binary/")):
                raise DownloadError(
                    f"Expected a video file but got content-type '{content_type}'. "
                    "This usually means the URL is expired, access-denied, or not a "
                    "direct file link. First bytes of response were not checked to "
                    "avoid buffering a large error body — inspect the URL manually."
                )

            total = int(r.headers.get("content-length", 0))
            if total and total > settings.MAX_DOWNLOAD_SIZE_MB * 1024 * 1024:
                raise DownloadError(
                    f"File is {total / (1024*1024):.0f}MB, exceeds "
                    f"MAX_DOWNLOAD_SIZE_MB={settings.MAX_DOWNLOAD_SIZE_MB}"
                )
            written = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 1024):
                    f.write(chunk)
                    written += len(chunk)
                    if written > settings.MAX_DOWNLOAD_SIZE_MB * 1024 * 1024:
                        raise DownloadError("Download exceeded MAX_DOWNLOAD_SIZE_MB")

        logger.info("Downloaded %s (%.1f MB)", dest, dest.stat().st_size / (1024 * 1024))
        return dest

    # ------------------------------------------------------------------
    # Google Drive
    # ------------------------------------------------------------------
    def _download_google_drive(self, url: str, dest_dir: Path, session_id: str) -> Path:
        """
        Handles both:
          https://drive.google.com/file/d/<FILE_ID>/view
          https://drive.google.com/open?id=<FILE_ID>
        For files that require auth (private to a company Drive), swap this
        for the official Google Drive API with a service account instead of
        the public gdown path.
        """
        try:
            import gdown  # pip install gdown
        except ImportError as exc:
            raise DownloadError(
                "gdown is required for Google Drive downloads: pip install gdown"
            ) from exc

        file_id = self._extract_gdrive_file_id(url)
        if not file_id:
            raise DownloadError(f"Could not extract a file ID from Google Drive URL: {url}")

        dest = dest_dir / f"{session_id}.mp4"
        gdown.download(id=file_id, output=str(dest), quiet=False)

        if not dest.exists() or dest.stat().st_size == 0:
            raise DownloadError(
                "Google Drive download failed or returned an empty file. "
                "The file may require authenticated access — use the Drive API "
                "with a service account for private company files."
            )
        return dest

    @staticmethod
    def _extract_gdrive_file_id(url: str) -> str | None:
        m = re.search(r"/d/([a-zA-Z0-9_-]+)", url) or re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
        return m.group(1) if m else None

    # ------------------------------------------------------------------
    # Generic fallback (yt-dlp) — covers Dropbox share links, Vimeo,
    # YouTube (unlisted class recordings), and many other hosts.
    # ------------------------------------------------------------------
    def _download_generic(self, url: str, dest_dir: Path, session_id: str) -> Path:
        try:
            import yt_dlp
        except ImportError as exc:
            raise DownloadError("yt-dlp is required as a fallback downloader: pip install yt-dlp") from exc

        out_template = str(dest_dir / f"{session_id}.%(ext)s")
        ydl_opts = {
            "outtmpl": out_template,
            "format": "best[ext=mp4]/best",
            "quiet": True,
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)

        path = Path(filename)
        if not path.exists():
            raise DownloadError(f"yt-dlp reported success but file not found: {filename}")
        return path

    _download_dropbox = _download_generic

    # ------------------------------------------------------------------
    # Zoom / Teams — intentionally not scraped. Wire these up to the
    # official APIs once you have OAuth credentials.
    # ------------------------------------------------------------------
    def _download_from_zoom_api(self, url: str, dest_dir: Path, session_id: str) -> Path:
        raise NotImplementedError(
            "Zoom recording links can't be reliably scraped (they're auth-gated "
            "and expire). Implement this via Zoom's Server-to-Server OAuth app: "
            "1) create an app at marketplace.zoom.us, 2) get an access token, "
            "3) GET https://api.zoom.us/v2/meetings/{meetingId}/recordings, "
            "4) download the `download_url` for the recording file with the "
            "access token as a Bearer header."
        )

    def _download_from_teams_api(self, url: str, dest_dir: Path, session_id: str) -> Path:
        raise NotImplementedError(
            "Teams recordings require Microsoft Graph API access: "
            "register an app in Azure AD, request "
            "OnlineMeetingRecording.Read.All, then GET "
            "https://graph.microsoft.com/v1.0/me/onlineMeetings/{meetingId}/recordings"
        )
