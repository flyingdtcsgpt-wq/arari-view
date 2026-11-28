"""메인 뷰어 창"""
import os
import shutil
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QImage, QKeySequence, QPainter,
                           QPixmap, QTransform)
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QMainWindow, QMenu, QMessageBox, QSlider, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import formats as F
from .dialogs import BatchDialog, DupesDialog, GifDialog
from .qtutil import Task, pil_to_qimage, qimage_to_pil
from .thumbs import ThumbGrid

APP = "ArariView"
CACHE_BYTES = 1200 * 1024 * 1024     # 디코딩한 이미지 캐시 한도 (용량 기준)
PREFETCH = 4

FIT_MODES = [("fit", "화면에 맞춤", "0"), ("width", "폭 맞춤", "2"),
             ("height", "높이 맞춤", "3"), ("actual", "원본 크기 (100%)", "1")]
SORT_MODES = [("name", "이름순"), ("date", "수정 날짜순"), ("size", "파일 크기순"),
              ("type", "형식순"), ("random", "무작위")]
BACKGROUNDS = [("어두운 회색", "#181818"), ("검정", "#000000"), ("회색", "#808080"),
               ("흰색", "#ffffff"), ("체크무늬 (투명 확인)", "checker")]
SLIDE_INTERVALS = [1, 2, 3, 5, 10, 20]


@dataclass
class Shown:
    images: list            # QImage (그리기 빠른 RGB32 / ARGB32_Premultiplied)
    durations: list | None
    pages: int
    page: int
    orig_size: tuple
    info: dict
    exif: list | None = None
    nbytes: int = 0


def _fast_format(q: QImage) -> QImage:
    """그리기 가장 빠른 형식으로 (화면 스레드에서 변환 비용이 없도록 작업 스레드에서 처리)"""
    return q.convertToFormat(QImage.Format_ARGB32_Premultiplied if q.hasAlphaChannel() else QImage.Format_RGB32)


# ====================================================================== 로더
class Loader(QObject):
    """우선순위 디코딩 큐
    - 지금 보는 사진(prio 0) 먼저, 미리 읽기는 거리 순
    - 이미 지나간(wanted() 가 False) 요청은 디코딩하지 않고 버림 → 빠르게 넘길 때 밀리지 않음"""
    loaded = Signal(object, int, int, object, str)   # item key, level, page, Shown|None, err

    def __init__(self, wanted=None):
        super().__init__()
        import heapq
        import threading
        self._heapq = heapq
        self.q = []
        self.cv = threading.Condition()
        self.pending = {}           # key -> 우선순위 (-1 = 처리 중)
        self.seq = 0
        self.wanted = wanted
        for _ in range(max(2, min(4, os.cpu_count() or 2))):
            threading.Thread(target=self._run, daemon=True).start()

    def request(self, item, full=0, page=0, prio=1):
        k = (item.key, int(full), page)
        with self.cv:
            if k in self.pending and self.pending[k] <= prio:
                return
            self.pending[k] = prio
            self.seq += 1
            self._heapq.heappush(self.q, (prio, self.seq, k, item))
            self.cv.notify()

    def _run(self):
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
                prio, _, k, item = self._heapq.heappop(self.q)
                if self.pending.get(k) != prio:
                    continue            # 이미 처리 중이거나 더 높은 우선순위로 다시 들어온 요청
                self.pending[k] = -1
            if prio > 0 and self.wanted is not None and not self.wanted(item.key):
                with self.cv:
                    self.pending.pop(k, None)
                continue
            key, full, page = k
            try:
                d = F.decode(item, full_raw=full, page=page, fast=True)
                imgs = [_fast_format(pil_to_qimage(im)) for im in d.images]
                exif = F.read_exif(item) if full == 0 and page == 0 else None
                s = Shown(imgs, d.durations if d.animated else None, d.pages, d.page, d.orig_size, d.info,
                          exif, sum(q.sizeInBytes() for q in imgs))
                err = ""
            except Exception as e:
                s, err = None, f"{type(e).__name__}: {e}"
            with self.cv:
                self.pending.pop(k, None)
            self.loaded.emit(key, full, page, s, err)


