"""
Extracts a mono 16kHz WAV audio track from a video file using FFmpeg.
16kHz mono is what Whisper expects internally, so extracting at that
rate avoids an extra resample step and keeps the file small.

Also handles leading silence: instructors open the room early and wait for the
student, so a recording routinely begins with 15-20 minutes of nothing. Every
second of that is paid for by whisper and (if enabled) pyannote.
"""
from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

from .config import settings

logger = logging.getLogger(__name__)


class AudioExtractionError(Exception):
    pass


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    """
    Run an ffmpeg/ffprobe command, turning "binary not installed" into an
    error that says so.

    Without this, a missing ffmpeg surfaces as a bare
    `FileNotFoundError: [WinError 2] The system cannot find the file
    specified` (or ENOENT on Linux) that names neither ffmpeg nor the file
    it supposedly can't find — it reads like the *video* is missing. That
    message then gets stored verbatim as the session's error_message and
    shown to the user, who has no way to act on it.
    """
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise AudioExtractionError(
            f"'{cmd[0]}' was not found on PATH. The transcription pipeline shells out to "
            f"both ffmpeg and ffprobe; install FFmpeg and make sure they're on the PATH of "
            f"the process running the Celery worker (a PATH change won't reach an "
            f"already-running shell — restart it)."
        ) from exc


def extract_audio(video_path: Path, session_id: str, sample_rate: int = 16000) -> Path:
    settings.ensure_dirs()
    audio_path = settings.AUDIO_DIR / f"{session_id}.wav"

    cmd = [
        "ffmpeg",
        "-y",  # overwrite
        "-i", str(video_path),
        "-vn",  # no video
        "-ac", "1",  # mono
        "-ar", str(sample_rate),
        "-acodec", "pcm_s16le",
        str(audio_path),
    ]

    logger.info("Extracting audio: %s", " ".join(cmd))
    result = _run(cmd)

    if result.returncode != 0:
        raise AudioExtractionError(
            f"ffmpeg failed (code {result.returncode}) for {video_path}:\n{result.stderr[-2000:]}"
        )
    if not audio_path.exists() or audio_path.stat().st_size == 0:
        raise AudioExtractionError(f"ffmpeg reported success but produced no audio for {video_path}")

    logger.info("Extracted audio -> %s (%.1f MB)", audio_path, audio_path.stat().st_size / (1024 * 1024))
    return audio_path


class SilentAudioError(AudioExtractionError):
    """The audio contains no speech at all."""


def find_first_speech(audio_path: Path) -> float:
    """
    Return the timestamp (seconds) where speech first begins.

    Instructors open the room early and wait, so recordings routinely start with
    15-20 minutes of an empty room (measured: 14.0 min on a real 78.5-min
    session, silent at -91 dB then speech at -23 dB). Whisper VAD-skips silence
    cheaply, but pyannote does not, and every stage still has to stream through
    it. Trimming it is free speed.

    Raises SilentAudioError when the file has no speech anywhere. That check is
    worth as much as the trimming: two of the three real recordings we were
    given had completely dead audio tracks (3 kb/s AAC, -91 dB throughout, from
    a 640x360 Zoom view). Catching that here costs seconds; discovering it after
    a 10-minute transcription costs ten minutes and produces a confusing
    "0 segments" instead of "this recording has no sound".
    """
    cmd = [
        "ffmpeg", "-i", str(audio_path),
        "-af", f"silencedetect=noise={settings.SILENCE_THRESHOLD_DB}dB:d=1.0",
        "-f", "null", "-",
    ]
    stderr = _run(cmd).stderr

    starts = [float(m) for m in re.findall(r"silence_start: (-?[\d.]+)", stderr)]
    ends = [float(m) for m in re.findall(r"silence_end: ([\d.]+)", stderr)]

    duration = get_duration_seconds(audio_path)

    # Wholly silent file: silence starts at ~0 and never really ends.
    #
    # Note ffmpeg DOES emit a silence_end at EOF in this case, so "no
    # silence_end" is not a sufficient test — it has to be "silence ran to the
    # end of the file". Getting this wrong means a dead recording sails past
    # here into a 10-minute transcription that returns zero segments, and the
    # user is told nothing useful. Two of the first three real recordings we
    # were given were exactly this case.
    silent_to_eof = not ends or ends[0] >= duration - 1.0
    if starts and starts[0] <= 1.0 and silent_to_eof:
        raise SilentAudioError(
            f"This recording has no audible sound anywhere ({duration/60:.0f} minutes of "
            f"silence below {settings.SILENCE_THRESHOLD_DB}dB). There is nothing to "
            f"transcribe. This usually means the recording captured video but no audio — "
            f"play the source file and check you can hear it before resubmitting."
        )

    # Leading silence only counts if the file *starts* silent.
    if not starts or starts[0] > 1.0 or not ends:
        return 0.0

    first_speech = ends[0]
    if first_speech < settings.MIN_LEADING_SILENCE_SECONDS:
        # A couple of seconds of quiet at the top isn't worth a re-encode.
        return 0.0
    if first_speech > duration * 0.9:
        # Speech only in the last 10%: more likely a broken recording than a
        # long wait. Don't silently throw away 90% of a session.
        logger.warning(
            "First speech at %.0fs of a %.0fs file (%.0f%%) — suspicious, not trimming",
            first_speech, duration, 100 * first_speech / duration,
        )
        return 0.0
    return first_speech


def trim_leading_silence(audio_path: Path, session_id: str) -> tuple[Path, float]:
    """
    Drop the dead air before the first word.

    Returns (path_to_use, offset_seconds). The offset is how much was removed —
    callers MUST add it back to every timestamp, or the report's evidence
    quotes will point at the wrong moment in the original recording. That
    matters: a reviewer clicks "[16:04]" expecting to hear that exact line.
    """
    if not settings.TRIM_LEADING_SILENCE:
        return audio_path, 0.0

    offset = find_first_speech(audio_path)
    if offset <= 0:
        logger.info("No significant leading silence")
        return audio_path, 0.0

    out = settings.AUDIO_DIR / f"{session_id}_trimmed.wav"
    # -c copy is not an option on WAV with -ss (it would cut on a byte
    # boundary); re-encoding PCM is exact and cheap.
    result = _run([
        "ffmpeg", "-y", "-ss", f"{offset:.3f}", "-i", str(audio_path),
        "-acodec", "pcm_s16le", "-ac", "1", "-ar", "16000", str(out),
    ])
    if result.returncode != 0 or not out.exists():
        logger.warning("Trim failed, using untrimmed audio: %s", result.stderr[-400:])
        return audio_path, 0.0

    logger.info(
        "Trimmed %.1f min of leading silence (speech starts at %s); %.1f min of audio remains",
        offset / 60, _mmss(offset), get_duration_seconds(out) / 60,
    )
    return out, offset


def _mmss(seconds: float) -> str:
    return f"{int(seconds)//60:02d}:{int(seconds)%60:02d}"


def get_duration_seconds(media_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    result = _run(cmd)
    if result.returncode != 0:
        raise AudioExtractionError(f"ffprobe failed for {media_path}: {result.stderr}")
    return float(result.stdout.strip())
