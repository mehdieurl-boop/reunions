from __future__ import annotations

import mimetypes
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from .audio import AudioPart, AudioPreparationError, PreparedAudio, prepare_for_french_pass
from .config import SUMMARY_MODEL, TRANSCRIPTION_MODEL, estimate_actual_transcription_cost
from .models import Segment


API_BASE_URL = "https://api.openai.com/v1"


class ApiError(RuntimeError):
    pass


ProgressCallback = Callable[[str], None]


@dataclass(slots=True)
class TimedWord:
    text: str
    start: float
    end: float


@dataclass(slots=True)
class TranscriptionResult:
    segments: list[Segment]
    used_language_fallback: bool
    estimated_cost_usd: float
    warnings: list[str]


@dataclass(slots=True)
class FrenchPassResult:
    words: list[TimedWord]
    quality_issues: list[str]

    @property
    def reliable(self) -> bool:
        return bool(self.words) and not self.quality_issues


def _api_error(response: httpx.Response) -> ApiError:
    try:
        payload = response.json()
        message = payload.get("error", {}).get("message") or response.text
    except (ValueError, TypeError):
        message = response.text
    if response.status_code == 401:
        message = "Cle API refusee. Verifie-la dans les parametres."
    elif response.status_code == 429:
        message = "Limite ou credit API atteint. Verifie la facturation OpenAI."
    elif response.status_code >= 500:
        message = "Le service de transcription est temporairement indisponible."
    return ApiError(str(message).strip() or f"Erreur API {response.status_code}")


