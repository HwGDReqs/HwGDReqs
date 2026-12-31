from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout


def show_qr(parent, url: str):
    if not url:
        return
    url = url.strip()
    dialog = QDialog(parent)
    dialog.setWindowTitle("QR Code")
    layout = QVBoxLayout(dialog)
    layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
    
    label = QLabel("Generating QR Code...")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(label)
    
    def generate():
        try:
            import qrcode
            from io import BytesIO
            qr = qrcode.QRCode(box_size=10, border=4)
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buffer = BytesIO()
            img.save(buffer, format="PNG")
            return buffer.getvalue()
        except ImportError:
            import requests
            response = requests.get(f"https://api.qrserver.com/v1/create-qr-code/?size=250x250&data={url}", timeout=5)
            response.raise_for_status()
            return response.content

    def on_generated(data):
        if isinstance(data, bytes):
            pixmap = QPixmap()
            pixmap.loadFromData(data)
            label.setPixmap(pixmap)
        else:
            label.setText(f"Failed to generate QR Code.\n{data}")

    class Worker(QThread):
        def run(self):
            try:
                data = generate()
                self.parent().generated = data
            except Exception as e:
                self.parent().generated = str(e)

    dialog.generated = None
    worker = Worker(dialog)
    worker.finished.connect(lambda: on_generated(dialog.generated))
    worker.start()
    
    dialog.exec()
