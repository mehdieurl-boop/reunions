from __future__ import annotations

import json

import httpx

from verbatim.api import (
    OpenAIClient,
    TimedWord,
    align_words_to_speakers,
    assess_french_transcription,
    build_french_prompt,
    extract_response_text,
    format_clock,
    friendly_speaker,
    looks_english,
    segments_for_audio_part,
    should_use_french_fallback,
    transcript_as_text,
)
from verbatim.config import (
    DEFAULT_GLOSSARY,
    SettingsStore,
    estimate_actual_transcription_cost,
    estimate_transcription_cost,
)
from verbatim.audio import AudioPart, chunk_ranges, mp3_compression_plan
from verbatim.exports import format_srt_time
from verbatim.models import Meeting, Segment
from verbatim.storage import MeetingRepository, UsageStore


def sample_meeting() -> Meeting:
    meeting = Meeting.create("Comite produit", "C:/audio/reunion.mp3", 7200, 1024, 0.72)
    meeting.segments = [
        Segment("speaker_0", 0.2, 5.8, "Bonjour a tous."),
        Segment("speaker_1", 6.0, 12.25, "On valide la version."),
    ]
    return meeting


def test_cost_estimate_for_two_hours() -> None:
    assert estimate_transcription_cost(7200) == 1.44
    assert estimate_actual_transcription_cost(7200) == 0.72
    assert estimate_actual_transcription_cost(7200, 7200) == 1.44


