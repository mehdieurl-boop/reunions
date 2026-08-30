from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg
from tinytag import TinyTag


SUPPORTED_EXTENSIONS = {
    ".flac",
    ".m4a",
    ".mp3",
    ".mp4",
    ".mpeg",
    ".mpga",
    ".ogg",
    ".wav",
    ".webm",
}
# Keep a comfortable margin below the API's 25 MB multipart limit. MP3 is used
# for normalized uploads because it is broadly accepted by transcription APIs
# and by Windows audio tooling.
UPLOAD_TARGET_BYTES = 20 * 1024 * 1024
# Avoid ultra-low-rate, multi-hour MP3 files. They may be readable locally while
# still being rejected by an upstream audio decoder, and a single very long
# request is also a poor fit for the transcription model's finite context.
MP3_BITRATES_KBPS = (64,)
# The diarization endpoint rejects audio longer than 1,400 seconds. Keep a
# deliberate margin so rounding or encoder padding can never cross that limit.
MODEL_MAXIMUM_AUDIO_SECONDS = 1400
MAXIMUM_PART_SECONDS = 20 * 60
FRENCH_PASS_MAXIMUM_SECONDS = 5 * 60


class AudioPreparationError(RuntimeError):
    pass


@dataclass(slots=True)
class AudioPart:
    path: Path
    offset_seconds: float
    duration_seconds: float


@dataclass(slots=True)
class PreparedAudio:
    parts: list[AudioPart]
    temporary_dir: Path | None = None
    compressed: bool = False

    def cleanup(self) -> None:
        if self.temporary_dir and self.temporary_dir.exists():
            shutil.rmtree(self.temporary_dir, ignore_errors=True)


def is_supported(path: Path) -> bool:
    return path.suffix.casefold() in SUPPORTED_EXTENSIONS


def _ffmpeg_executable() -> str:
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - installation/environment dependent
        raise AudioPreparationError("FFmpeg est introuvable dans l'installation.") from exc