def compose_spread(a: QImage, b: QImage, rtl: bool) -> QImage:
    """두 쪽 보기: 같은 높이로 맞춰 나란히 붙임"""
    h = max(a.height(), b.height())
    a2 = a if a.height() == h else a.scaledToHeight(h, Qt.SmoothTransformation)
    b2 = b if b.height() == h else b.scaledToHeight(h, Qt.SmoothTransformation)
    left, right = (b2, a2) if rtl else (a2, b2)
    out = QImage(left.width() + right.width(), h, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawImage(0, 0, left)
    p.drawImage(left.width(), 0, right)
    p.end()
    return out


# ====================================================================== 보기 영역
class ImageView(QWidget):
    zoomChanged = Signal()
    _scaled = Signal(object, object)     # key, QImage

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.frames: list[QImage] = []
        self.scaled_cache: dict = {}
        self.durations = None
        self.frame = 0
        self.playing = True
        self.anim = QTimer(self, singleShot=True)
        self.anim.timeout.connect(self._next_frame)
        self.auto = True            # True: 맞춤 방식(win.fit_mode)에 따라 자동 배율
        self.scale = 1.0
        self.offset = QPointF()
        self.rotation = 0
        self.flip_h = self.flip_v = False
        self._drag = None
        self.message = ""
        self.overlay: list[str] = []
        self.corner = ""
        self.show_info = True
        self.bg = "#181818"
        self._scaler = ThreadPoolExecutor(max_workers=1)
        self._scaling = set()
        self._scaled.connect(self._on_scaled)

    # ---------------------------------------------------------- 고품질 축소 (작업 스레드)
    def _request_scaled(self, key, img, tw, th):
        if key in self._scaling:
            return
        self._scaling.add(key)

        def job():
            self._scaled.emit(key, img.scaled(tw, th, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        self._scaler.submit(job)

    def _on_scaled(self, key, img):
        self._scaling.discard(key)
        if key[0] == id(self.frames):
            if len(self.scaled_cache) > 60:
                self.scaled_cache.clear()
            self.scaled_cache[key] = img
            self.update()

    def current_qimage(self):
        return self.frames[self.frame] if self.frames else None

    def set_frames(self, frames, durations=None, keep_view=False, start="top"):
        old_w = self.frames[0].width() if self.frames else None
        same = frames is self.frames
        self.frames = frames or []
        if not same:
            self.scaled_cache, self.frame = {}, 0
        self.durations = durations
        if self.frames and keep_view and old_w and not self.auto:
            self.scale *= old_w / self.frames[0].width()     # 해상도가 바뀌어도 같은 크기로
        elif not keep_view:
            self.rotation, self.flip_h, self.flip_v = 0, False, False
            if not (self.win.keep_zoom and not self.auto):
                self.auto = True
            self.place(start)
        self.anim.stop()
        if durations and self.playing:
            self.anim.start(durations[0])
        self._clamp()
        self.update()
        self.zoomChanged.emit()

    def _next_frame(self):
        if not self.durations:
            return
        self.frame = (self.frame + 1) % len(self.frames)
        self.update()
        if self.playing:
            self.anim.start(self.durations[self.frame])

    def toggle_play(self):
        if not self.durations:
            return
        self.playing = not self.playing
        if self.playing:
            self.anim.start(self.durations[self.frame])
        else:
            self.anim.stop()
        self.win.update_status()

    def step_frame(self, d):
        if self.durations:
            self.playing = False
            self.anim.stop()
            self.frame = (self.frame + d) % len(self.frames)
            self.update()
            self.win.update_status()

    # ---------------------------------------------------------- 배율
    def _img_size(self):
        w, h = self.frames[0].width(), self.frames[0].height()
        return (h, w) if self.rotation % 180 else (w, h)

    def auto_scale(self):
        if not self.frames:
            return 1.0
        w, h = self._img_size()
        W, H = max(1, self.width()), max(1, self.height())
        mode = self.win.fit_mode
        big = self.win.enlarge_small
        if mode == "actual":
            return 1.0
        if mode == "width":
            k = W / w
        elif mode == "height":
            k = H / h
        else:
            k = min(W / w, H / h)
        return k if big else min(k, 1.0)

    def cur_scale(self):
        return self.auto_scale() if self.auto else self.scale

    def zoom_at(self, factor, pos=None):
        if not self.frames:
            return
        pos = pos or QPointF(self.width() / 2, self.height() / 2)
        old = self.cur_scale()
        new = max(0.01, min(40.0, old * factor))
        self.set_scale(new, pos)

    def set_scale(self, new, pos=None):
        if not self.frames:
            return
        pos = pos or QPointF(self.width() / 2, self.height() / 2)
        old = self.cur_scale()
        center = QPointF(self.width() / 2, self.height() / 2)
        img_pt = (pos - center - self.offset) / old
        self.auto, self.scale = False, new
        self.offset = pos - center - img_pt * new
        self._clamp()
        self.update()
        self.zoomChanged.emit()

    def set_auto(self, start="top"):
        self.auto = True
        self.place(start)
        self._clamp()
        self.update()
        self.zoomChanged.emit()

    def place(self, start="top"):
        """새 이미지 위치: 넘칠 때 위(또는 아래)부터. 오른쪽→왼쪽 모드면 오른쪽부터."""
        self.offset = QPointF(0, 0)
        if not self.frames:
            return
        mx, my = self._limits()
        x = -mx if self.win.rtl else mx
        y = my if start == "top" else -my
        self.offset = QPointF(x, y)

    def _limits(self):
        s = self.cur_scale()
        w, h = self._img_size()
        return max(0.0, (w * s - self.width()) / 2), max(0.0, (h * s - self.height()) / 2)

    def _clamp(self):
        if not self.frames:
            return
        mx, my = self._limits()
        self.offset = QPointF(max(-mx, min(mx, self.offset.x())), max(-my, min(my, self.offset.y())))

    def scroll(self, dy, dx=0.0):
        """화면 스크롤. 실제로 움직였으면 True"""
        if not self.frames:
            return False
        old = QPointF(self.offset)
        self.offset = self.offset + QPointF(dx, dy)
        self._clamp()
        moved = (self.offset - old).manhattanLength() > 0.5
        if moved:
            self.update()
        return moved

    def rotate(self, deg):
        self.rotation = (self.rotation + deg) % 360
        self.scaled_cache = {}
        self.place()
        self.update()
        self.zoomChanged.emit()

    def flip(self, horizontal=True):
        if horizontal:
            self.flip_h = not self.flip_h
        else:
            self.flip_v = not self.flip_v
        self.update()

    # ---------------------------------------------------------- 그리기
    def _paint_bg(self, p):
        if self.bg == "checker":
            p.fillRect(self.rect(), QColor(200, 200, 200))
            c = QColor(160, 160, 160)
            n = 12
            for y in range(0, self.height(), n):
                for x in range((y // n % 2) * n, self.width(), n * 2):
                    p.fillRect(x, y, n, n, c)
        else:
            p.fillRect(self.rect(), QColor(self.bg))

    def paintEvent(self, _):
        p = QPainter(self)
        self._paint_bg(p)
        if self.frames:
            img = self.frames[self.frame]
            s = self.cur_scale()
            c = QPointF(self.width() / 2, self.height() / 2) + self.offset
            w, h = img.width(), img.height()
            draw_s = s
            # 많이 축소할 때: 고품질 축소본(작업 스레드에서 만듦)이 있으면 그것을, 없으면 우선 빠르게 그림
            if s < 0.7:
                tw, th = max(1, round(w * s)), max(1, round(h * s))
                key = (id(self.frames), self.frame, tw, th)
                sp = self.scaled_cache.get(key)
                if sp is not None:
                    img, w, h, draw_s = sp, tw, th, 1.0
                elif not self.durations:
                    self._request_scaled(key, img, tw, th)
            p.setRenderHint(QPainter.SmoothPixmapTransform, s < 2.5)
            t = QTransform()
            t.translate(c.x(), c.y())
            t.rotate(self.rotation)
            t.scale(draw_s * (-1 if self.flip_h else 1), draw_s * (-1 if self.flip_v else 1))
            p.setTransform(t)
            p.drawImage(QRectF(-w / 2, -h / 2, w, h), img, QRectF(0, 0, w, h))
            p.resetTransform()
        light = self.bg in ("#ffffff", "#808080", "checker")
        if self.message:
            p.setPen(QColor(40, 40, 40) if light else QColor(210, 210, 210))
            p.setFont(QFont("", 13))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
        p.setFont(QFont("", 10))
        fm = p.fontMetrics()
        lh = fm.height() + 2
        if self.show_info and self.overlay:
            bw = max(fm.horizontalAdvance(l) for l in self.overlay) + 20
            p.fillRect(QRectF(10, 10, bw, lh * len(self.overlay) + 12), QColor(0, 0, 0, 150))
            p.setPen(QColor(235, 235, 235))
            for i, line in enumerate(self.overlay):
                p.drawText(20, 16 + fm.ascent() + i * lh, line)
        if self.corner:
            bw = fm.horizontalAdvance(self.corner) + 20
            r = QRectF(self.width() - bw - 10, self.height() - lh - 22, bw, lh + 12)
            p.fillRect(r, QColor(0, 0, 0, 150))
            p.setPen(QColor(235, 235, 235))
            p.drawText(r, Qt.AlignCenter, self.corner)

    def resizeEvent(self, e):
        self.scaled_cache = {}
        self._clamp()
        self.zoomChanged.emit()
        super().resizeEvent(e)

    # ---------------------------------------------------------- 마우스
    def wheelEvent(self, e):
        up = e.angleDelta().y() > 0
        if e.modifiers() & Qt.ControlModifier or not self.win.wheel_navigates:
            self.zoom_at(1.25 if up else 0.8, e.position())
        else:
            # 이미지가 화면보다 크면 먼저 스크롤, 끝에 닿으면 넘김
            if not self.scroll(self.height() * 0.25 * (1 if up else -1)):
                self.win.step(-1 if up else 1)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = (e.position(), self.offset)
            self.setCursor(Qt.ClosedHandCursor)
        elif e.button() == Qt.MiddleButton:
            self.set_auto() if not self.auto else self.set_scale(1.0, e.position())
        elif e.button() == Qt.BackButton:
            self.win.step(-1)
        elif e.button() == Qt.ForwardButton:
            self.win.step(1)

    def mouseMoveEvent(self, e):
        if self._drag:
            start, off = self._drag
            self.offset = off + (e.position() - start)
            self._clamp()
            self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.win.toggle_fullscreen()

    def contextMenuEvent(self, e):
        self.win.context_menu(e.globalPos())

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if urls:
            self.win.open_path(urls[0].toLocalFile())


# ====================================================================== 하단 탐색 막대
class SeekBar(QWidget):
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.setStyleSheet("QWidget{background:#202020;color:#ccc} QLabel{padding:0 6px}")
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 2, 6, 2)
        self.left = QLabel()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setMinimum(0)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.setToolTip("끌어서 고속 탐색")
        self.pos = QLabel()
        self.pos.setMinimumWidth(170)
        self.pos.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.left, 3)
        h.addWidget(self.slider, 4)
        h.addWidget(self.pos)
        self._t = QTimer(self, singleShot=True, interval=40)
        self._t.timeout.connect(lambda: self.seek.emit(self.slider.value()))
        self.slider.valueChanged.connect(self._changed)
        self._quiet = False

    @staticmethod
    def text(idx, n):
        return f"{idx + 1} / {n}   (남은 {n - idx - 1}장)" if n else ""

    def _changed(self, v):
        if self._quiet:
            return
        self.pos.setText(self.text(v, self.slider.maximum() + 1))
        self._t.start()

    def set(self, idx, n):
        self._quiet = True
        self.slider.setMaximum(max(0, n - 1))
        self.slider.setValue(max(0, idx))
        self._quiet = False
        self.pos.setText(self.text(idx, n))


# ====================================================================== 메인 창
HELP = """■ 넘기기
  → PgDn 휠아래 : 다음      ← PgUp 휠위 : 이전
  Space / Backspace / ↓ / ↑ : 화면보다 큰 이미지는 스크롤 후 넘김
  Shift+←/→ : 10장씩      Home / End : 처음 / 마지막      Ctrl+G : 번호로 이동
  마지막 장에서 한 번 더 → : 다음 압축파일/폴더로
  Ctrl+→ / Ctrl+← : 다음 / 이전 압축파일(폴더)
  아래 막대를 끌면 고속 탐색,  T : 썸네일 보기
  PDF·AI·다중 TIFF 는 → / ← 로 페이지도 넘어갑니다 ( [ ] : 페이지만 )

■ 보기 방식
  0 또는 * : 화면에 맞춤     2 : 폭 맞춤     3 : 높이 맞춤     1 또는 / : 원본 크기
  E : 작은 이미지도 확대해서 맞춤 (켜기/끄기)
  K : 배율 유지 (다음 이미지도 같은 배율)
  + / - / Ctrl+휠 : 확대·축소     드래그 : 이동     가운데 버튼 : 맞춤 ↔ 100%
  D : 두 쪽 보기     Shift+D : 오른쪽→왼쪽 (만화)     Shift+C : 첫 장(표지) 따로
  Enter, F, 더블클릭 : 전체화면     R / L : 회전     H / V : 좌우 / 상하 반전
  B : 배경색 바꾸기     I : 정보 표시     W : 휠 = 넘기기 ↔ 확대
  S : 슬라이드쇼     Z : RAW 실제 현상 ↔ 내장 미리보기
  P : 움짤 재생/정지      , / . : 한 프레임씩

■ 작업
  M : 표시(★)     Ctrl+Shift+M : 표시 모두 해제
  Ctrl+S : 다른 이름으로 저장 (움짤은 움짤 그대로 / 원본 추출)
  Ctrl+B : 일괄 변환 (JPG 등, 최대 가로/세로 지정)
  Ctrl+T : 글자 추출 (OCR) - 확대 중이면 보이는 영역만
  Ctrl+P : PDF 편집 (글자 추가·수정, 이미지 넣기, 지우기, 형광펜, 페이지 정리, 글자 인식층)
  Ctrl+Shift+P : 이미지들로 PDF 만들기
  Ctrl+E : WebP·PNG 최적화 변환 (스마트 최적화, 자르기, 크기)
  Ctrl+Shift+E : 지금 보이는 영역(확대·이동 상태)만 잘라 WebP 로 저장
  Ctrl+A : 움짤 만들기 (GIF / WebP / APNG)
  Ctrl+D : 중복·유사 이미지 찾기 (크기순 정렬)
  Ctrl+C : 이미지 복사      Ctrl+V : 클립보드 이미지 보기      Delete : 휴지통으로 (RAW 짝 포함)
  Ctrl+Shift+C / X : 표시한 사진 복사 / 이동 (RAW 짝 포함)      F2 : 파일 이름 일괄 변경
  Ctrl+I : 자세한 정보 (전체 EXIF·히스토그램·촬영 위치 지도)
  Ctrl+O : 파일 열기     Ctrl+Shift+O : 폴더 열기
  우클릭 : 전체 메뉴      Esc : 전체화면 해제 / 썸네일 닫기 / 종료"""


class Viewer(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("ArariView", "ArariView")
        st = self.settings
        self.fit_mode = st.value("fit_mode", "fit")
        self.enlarge_small = st.value("enlarge_small", False, type=bool)
        self.keep_zoom = st.value("keep_zoom", False, type=bool)
        self.wheel_navigates = st.value("wheel_navigates", True, type=bool)
        self.two_page = st.value("two_page", False, type=bool)
        self.rtl = st.value("rtl", False, type=bool)
        self.cover_single = st.value("cover_single", True, type=bool)
        self.sort_mode = st.value("sort_mode", "name")
        self.sort_reverse = st.value("sort_reverse", False, type=bool)
        self.slide_sec = st.value("slide_sec", 3, type=int)
        self.slide_loop = st.value("slide_loop", True, type=bool)
        self.recent = st.value("recent", [], type=list) or []
        self.raw_auto_hq = st.value("raw_auto_hq", True, type=bool)
        self.pair_raw = st.value("pair_raw", True, type=bool)
        self.resume_on = st.value("resume_on", True, type=bool)
        import json
        try:
            self.resume = json.loads(st.value("resume", "{}") or "{}")
        except Exception:
            self.resume = {}

        self.setWindowTitle(APP)
        self.resize(1400, 900)
        if st.value("geometry"):
            self.restoreGeometry(st.value("geometry"))
        self.view = ImageView(self)
        self.view.bg = st.value("bg", "#181818")
        self.view.show_info = st.value("show_info", True, type=bool)
        self.grid = ThumbGrid()
        self.grid.activated_index.connect(self._grid_pick)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(lambda p: self.context_menu(self.grid.mapToGlobal(p)))
        self.stack = QStackedWidget()
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.grid)
        self.bar = SeekBar()
        self.bar.seek.connect(self.go)
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.stack, 1)
        v.addWidget(self.bar)
        self.setCentralWidget(central)
        self.setStyleSheet("QMainWindow{background:#181818}")

        self.source: F.Source | None = None
        self.base_items: list[F.Item] = []      # 정렬 전 원래 순서
        self.items: list[F.Item] = []
        self.idx = -1
        self.span = 1                           # 두 쪽 보기에서 현재 표시 중인 장 수
        self.page = 0
        self.full_mode = 0                      # RAW: 0 미리보기 / 1 절반 현상 / 2 원본 현상
        self.marked: dict = {}
        self.cache: OrderedDict = OrderedDict()
        self.spread_cache: OrderedDict = OrderedDict()
        self.exif_cache = {}
        self._edge_armed = 0
        self._toast_text = ""
        self._toast = QTimer(self, singleShot=True)
        self._toast.timeout.connect(self._clear_toast)
        self.slide = QTimer(self)
        self.slide.timeout.connect(self._slide_tick)

        self._window = frozenset()
        self.loader = Loader(self._wanted)
        self.loader.loaded.connect(self.on_loaded)
        self.view.zoomChanged.connect(self.update_status)
        self.view.message = "파일·폴더·압축파일을 끌어다 놓거나 Ctrl+O 로 여세요\n\n우클릭 : 메뉴      F1 : 단축키"
        self._actions()

    def save_settings(self):
        st = self.settings
        for k in ("fit_mode", "enlarge_small", "keep_zoom", "wheel_navigates", "two_page", "rtl",
                  "cover_single", "sort_mode", "sort_reverse", "slide_sec", "slide_loop", "recent",
                  "raw_auto_hq", "pair_raw", "resume_on"):
            st.setValue(k, getattr(self, k))
        st.setValue("bg", self.view.bg)
        st.setValue("show_info", self.view.show_info)
        st.setValue("geometry", self.saveGeometry())

    # ------------------------------------------------------------ 단축키
    def _actions(self):
        def act(keys, fn):
            a = QAction(self)
            a.setShortcuts([QKeySequence(k) for k in (keys if isinstance(keys, list) else [keys])])
            a.triggered.connect(fn)
            self.addAction(a)
        act("Ctrl+O", self.open_dialog)
        act("Ctrl+Shift+O", self.open_folder_dialog)
        act("Ctrl+S", self.save_as)
        act("Ctrl+B", self.batch_dialog)
        act("Ctrl+A", self.gif_dialog)
        act("Ctrl+D", self.dupes_dialog)
        act("Ctrl+E", self.webp_dialog)
        act("Ctrl+T", self.ocr_current)
        act("Ctrl+P", self.pdf_edit)
        act("Ctrl+I", self.info_dialog)
        act("F2", self.rename_dialog)
        act("Ctrl+Shift+C", lambda: self.copy_marked(False))
        act("Ctrl+Shift+X", lambda: self.copy_marked(True))
        act("Ctrl+V", self.paste_clipboard)
        act("Ctrl+Shift+P", self.images_to_pdf)
        act("Ctrl+Shift+E", self.save_visible)
        act("Ctrl+G", self.goto_dialog)
        act("Ctrl+C", self.copy_current)
        act("Ctrl+Shift+M", self.clear_marks)
        act("Ctrl+Right", lambda: self.next_container(1))
        act("Ctrl+Left", lambda: self.next_container(-1))
        act("F1", self.show_help)
        act("F11", self.toggle_fullscreen)

    def keyPressEvent(self, e):
        k, mod = e.key(), e.modifiers()
        if self.stack.currentWidget() is self.grid:
            if k in (Qt.Key_Escape, Qt.Key_T):
                self.show_grid(False)
            return
        if mod & Qt.ControlModifier:
            return super().keyPressEvent(e)
        shift = bool(mod & Qt.ShiftModifier)
        H = self.view.height() * 0.85
        rtl = -1 if self.rtl else 1
        table = {
            Qt.Key_Right: lambda: self.step(rtl * (10 if shift else 1)),
            Qt.Key_Left: lambda: self.step(-rtl * (10 if shift else 1)),
            Qt.Key_PageDown: lambda: self.step(1), Qt.Key_PageUp: lambda: self.step(-1),
            Qt.Key_Down: lambda: self.view.scroll(-H * 0.3) or self.step(1),
            Qt.Key_Up: lambda: self.view.scroll(H * 0.3) or self.step(-1, start="bottom"),
            Qt.Key_Space: lambda: self.view.scroll(-H) or self.step(1),
            Qt.Key_Backspace: lambda: self.view.scroll(H) or self.step(-1, start="bottom"),
            Qt.Key_Home: lambda: self.go(0), Qt.Key_End: lambda: self.go(len(self.items) - 1),
            Qt.Key_Plus: lambda: self.view.zoom_at(1.25), Qt.Key_Equal: lambda: self.view.zoom_at(1.25),
            Qt.Key_Minus: lambda: self.view.zoom_at(0.8), Qt.Key_Underscore: lambda: self.view.zoom_at(0.8),
            Qt.Key_0: lambda: self.set_fit_mode("fit"), Qt.Key_Asterisk: lambda: self.set_fit_mode("fit"),
            Qt.Key_1: lambda: self.set_fit_mode("actual"), Qt.Key_Slash: lambda: self.set_fit_mode("actual"),
            Qt.Key_2: lambda: self.set_fit_mode("width"), Qt.Key_3: lambda: self.set_fit_mode("height"),
            Qt.Key_E: self.toggle_enlarge, Qt.Key_K: self.toggle_keep_zoom,
            Qt.Key_Return: self.toggle_fullscreen, Qt.Key_Enter: self.toggle_fullscreen,
            Qt.Key_F: self.toggle_fullscreen, Qt.Key_Escape: self.escape,
            Qt.Key_Z: self.toggle_full_raw,
            Qt.Key_R: lambda: self.view.rotate(90), Qt.Key_L: lambda: self.view.rotate(-90),
            Qt.Key_H: lambda: self.view.flip(True), Qt.Key_V: lambda: self.view.flip(False),
            Qt.Key_I: self.toggle_info, Qt.Key_W: self.toggle_wheel, Qt.Key_B: self.cycle_bg,
            Qt.Key_S: self.toggle_slideshow,
            Qt.Key_D: self.toggle_rtl if shift else self.toggle_two_page,
            Qt.Key_C: self.toggle_cover if shift else None,
            Qt.Key_P: self.view.toggle_play,
            Qt.Key_Comma: lambda: self.view.step_frame(-1), Qt.Key_Period: lambda: self.view.step_frame(1),
            Qt.Key_Less: lambda: self.view.step_frame(-1), Qt.Key_Greater: lambda: self.view.step_frame(1),
            Qt.Key_BracketLeft: lambda: self.set_page(self.page - 1),
            Qt.Key_BracketRight: lambda: self.set_page(self.page + 1),
            Qt.Key_M: self.toggle_mark, Qt.Key_T: lambda: self.show_grid(True),
            Qt.Key_Delete: self.delete_current, Qt.Key_F5: self.reload,
        }
        fn = table.get(k)
        if fn:
            fn()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------ 메뉴
    def context_menu(self, gpos):
        m = QMenu(self)

        def add(menu, text, fn, key="", checked=None):
            a = menu.addAction(text + (f"\t{key}" if key else ""))
            if checked is not None:
                a.setCheckable(True)
                a.setChecked(checked)
            a.triggered.connect(fn)
            return a

        add(m, "파일 열기…", self.open_dialog, "Ctrl+O")
        add(m, "폴더 열기…", self.open_folder_dialog, "Ctrl+Shift+O")
        if self.recent:
            rm = m.addMenu("최근 연 항목")
            for p in self.recent:
                add(rm, p, lambda _=False, p=p: self.open_path(p))
        m.addSeparator()

        vm = m.addMenu("보기 방식")
        for key, label, sc in FIT_MODES:
            add(vm, label, lambda _=False, k=key: self.set_fit_mode(k), sc,
                checked=self.fit_mode == key and self.view.auto)
        vm.addSeparator()
        add(vm, "작은 이미지도 확대해서 맞춤", self.toggle_enlarge, "E", checked=self.enlarge_small)
        add(vm, "배율 유지 (다음 이미지도 같은 배율)", self.toggle_keep_zoom, "K", checked=self.keep_zoom)
        vm.addSeparator()
        zm = vm.addMenu("배율 지정")
        for z in (25, 50, 75, 100, 150, 200, 300, 400):
            add(zm, f"{z}%", lambda _=False, z=z: self.view.set_scale(z / 100))
        add(vm, "확대", lambda: self.view.zoom_at(1.25), "+")
        add(vm, "축소", lambda: self.view.zoom_at(0.8), "-")
        vm.addSeparator()
        add(vm, "두 쪽 보기", self.toggle_two_page, "D", checked=self.two_page)
        add(vm, "오른쪽 → 왼쪽 (만화)", self.toggle_rtl, "Shift+D", checked=self.rtl)
        add(vm, "첫 장(표지)은 한 쪽으로", self.toggle_cover, "Shift+C", checked=self.cover_single)
        vm.addSeparator()
        add(vm, "시계 방향 회전", lambda: self.view.rotate(90), "R")
        add(vm, "반시계 방향 회전", lambda: self.view.rotate(-90), "L")
        add(vm, "좌우 반전", lambda: self.view.flip(True), "H")
        add(vm, "상하 반전", lambda: self.view.flip(False), "V")
        vm.addSeparator()
        bm = vm.addMenu("배경색")
        for label, val in BACKGROUNDS:
            add(bm, label, lambda _=False, v=val: self.set_bg(v), checked=self.view.bg == val)
        add(vm, "정보 표시", self.toggle_info, "I", checked=self.view.show_info)
        add(vm, "휠로 넘기기 (끄면 휠 = 확대)", self.toggle_wheel, "W", checked=self.wheel_navigates)
        add(vm, "전체화면", self.toggle_fullscreen, "Enter", checked=self.isFullScreen())

        sm = m.addMenu("정렬")
        for key, label in SORT_MODES:
            add(sm, label, lambda _=False, k=key: self.set_sort(k), checked=self.sort_mode == key)
        sm.addSeparator()
        add(sm, "역순", lambda: self.set_sort(self.sort_mode, not self.sort_reverse), checked=self.sort_reverse)
        sm.addSeparator()
        add(sm, "RAW+JPG 짝은 하나로 보기 (지우기·복사·이동은 함께)", self.toggle_pair, checked=self.pair_raw)
        add(sm, "압축파일·폴더를 다시 열면 보던 곳부터", self.toggle_resume, checked=self.resume_on)

        ssm = m.addMenu("슬라이드쇼")
        add(ssm, "시작 / 정지", self.toggle_slideshow, "S", checked=self.slide.isActive())
        ssm.addSeparator()
        for sec in SLIDE_INTERVALS:
            add(ssm, f"{sec}초 간격", lambda _=False, s=sec: self.set_slide_sec(s), checked=self.slide_sec == sec)
        add(ssm, "끝나면 처음부터 반복", self.toggle_slide_loop, checked=self.slide_loop)

        nm = m.addMenu("이동")
        add(nm, "썸네일 보기" if self.stack.currentWidget() is self.view else "이미지 보기",
            lambda: self.show_grid(self.stack.currentWidget() is self.view), "T")
        add(nm, "다음 압축파일/폴더", lambda: self.next_container(1), "Ctrl+→")
        add(nm, "이전 압축파일/폴더", lambda: self.next_container(-1), "Ctrl+←")
        add(nm, "번호로 이동…", self.goto_dialog, "Ctrl+G")
        add(nm, "처음", lambda: self.go(0), "Home")
        add(nm, "마지막", lambda: self.go(len(self.items) - 1), "End")
        m.addSeparator()

        add(m, "다른 이름으로 저장…", self.save_as, "Ctrl+S")
        add(m, "일괄 변환 (JPG 등)…", self.batch_dialog, "Ctrl+B")
        add(m, "글자 추출 (OCR)…", self.ocr_current, "Ctrl+T")
        pm = m.addMenu("PDF")
        cur_doc = bool(self.items) and self.items[self.idx].ext in F.DOC_EXT
        add(pm, "이 PDF 편집…" if cur_doc else "PDF 편집기 열기…", self.pdf_edit, "Ctrl+P")
        add(pm, "이미지들로 PDF 만들기…", self.images_to_pdf, "Ctrl+Shift+P")
        m.addSeparator()
        add(m, "WebP·PNG 최적화 변환…", self.webp_dialog, "Ctrl+E")
        add(m, "보이는 영역만 WebP 로 저장…", self.save_visible, "Ctrl+Shift+E")
        add(m, "움짤 만들기…", self.gif_dialog, "Ctrl+A")
        add(m, "중복·유사 이미지 찾기…", self.dupes_dialog, "Ctrl+D")
        m.addSeparator()
        add(m, "표시(★) 하기/해제", self.toggle_mark, "M")
        add(m, "표시 모두 해제", self.clear_marks, "Ctrl+Shift+M")
        add(m, "표시한 사진 복사…" if self.marked else "이 사진 복사…", lambda: self.copy_marked(False), "Ctrl+Shift+C")
        add(m, "표시한 사진 이동…" if self.marked else "이 사진 이동…", lambda: self.copy_marked(True), "Ctrl+Shift+X")
        add(m, "파일 이름 일괄 변경…", self.rename_dialog, "F2")
        add(m, "자세한 정보 (EXIF·히스토그램·위치)…", self.info_dialog, "Ctrl+I")
        add(m, "클립보드 이미지 보기", self.paste_clipboard, "Ctrl+V")
        add(m, "이미지 복사", self.copy_current, "Ctrl+C")
        add(m, "파일 위치 열기", self.reveal)
        add(m, "휴지통으로", self.delete_current, "Del")
        add(m, "새로 고침", self.reload, "F5")
        if self.items and self.items[self.idx].ext in F.RAW_EXT:
            add(m, "RAW 원본 크기 현상 ↔ 미리보기", self.toggle_full_raw, "Z", checked=self.full_mode == 2)
            add(m, "미리보기가 작으면 자동 고화질", self.toggle_raw_auto, checked=self.raw_auto_hq)
        m.addSeparator()
        from . import shell
        if shell.available():
            om = m.addMenu("설정")
            add(om, "탐색기 우클릭 메뉴에 등록", self.register_shell)
            add(om, "탐색기 우클릭 메뉴 제거", self.unregister_shell)
        add(m, "단축키 도움말", self.show_help, "F1")
        m.exec(gpos)

    def show_help(self):
        QMessageBox.information(self, "단축키", HELP)

    # ------------------------------------------------------------ 열기
    def open_dialog(self):
        exts = sorted(F.IMAGE_EXT | F.ARCHIVE_EXT)
        pat = " ".join(f"*{e}" for e in exts) + " " + " ".join(f"*{e.upper()}" for e in exts)
        start = ""
        if self.items and self.items[self.idx].local_path() and not self.source.is_archive:
            start = os.path.dirname(self.items[self.idx].name)
        path, _ = QFileDialog.getOpenFileName(self, "열기", start,
                                              f"이미지·압축파일 ({pat});;모든 파일 (*)")
        if path:
            self.open_path(path)

    def open_folder_dialog(self):
        d = QFileDialog.getExistingDirectory(self, "폴더 열기")
        if d:
            self.open_path(d)

    def open_path(self, path, at_end=False):
        path = os.path.abspath(path)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            src = F.open_source(path)
            items = src.items()
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "열기 실패", f"{os.path.basename(path)}\n\n{e}")
            return False
        QApplication.restoreOverrideCursor()
        self._add_recent(path)
        self.set_source(src, items)
        if not self.items:
            self.view.set_frames([])
            self.view.overlay = []
            self.view.message = f"{src.title}\n\n이미지가 없습니다"
            self.update_status()
            return True
        start = len(self.items) - 1 if at_end else 0
        if not os.path.isdir(path) and F.ext_of(path) not in F.ARCHIVE_EXT:
            for i, it in enumerate(self.items):
                if os.path.normcase(it.name) == os.path.normcase(path) or \
                        (it.pair is not None and os.path.normcase(it.pair.name) == os.path.normcase(path)):
                    start = i
                    break
        elif not at_end and self.resume_on and self.resume.get(src.path):
            j = self._index_of(self.resume[src.path])
            if 0 < j < len(self.items) - 1:      # 끝까지 본 것은 처음부터
                start = j
                QTimer.singleShot(50, lambda: self.toast(f"이어 보기: {j + 1}/{len(self.items)}   (Home: 처음부터)", 3500))
        self.go(start)
        return True

    def _add_recent(self, path):
        self.recent = [path] + [p for p in self.recent if p != path]
        self.recent = self.recent[:12]

    def set_source(self, src, items, sort=True):
        self._remember_pos()
        if self.source and self.source is not src:
            self.source.close()
        self.source, self.base_items = src, items
        self.items = self._arrange(items) if sort else list(items)
        for it in (self.items if not sort else []):
            it.pair = None
        self._watch(src)
        self.cache.clear()
        self.spread_cache.clear()
        self.idx, self._edge_armed, self.span = -1, 0, 1
        if self.stack.currentWidget() is self.grid:
            self.grid.set_items(self.items, 0, self.marked)

    def _arrange(self, items):
        out = F.sort_items(items, self.sort_mode, self.sort_reverse)
        for it in out:
            it.pair = None
        if self.pair_raw and isinstance(self.source, F.FolderSource):
            out = F.pair_raw_jpg(out)
        return out

    def _index_of(self, name):
        for i, it in enumerate(self.items):
            if it.name == name or (it.pair is not None and it.pair.name == name):
                return i
        return 0

    def toggle_pair(self):
        self.pair_raw = not self.pair_raw
        if self.items and isinstance(self.source, F.FolderSource):
            self.set_sort(self.sort_mode)
        self.toast("RAW+JPG 짝 묶기: " + ("켜짐" if self.pair_raw else "꺼짐"))

    def toggle_resume(self):
        self.resume_on = not self.resume_on
        self.toast("이어 보기: " + ("켜짐" if self.resume_on else "꺼짐"))

    # ------------------------------------------------------------ 이어 보기
    def _remember_pos(self):
        c = self.container_path()
        if c and self.items and 0 <= self.idx < len(self.items):
            self.resume.pop(c, None)
            self.resume[c] = self.items[self.idx].name     # 최근 것이 뒤로

    # ------------------------------------------------------------ 폴더 감시 (새 사진 자동 반영)
    def _watch(self, src):
        from PySide6.QtCore import QFileSystemWatcher
        if not hasattr(self, "_watcher"):
            self._watcher = QFileSystemWatcher(self)
            self._watch_timer = QTimer(self, singleShot=True, interval=800)
            self._watch_timer.timeout.connect(self._rescan)
            self._watcher.directoryChanged.connect(lambda _: self._watch_timer.start())
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        if isinstance(src, F.FolderSource) and not src.recursive:
            self._watcher.addPath(src.path)

    def _rescan(self):
        if not isinstance(self.source, F.FolderSource) or not self.items:
            return
        cur = self.items[self.idx].name
        old = {i.name for i in self.base_items}
        new_items = self.source.items()
        if {i.name for i in new_items} == old:
            return
        added = len({i.name for i in new_items} - old)
        self.base_items = new_items
        self.items = self._arrange(new_items)
        if not self.items:
            return
        keys = {i.key for i in self.items}
        self.marked = {k: v for k, v in self.marked.items() if k in keys}
        self.idx = self._index_of(cur)
        self._update_window()
        self.update_status()
        self.prefetch()
        if self.stack.currentWidget() is self.grid:
            self.grid.set_items(self.items, self.idx, self.marked)
        if added:
            self.toast(f"새 사진 {added}장")

    def set_sort(self, mode, reverse=None):
        self.sort_mode = mode
        if reverse is not None:
            self.sort_reverse = reverse
        if not self.items or isinstance(self.source, F.ListSource):
            return
        cur = self.items[self.idx]
        self.items = self._arrange(self.base_items)
        self.idx = -1
        self.go(self._index_of(cur.name))
        if self.stack.currentWidget() is self.grid:
            self.grid.set_items(self.items, self.idx, self.marked)
        self.toast("정렬: " + dict(SORT_MODES)[mode] + (" (역순)" if self.sort_reverse else ""))

    def reload(self):
        if not self.source or isinstance(self.source, F.ListSource):
            return
        cur = self.items[self.idx].name if self.items else None
        path = self.source.path
        self.open_path(cur if cur and not self.source.is_archive else path)

    def container_path(self):
        if not self.source or isinstance(self.source, (F.ListSource, F.MemorySource)):
            return None
        return self.source.path

    def next_container(self, d):
        cur = self.container_path()
        if not cur:
            return False
        sibs = F.sibling_containers(cur)
        norm = [os.path.normcase(p) for p in sibs]
        try:
            i = norm.index(os.path.normcase(cur))
        except ValueError:
            return False
        j = i + d
        if not 0 <= j < len(sibs):
            self.toast("마지막 압축파일/폴더입니다" if d > 0 else "첫 번째 압축파일/폴더입니다")
            return False
        self.open_path(sibs[j], at_end=d < 0)
        self.toast(("▶ " if d > 0 else "◀ ") + os.path.basename(sibs[j]))
        return True

    # ------------------------------------------------------------ 이동
    def cur_shown(self):
        if not self.items or self.idx < 0:
            return None
        return self.cache.get((self.items[self.idx].key, self.full_mode, self.page))

    def step(self, d, start="top"):
        if not self.items:
            return
        s = self.cur_shown()
        if s and s.pages > 1 and abs(d) == 1 and 0 <= self.page + d < s.pages:
            self.set_page(self.page + d, start)
            return
        if self.two_page and abs(d) == 1:
            j = self.idx + (self.span if d > 0 else -self._prev_span())
        else:
            j = self.idx + d
        if 0 <= j < len(self.items):
            self._edge_armed = 0
            self.go(j, start=start)
            return
        if abs(d) > 1:
            self.go(max(0, min(len(self.items) - 1, j)))
            return
        if self.slide.isActive():
            if self.slide_loop:
                self.go(0)
            else:
                self.toggle_slideshow()
            return
        if self._edge_armed == d:
            self._edge_armed = 0
            self.next_container(d)
        else:
            self._edge_armed = d
            if self.container_path():
                self.toast("마지막 장입니다 — 한 번 더 누르면 다음 압축파일/폴더" if d > 0
                           else "첫 장입니다 — 한 번 더 누르면 이전 압축파일/폴더")
            else:
                self.toast("마지막 장입니다" if d > 0 else "첫 장입니다")

    def _prev_span(self):
        """두 쪽 보기에서 뒤로 갈 때 몇 장 갈지"""
        j = self.idx - 2
        if j < 0 or (self.cover_single and j == 0):
            return 1 if self.idx >= 1 else 2
        a, b = self._shown_for(j), self._shown_for(j + 1)
        if a and b and self._is_portrait(a) and self._is_portrait(b):
            return 2
        return 1

    def _shown_for(self, i):
        return self.cache.get((self.items[i].key, False, 0)) if 0 <= i < len(self.items) else None

    @staticmethod
    def _is_portrait(s):
        q = s.images[0]
        return q.height() >= q.width() and not s.durations and s.pages == 1

    def go(self, i, page=0, start="top"):
        if not self.items:
            return
        i = max(0, min(len(self.items) - 1, i))
        changed = i != self.idx
        self.idx = i
        self._update_window()
        if changed:
            self.full_mode = 0
            self.page = page
        self.show_current(keep_view=not changed, start=start)
        self.prefetch()

    def set_page(self, p, start="top"):
        s = self.cur_shown()
        if not s or s.pages <= 1:
            return
        p = max(0, min(s.pages - 1, p))
        if p != self.page:
            self.page = p
            self.show_current(start=start)

    def show_current(self, keep_view=False, start="top"):
        it = self.items[self.idx]
        if self.full_mode == 0 and self.raw_auto_hq:
            pre = self.cache.get((it.key, 0, self.page))
            if pre is not None and pre.info.get("small_preview"):
                self.full_mode = 1      # 미리보기가 작은 RAW 는 자동으로 고화질
        key = (it.key, self.full_mode, self.page)
        self.span = 1
        if key in self.cache:
            self.cache.move_to_end(key)
            s = self.cache[key]
            frames, durs = s.images, s.durations
            # 두 쪽 보기
            if self.two_page and not self.full_mode and self.page == 0 and self._is_portrait(s) \
                    and not (self.cover_single and self.idx == 0):
                nxt = self._shown_for(self.idx + 1)
                if nxt is None and self.idx + 1 < len(self.items):
                    self.loader.request(self.items[self.idx + 1], 0, 0, prio=0)
                elif nxt is not None and self._is_portrait(nxt):
                    sk = (it.key, self.items[self.idx + 1].key, self.rtl)
                    if sk not in self.spread_cache:
                        self.spread_cache[sk] = [compose_spread(s.images[0], nxt.images[0], self.rtl)]
                        while len(self.spread_cache) > 6:
                            self.spread_cache.popitem(last=False)
                    frames, durs = self.spread_cache[sk], None
                    self.span = 2
            self.view.message = ""
            self.view.set_frames(frames, durs, keep_view=keep_view, start=start)
        else:
            fb = self.cache.get((it.key, 1, self.page)) if self.full_mode == 2 else None
            fb = fb or self.cache.get((it.key, 0, self.page))
            if self.full_mode and fb:
                self.view.message = ""
                self.view.set_frames(fb.images, None, keep_view=keep_view)
                self.toast("RAW 원본 현상 중…" if self.full_mode == 2 else "고화질로 불러오는 중…", 60000)
            else:
                self.view.set_frames([])
                self.view.message = "불러오는 중…"
            self.loader.request(it, self.full_mode, self.page, prio=0)
        self._pending_start = start
        self.update_overlay()
        self.update_status()

    def _update_window(self):
        """미리 읽기 대상 범위 (이 밖의 요청은 로더가 버림)"""
        lo, hi = max(0, self.idx - 3), min(len(self.items), self.idx + PREFETCH + 3)
        self._window = frozenset(it.key for it in self.items[lo:hi])

    def _wanted(self, key):
        return key in self._window

    def prefetch(self):
        for d in list(range(1, PREFETCH + 1)) + [-1, -2]:
            j = self.idx + d
            if 0 <= j < len(self.items) and (self.items[j].key, 0, 0) not in self.cache:
                self.loader.request(self.items[j], 0, 0, prio=abs(d) + (0 if d > 0 else 1))

    def _cache_put(self, k, s):
        self.cache[k] = s
        self.cache.move_to_end(k)
        total = sum(v.nbytes for v in self.cache.values())
        while total > CACHE_BYTES and len(self.cache) > 2:
            old = self.cache.popitem(last=False)[1]
            total -= old.nbytes

    def on_loaded(self, key, full, page, s, err):
        if s is not None:
            self._cache_put((key, full, page), s)
            if s.exif is not None:
                self.exif_cache[key] = s.exif
        if not self.items or self.idx < 0:
            return
        cur = self.items[self.idx]
        small = s is not None and s.info.get("small_preview") and self.raw_auto_hq
        # 내장 미리보기가 작은 RAW → 다음 장은 미리 고화질 준비
        if small and self.idx + 1 < len(self.items) and key == self.items[self.idx + 1].key:
            self.loader.request(self.items[self.idx + 1], 1, 0, prio=2)
        # 지금 보는 RAW 의 미리보기가 작으면 자동으로 고화질(절반 크기 현상)로 교체
        if small and key == cur.key and full == 0 and self.full_mode == 0 and page == self.page:
            self.full_mode = 1
            self.show_current(keep_view=False, start=getattr(self, "_pending_start", "top"))
            return
        # 두 쪽 보기에서 옆 장이 늦게 도착한 경우
        if self.two_page and self.idx + 1 < len(self.items) and key == self.items[self.idx + 1].key \
                and self.span == 1 and (cur.key, False, 0) in self.cache:
            self.show_current(keep_view=False, start=getattr(self, "_pending_start", "top"))
            return
        if cur.key != key or full != self.full_mode or page != self.page:
            return
        if full:
            self._clear_toast()
        if s is None:
            self.view.set_frames([])
            self.view.message = f"열 수 없습니다\n\n{err}"
            self.update_status()
        else:
            self.show_current(keep_view=full, start=getattr(self, "_pending_start", "top"))

    # ------------------------------------------------------------ 썸네일
    def show_grid(self, on):
        if on and self.items:
            self.stack.setCurrentWidget(self.grid)
            self.grid.set_items(self.items, self.idx, self.marked)
            self.grid.setFocus()
        else:
            self.stack.setCurrentWidget(self.view)
            self.view.setFocus()

    def _grid_pick(self, i):
        self.show_grid(False)
        self.go(i)

    # ------------------------------------------------------------ 보기 설정
    def set_fit_mode(self, mode):
        self.fit_mode = mode
        self.view.set_auto()
        self.toast(dict((k, l) for k, l, _ in FIT_MODES)[mode] +
                   (" (작은 이미지도 확대)" if self.enlarge_small and mode != "actual" else ""))

    def toggle_enlarge(self):
        self.enlarge_small = not self.enlarge_small
        self.view.set_auto()
        self.toast("작은 이미지도 확대: " + ("켜짐" if self.enlarge_small else "꺼짐"))

    def toggle_keep_zoom(self):
        self.keep_zoom = not self.keep_zoom
        self.toast("배율 유지: " + ("켜짐" if self.keep_zoom else "꺼짐"))

    def toggle_two_page(self):
        self.two_page = not self.two_page
        self.spread_cache.clear()
        if self.items:
            self.show_current()
        self.toast("두 쪽 보기: " + ("켜짐" if self.two_page else "꺼짐"))

    def toggle_rtl(self):
        self.rtl = not self.rtl
        if self.items:
            self.show_current()
        self.toast("넘기는 방향: " + ("오른쪽 → 왼쪽 (만화)" if self.rtl else "왼쪽 → 오른쪽"))

    def toggle_cover(self):
        self.cover_single = not self.cover_single
        if self.items:
            self.show_current()
        self.toast("첫 장 한 쪽 보기: " + ("켜짐" if self.cover_single else "꺼짐"))

    def set_bg(self, v):
        self.view.bg = v
        self.view.update()

    def cycle_bg(self):
        vals = [v for _, v in BACKGROUNDS]
        i = vals.index(self.view.bg) if self.view.bg in vals else 0
        self.set_bg(vals[(i + 1) % len(vals)])
        self.toast("배경: " + BACKGROUNDS[(i + 1) % len(vals)][0])

    def toggle_slideshow(self):
        if self.slide.isActive():
            self.slide.stop()
            self.toast("슬라이드쇼 정지")
        elif self.items:
            self.slide.start(self.slide_sec * 1000)
            self.toast(f"슬라이드쇼 시작 ({self.slide_sec}초, S: 정지)")
        self.update_status()

    def set_slide_sec(self, s):
        self.slide_sec = s
        if self.slide.isActive():
            self.slide.start(s * 1000)

    def toggle_slide_loop(self):
        self.slide_loop = not self.slide_loop

    def _slide_tick(self):
        if self.view.durations and self.view.playing and \
                sum(self.view.durations) > self.slide_sec * 1000 and self.view.frame != len(self.view.frames) - 1:
            return      # 긴 움짤은 끝까지 재생 후 넘김
        self.step(1)

    def toggle_full_raw(self):
        if self.items and self.items[self.idx].ext in F.RAW_EXT:
            self.full_mode = 0 if self.full_mode == 2 else 2
            self.show_current(keep_view=True)

    def toggle_raw_auto(self):
        self.raw_auto_hq = not self.raw_auto_hq
        self.toast("작은 RAW 미리보기 자동 고화질: " + ("켜짐" if self.raw_auto_hq else "꺼짐"))

    def toggle_info(self):
        self.view.show_info = not self.view.show_info
        self.view.update()

    def toggle_wheel(self):
        self.wheel_navigates = not self.wheel_navigates
        self.toast("휠: " + ("이전/다음" if self.wheel_navigates else "확대/축소"))

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self.bar.show()
        else:
            self.bar.hide()
            self.showFullScreen()
        self.update_status()

    def escape(self):
        if self.slide.isActive():
            self.toggle_slideshow()
        elif self.isFullScreen():
            self.toggle_fullscreen()
        else:
            self.close()

    # ------------------------------------------------------------ 작업
    def toggle_mark(self):
        if not self.items:
            return
        for it in self.items[self.idx:self.idx + self.span]:
            if it.key in self.marked:
                del self.marked[it.key]
            else:
                self.marked[it.key] = it
        self.update_overlay()
        self.toast(f"표시 {len(self.marked)}장")

    def clear_marks(self):
        self.marked.clear()
        self.update_overlay()
        self.toast("표시 모두 해제")

    def goto_dialog(self):
        if not self.items:
            return
        n, ok = QInputDialog.getInt(self, "이동", f"번호 (1 ~ {len(self.items)})", self.idx + 1, 1, len(self.items))
        if ok:
            self.go(n - 1)

    def copy_current(self):
        img = self.view.current_qimage()
        if img is not None:
            QApplication.clipboard().setImage(img)
            self.toast("클립보드에 복사했습니다")

    def reveal(self):
        if not self.items:
            return
        it = self.items[self.idx]
        path = it.local_path() if not it.source.is_archive else it.source.path
        if not path:
            return
        import subprocess
        import sys
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(path)])
        except Exception as e:
            QMessageBox.warning(self, "오류", str(e))

    def save_as(self):
        if not self.items:
            return
        it = self.items[self.idx]
        s = self.cur_shown()
        base = os.path.splitext(it.display)[0]
        if self.source.is_archive:
            start = os.path.dirname(self.source.path)
        elif it.local_path():
            start = os.path.dirname(it.name)
        else:
            start = os.path.expanduser("~")
        if s and s.durations:
            filters = "GIF (*.gif);;WebP (*.webp);;APNG (*.png);;원본 파일 그대로 (*" + it.ext + ")"
            default = base + ".gif"
        else:
            filters = ("JPG (*.jpg);;PNG (*.png);;WebP (*.webp);;TIFF (*.tif);;BMP (*.bmp);;"
                       "원본 파일 그대로 (*" + it.ext + ")")
            default = base + ".jpg"
        out, flt = QFileDialog.getSaveFileName(self, "다른 이름으로 저장", os.path.join(start, default), filters)
        if not out:
            return
        try:
            if flt.startswith("원본"):
                if not out.lower().endswith(it.ext):
                    out += it.ext
                lp = it.local_path()
                if lp:
                    shutil.copy2(lp, out)
                else:
                    with open(out, "wb") as f:
                        f.write(it.read())
            elif s and s.durations:
                ext = os.path.splitext(out)[1].lower()
                if ext not in (".gif", ".webp", ".png"):
                    out, ext = out + ".gif", ".gif"
                frames = [qimage_to_pil(q) for q in s.images]
                kw = dict(save_all=True, append_images=frames[1:], duration=s.durations, loop=0)
                if ext == ".gif":
                    frames[0].save(out, "GIF", disposal=2, **kw)
                elif ext == ".webp":
                    frames[0].save(out, "WEBP", quality=90, **kw)
                else:
                    frames[0].save(out, "PNG", **kw)
            else:
                img = self.view.current_qimage()
                t = QTransform().rotate(self.view.rotation).scale(-1 if self.view.flip_h else 1,
                                                                   -1 if self.view.flip_v else 1)
                if not t.isIdentity():
                    img = img.transformed(t)
                ext = os.path.splitext(out)[1].lower()
                if ext in (".jpg", ".jpeg", ".bmp"):
                    img = img.convertToFormat(QImage.Format_RGB888)
                if not img.save(out, quality=95):
                    raise RuntimeError("저장 실패")
            self.toast(f"저장했습니다: {os.path.basename(out)}")
        except Exception as e:
            QMessageBox.warning(self, "저장 실패", str(e))

    def _default_out_dir(self, suffix):
        if not self.source or isinstance(self.source, F.ListSource):
            it = self.items[self.idx] if self.items else None
            base = os.path.dirname(it.name) if it and it.local_path() else os.path.expanduser("~")
            return os.path.join(base, suffix)
        if self.source.is_archive:
            return os.path.splitext(self.source.path)[0] + "_" + suffix
        return os.path.join(self.source.path, suffix)

    def batch_dialog(self):
        if self.items:
            BatchDialog(self, self.items, list(self.marked.values()), self.idx,
                        self._default_out_dir("변환")).exec()

    def webp_dialog(self):
        if self.items:
            from .webp_dialog import WebpDialog
            out = "" if (self.source and not self.source.is_archive and not isinstance(self.source, F.ListSource)) \
                else self._default_out_dir("webp")
            WebpDialog(self, self.items, list(self.marked.values()), self.idx, out).exec()

    def save_visible(self):
        if self.items and self.view.frames:
            from .webp_dialog import save_visible_region
            save_visible_region(self)

    # ------------------------------------------------------------ 추가 기능
    def info_dialog(self):
        if not self.items:
            return
        from .features import InfoDialog
        InfoDialog(self, self.items[self.idx], self.view.current_qimage(), self.cur_shown()).exec()

    def rename_dialog(self):
        if not self.items or self.source.is_archive or not isinstance(self.source, (F.FolderSource, F.ListSource)):
            self.toast("폴더의 사진만 이름을 바꿀 수 있습니다")
            return
        from .features import RenameDialog
        targets = list(self.marked.values()) or self.items
        d = RenameDialog(self, targets)
        if not d.items:
            self.toast("이름을 바꿀 수 있는 파일이 없습니다")
            return
        if d.exec():
            cur = self.items[self.idx].name
            newcur = getattr(d, "renamed", {}).get(cur, cur)
            self.marked.clear()
            self.exif_cache.clear()
            self.open_path(newcur if os.path.exists(newcur) else self.source.path)
            self.toast(f"{len(getattr(d, 'renamed', {}))}개 이름을 바꿨습니다")

    def copy_marked(self, move=False):
        if not self.items:
            return
        from .features import copy_or_move
        targets = list(self.marked.values()) or [self.items[self.idx]]
        if move and any(t.source.is_archive or not t.local_path() for t in targets):
            QMessageBox.information(self, "이동", "압축파일 안의 이미지는 이동할 수 없습니다 (복사는 가능).")
            return
        last = self.settings.value("copy_dir", "")
        d = QFileDialog.getExistingDirectory(self, f"{len(targets)}장을 {'이동' if move else '복사'}할 폴더", last)
        if not d:
            return
        self.settings.setValue("copy_dir", d)
        task = Task(copy_or_move, targets, d, move=move)
        self._copy_task = task

        def done(r):
            ok, fails = r
            self.toast(f"{ok}개 파일 {'이동' if move else '복사'} 완료" + (f", 실패 {len(fails)}" if fails else ""), 4000)
            if fails:
                QMessageBox.warning(self, "실패", "\n".join(fails[:15]))
            if move:
                self.marked.clear()
                self.refresh_after_delete()
        task.finished.connect(done)
        task.progress.connect(lambda a, b: self.toast(f"{'이동' if move else '복사'} 중… {a}/{b}", 60000))
        task.failed.connect(lambda e: QMessageBox.warning(self, "실패", e))
        task.start()

    def paste_clipboard(self):
        from PySide6.QtCore import QBuffer, QIODevice
        cb = QApplication.clipboard()
        md = cb.mimeData()
        if md.hasUrls() and md.urls()[0].isLocalFile():
            self.open_path(md.urls()[0].toLocalFile())
            return
        img = cb.image()
        if img.isNull():
            self.toast("클립보드에 이미지가 없습니다")
            return
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        import time
        name = time.strftime("클립보드_%Y%m%d_%H%M%S.png")
        src = F.MemorySource("클립보드", {name: bytes(buf.data())})
        self.set_source(src, src.items(), sort=False)
        self.go(0)

    # ------------------------------------------------------------ 글자 추출 / PDF
    def ocr_current(self):
        if not self.items or not self.view.frames:
            return
        from . import ocr
        from .pdf_editor import TextResultDialog
        it = self.items[self.idx]
        page = self.page
        q = self.view.current_qimage()
        # 확대해서 일부만 보고 있으면 보이는 영역만 인식
        region = None
        v = self.view
        if not v.auto and v.rotation == 0 and not (v.flip_h or v.flip_v):
            s_ = v.cur_scale()
            W, H = q.width() * s_, q.height() * s_
            left = v.width() / 2 + v.offset.x() - W / 2
            top = v.height() / 2 + v.offset.y() - H / 2
            x0, y0 = max(0, -left / s_), max(0, -top / s_)
            x1, y1 = min(q.width(), (v.width() - left) / s_), min(q.height(), (v.height() - top) / s_)
            if x1 - x0 < q.width() * 0.98 or y1 - y0 < q.height() * 0.98:
                region = (int(x0), int(y0), int(x1), int(y1))
        img = qimage_to_pil(q)
        if v.rotation or v.flip_h or v.flip_v:
            t = QTransform().rotate(v.rotation).scale(-1 if v.flip_h else 1, -1 if v.flip_v else 1)
            img = qimage_to_pil(q.transformed(t))

        def job(progress=None, cancel=None):
            # PDF 는 글자층이 있으면 그대로 읽음 (정확)
            if it.ext in F.DOC_EXT and region is None:
                from .pdf_tools import fitz
                lp = it.local_path()
                ft = "pdf" if it.ext == ".ai" else it.ext[1:]
                doc = fitz.open(lp, filetype=ft) if lp else fitz.open(stream=it.read(), filetype=ft)
                try:
                    t = doc[page].get_text("text", sort=True).strip()
                finally:
                    doc.close()
                if t:
                    return t, "PDF 글자층"
            im = img.crop(region) if region else img
            text = ocr.lines_to_text(ocr.recognize(im))
            if ocr.LAST_NOTE:
                text = f"[안내] {ocr.LAST_NOTE}\n\n{text}"
            return text, ocr.engine_name() or ""

        task = Task(job)
        self._ocr_task = task

        def done(r):
            self._clear_toast()
            text, eng = r
            title = f"글자 추출 — {it.display}" + (" (보이는 영역)" if region else "") + (f"  [{eng}]" if eng else "")
            TextResultDialog(self, title, text or "(글자를 찾지 못했습니다)",
                             os.path.splitext(it.display)[0] + ".txt").exec()
        task.finished.connect(done)
        task.failed.connect(lambda e: (self._clear_toast(), QMessageBox.warning(self, "글자 추출", e)))
        self.toast("글자 인식 중…", 120000)
        task.start()

    def pdf_edit(self):
        from .pdf_editor import PdfEditor
        it = self.items[self.idx] if self.items else None
        try:
            if it and it.ext in F.DOC_EXT:
                lp = it.local_path() if not it.source.is_archive else None
                w = PdfEditor(lp, None if lp else it.read(), it.display, page=self.page, parent=self)
            else:
                w = PdfEditor(parent=self)
        except Exception as e:
            QMessageBox.warning(self, "PDF 편집", f"{type(e).__name__}: {e}")
            return
        w.setWindowFlag(Qt.Window, True)
        w.saved.connect(self._pdf_saved)
        w.show()

    def _pdf_saved(self, path):
        if self.items and any(os.path.normcase(i.name) == os.path.normcase(path) for i in self.items):
            for k in [k for k in self.cache if os.path.normcase(str(k[0][1])) == os.path.normcase(path)]:
                del self.cache[k]
            self.show_current(keep_view=True)
        elif self.source and not self.source.is_archive and \
                os.path.normcase(os.path.dirname(path)) == os.path.normcase(self.source.path):
            self.reload()

    def images_to_pdf(self):
        if not self.items:
            return
        from .dialogs import _TargetChooser
        from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QFormLayout
        d = QDialog(self)
        d.setWindowTitle("이미지들로 PDF 만들기")
        f = QFormLayout(d)
        tc = _TargetChooser(self.items, list(self.marked.values()), self.idx)
        (tc.r_mark if self.marked else tc.r_all).setChecked(True)
        f.addRow("대상", tc)
        a4 = QCheckBox("A4 용지에 맞춤 (끄면 이미지 크기 그대로 한 장씩)")
        f.addRow("", a4)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec() != QDialog.Accepted:
            return
        items = [i for i in tc.selected() if i.ext not in F.DOC_EXT]
        if not items:
            return
        base = self.source.title if self.source else "images"
        out, _ = QFileDialog.getSaveFileName(self, "PDF 저장",
                                             os.path.join(os.path.dirname(self._default_out_dir("x")),
                                                          os.path.splitext(base)[0] + ".pdf"), "PDF (*.pdf)")
        if not out:
            return
        from . import pdf_tools
        getters = [lambda it=it: F.decode(it, full_raw=1, max_frames=1).images[0] for it in items]
        task = Task(pdf_tools.images_to_pdf, getters, out, fit_a4=a4.isChecked())
        self._pdf_task = task
        task.progress.connect(lambda a, b: self.toast(f"PDF 만드는 중… {a}/{b}", 60000))
        task.finished.connect(lambda p: p and self.toast(f"저장: {os.path.basename(p)} ({len(items)}쪽)", 4000))
        task.failed.connect(lambda e: QMessageBox.warning(self, "PDF", e))
        task.start()

    def gif_dialog(self):
        if self.items:
            d = os.path.dirname(self._default_out_dir("x"))
            GifDialog(self, self.items, list(self.marked.values()), self.idx, d).exec()

    def dupes_dialog(self):
        if not self.items:
            return
        dlg = DupesDialog(self, self.source, self.items)
        dlg.viewGroups.connect(self._view_dupes)
        dlg.setModal(False)
        dlg.show()
        self._dupes = dlg

    def _view_dupes(self, playlist, start):
        if not playlist:
            return
        self.set_source(F.ListSource("중복·유사 이미지 (크기순)", playlist), playlist, sort=False)
        self.go(start)
        self.raise_()
        self.activateWindow()

    def delete_current(self):
        if not self.items:
            return
        it = self.items[self.idx]
        if not it.local_path() or it.source.is_archive:
            self.toast("압축파일 안의 이미지는 삭제할 수 없습니다")
            return
        try:
            from send2trash import send2trash
        except ImportError:
            QMessageBox.warning(self, "삭제", "send2trash 모듈이 필요합니다.")
            return
        names = it.display + (f"\n{it.pair.display}  (RAW 짝)" if it.pair is not None else "")
        if QMessageBox.question(self, "삭제", f"휴지통으로 보낼까요?\n\n{names}") != QMessageBox.Yes:
            return
        try:
            send2trash(it.name)
            if it.pair is not None and os.path.exists(it.pair.name):
                send2trash(it.pair.name)
        except Exception as e:
            QMessageBox.warning(self, "삭제 실패", str(e))
            return
        self.refresh_after_delete()

    def refresh_after_delete(self):
        before = self.idx

        def alive(i):
            return not i.local_path() or i.source.is_archive or os.path.exists(i.name)
        self.items = [i for i in self.items if alive(i)]
        self.base_items = [i for i in self.base_items if alive(i)]
        keys = {i.key for i in self.items}
        for k in [k for k in self.cache if k[0] not in keys]:
            del self.cache[k]
        self.spread_cache.clear()
        self.marked = {k: v for k, v in self.marked.items() if k in keys}
        if not self.items:
            self.idx = -1
            self.view.set_frames([])
            self.view.overlay = []
            self.view.message = "남은 이미지가 없습니다"
            self.update_status()
            return
        self.idx = -1
        self.go(min(before, len(self.items) - 1))

    def register_shell(self):
        from . import shell
        try:
            shell.register()
            QMessageBox.information(self, "등록", "탐색기 우클릭 메뉴에 'ArariView 로 보기'를 추가했습니다.\n"
                                    "(Windows 11 은 '추가 옵션 표시' 안에 있습니다)")
        except Exception as e:
            QMessageBox.warning(self, "등록 실패", str(e))

    def unregister_shell(self):
        from . import shell
        try:
            shell.unregister()
            QMessageBox.information(self, "제거", "우클릭 메뉴를 제거했습니다.")
        except Exception as e:
            QMessageBox.warning(self, "제거 실패", str(e))

    # ------------------------------------------------------------ 표시
    def toast(self, text, ms=2200):
        self._toast_text = text
        self.view.corner = text
        self.view.update()
        self._toast.start(ms)

    def _clear_toast(self):
        self._toast_text = ""
        self.update_status()

    def update_overlay(self):
        if not self.items or self.idx < 0:
            self.view.overlay = []
            return
        lines = []
        for it in self.items[self.idx:self.idx + self.span]:
            name = ("★ " if it.key in self.marked else "") + it.display
            if it.pair is not None:
                name += f"   (+{it.pair.ext[1:].upper()})"
            lines.append(name)
            if it.tag:
                lines.append(it.tag)
            if self.span == 1:
                lines += self.exif_cache.get(it.key, [])   # 촬영 정보는 디코딩 스레드에서 읽어 둠
        self.view.overlay = lines
        self.view.update()

    def update_status(self):
        n = len(self.items)
        if not n or self.idx < 0:
            self.bar.set(0, 0)
            self.bar.left.setText("")
            self.setWindowTitle(APP)
            self.view.corner = self._toast_text
            return
        it = self.items[self.idx]
        s = self.cur_shown()
        last = self.idx + self.span - 1
        parts = []
        if self.source:
            parts.append(("📦 " if self.source.is_archive else "") + self.source.title)
        if self.view.frames:
            q = s.images[0] if s else self.view.frames[0]
            if s and s.orig_size and s.orig_size[0] and s.orig_size != (q.width(), q.height()):
                parts.append(f"{s.orig_size[0]}×{s.orig_size[1]} (표시 {q.width()}×{q.height()})")
            else:
                parts.append(f"{q.width()}×{q.height()}")
            mode = dict((k, l) for k, l, _ in FIT_MODES)[self.fit_mode] if self.view.auto else "사용자 배율"
            parts.append(f"{self.view.cur_scale() * 100:.0f}% {mode}")
        parts.append(F.human_size(it.size))
        if it.ext in F.RAW_EXT:
            parts.append({0: "RAW 내장 미리보기 (Z: 원본 현상)", 1: "RAW 현상 ½ (Z: 원본)",
                          2: "RAW 원본 현상"}[int(self.full_mode)])
        if s and s.pages > 1:
            parts.append(f"페이지 {self.page + 1}/{s.pages}")
        if self.view.durations:
            parts.append(f"프레임 {self.view.frame + 1}/{len(self.view.frames)}" +
                         ("" if self.view.playing else " ⏸"))
        if self.span == 2:
            parts.append("두 쪽" + (" ←" if self.rtl else ""))
        if self.slide.isActive():
            parts.append(f"▶ 슬라이드쇼 {self.slide_sec}초")
        if self.marked:
            parts.append(f"★ {len(self.marked)}")
        self.bar.left.setText("   ·   ".join(parts))
        self.bar.set(self.idx, n)
        if self.span == 2:
            self.bar.pos.setText(f"{self.idx + 1}-{last + 1} / {n}   (남은 {n - last - 1}장)")
        self.setWindowTitle(f"{it.display}  [{self.idx + 1}/{n}] - {APP}")
        if self._toast_text:
            self.view.corner = self._toast_text
        elif self.isFullScreen():
            self.view.corner = self.bar.pos.text()
        else:
            self.view.corner = ""
        self.view.update()

    def closeEvent(self, e):
        self._remember_pos()
        import json
        self.settings.setValue("resume", json.dumps(dict(list(self.resume.items())[-500:]), ensure_ascii=False))
        self.save_settings()
        try:
            from . import webp_core
            webp_core.stop_png_pool()
        except Exception:
            pass
        if self.source:
            self.source.close()
        super().closeEvent(e)