class OpenAIClient:
    def __init__(self, api_key: str, timeout_seconds: float = 3600) -> None:
        self.api_key = api_key.strip()
        self.timeout = httpx.Timeout(timeout_seconds, connect=30)

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def transcribe(
        self,
        prepared: PreparedAudio,
        language: str = "fr",
        progress: ProgressCallback | None = None,
        strict_french: bool = False,
        glossary: str = "",
    ) -> TranscriptionResult:
        segments: list[Segment] = []
        fallback_duration_seconds = 0.0
        fallback_applied = False
        warnings: list[str] = []
        part_total = len(prepared.parts)
        with httpx.Client(timeout=self.timeout, headers=self.headers) as client:
            for index, part in enumerate(prepared.parts, start=1):
                if progress:
                    progress(f"Transcription de la partie {index}/{part_total}...")
                mime_type = audio_mime_type(part.path)
                with part.path.open("rb") as audio_file:
                    files = {
                        "file": (
                            part.path.name,
                            audio_file,
                            mime_type,
                        )
                    }
                    data = {
                        "model": TRANSCRIPTION_MODEL,
                        "response_format": "diarized_json",
                        "chunking_strategy": "auto",
                        "language": language,
                    }
                    try:
                        response = client.post(
                            f"{API_BASE_URL}/audio/transcriptions",
                            data=data,
                            files=files,
                        )
                    except httpx.TimeoutException as exc:
                        raise ApiError("La transcription a depasse le delai autorise.") from exc
                    except httpx.HTTPError as exc:
                        raise ApiError(f"Connexion impossible : {exc}") from exc
                if response.is_error:
                    raise _api_error(response)
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ApiError("La reponse de transcription est illisible.") from exc

                raw_segments = payload.get("segments")
                if not isinstance(raw_segments, list):
                    raise ApiError("La reponse ne contient aucun segment avec intervenant.")
                part_segments: list[Segment] = []
                for raw in raw_segments:
                    speaker = friendly_speaker(str(raw.get("speaker", "Intervenant")))
                    if part_total > 1:
                        # Speaker IDs are not guaranteed to remain stable between API calls.
                        speaker = f"{speaker} - partie {index}"
                    part_segments.append(
                        Segment(
                            speaker=speaker,
                            start=float(raw.get("start", 0)) + part.offset_seconds,
                            end=float(raw.get("end", 0)) + part.offset_seconds,
                            text=str(raw.get("text", "")).strip(),
                        )
                    )

                if should_use_french_fallback(
                    language,
                    " ".join(segment.text for segment in part_segments),
                    strict_french,
                ):
                    reconstructed: list[Segment] = []
                    try:
                        french_prepared = prepare_for_french_pass(part)
                    except AudioPreparationError as exc:
                        warnings.append(
                            f"Partie {index} : correction francaise non preparee ({exc})."
                        )
                        segments.extend(part_segments)
                        continue
                    try:
                        french_total = len(french_prepared.parts)
                        for french_index, french_part in enumerate(
                            french_prepared.parts, start=1
                        ):
                            speakers = segments_for_audio_part(
                                part_segments,
                                french_part,
                                include_end=french_index == french_total,
                            )
                            if not speakers:
                                continue
                            if progress:
                                progress(
                                    "Francais strict, "
                                    f"partie {index}/{part_total}, "
                                    f"bloc {french_index}/{french_total}..."
                                )
                            # The request may be billed even when its result is rejected.
                            fallback_duration_seconds += french_part.duration_seconds
                            try:
                                french_result = self._transcribe_french_words(
                                    client,
                                    french_part.path,
                                    french_part.offset_seconds,
                                    french_part.duration_seconds,
                                    glossary,
                                )
                            except ApiError as exc:
                                warnings.append(
                                    f"Partie {index}, bloc {french_index} : "
                                    f"correction francaise indisponible ({exc})."
                                )
                                reconstructed.extend(speakers)
                                continue
                            if not french_result.reliable:
                                reason = ", ".join(french_result.quality_issues) or "texte vide"
                                warnings.append(
                                    f"Partie {index}, bloc {french_index} : "
                                    f"correction francaise rejetee ({reason})."
                                )
                                reconstructed.extend(speakers)
                                continue

                            corrected = align_words_to_speakers(
                                french_result.words,
                                speakers,
                            )
                            if not corrected:
                                warnings.append(
                                    f"Partie {index}, bloc {french_index} : "
                                    "recalage sur les intervenants impossible."
                                )
                                reconstructed.extend(speakers)
                                continue
                            reconstructed.extend(corrected)
                            fallback_applied = True
                    finally:
                        french_prepared.cleanup()
                    if reconstructed:
                        part_segments = sorted(reconstructed, key=lambda item: item.start)

                segments.extend(part_segments)

        duration_seconds = sum(part.duration_seconds for part in prepared.parts)
        return TranscriptionResult(
            segments=segments,
            used_language_fallback=fallback_applied,
            estimated_cost_usd=estimate_actual_transcription_cost(
                duration_seconds,
                fallback_duration_seconds,
            ),
            warnings=warnings,
        )

    def _transcribe_french_words(
        self,
        client: httpx.Client,
        path: Path,
        offset_seconds: float,
        duration_seconds: float,
        glossary: str = "",
    ) -> FrenchPassResult:
        """Recover source-language text while keeping timestamps for speaker alignment."""
        mime_type = audio_mime_type(path)
        with path.open("rb") as audio_file:
            files = {"file": (path.name, audio_file, mime_type)}
            # httpx 0.28 treats a list of (key, value) tuples as a raw byte
            # stream, which fails with "expected a bytes-like object, tuple
            # found". A mapping produces the intended multipart form fields.
            data = {
                "model": "whisper-1",
                "response_format": "verbose_json",
                "language": "fr",
                "prompt": build_french_prompt(glossary),
                "temperature": "0",
                "timestamp_granularities[]": "word",
            }
            try:
                response = client.post(
                    f"{API_BASE_URL}/audio/transcriptions",
                    data=data,
                    files=files,
                )
            except httpx.TimeoutException as exc:
                raise ApiError("La correction francaise a depasse le delai autorise.") from exc
            except httpx.HTTPError as exc:
                raise ApiError(f"Connexion impossible pendant la correction : {exc}") from exc
        if response.is_error:
            raise _api_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ApiError("La reponse de correction francaise est illisible.") from exc
        return FrenchPassResult(
            words=extract_timed_words(payload, offset_seconds),
            quality_issues=assess_french_transcription(payload, duration_seconds),
        )

    def summarize(self, title: str, transcript: str) -> str:
        instructions = (
            "Tu rediges un compte rendu de reunion en francais, strictement fonde "
            "sur la transcription. Utilise les rubriques : Synthese, Decisions, "
            "Actions (responsable et echeance uniquement si explicites), Points en "
            "suspens. N'invente aucune information. Signale les incertitudes."
        )
        payload = {
            "model": SUMMARY_MODEL,
            "instructions": instructions,
            "input": f"REUNION : {title}\n\nTRANSCRIPTION :\n{transcript}",
            "store": False,
        }
        try:
            with httpx.Client(timeout=self.timeout, headers=self.headers) as client:
                response = client.post(f"{API_BASE_URL}/responses", json=payload)
        except httpx.TimeoutException as exc:
            raise ApiError("La generation du compte rendu a expire.") from exc
        except httpx.HTTPError as exc:
            raise ApiError(f"Connexion impossible : {exc}") from exc
        if response.is_error:
            raise _api_error(response)
        try:
            return extract_response_text(response.json())
        except (ValueError, TypeError) as exc:
            raise ApiError("Le compte rendu recu est illisible.") from exc


