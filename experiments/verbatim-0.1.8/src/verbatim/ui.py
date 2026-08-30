from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .api import OpenAIClient, TranscriptionResult, format_clock, transcript_as_text
from . import __version__
from .audio import SUPPORTED_EXTENSIONS, file_size, is_supported, prepare_for_upload, probe_duration
from .config import Settings, SettingsStore, estimate_transcription_cost
from .exports import export_meeting
from .models import Meeting
from .storage import MeetingRepository, UsageStore
from .workers import TaskThread


def human_size(value: int) -> str:
    size = float(max(value, 0))
    for unit in ("o", "Ko", "Mo", "Go"):
        if size < 1024 or unit == "Go":
            return f"{size:.0f} {unit}" if unit in {"o", "Ko"} else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} Go"


def display_date(iso_value: str) -> str:
    try:
        value = datetime.fromisoformat(iso_value).astimezone()
        return value.strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return iso_value


class SettingsDialog(QDialog):
    def __init__(self, store: SettingsStore, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.store = store
        self.settings = settings
        self.setWindowTitle("Parametres")
        self.setMinimumWidth(470)
        self.setMinimumHeight(690)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        title = QLabel("Connexion et budget")
        title.setStyleSheet("font-size: 20px; font-weight: 650;")
        layout.addWidget(title)
        note = QLabel(
            "La cle est stockee par le Gestionnaire d'identifiants Windows, "
            "jamais dans les fichiers de l'application."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #667085;")
        layout.addWidget(note)

        form = QFormLayout()
        form.setVerticalSpacing(14)
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText(
            "Cle deja enregistree" if store.get_api_key() else "sk-..."
        )
        self.limit = QDoubleSpinBox()
        self.limit.setRange(0, 10000)
        self.limit.setDecimals(2)
        self.limit.setSuffix(" $ / mois")
        self.limit.setValue(settings.monthly_limit_usd)
        self.strict_french = QCheckBox(
            "Toujours refaire le texte en francais sans traduction"
        )
        self.strict_french.setChecked(settings.strict_french)
        form.addRow("Cle API OpenAI", self.api_key)
        form.addRow("Plafond local", self.limit)
        form.addRow("Francais strict", self.strict_french)
        layout.addLayout(form)

        glossary_title = QLabel("Vocabulaire attendu")
        glossary_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        layout.addWidget(glossary_title)
        glossary_note = QLabel(
            "Un terme par ligne. Cette liste est envoyee uniquement avec l'audio, "
            "apres confirmation, pour guider l'orthographe sans ajouter de mots."
        )
        glossary_note.setWordWrap(True)
        glossary_note.setStyleSheet("color: #667085; font-size: 12px;")
        layout.addWidget(glossary_note)
        self.glossary = QTextEdit()
        self.glossary.setAcceptRichText(False)
        self.glossary.setPlainText(settings.glossary)
        self.glossary.setMinimumHeight(190)
        layout.addWidget(self.glossary)

        hint = QLabel(
            "Le plafond bloque les nouveaux envois selon les estimations locales. "
            "Il ne remplace pas la limite de depense configuree chez OpenAI."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #667085; font-size: 12px;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self) -> None:
        key = self.api_key.text().strip()
        try:
            if key:
                self.store.set_api_key(key)
            self.settings.monthly_limit_usd = self.limit.value()
            self.settings.strict_french = self.strict_french.isChecked()
            self.settings.glossary = self.glossary.toPlainText().strip()
            self.store.save(self.settings)
        except Exception as exc:
            QMessageBox.critical(self, "Enregistrement impossible", str(exc))
            return
        super().accept()


class RenameSpeakerDialog(QDialog):
    def __init__(self, speakers: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Renommer un intervenant")
        self.setMinimumWidth(400)
        layout = QFormLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        self.old_name = QComboBox()
        self.old_name.addItems(speakers)
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Ex. Mehdi")
        layout.addRow("Intervenant actuel", self.old_name)
        layout.addRow("Nouveau nom", self.new_name)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"Verbatim {__version__} - Transcription de reunions")
        self.resize(1280, 820)
        self.setMinimumSize(980, 660)
        self.setAcceptDrops(True)

        self.settings_store = SettingsStore()
        self.settings = self.settings_store.load()
        self.repository = MeetingRepository()
        self.usage = UsageStore()
        self.current_meeting: Meeting | None = None
        self.task_thread: TaskThread | None = None
        self.task_meeting_id: str | None = None
        self._loading_table = False

        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.audio_output.setVolume(0.85)
        self.player.positionChanged.connect(self._on_player_position)
        self.player.durationChanged.connect(self._on_player_duration)
        self.player.playbackStateChanged.connect(self._on_playback_state)

        self._build_ui()
        self._refresh_history()
        self._update_usage_label()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(290)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(22, 24, 22, 20)
        side_layout.setSpacing(10)
        brand = QLabel("VERBATIM")
        brand.setObjectName("brand")
        subtitle = QLabel("Reunions vers texte")
        subtitle.setObjectName("brandSubtitle")
        side_layout.addWidget(brand)
        side_layout.addWidget(subtitle)
        side_layout.addSpacing(14)
        import_button = QPushButton("Importer une reunion")
        import_button.setObjectName("importButton")
        import_button.clicked.connect(self._choose_file)
        side_layout.addWidget(import_button)
        side_layout.addSpacing(8)
        history_title = QLabel("HISTORIQUE LOCAL")
        history_title.setStyleSheet(
            "color:#7785A2; font-size:11px; font-weight:650; letter-spacing:1px;"
        )
        side_layout.addWidget(history_title)
        self.history_list = QListWidget()
        self.history_list.setObjectName("historyList")
        self.history_list.currentItemChanged.connect(self._open_history_item)
        side_layout.addWidget(self.history_list, 1)
        self.usage_label = QLabel()
        self.usage_label.setObjectName("usageLabel")
        self.usage_label.setWordWrap(True)
        side_layout.addWidget(self.usage_label)
        settings_button = QPushButton("Parametres")
        settings_button.clicked.connect(self._open_settings)
        side_layout.addWidget(settings_button)
        root_layout.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.stack.setContentsMargins(28, 24, 28, 24)
        self.empty_page = self._make_empty_page()
        self.meeting_page = self._make_meeting_page()
        self.stack.addWidget(self.empty_page)
        self.stack.addWidget(self.meeting_page)
        root_layout.addWidget(self.stack, 1)

    def _make_empty_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(36, 36, 36, 36)
        card = QFrame()
        card.setObjectName("emptyCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(70, 70, 70, 70)
        card_layout.addStretch()
        icon = QLabel("AUDIO  ->  TEXTE")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setStyleSheet(
            "color:#4C7CF3; font-size:14px; font-weight:700; letter-spacing:2px;"
        )
        title = QLabel("Depose ta reunion ici")
        title.setObjectName("emptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel(
            "MP3, M4A, WAV, MP4, WebM...\n"
            "Le cout est toujours affiche avant l'envoi."
        )
        subtitle.setObjectName("emptySubtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setWordWrap(True)
        button = QPushButton("Choisir un fichier")
        button.setObjectName("primaryButton")
        button.setMaximumWidth(220)
        button.clicked.connect(self._choose_file)
        card_layout.addWidget(icon)
        card_layout.addSpacing(20)
        card_layout.addWidget(title)
        card_layout.addSpacing(8)
        card_layout.addWidget(subtitle)
        card_layout.addSpacing(24)
        card_layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)
        card_layout.addStretch()
        layout.addWidget(card)
        return page

    def _make_meeting_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(28, 24, 28, 24)
        card = QFrame()
        card.setObjectName("contentCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        self.meeting_title = QLabel()
        self.meeting_title.setObjectName("meetingTitle")
        self.meeting_meta = QLabel()
        self.meeting_meta.setObjectName("meetingMeta")
        title_box.addWidget(self.meeting_title)
        title_box.addWidget(self.meeting_meta)
        header.addLayout(title_box, 1)
        self.transcribe_button = QPushButton("Transcrire")
        self.transcribe_button.setObjectName("primaryButton")
        self.transcribe_button.clicked.connect(self._start_transcription)
        self.summary_button = QPushButton("Compte rendu")
        self.summary_button.clicked.connect(self._start_summary)
        self.export_button = QPushButton("Exporter")
        self.export_button.clicked.connect(self._show_export_menu)
        header.addWidget(self.summary_button)
        header.addWidget(self.export_button)
        header.addWidget(self.transcribe_button)
        layout.addLayout(header)

        self.status_label = QLabel()
        self.status_label.setObjectName("statusLabel")
        layout.addWidget(self.status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        player_row = QHBoxLayout()
        self.play_button = QPushButton("Lire")
        self.play_button.setFixedWidth(80)
        self.play_button.clicked.connect(self._toggle_playback)
        self.position_label = QLabel("00:00:00")
        self.timeline = QSlider(Qt.Orientation.Horizontal)
        self.timeline.setRange(0, 0)
        self.timeline.sliderMoved.connect(self.player.setPosition)
        player_row.addWidget(self.play_button)
        player_row.addWidget(self.position_label)
        player_row.addWidget(self.timeline, 1)
        layout.addLayout(player_row)

        toolbar = QHBoxLayout()
        self.rename_button = QPushButton("Renommer un intervenant")
        self.rename_button.clicked.connect(self._rename_speaker)
        self.open_source_button = QPushButton("Ouvrir le fichier source")
        self.open_source_button.clicked.connect(self._open_source)
        self.delete_button = QPushButton("Retirer de l'historique")
        self.delete_button.setObjectName("dangerButton")
        self.delete_button.clicked.connect(self._delete_current_record)
        toolbar.addWidget(self.rename_button)
        toolbar.addWidget(self.open_source_button)
        toolbar.addStretch()
        toolbar.addWidget(self.delete_button)
        layout.addLayout(toolbar)

        self.transcript_table = QTableWidget(0, 3)
        self.transcript_table.setHorizontalHeaderLabels(["Temps", "Intervenant", "Texte"])
        self.transcript_table.setAlternatingRowColors(True)
        self.transcript_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.transcript_table.verticalHeader().setVisible(False)
        header_view = self.transcript_table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.transcript_table.itemChanged.connect(self._table_item_changed)
        self.transcript_table.cellDoubleClicked.connect(self._seek_to_row)
        layout.addWidget(self.transcript_table, 1)

        self.summary_view = QTextEdit()
        self.summary_view.setPlaceholderText("Le compte rendu apparaitra ici.")
        self.summary_view.setMinimumHeight(150)
        self.summary_view.textChanged.connect(self._summary_edited)
        self.summary_view.hide()
        layout.addWidget(self.summary_view)
        page_layout.addWidget(card)
        return page

    def _choose_file(self) -> None:
        if self.task_thread is not None:
            QMessageBox.information(
                self, "Operation en cours", "Attends la fin de l'operation avant un nouvel import."
            )
            return
        filters = "Reunions (*.mp3 *.m4a *.wav *.mp4 *.webm *.mpeg *.mpga *.ogg *.flac)"
        path, _ = QFileDialog.getOpenFileName(self, "Importer une reunion", "", filters)
        if path:
            self._import_file(Path(path))

    def _import_file(self, path: Path) -> None:
        if self.task_thread is not None:
            QMessageBox.information(
                self, "Operation en cours", "Attends la fin de l'operation avant un nouvel import."
            )
            return
        if not path.exists() or not is_supported(path):
            QMessageBox.warning(self, "Format non pris en charge", "Choisis un fichier audio ou video compatible.")
            return
        try:
            duration = probe_duration(path)
            size = file_size(path)
        except Exception as exc:
            QMessageBox.critical(self, "Lecture impossible", str(exc))
            return
        meeting = Meeting.create(
            title=path.stem,
            source_path=str(path.resolve()),
            duration_seconds=duration,
            file_size_bytes=size,
            estimated_cost_usd=estimate_transcription_cost(duration),
        )
        self.repository.save(meeting)
        self._refresh_history(select_id=meeting.id)
        self._show_meeting(meeting)

    def _show_meeting(self, meeting: Meeting) -> None:
        self.current_meeting = meeting
        meeting.estimated_cost_usd = estimate_transcription_cost(meeting.duration_seconds)
        self.stack.setCurrentWidget(self.meeting_page)
        self.meeting_title.setText(meeting.title)
        self.meeting_meta.setText(
            f"{format_clock(meeting.duration_seconds)}  |  {human_size(meeting.file_size_bytes)}  |  "
            f"cout maximum {meeting.estimated_cost_usd:.2f} $"
        )
        source_exists = Path(meeting.source_path).exists()
        self.open_source_button.setEnabled(source_exists)
        self.player.setSource(QUrl.fromLocalFile(meeting.source_path) if source_exists else QUrl())
        self._populate_table(meeting)
        self._set_summary_text(meeting.summary)
        self.summary_view.setVisible(bool(meeting.summary))
        self._update_controls()

    def _populate_table(self, meeting: Meeting) -> None:
        self._loading_table = True
        self.transcript_table.setRowCount(len(meeting.segments))
        for row, segment in enumerate(meeting.segments):
            time_item = QTableWidgetItem(format_clock(segment.start))
            time_item.setFlags(time_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            time_item.setData(Qt.ItemDataRole.UserRole, segment.start)
            speaker_item = QTableWidgetItem(segment.speaker)
            text_item = QTableWidgetItem(segment.text)
            self.transcript_table.setItem(row, 0, time_item)
            self.transcript_table.setItem(row, 1, speaker_item)
            self.transcript_table.setItem(row, 2, text_item)
        self.transcript_table.resizeRowsToContents()
        self._loading_table = False

    def _set_summary_text(self, text: str) -> None:
        blocker = QSignalBlocker(self.summary_view)
        self.summary_view.setPlainText(text)
        del blocker

    def _update_controls(self) -> None:
        meeting = self.current_meeting
        busy = self.task_thread is not None
        has_segments = bool(meeting and meeting.segments)
        source_exists = bool(meeting and Path(meeting.source_path).exists())
        self.transcribe_button.setEnabled(bool(meeting) and source_exists and not busy)
        self.transcribe_button.setText("Retranscrire" if has_segments else "Transcrire")
        self.summary_button.setEnabled(has_segments and not busy)
        self.export_button.setEnabled(has_segments and not busy)
        self.rename_button.setEnabled(has_segments and not busy)
        self.delete_button.setEnabled(bool(meeting) and not busy)
        self.history_list.setEnabled(not busy)
        self.status_label.setToolTip("")
        if meeting:
            self.status_label.setToolTip("\n".join(meeting.transcription_warnings))
            if not source_exists and not has_segments:
                self.status_label.setText(
                    "Le fichier source a ete deplace ou supprime. Importe-le de nouveau."
                )
            elif meeting.status == "transcribing":
                self.status_label.setText("Preparation et transcription en cours...")
            elif meeting.status == "error":
                self.status_label.setText(f"Erreur : {meeting.error}")
            elif has_segments:
                correction = (
                    " - francais corrige automatiquement"
                    if meeting.language_fallback_used
                    else ""
                )
                warning = " - avertissement qualite" if meeting.transcription_warnings else ""
                self.status_label.setText(
                    f"Transcription disponible - {len(meeting.segments)} segments - "
                    f"{len(meeting.speakers)} intervenants{correction}{warning}"
                )
            else:
                self.status_label.setText("Pret a etre transcrit. Aucun fichier n'a encore ete envoye.")

    def _start_transcription(self) -> None:
        meeting = self.current_meeting
        if not meeting:
            return
        api_key = self.settings_store.get_api_key()
        if not api_key:
            QMessageBox.information(
                self,
                "Cle API necessaire",
                "Ajoute d'abord ta cle API OpenAI dans les parametres.",
            )
            self._open_settings()
            return
        current_spend = self.usage.month_total()
        meeting.estimated_cost_usd = estimate_transcription_cost(meeting.duration_seconds)
        projected = current_spend + meeting.estimated_cost_usd
        if self.settings.monthly_limit_usd and projected > self.settings.monthly_limit_usd:
            QMessageBox.warning(
                self,
                "Plafond mensuel atteint",
                f"Cet envoi porterait l'estimation mensuelle a {projected:.2f} $, "
                f"au-dessus du plafond de {self.settings.monthly_limit_usd:.2f} $.",
            )
            return
        french_cost_note = (
            "Le mode Francais strict effectuera une seconde passe par blocs courts. "
            "Un bloc peu fiable sera ecarte, mais son envoi peut rester facture."
            if self.settings.strict_french and self.settings.language.casefold().startswith("fr")
            else "La seconde passe n'est utilisee que si l'API renvoie de l'anglais."
        )
        answer = QMessageBox.question(
            self,
            "Confirmer l'envoi payant",
            f"Duree : {format_clock(meeting.duration_seconds)}\n"
            f"Cout maximum : {meeting.estimated_cost_usd:.2f} $\n"
            f"{french_cost_note}\n\n"
            "Le fichier audio sera envoye a l'API OpenAI. Continuer ?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        source = Path(meeting.source_path)
        meeting.status = "transcribing"
        meeting.error = ""
        meeting.transcription_warnings = []
        self.repository.save(meeting)
        self.progress_bar.show()
        self._update_controls()

        def task(progress: Callable[[str], None]):
            progress("Preparation du fichier audio...")
            prepared = prepare_for_upload(source, meeting.duration_seconds)
            try:
                client = OpenAIClient(api_key)
                return client.transcribe(
                    prepared,
                    self.settings.language,
                    progress,
                    strict_french=self.settings.strict_french,
                    glossary=self.settings.glossary,
                )
            finally:
                prepared.cleanup()

        self.task_meeting_id = meeting.id
        self.task_thread = TaskThread(task, self)
        self.task_thread.progress.connect(self.status_label.setText)
        self.task_thread.succeeded.connect(self._transcription_done)
        self.task_thread.failed.connect(self._task_failed)
        self.task_thread.finished.connect(self._thread_finished)
        self._update_controls()
        self.task_thread.start()

    def _transcription_done(self, result: object) -> None:
        if not self.task_meeting_id:
            return
        meeting = self.repository.load(self.task_meeting_id)
        if not meeting:
            return
        if not isinstance(result, TranscriptionResult):
            raise TypeError("Resultat de transcription inattendu")
        meeting.segments = result.segments
        meeting.status = "done"
        meeting.error = ""
        meeting.language_fallback_used = result.used_language_fallback
        meeting.transcription_warnings = result.warnings
        self.repository.save(meeting)
        self.usage.record(
            result.estimated_cost_usd,
            "transcription",
            meeting.id,
        )
        if self.current_meeting and self.current_meeting.id == meeting.id:
            self.current_meeting = meeting
            self._populate_table(meeting)
        self._refresh_history(select_id=meeting.id)
        self._update_usage_label()
        if result.warnings:
            QMessageBox.warning(
                self,
                "Transcription terminee avec avertissement",
                "Certaines corrections francaises semblaient peu fiables et n'ont "
                "pas remplace la premiere transcription. Le contenu a ete conserve.\n\n"
                + "\n".join(f"- {warning}" for warning in result.warnings[:8]),
            )

    def _start_summary(self) -> None:
        meeting = self.current_meeting
        api_key = self.settings_store.get_api_key()
        if not meeting or not meeting.segments or not api_key:
            return
        summary_estimate = 0.03
        projected = self.usage.month_total() + summary_estimate
        if self.settings.monthly_limit_usd and projected > self.settings.monthly_limit_usd:
            QMessageBox.warning(
                self,
                "Plafond mensuel atteint",
                f"Ce compte rendu porterait l'estimation mensuelle a {projected:.2f} $, "
                f"au-dessus du plafond de {self.settings.monthly_limit_usd:.2f} $.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Generer le compte rendu",
            "Le texte de la transcription sera envoye au modele de synthese. "
            "Cout estime : moins de 0,05 $. Continuer ?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.progress_bar.show()
        self.status_label.setText("Generation du compte rendu...")
        self._update_controls()
        transcript = transcript_as_text(meeting.segments)

        def task(progress: Callable[[str], None]):
            progress("Generation du compte rendu...")
            return OpenAIClient(api_key).summarize(meeting.title, transcript)

        self.task_meeting_id = meeting.id
        self.task_thread = TaskThread(task, self)
        self.task_thread.succeeded.connect(self._summary_done)
        self.task_thread.failed.connect(self._task_failed)
        self.task_thread.finished.connect(self._thread_finished)
        self._update_controls()
        self.task_thread.start()

    def _summary_done(self, summary: object) -> None:
        if not self.task_meeting_id:
            return
        meeting = self.repository.load(self.task_meeting_id)
        if not meeting:
            return
        meeting.summary = str(summary)
        self.repository.save(meeting)
        if self.current_meeting and self.current_meeting.id == meeting.id:
            self.current_meeting = meeting
            self._set_summary_text(meeting.summary)
            self.summary_view.show()
        self.usage.record(0.03, "summary", meeting.id)
        self._update_usage_label()

    def _task_failed(self, message: str) -> None:
        if self.task_meeting_id:
            meeting = self.repository.load(self.task_meeting_id)
            if meeting:
                meeting.status = "error"
                meeting.error = message
                self.repository.save(meeting)
                if self.current_meeting and self.current_meeting.id == meeting.id:
                    self.current_meeting = meeting
        QMessageBox.critical(self, "Operation impossible", message)

    def _thread_finished(self) -> None:
        self.progress_bar.hide()
        if self.current_meeting and self.current_meeting.status == "transcribing":
            self.current_meeting.status = "done" if self.current_meeting.segments else "ready"
        self.task_thread = None
        self.task_meeting_id = None
        self._update_controls()

    def _table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading_table or not self.current_meeting:
            return
        row = item.row()
        if not (0 <= row < len(self.current_meeting.segments)):
            return
        if item.column() == 1:
            self.current_meeting.segments[row].speaker = item.text().strip() or "Intervenant"
        elif item.column() == 2:
            self.current_meeting.segments[row].text = item.text().strip()
        else:
            return
        self.repository.save(self.current_meeting)
        self._update_controls()

    def _summary_edited(self) -> None:
        if not self.current_meeting or not self.summary_view.isVisible():
            return
        self.current_meeting.summary = self.summary_view.toPlainText()
        QTimer.singleShot(300, self._save_current)

    def _save_current(self) -> None:
        if self.current_meeting:
            self.repository.save(self.current_meeting)

    def _rename_speaker(self) -> None:
        meeting = self.current_meeting
        if not meeting or not meeting.speakers:
            return
        dialog = RenameSpeakerDialog(meeting.speakers, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        old_name = dialog.old_name.currentText()
        new_name = dialog.new_name.text().strip()
        if not new_name:
            return
        meeting.rename_speaker(old_name, new_name)
        self.repository.save(meeting)
        self._populate_table(meeting)
        self._update_controls()

    def _show_export_menu(self) -> None:
        menu = QMenu(self)
        for label, suffix in (
            ("Document Word (.docx)", ".docx"),
            ("Document PDF (.pdf)", ".pdf"),
            ("Texte brut (.txt)", ".txt"),
            ("Sous-titres (.srt)", ".srt"),
        ):
            action = QAction(label, menu)
            action.triggered.connect(lambda checked=False, ext=suffix: self._export(ext))
            menu.addAction(action)
        menu.exec(self.export_button.mapToGlobal(self.export_button.rect().bottomLeft()))

    def _export(self, suffix: str) -> None:
        meeting = self.current_meeting
        if not meeting:
            return
        filters = {
            ".docx": "Document Word (*.docx)",
            ".pdf": "Document PDF (*.pdf)",
            ".txt": "Texte (*.txt)",
            ".srt": "Sous-titres (*.srt)",
        }
        default_name = f"{meeting.title}{suffix}"
        path, _ = QFileDialog.getSaveFileName(self, "Exporter", default_name, filters[suffix])
        if not path:
            return
        destination = Path(path)
        if destination.suffix.casefold() != suffix:
            destination = destination.with_suffix(suffix)
        try:
            export_meeting(meeting, destination)
        except Exception as exc:
            QMessageBox.critical(self, "Export impossible", str(exc))
            return
        QMessageBox.information(self, "Export termine", f"Fichier cree :\n{destination}")

    def _open_source(self) -> None:
        if self.current_meeting:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.current_meeting.source_path))

    def _delete_current_record(self) -> None:
        meeting = self.current_meeting
        if not meeting:
            return
        answer = QMessageBox.question(
            self,
            "Retirer de l'historique",
            "La transcription locale sera retiree. Le fichier audio original ne sera pas supprime.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.repository.delete_record(meeting.id)
        self.current_meeting = None
        self.player.stop()
        self.stack.setCurrentWidget(self.empty_page)
        self._refresh_history()

    def _refresh_history(self, select_id: str | None = None) -> None:
        blocker = QSignalBlocker(self.history_list)
        self.history_list.clear()
        selected_row = -1
        for index, meeting in enumerate(self.repository.list_all()):
            item = QListWidgetItem(
                f"{meeting.title}\n{display_date(meeting.updated_at)}  |  {format_clock(meeting.duration_seconds)}"
            )
            item.setData(Qt.ItemDataRole.UserRole, meeting.id)
            item.setToolTip(meeting.source_path)
            self.history_list.addItem(item)
            if select_id == meeting.id:
                selected_row = index
        del blocker
        if selected_row >= 0:
            self.history_list.setCurrentRow(selected_row)

    def _open_history_item(self, current: QListWidgetItem | None, previous=None) -> None:
        if not current:
            return
        meeting = self.repository.load(str(current.data(Qt.ItemDataRole.UserRole)))
        if meeting:
            self._show_meeting(meeting)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.settings_store, self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.settings = self.settings_store.load()
            self._update_usage_label()

    def _update_usage_label(self) -> None:
        total = self.usage.month_total()
        limit = self.settings.monthly_limit_usd
        self.usage_label.setText(
            f"Estimation du mois : {total:.2f} $"
            + (f" / {limit:.2f} $" if limit else "")
        )

    def _toggle_playback(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _on_playback_state(self, state: QMediaPlayer.PlaybackState) -> None:
        self.play_button.setText(
            "Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Lire"
        )

    def _on_player_position(self, position: int) -> None:
        if not self.timeline.isSliderDown():
            self.timeline.setValue(position)
        self.position_label.setText(format_clock(position / 1000))

    def _on_player_duration(self, duration: int) -> None:
        self.timeline.setRange(0, max(duration, 0))

    def _seek_to_row(self, row: int, column: int) -> None:
        item = self.transcript_table.item(row, 0)
        if item:
            self.player.setPosition(int(float(item.data(Qt.ItemDataRole.UserRole) or 0) * 1000))
            self.player.play()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if len(urls) == 1 and is_supported(Path(urls[0].toLocalFile())):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            self._import_file(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.task_thread and self.task_thread.isRunning():
            QMessageBox.information(
                self,
                "Operation en cours",
                "Attends la fin de l'operation avant de fermer l'application. "
                "Cela evite de perdre une transcription deja envoyee.",
            )
            event.ignore()
            return
        self.player.stop()
        event.accept()

