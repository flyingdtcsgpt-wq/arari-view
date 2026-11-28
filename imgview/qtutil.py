import threading

from PIL import Image
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage


def pil_to_qimage(im: Image.Image) -> QImage:
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    if im.mode == "RGBA":
        fmt, bpp = QImage.Format_RGBA8888, 4
    else:
        fmt, bpp = QImage.Format_RGB888, 3
    data = im.tobytes()
    return QImage(data, im.width, im.height, im.width * bpp, fmt).copy()


def qimage_to_pil(img: QImage) -> Image.Image:
    img = img.convertToFormat(QImage.Format_RGBA8888)
    return Image.frombuffer("RGBA", (img.width(), img.height()), bytes(img.constBits()),
                            "raw", "RGBA", img.bytesPerLine(), 1).copy()


class Task(QObject):
    """함수를 백그라운드 스레드에서 실행하고 진행률/결과를 시그널로 전달"""
    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kw):
        super().__init__()
        self.fn, self.args, self.kw = fn, args, kw
        self.cancelled = False

    def start(self):
        def run():
            try:
                r = self.fn(*self.args, progress=lambda a, b: self.progress.emit(a, b),
                            cancel=lambda: self.cancelled, **self.kw)
                self.finished.emit(r)
            except Exception as e:
                self.failed.emit(str(e))
        threading.Thread(target=run, daemon=True).start()

    def cancel(self):
        self.cancelled = True
