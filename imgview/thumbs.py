"""썸네일 격자 (고속 탐색)"""
import os
import threading
from collections import deque

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QListView, QListWidget, QListWidgetItem

from .formats import decode_small, thumb_cache_key
from .qtutil import pil_to_qimage

THUMB = 180


class _ThumbWorker(QObject):
    ready = Signal(int, int, object)   # generation, index, QImage

    def __init__(self, n_threads=None):
        super().__init__()
        self.q = deque()
        self.cv = threading.Condition()
        self.gen = 0
        self.items = []
        self.done = set()
        from PySide6.QtCore import QStandardPaths
        base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
        self.cache_dir = os.path.join(base, "thumbs") if base else None
        for _ in range(n_threads or max(2, min(6, os.cpu_count() or 2))):
            threading.Thread(target=self._run, daemon=True).start()

    # 썸네일 디스크 캐시 (RAW·큰 사진 폴더를 다시 열 때 즉시 표시)
    def _path(self, item):
        if not self.cache_dir:
            return None
        k = thumb_cache_key(item)
        return os.path.join(self.cache_dir, k[:2], k + ".jpg") if k else None

    def _cached(self, item):
        p = self._path(item)
        if p and os.path.exists(p):
            from PySide6.QtGui import QImage
            img = QImage(p)
            return None if img.isNull() else img
        return None

    def _store(self, item, im):
        p = self._path(item)
        if not p:
            return
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if im.mode == "RGBA":
                from PIL import Image
                bg = Image.new("RGB", im.size, (40, 40, 40))
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            tmp = p + ".tmp"
            im.convert("RGB").save(tmp, "JPEG", quality=85)
            os.replace(tmp, p)
        except Exception:
            pass

    def reset(self, items):
        with self.cv:
            self.gen += 1
            self.items = items
            self.q.clear()
            self.done = set()

    def want(self, indexes):
        """indexes 를 가장 먼저 처리 (보이는 영역 우선)"""
        with self.cv:
            for i in reversed(indexes):
                if i not in self.done:
                    self.q.appendleft(i)
            self.cv.notify_all()

    def _run(self):
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
                i = self.q.popleft()
                if i in self.done or i >= len(self.items):
                    continue
                self.done.add(i)
                gen, item = self.gen, self.items[i]
            img = self._cached(item)
            if img is None:
                try:
                    im, _ = decode_small(item, THUMB)
                    img = pil_to_qimage(im)
                    self._store(item, im)
                except Exception:
                    img = None
            self.ready.emit(gen, i, img)


class ThumbGrid(QListWidget):
    activated_index = Signal(int)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setGridSize(QSize(THUMB + 24, THUMB + 40))
        self.setSpacing(4)
        self.setWordWrap(True)
        self.setStyleSheet("QListWidget{background:#181818;color:#ccc;border:none}"
                           "QListWidget::item:selected{background:#2d5f9a}")
        self.worker = _ThumbWorker()
        self.worker.ready.connect(self._ready)
        self._timer = QTimer(self, singleShot=True, interval=60)
        self._timer.timeout.connect(self._request_visible)
        self.verticalScrollBar().valueChanged.connect(lambda: self._timer.start())
        self.itemActivated.connect(lambda it: self.activated_index.emit(self.row(it)))
        self._items_key = None
        ph = QPixmap(THUMB, THUMB)
        ph.fill(QColor(40, 40, 40))
        self._placeholder = QIcon(ph)

    def set_items(self, items, current, marked_keys=()):
        key = (id(items), len(items))
        if key != self._items_key:
            self._items_key = key
            self.clear()
            self.worker.reset(items)
            for it in items:
                w = QListWidgetItem(self._placeholder, it.display)
                w.setToolTip(it.name)
                w.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
                self.addItem(w)
        self.update_marks(items, marked_keys)
        if 0 <= current < self.count():
            self.setCurrentRow(current)
            self.scrollToItem(self.item(current), QListView.PositionAtCenter)
        self._timer.start()

    def update_marks(self, items, marked_keys):
        for i, it in enumerate(items[:self.count()]):
            t = ("★ " if it.key in marked_keys else "") + it.display
            if self.item(i).text() != t:
                self.item(i).setText(t)

    def _request_visible(self):
        if not self.count():
            return
        vp = self.viewport().rect()
        a = self.indexAt(vp.topLeft() + QPoint(5, 5)).row()
        b = self.indexAt(vp.bottomRight() - QPoint(5, 5)).row()
        a = 0 if a < 0 else a
        b = self.count() - 1 if b < 0 else b
        per_page = max(1, b - a + 1)
        lo, hi = max(0, a - per_page), min(self.count() - 1, b + per_page * 2)
        self.worker.want(list(range(a, b + 1)) + list(range(b + 1, hi + 1)) + list(range(lo, a)))

    def _ready(self, gen, i, img):
        if gen != self.worker.gen or i >= self.count():
            return
        if img is not None:
            self.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._timer.start()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.activated_index.emit(self.currentRow())
            return
        if e.key() in (Qt.Key_Escape, Qt.Key_T):
            e.ignore()          # 메인 창이 처리 (썸네일 닫기)
            return
        super().keyPressEvent(e)
