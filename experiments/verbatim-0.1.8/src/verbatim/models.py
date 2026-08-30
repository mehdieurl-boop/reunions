from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class Segment:
    speaker: str
    start: float
    end: float
    text: str

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Segment":
        return cls(
            speaker=str(value.get("speaker", "Intervenant")),
            start=float(value.get("start", 0)),
            end=float(value.get("end", 0)),
            text=str(value.get("text", "")).strip(),
        )


@dataclass(slots=True)
class Meeting:
    id: str
    title: str
    source_path: str
    created_at: str
    updated_at: str
    duration_seconds: float = 0
    file_size_bytes: int = 0
    estimated_cost_usd: float = 0
    status: str = "ready"
    segments: list[Segment] = field(default_factory=list)
    summary: str = ""
    error: str = ""
    language_fallback_used: bool = False
    transcription_warnings: list[str] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        title: str,
        source_path: str,
        duration_seconds: float,
        file_size_bytes: int,
        estimated_cost_usd: float,
    ) -> "Meeting":
        now = utc_now_iso()
        return cls(
            id=uuid4().hex,
            title=title,
            source_path=source_path,
            created_at=now,
            updated_at=now,
            duration_seconds=duration_seconds,
            file_size_bytes=file_size_bytes,
            estimated_cost_usd=estimated_cost_usd,
        )

    def touch(self) -> None:
        self.updated_at = utc_now_iso()

    def rename_speaker(self, old_name: str, new_name: str) -> int:
        new_name = new_name.strip()
        if not new_name:
            return 0
        changed = 0
        for segment in self.segments:
            if segment.speaker == old_name:
                segment.speaker = new_name
                changed += 1
        if changed:
            self.touch()
        return changed

    @property
    def speakers(self) -> list[str]:
        return sorted({segment.speaker for segment in self.segments}, key=str.casefold)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Meeting":
        return cls(
            id=str(value["id"]),
            title=str(value.get("title", "Reunion")),
            source_path=str(value.get("source_path", "")),
            created_at=str(value.get("created_at", utc_now_iso())),
            updated_at=str(value.get("updated_at", value.get("created_at", utc_now_iso()))),
            duration_seconds=float(value.get("duration_seconds", 0)),
            file_size_bytes=int(value.get("file_size_bytes", 0)),
            estimated_cost_usd=float(value.get("estimated_cost_usd", 0)),
            status=str(value.get("status", "ready")),
            segments=[Segment.from_dict(item) for item in value.get("segments", [])],
            summary=str(value.get("summary", "")),
            error=str(value.get("error", "")),
            language_fallback_used=bool(value.get("language_fallback_used", False)),
            transcription_warnings=[
                str(item) for item in value.get("transcription_warnings", []) if str(item).strip()
            ],
        )

