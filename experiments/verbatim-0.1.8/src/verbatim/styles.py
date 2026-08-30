APP_STYLESHEET = """
QWidget {
    color: #172033;
    font-family: "Segoe UI";
    font-size: 13px;
}
QMainWindow, QDialog {
    background: #F5F7FB;
}
#sidebar {
    background: #111A2E;
    border: none;
}
#brand {
    color: #FFFFFF;
    font-size: 24px;
    font-weight: 700;
    letter-spacing: 2px;
}
#brandSubtitle, #usageLabel {
    color: #9AA7C2;
}
#sidebar QPushButton {
    min-height: 38px;
    border-radius: 9px;
    padding: 0 13px;
    text-align: left;
    color: #DDE5F5;
    background: transparent;
    border: 1px solid #2B3854;
}
#sidebar QPushButton:hover {
    background: #1B2945;
    border-color: #53698F;
}
#importButton {
    background: #4C7CF3;
    border: none;
    color: white;
    font-weight: 600;
    text-align: center;
}
#importButton:hover { background: #3D6EEA; }
#historyList {
    background: transparent;
    border: none;
    color: #DCE4F3;
    outline: none;
}
#historyList::item {
    border-radius: 8px;
    padding: 10px 8px;
    margin: 2px 0;
}
#historyList::item:selected { background: #253555; }
#historyList::item:hover { background: #1B2945; }
#contentCard, #emptyCard {
    background: #FFFFFF;
    border: 1px solid #E2E7F0;
    border-radius: 14px;
}
#emptyTitle {
    font-size: 25px;
    font-weight: 650;
    color: #14213D;
}
#emptySubtitle, #meetingMeta, #statusLabel {
    color: #6D7890;
}
#meetingTitle {
    font-size: 24px;
    font-weight: 650;
    color: #14213D;
}
QPushButton {
    min-height: 36px;
    border-radius: 8px;
    padding: 0 14px;
    background: #FFFFFF;
    border: 1px solid #D5DCE8;
}
QPushButton:hover { border-color: #7890B8; background: #F9FAFD; }
QPushButton:disabled { color: #A8B0BF; background: #F1F3F7; }
#primaryButton {
    background: #315FD5;
    border: none;
    color: white;
    font-weight: 600;
}
#primaryButton:hover { background: #2854C3; }
#dangerButton { color: #B42318; }
QTableWidget {
    background: #FFFFFF;
    alternate-background-color: #F8FAFD;
    border: 1px solid #E0E6EF;
    border-radius: 8px;
    gridline-color: #E9EDF3;
    selection-background-color: #E6EEFF;
    selection-color: #172033;
}
QHeaderView::section {
    background: #EEF2F8;
    border: none;
    border-bottom: 1px solid #DCE3EE;
    padding: 9px;
    font-weight: 600;
}
QLineEdit, QDoubleSpinBox, QComboBox, QTextEdit {
    background: white;
    border: 1px solid #CCD5E3;
    border-radius: 7px;
    padding: 7px;
}
QProgressBar {
    border: none;
    border-radius: 3px;
    background: #E7ECF4;
    max-height: 6px;
}
QProgressBar::chunk { background: #4C7CF3; border-radius: 3px; }
QSlider::groove:horizontal { height: 4px; background: #DDE4EF; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: #315FD5; border-radius: 7px; }
"""


