from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import app_data_dir
from .models import Meeting


class MeetingRepository:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or app_data_dir()
        self.meetings_dir = self.base_dir / "meetings"
        self.meetings_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, meeting_id: str) -> Path:
        safe_id = "".join(char for char in meeting_id if char.isalnum() or char in "-_")
        return self.meetings_dir / f"{safe_id}.json"

    def save(self, meeting: Meeting) -> None:
        meeting.touch()
        path = self._path(meeting.id)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(meeting.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(path)

    def load(self, meeting_id: str) -> Meeting | None:
        path = self._path(meeting_id)
        if not path.exists():
            return None
        try:
            return Meeting.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, KeyError, ValueError, TypeError, json.JSONDecodeError):
            return None

    def list_all(self) -> list[Meeting]:
        meetings: list[Meeting] = []
        for path in self.meetings_dir.glob("*.json"):
            try:
                meetings.append(
                    Meeting.from_dict(json.loads(path.read_text(encoding="utf-8")))
                )
            except (OSError, KeyError, ValueError, TypeError, json.JSONDecodeError):
                continue
        return sorted(meetings, key=lambda item: item.updated_at, reverse=True)

    def delete_record(self, meeting_id: str) -> None:
        """Delete only local metadata; never remove the user's source recording."""
        path = self._path(meeting_id)
        if path.exists():
            path.unlink()


class UsageStore:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or app_data_dir()
        self.path = self.base_dir / "usage.json"

    @staticmethod
    def current_month() -> str:
        return datetime.now().strftime("%Y-%m")

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def month_total(self, month: str | None = None) -> float:
        month = month or self.current_month()
        data = self._read()
        return round(float(data.get(month, {}).get("estimated_usd", 0)), 4)

    def record(self, amount_usd: float, kind: str, meeting_id: str) -> None:
        data = self._read()
        month = self.current_month()
        bucket = data.setdefault(month, {"estimated_usd": 0, "events": []})
        bucket["estimated_usd"] = round(
            float(bucket.get("estimated_usd", 0)) + max(amount_usd, 0), 4
        )
        bucket.setdefault("events", []).append(
            {
                "at": datetime.now().isoformat(timespec="seconds"),
                "kind": kind,
                "meeting_id": meeting_id,
                "estimated_usd": round(max(amount_usd, 0), 4),
            }
        )
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)