def probe_duration(path: Path) -> float:
    try:
        tag = TinyTag.get(path)
        if tag.duration and tag.duration > 0:
            return float(tag.duration)
    except Exception:
        pass

    command = [_ffmpeg_executable(), "-hide_banner", "-i", str(path), "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not match:
        raise AudioPreparationError("Impossible de lire la duree de ce fichier.")
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _encode_part(
    source: Path,
    destination: Path,
    start_seconds: float,
    duration_seconds: float,
    bitrate_kbps: int,
) -> None:
    command = [
        _ffmpeg_executable(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_seconds:.3f}",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-t",
        f"{duration_seconds:.3f}",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-map_metadata",
        "-1",
        "-c:a",
        "libmp3lame",
        "-b:a",
        f"{bitrate_kbps}k",
        str(destination),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if (
        result.returncode != 0
        or not destination.exists()
        or destination.stat().st_size < 1024
    ):
        message = result.stderr.strip() or "conversion audio inconnue"
        raise AudioPreparationError(f"La preparation audio a echoue : {message}")

    _validate_part(destination, duration_seconds)


def _copy_mp3_part(
    source: Path,
    destination: Path,
    start_seconds: float,
    duration_seconds: float,
) -> None:
    """Split an already normalized MP3 without another lossy encoding pass."""
    command = [
        _ffmpeg_executable(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_seconds:.3f}",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-t",
        f"{duration_seconds:.3f}",
        "-vn",
        "-map_metadata",
        "-1",
        "-c:a",
        "copy",
        str(destination),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not destination.exists() or destination.stat().st_size < 1024:
        message = result.stderr.strip() or "decoupage audio inconnu"
        raise AudioPreparationError(f"Le decoupage audio a echoue : {message}")
    _validate_part(destination, duration_seconds)


def _validate_part(destination: Path, expected_duration_seconds: float) -> None:
    encoded_duration = probe_duration(destination)
    if encoded_duration < max(1, expected_duration_seconds * 0.95):
        raise AudioPreparationError(
            "La copie audio preparee est incomplete. Le fichier source peut etre endommage."
        )

    # Decode the complete prepared part before it can be uploaded. Merely
    # probing the header is insufficient to detect damaged frames near the end.
    validation = subprocess.run(
        [
            _ffmpeg_executable(),
            "-v",
            "error",
            "-xerror",
            "-i",
            str(destination),
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if validation.returncode != 0:
        message = validation.stderr.strip() or "decodage audio incomplet"
        raise AudioPreparationError(
            f"La copie audio preparee n'est pas lisible jusqu'a la fin : {message}"
        )


def mp3_compression_plan(duration_seconds: float) -> tuple[int, int]:
    """Choose a safe MP3 bitrate and maximum part duration for an upload."""
    duration = max(duration_seconds, 1)
    available_kbps = math.floor((UPLOAD_TARGET_BYTES * 8 / duration) / 1000 * 0.93)
    bitrate = max(
        (value for value in MP3_BITRATES_KBPS if value <= available_kbps),
        default=MP3_BITRATES_KBPS[0],
    )
    size_limited_seconds = math.floor(
        (UPLOAD_TARGET_BYTES * 8 / (bitrate * 1000)) * 0.90
    )
    return bitrate, min(MAXIMUM_PART_SECONDS, MODEL_MAXIMUM_AUDIO_SECONDS, size_limited_seconds)


def chunk_ranges(duration_seconds: float, maximum_seconds: float) -> list[tuple[float, float]]:
    """Return complete, non-overlapping audio ranges for deterministic splitting."""
    duration = max(0.0, float(duration_seconds))
    maximum = max(1.0, float(maximum_seconds))
    ranges: list[tuple[float, float]] = []
    offset = 0.0
    while offset < duration - 0.001:
        part_duration = min(maximum, duration - offset)
        ranges.append((offset, part_duration))
        offset += part_duration
    return ranges


def prepare_for_upload(source: Path, duration_seconds: float | None = None) -> PreparedAudio:
    source = source.resolve()
    if not source.exists() or not source.is_file():
        raise AudioPreparationError("Le fichier source est introuvable.")
    if not is_supported(source):
        raise AudioPreparationError("Ce format audio ou video n'est pas pris en charge.")

    duration = duration_seconds or probe_duration(source)
    if source.stat().st_size <= UPLOAD_TARGET_BYTES and duration <= MAXIMUM_PART_SECONDS:
        return PreparedAudio(
            parts=[AudioPart(source, 0, duration)],
            temporary_dir=None,
            compressed=False,
        )

    # Normalize and split long or oversized recordings. Shorter chunks improve
    # decoding reliability and stay below the diarization model's duration cap.
    bitrate, maximum_part_seconds = mp3_compression_plan(duration)
    temporary_dir = Path(tempfile.mkdtemp(prefix="verbatim-audio-"))
    parts: list[AudioPart] = []
    try:
        for index, (offset, part_duration) in enumerate(
            chunk_ranges(duration, maximum_part_seconds)
        ):
            destination = temporary_dir / f"part-{index + 1:03d}.mp3"
            _encode_part(source, destination, offset, part_duration, bitrate)
            if destination.stat().st_size > UPLOAD_TARGET_BYTES:
                raise AudioPreparationError(
                    "Une partie audio depasse encore la taille de securite apres compression."
                )
            parts.append(AudioPart(destination, offset, part_duration))
    except Exception:
        shutil.rmtree(temporary_dir, ignore_errors=True)
        raise

    return PreparedAudio(parts=parts, temporary_dir=temporary_dir, compressed=True)


def prepare_for_french_pass(part: AudioPart) -> PreparedAudio:
    """Split one diarization part into short source-language transcription blocks."""
    if part.duration_seconds <= FRENCH_PASS_MAXIMUM_SECONDS:
        return PreparedAudio(parts=[part], temporary_dir=None, compressed=False)

    temporary_dir = Path(tempfile.mkdtemp(prefix="verbatim-french-"))
    parts: list[AudioPart] = []
    try:
        for index, (local_offset, duration) in enumerate(
            chunk_ranges(part.duration_seconds, FRENCH_PASS_MAXIMUM_SECONDS)
        ):
            destination = temporary_dir / f"french-{index + 1:03d}.mp3"
            if part.path.suffix.casefold() == ".mp3":
                _copy_mp3_part(part.path, destination, local_offset, duration)
            else:
                _encode_part(part.path, destination, local_offset, duration, 64)
            parts.append(
                AudioPart(
                    destination,
                    part.offset_seconds + local_offset,
                    duration,
                )
            )
    except Exception:
        shutil.rmtree(temporary_dir, ignore_errors=True)
        raise
    return PreparedAudio(parts=parts, temporary_dir=temporary_dir, compressed=True)


def file_size(path: Path) -> int:
    return os.path.getsize(path)

