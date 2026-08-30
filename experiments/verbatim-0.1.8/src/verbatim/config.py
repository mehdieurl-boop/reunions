from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import keyring
from keyring.errors import KeyringError
from platformdirs import user_data_path


APP_NAME = "Verbatim"
APP_AUTHOR = "Orvane"
KEYRING_SERVICE = "Verbatim OpenAI API"
KEYRING_ACCOUNT = "openai-api-key"
TRANSCRIPTION_MODEL = "gpt-4o-transcribe-diarize"
SUMMARY_MODEL = "gpt-5.6-luna"
PRIMARY_TRANSCRIPTION_USD_PER_MINUTE = 0.006
LANGUAGE_FALLBACK_USD_PER_MINUTE = 0.006
MAX_TRANSCRIPTION_USD_PER_MINUTE = (
    PRIMARY_TRANSCRIPTION_USD_PER_MINUTE + LANGUAGE_FALLBACK_USD_PER_MINUTE
)

DEFAULT_GLOSSARY = """Nom du projet
Nom de famille
KPI
SSIAP 2
CSEE
PAPRIPACT
RPS
DUERP
RRH"""


def app_data_dir() -> Path:
    path = Path(user_data_path(APP_NAME, APP_AUTHOR))
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass(slots=True)
class Settings:
    monthly_limit_usd: float = 20.0
    language: str = "fr"
    confirm_before_api_call: bool = True
    strict_french: bool = True
    glossary: str = DEFAULT_GLOSSARY


class SettingsStore:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or app_data_dir()
        self.path = self.base_dir / "settings.json"

    def load(self) -> Settings:
        if not self.path.exists():
            return Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return Settings(
                monthly_limit_usd=max(0, float(raw.get("monthly_limit_usd", 20))),
                language=str(raw.get("language", "fr")),
                confirm_before_api_call=bool(raw.get("confirm_before_api_call", True)),
                strict_french=bool(raw.get("strict_french", True)),
                glossary=str(raw.get("glossary", DEFAULT_GLOSSARY)),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return Settings()

    def save(self, settings: Settings) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(asdict(settings), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.path)

    @staticmethod
    def get_api_key() -> str | None:
        try:
            value = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
            return value.strip() if value else None
        except KeyringError:
            return None

    @staticmethod
    def set_api_key(value: str) -> None:
        value = value.strip()
        if not value:
            return
        try:
            keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, value)
        except KeyringError as exc:
            raise RuntimeError(
                "Impossible d'enregistrer la cle dans le Gestionnaire "
                "d'identifiants Windows."
            ) from exc


def estimate_transcription_cost(duration_seconds: float) -> float:
    """Return the conservative maximum shown before the paid API call."""
    minutes = max(duration_seconds, 0) / 60
    return round(minutes * MAX_TRANSCRIPTION_USD_PER_MINUTE, 4)


def estimate_actual_transcription_cost(
    duration_seconds: float,
    fallback_duration_seconds: float = 0,
) -> float:
    """Estimate the calls actually made (diarization plus any French fallback)."""
    primary_minutes = max(duration_seconds, 0) / 60
    fallback_minutes = max(fallback_duration_seconds, 0) / 60
    return round(
        primary_minutes * PRIMARY_TRANSCRIPTION_USD_PER_MINUTE
        + fallback_minutes * LANGUAGE_FALLBACK_USD_PER_MINUTE,
        4,
    )

