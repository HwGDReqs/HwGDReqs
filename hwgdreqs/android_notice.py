from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from hwgdreqs.config import asset_path
from hwgdreqs.qr_dialog import show_qr

PLAY_STORE_URL = "https://play.google.com/store/apps/details?id=com.malikhw.hwgdreqs"


def _screenshot(name: str, w: int, h: int) -> QLabel:
    label = QLabel()
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    pixmap = QPixmap(str(asset_path(name)))
    if not pixmap.isNull():
        label.setPixmap(pixmap.scaled(
            w, h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))
    return label


class AndroidAppDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("NEW! HwGDReqs for Android")
        self.setModal(True)
        self.never_show = False

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(24, 24, 24, 20)

        msg = QLabel(
            "<b>NEW! the android app is on the play store!</b><br>"
            "If you ever stream from phone or want to see the queue/chat "
            "from your phone well this is for you!"
        )
        msg.setWordWrap(True)
        msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(msg)

        shots = QHBoxLayout()
        shots.addWidget(_screenshot("mobile_screenshot1.png", 170, 340))
        shots.addWidget(_screenshot("mobile_screenshot2.png", 170, 340))
        layout.addLayout(shots)
        layout.addWidget(_screenshot("mobile_screenshot3.png", 420, 170))

        buttons = QHBoxLayout()
        later_btn = QPushButton("Later")
        later_btn.clicked.connect(self.reject)
        never_btn = QPushButton("Do not show again")
        never_btn.clicked.connect(self._on_never)
        try_btn = QPushButton("Try")
        try_btn.setDefault(True)
        try_btn.clicked.connect(lambda: show_qr(self, PLAY_STORE_URL))
        for btn in (later_btn, never_btn, try_btn):
            buttons.addWidget(btn)
        layout.addLayout(buttons)

    def _on_never(self) -> None:
        self.never_show = True
        self.accept()