def extract_response_text(payload: dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    pieces: list[str] = []
    for item in payload.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str) and text.strip():
                pieces.append(text.strip())
    if not pieces:
        raise ValueError("No text in Responses API payload")
    return "\n\n".join(pieces)


def friendly_speaker(value: str) -> str:
    value = value.strip() or "Intervenant"
    match = re.fullmatch(r"speaker[_\s-]?(\d+)", value, flags=re.IGNORECASE)
    if match:
        return f"Intervenant {int(match.group(1)) + 1}"
    if re.fullmatch(r"[A-Z]", value):
        return f"Intervenant {value}"
    return value


_ENGLISH_MARKERS = {
    "and", "are", "because", "but", "can", "for", "from", "have", "here",
    "into", "is", "it", "meeting", "not", "of", "on", "that", "the", "this",
    "to", "we", "what", "will", "with", "you",
}
_FRENCH_MARKERS = {
    "alors", "avec", "avoir", "bonjour", "car", "ce", "cette", "dans", "des",
    "est", "et", "faire", "il", "je", "la", "le", "les", "mais", "nous", "on",
    "pas", "pour", "que", "qui", "reunion", "sur", "une", "vous",
}


def looks_english(text: str) -> bool:
    """Conservatively flag an English result when French was explicitly requested."""
    words = re.findall(r"[a-zA-ZÀ-ÿ']+", text.casefold())
    if len(words) < 20:
        return False
    english_score = sum(word in _ENGLISH_MARKERS for word in words)
    french_score = sum(word in _FRENCH_MARKERS for word in words)
    return english_score >= 5 and english_score > max(2, french_score * 1.5)


def should_use_french_fallback(language: str, text: str, strict_french: bool) -> bool:
    """Select the source-language pass for strict French or detected translation."""
    return language.casefold().startswith("fr") and (strict_french or looks_english(text))


def build_french_prompt(glossary: str) -> str:
    """Build a concise conditioning prompt without asking Whisper to add terms."""
    terms: list[str] = []
    used_characters = 0
    for raw_line in glossary.splitlines():
        term = re.sub(r"\s+", " ", raw_line).strip(" ;,")
        if not term or term.casefold() in {item.casefold() for item in terms}:
            continue
        added = len(term) + (2 if terms else 0)
        if len(terms) >= 80 or used_characters + added > 1200:
            break
        terms.append(term)
        used_characters += added

    vocabulary = "; ".join(terms)
    prompt = (
        "Français fidèle, sans traduction ni invention. Garder les sigles tels "
        "quels, sans les développer s'ils ne le sont pas à l'oral. Conserver "
        "noms propres, répétitions et hésitations audibles. "
    )
    if vocabulary:
        prompt += (
            "Termes attendus uniquement s'ils sont prononcés : "
            f"{vocabulary}. "
        )
    return prompt + "Ne rien ajouter depuis cette liste."


def segments_for_audio_part(
    segments: list[Segment],
    part: AudioPart,
    include_end: bool = False,
) -> list[Segment]:
    """Assign every diarized segment to exactly one short correction block."""
    start = part.offset_seconds
    end = start + part.duration_seconds
    selected: list[Segment] = []
    for segment in segments:
        midpoint = (segment.start + segment.end) / 2
        inside = start <= midpoint < end or (include_end and start <= midpoint <= end)
        if inside:
            selected.append(segment)
    return selected