def test_long_recording_is_split_into_standard_mp3_parts() -> None:
    duration = 2 * 3600 + 34 * 60 + 13
    bitrate, maximum_part_seconds = mp3_compression_plan(duration)
    assert bitrate == 64
    assert maximum_part_seconds == 20 * 60
    assert maximum_part_seconds < 1400
    assert -(-duration // maximum_part_seconds) == 8
    assert len(chunk_ranges(20 * 60, 5 * 60)) == 4


def test_language_detection_is_conservative() -> None:
    english = (
        "The meeting is about the project and we will decide what we can do "
        "with it today for the whole team."
    )
    french = (
        "Bonjour, nous allons parler du projet et nous allons decider ce que "
        "nous pouvons faire avec toute l'equipe."
    )
    assert looks_english(english)
    assert not looks_english(french)
    assert not looks_english("The meeting is short.")
    assert should_use_french_fallback("fr", french, strict_french=True)
    assert should_use_french_fallback("fr", english, strict_french=False)
    assert not should_use_french_fallback("en", english, strict_french=True)


def test_french_words_keep_diarized_speakers() -> None:
    speakers = [
        Segment("Intervenant 1", 0, 2, "Hello everyone"),
        Segment("Intervenant 2", 2, 5, "We can start"),
    ]
    words = [
        TimedWord("Bonjour", 0.1, 0.8),
        TimedWord("a", 0.9, 1.0),
        TimedWord("tous", 1.1, 1.6),
        TimedWord("On", 2.1, 2.4),
        TimedWord("commence", 2.5, 3.2),
        TimedWord("?", 3.2, 3.3),
    ]
    corrected = align_words_to_speakers(words, speakers)
    assert [segment.speaker for segment in corrected] == ["Intervenant 1", "Intervenant 2"]
    assert [segment.text for segment in corrected] == ["Bonjour a tous", "On commence?"]


def test_french_fallback_builds_valid_multipart_request(tmp_path) -> None:
    audio = tmp_path / "part.mp3"
    audio.write_bytes(b"offline audio placeholder")

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        assert b'name="timestamp_granularities[]"' in body
        assert b"word" in body
        return httpx.Response(200, json={"words": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = OpenAIClient("offline-test")._transcribe_french_words(
            client,
            audio,
            0,
            300,
            "Mase\nétablissement masé",
        )
    assert result.words == []
    assert result.quality_issues == ["texte vide"]


def test_glossary_conditions_spelling_without_global_replacement() -> None:
    prompt = build_french_prompt(DEFAULT_GLOSSARY)
    assert "Mase" in prompt
    assert "établissement masé" in prompt
    assert "uniquement s'ils sont prononcés" in prompt
    assert "Ne rien ajouter" in prompt


def test_quality_guard_rejects_repetition_and_bad_whisper_metrics() -> None:
    repeated = " ".join(["la duree francaise est relativement moindre"] * 12)
    payload = {
        "language": "fr",
        "text": repeated,
        "words": [
            {"word": word, "start": index * 0.2, "end": index * 0.2 + 0.1}
            for index, word in enumerate(repeated.split())
        ],
        "segments": [
            {
                "start": 0,
                "end": 20,
                "text": repeated,
                "compression_ratio": 3.1,
                "avg_logprob": -1.4,
                "no_speech_prob": 0.1,
            }
        ],
    }
    issues = assess_french_transcription(payload, 20)
    assert "repetitions anormales detectees" in issues
    assert "texte trop compresse ou repetitif" in issues
    assert "confiance audio insuffisante" in issues


def test_quality_guard_accepts_normal_french_transcription() -> None:
    payload = {
        "language": "french",
        "text": "Bonjour, nous ouvrons le bilan SSCT de l'etablissement mase.",
        "words": [
            {"word": "Bonjour", "start": 0.1, "end": 0.5},
            {"word": "nous", "start": 0.6, "end": 0.8},
        ],
        "segments": [
            {
                "start": 0,
                "end": 5,
                "text": "Bonjour, nous ouvrons le bilan SSCT.",
                "compression_ratio": 1.2,
                "avg_logprob": -0.2,
                "no_speech_prob": 0.01,
            }
        ],
    }
    assert assess_french_transcription(payload, 5) == []


def test_short_correction_blocks_do_not_duplicate_speakers(tmp_path) -> None:
    segments = [
        Segment("A", 0, 120, "un"),
        Segment("B", 290, 310, "deux"),
        Segment("A", 590, 610, "trois"),
    ]
    blocks = [
        AudioPart(tmp_path / "one.mp3", 0, 300),
        AudioPart(tmp_path / "two.mp3", 300, 300),
        AudioPart(tmp_path / "three.mp3", 600, 10),
    ]
    selected = [
        segment
        for index, block in enumerate(blocks)
        for segment in segments_for_audio_part(
            segments, block, include_end=index == len(blocks) - 1
        )
    ]
    assert selected == segments


def test_time_formatters() -> None:
    assert format_clock(3723.9) == "01:02:03"
    assert format_srt_time(3723.456) == "01:02:03,456"


def test_rename_speaker_is_global() -> None:
    meeting = sample_meeting()
    meeting.segments.append(Segment("speaker_0", 13, 20, "Merci."))
    assert meeting.rename_speaker("speaker_0", "Alice") == 2
    assert [segment.speaker for segment in meeting.segments] == [
        "Alice",
        "speaker_1",
        "Alice",
    ]


def test_transcript_text() -> None:
    text = transcript_as_text(sample_meeting().segments)
    assert "[00:00:00] speaker_0 : Bonjour a tous." in text
    assert "[00:00:06] speaker_1 : On valide la version." in text


def test_extract_responses_api_text() -> None:
    payload = {
        "output": [
            {"content": [{"type": "output_text", "text": "Synthese\nTout va bien."}]}
        ]
    }
    assert extract_response_text(payload) == "Synthese\nTout va bien."


def test_speaker_names_are_user_friendly() -> None:
    assert friendly_speaker("speaker_0") == "Intervenant 1"
    assert friendly_speaker("B") == "Intervenant B"
    assert friendly_speaker("Alice") == "Alice"


def test_repository_round_trip(tmp_path) -> None:
    repository = MeetingRepository(tmp_path)
    meeting = sample_meeting()
    meeting.transcription_warnings = ["correction francaise rejetee"]
    repository.save(meeting)
    loaded = repository.load(meeting.id)
    assert loaded is not None
    assert loaded.title == meeting.title
    assert loaded.segments[1].text == "On valide la version."
    assert loaded.transcription_warnings == ["correction francaise rejetee"]


def test_old_settings_receive_the_default_glossary(tmp_path) -> None:
    (tmp_path / "settings.json").write_text(
        json.dumps({"strict_french": True}),
        encoding="utf-8",
    )
    settings = SettingsStore(tmp_path).load()
    assert "KPI" in settings.glossary
    assert "établissement masé" in settings.glossary


def test_usage_store_accumulates_current_month(tmp_path) -> None:
    usage = UsageStore(tmp_path)
    usage.record(0.72, "transcription", "meeting-1")
    usage.record(0.03, "summary", "meeting-1")
    assert usage.month_total() == 0.75
    raw = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert len(raw[usage.current_month()]["events"]) == 2