def _payload_text(payload: dict[str, Any]) -> str:
    direct = payload.get("text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    pieces: list[str] = []
    for key, text_key in (("words", "word"), ("segments", "text")):
        raw_items = payload.get(key)
        if not isinstance(raw_items, list):
            continue
        for item in raw_items:
            if isinstance(item, dict):
                value = item.get(text_key)
                if isinstance(value, str) and value.strip():
                    pieces.append(value.strip())
        if pieces:
            break
    return " ".join(pieces)


def _safe_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def assess_french_transcription(
    payload: dict[str, Any],
    duration_seconds: float,
) -> list[str]:
    """Reject known Whisper failure patterns before they overwrite diarized text."""
    issues: list[str] = []
    text = _payload_text(payload)
    tokens = re.findall(r"[\wÀ-ÿ]+(?:[-'][\wÀ-ÿ]+)*", text.casefold())
    if not tokens:
        return ["texte vide"]

    language = str(payload.get("language", "")).strip().casefold()
    if language in {"en", "eng", "english", "anglais"}:
        issues.append("langue anglaise detectee")

    if len(tokens) >= 40:
        ngrams = [tuple(tokens[index : index + 5]) for index in range(len(tokens) - 4)]
        counts = Counter(ngrams)
        maximum_repeats = max(counts.values(), default=0)
        unique_ratio = len(counts) / len(ngrams) if ngrams else 1.0
        if maximum_repeats >= 6 or unique_ratio < 0.35:
            issues.append("repetitions anormales detectees")

    raw_segments = payload.get("segments")
    if isinstance(raw_segments, list):
        observed = 0.0
        bad_compression = 0.0
        bad_confidence = 0.0
        false_speech = 0.0
        for raw in raw_segments:
            if not isinstance(raw, dict):
                continue
            start = _safe_float(raw.get("start")) or 0.0
            end = _safe_float(raw.get("end"))
            segment_duration = max(0.1, (end - start) if end is not None else 0.1)
            observed += segment_duration
            compression_ratio = _safe_float(raw.get("compression_ratio"))
            average_log_probability = _safe_float(raw.get("avg_logprob"))
            no_speech_probability = _safe_float(raw.get("no_speech_prob"))
            if compression_ratio is not None and compression_ratio > 2.4:
                bad_compression += segment_duration
            if average_log_probability is not None and average_log_probability < -1.0:
                bad_confidence += segment_duration
            if (
                no_speech_probability is not None
                and no_speech_probability > 0.8
                and str(raw.get("text", "")).strip()
            ):
                false_speech += segment_duration

        reference = min(observed, max(float(duration_seconds), 0.1))
        threshold = max(reference * 0.2, 2.0)
        if bad_compression >= threshold:
            issues.append("texte trop compresse ou repetitif")
        if bad_confidence >= threshold:
            issues.append("confiance audio insuffisante")
        if false_speech >= threshold:
            issues.append("parole detectee dans un silence probable")

    return issues


def extract_timed_words(payload: dict[str, Any], offset_seconds: float = 0) -> list[TimedWord]:
    raw_items = payload.get("words")
    text_key = "word"
    if not isinstance(raw_items, list) or not raw_items:
        raw_items = payload.get("segments")
        text_key = "text"
    if not isinstance(raw_items, list):
        return []
    words: list[TimedWord] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        text = str(raw.get(text_key, "")).strip()
        if not text:
            continue
        try:
            start = float(raw.get("start", 0)) + offset_seconds
            end = float(raw.get("end", raw.get("start", 0))) + offset_seconds
        except (TypeError, ValueError):
            continue
        words.append(TimedWord(text=text, start=start, end=end))
    return words


def align_words_to_speakers(words: list[TimedWord], speakers: list[Segment]) -> list[Segment]:
    if not words or not speakers:
        return []
    grouped: list[list[str]] = [[] for _ in speakers]
    for word in words:
        midpoint = (word.start + word.end) / 2
        best_index = min(
            range(len(speakers)),
            key=lambda index: distance_to_interval(
                midpoint,
                speakers[index].start,
                speakers[index].end,
            ),
        )
        grouped[best_index].append(word.text)
    corrected: list[Segment] = []
    for index, segment in enumerate(speakers):
        corrected_text = join_transcript_tokens(grouped[index])
        corrected.append(
            Segment(
                speaker=segment.speaker,
                start=segment.start,
                end=segment.end,
                # If no corrected word lands in a diarized interval, retaining
                # the first pass is safer than silently dropping its content.
                text=corrected_text or segment.text,
            )
        )
    return corrected


def distance_to_interval(value: float, start: float, end: float) -> float:
    if start <= value <= end:
        return 0
    return min(abs(value - start), abs(value - end))


def join_transcript_tokens(tokens: list[str]) -> str:
    text = " ".join(token.strip() for token in tokens if token.strip())
    text = re.sub(r"\s+([,.;:!?%)\]»])", r"\1", text)
    text = re.sub(r"([([«])\s+", r"\1", text)
    text = re.sub(r"\b([cdjlmnstquCDJLMNSTQU])'\s+", r"\1'", text)
    return text.strip()


def audio_mime_type(path: Path) -> str:
    explicit = {
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".mp4": "video/mp4",
        ".mpeg": "video/mpeg",
        ".mpga": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".wav": "audio/wav",
        ".webm": "audio/webm",
    }
    return explicit.get(
        path.suffix.casefold(), mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    )


def transcript_as_text(segments: list[Segment]) -> str:
    return "\n".join(
        f"[{format_clock(segment.start)}] {segment.speaker} : {segment.text}"
        for segment in segments
    )


def format_clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"

