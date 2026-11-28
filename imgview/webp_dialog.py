"""WebP·PNG 최적화 변환 (webp-converter 엔진 연동)

- 일반 이미지(JPG·PNG·GIF·WebP·HEIC 등) 파일  → webp_core.convert()  (움짤 전체 프레임, 메타데이터 유지)
- RAW·PSD·PDF·AI·SVG·압축파일 속 이미지 등     → 뷰어가 디코딩 → webp_core.encode_image()
"""
import os
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem, QWidget)

from . import formats as F
from . import webp_core as core
from .dialogs import _RunDialog, _TargetChooser
from .qtutil import Task

_LOSSLESS_LIKE = {".psd", ".psb", ".svg", ".pdf", ".ai", ".xps", ".oxps", ".epub", ".qoi", ".dds"}
RATIOS = [("자르지 않음", None), ("1:1", (1, 1)), ("4:3", (4, 3)), ("3:2", (3, 2)),
          ("16:9", (16, 9)), ("4:5 (인스타)", (4, 5)), ("9:16 (세로 영상)", (9, 16)), ("직접 입력", "custom")]
RESIZE = [("원본 크기", "none"), ("긴 변", "long"), ("가로", "width"), ("세로", "height"),
          ("퍼센트", "percent"), ("상자 안에 맞춤 (W×H)", "fit"), ("꽉 채우기 (정확히 W×H)", "cover")]


# ------------------------------------------------------------------ 설정 저장/불러오기
def load_settings() -> core.Settings:
    st = QSettings("ArariView", "ArariView")
    s = core.Settings()
    for k, v in vars(core.Settings()).items():
        if k in ("output_dir", "crop_ratio"):
            continue
        val = st.value("webp/" + k, None)
        if val is None:
            continue
        if isinstance(v, bool):
            val = val in (True, "true", "1", 1)
        elif isinstance(v, int):
            val = int(val)
        elif isinstance(v, float):
            val = float(val)
        setattr(s, k, val)
    cr = st.value("webp/crop_ratio", "")
    if cr:
        a, b = str(cr).split(":")
        s.crop_ratio = (float(a), float(b))
    return s


def save_settings(s: core.Settings):
    st = QSettings("ArariView", "ArariView")
    for k, v in vars(s).items():
        if k == "output_dir":
            continue
        if k == "crop_ratio":
            st.setValue("webp/crop_ratio", f"{v[0]:g}:{v[1]:g}" if v else "")
        else:
            st.setValue("webp/" + k, v)


# ------------------------------------------------------------------ 변환 한 장
def _raw_pil(item: F.Item, full_raw: bool):
    d = F.decode(item, full_raw=2 if full_raw else 0, max_frames=1)
    if d.info.get("small_preview"):
        exif = d.exif
        d = F.decode(item, full_raw=1, max_frames=1)
        d.exif = d.exif or exif
    im = d.images[0]
    if d.exif:
        im.info["exif"] = d.exif
    return im, d.orig_size


def convert_item(item: F.Item, s: core.Settings, full_raw=False, tmp_root=None) -> core.Result:
    """뷰어의 Item 하나를 변환해 저장"""
    local = item.local_path() if not item.source.is_archive else None
    if local and item.ext in core.SUPPORTED_EXTS:
        return core.convert(local, s)

    src = Path(local) if local else Path(item.display)
    res = core.Result(src=src, orig_bytes=item.size)
    try:
        out_dir = Path(s.output_dir) if s.output_dir else (src.parent if local else None)
        if out_dir is None:
            raise RuntimeError("저장 폴더를 지정해야 합니다")
        out_dir.mkdir(parents=True, exist_ok=True)
        dst = core.output_path(out_dir / src.name, s, reserve=True)

        if item.ext in core.SUPPORTED_EXTS:
            # 압축파일 속 일반 이미지 → 임시 파일로 꺼내 엔진에 그대로 맡김 (움짤·메타데이터 유지)
            d = tempfile.mkdtemp(prefix="arariview_", dir=tmp_root)
            try:
                p = Path(d) / item.display
                p.write_bytes(item.read())
                r = core.convert(p, s, dst=dst)
                r.src = src
                return r
            finally:
                shutil.rmtree(d, ignore_errors=True)

        # RAW·PSD·PDF·SVG 등 → 디코딩해서 메모리 변환
        if item.ext in F.RAW_EXT:
            img, orig = _raw_pil(item, full_raw)
        else:
            dec = F.decode(item, max_frames=1)
            img, orig = dec.images[0], dec.orig_size
            if dec.exif:
                img.info["exif"] = dec.exif
        res.orig_size = orig
        data, detail, size = core.encode_image(img, s, lossless_source=item.ext in _LOSSLESS_LIKE)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        res.dst, res.new_bytes, res.new_size, res.detail = dst, len(data), size, detail
    except MemoryError:
        res.error = "메모리가 부족합니다 (이미지가 너무 큼)"
    except Exception as e:  # noqa: BLE001
        res.error = f"{type(e).__name__}: {e}"
    return res


def run_batch(items, s, full_raw=False, progress=None, cancel=None, on_result=None):
    workers = core.cpu_workers()
    core.set_big_image_limit(2)
    if s.out_format == "png":
        core.start_png_pool(workers)
    done = [0]

    def work(it):
        if cancel and cancel():
            return None
        r = convert_item(it, s, full_raw)
        done[0] += 1
        if on_result:
            on_result(r)
        if progress:
            progress(done[0], len(items))
        return r
    try:
        with ThreadPoolExecutor(workers) as ex:
            results = [r for r in ex.map(work, items) if r is not None]
    finally:
        core.release_names()
    return results


# ------------------------------------------------------------------ 설정 위젯
class SettingsForm:
    """WebP 설정 입력 줄들을 form 에 추가"""
    def __init__(self, form, s: core.Settings, out_dir: str, allow_crop=True):
        self.fmt = QComboBox()
        self.fmt.addItems(["WebP", "PNG (최적화)"])
        self.fmt.setCurrentIndex(1 if s.out_format == "png" else 0)
        form.addRow("형식", self.fmt)

        h = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["스마트 최적화 (자동)", "품질 직접 지정", "무손실"])
        self.mode.setCurrentIndex(["smart", "quality", "lossless"].index(s.mode))
        self.level = QComboBox()
        self.level.addItems(["최고 화질 (확대해도 차이 없음)", "균형", "작은 용량 (웹 업로드용)"])
        self.level.setCurrentIndex(["best", "balanced", "small"].index(s.smart_level))
        self.q = QSpinBox()
        self.q.setRange(1, 100)
        self.q.setValue(s.quality)
        self.q.setPrefix("품질 ")
        h.addWidget(self.mode)
        h.addWidget(self.level)
        h.addWidget(self.q)
        form.addRow("압축", h)
        self.mode.currentIndexChanged.connect(self._sync)
        self.fmt.currentIndexChanged.connect(self._sync)

        h = QHBoxLayout()
        self.rmode = QComboBox()
        for label, key in RESIZE:
            self.rmode.addItem(label, key)
        self.rmode.setCurrentIndex([k for _, k in RESIZE].index(s.resize_mode))
        self.long = QSpinBox()
        self.long.setRange(16, 16383)
        self.long.setValue(s.long_side or 1920)
        self.long.setSuffix(" px")
        self.w = QSpinBox()
        self.w.setRange(0, 16383)
        self.w.setValue(s.width or 1920)
        self.w.setPrefix("W ")
        self.h = QSpinBox()
        self.h.setRange(0, 16383)
        self.h.setValue(s.height or 1080)
        self.h.setPrefix("H ")
        self.pct = QDoubleSpinBox()
        self.pct.setRange(1, 100)
        self.pct.setValue(s.percent)
        self.pct.setSuffix(" %")
        for wdg in (self.rmode, self.long, self.w, self.h, self.pct):
            h.addWidget(wdg)
        h.addStretch()
        form.addRow("크기", h)
        self.rmode.currentIndexChanged.connect(self._sync)
        self.noup = QCheckBox("원본보다 크게 확대하지 않음")
        self.noup.setChecked(s.no_upscale)
        form.addRow("", self.noup)

        self.allow_crop = allow_crop
        h = QHBoxLayout()
        self.ratio = QComboBox()
        for label, v in RATIOS:
            self.ratio.addItem(label, v)
        self.ra, self.rb = QDoubleSpinBox(), QDoubleSpinBox()
        for sp in (self.ra, self.rb):
            sp.setRange(0.1, 100)
            sp.setDecimals(1)
        self.ra.setValue(16)
        self.rb.setValue(9)
        if s.crop_ratio:
            match = [i for i, (_, v) in enumerate(RATIOS) if v == tuple(int(x) for x in s.crop_ratio)]
            if match:
                self.ratio.setCurrentIndex(match[0])
            else:
                self.ratio.setCurrentIndex(len(RATIOS) - 1)
                self.ra.setValue(s.crop_ratio[0])
                self.rb.setValue(s.crop_ratio[1])
        self.anchor = QComboBox()
        self.anchor.addItems(["가운데", "자동 (디테일 많은 쪽)"])
        self.anchor.setCurrentIndex(1 if s.crop_anchor == "smart" else 0)
        self.flip = QCheckBox("세로 사진은 비율 뒤집기")
        self.flip.setChecked(s.crop_flip_portrait)
        for wdg in (self.ratio, self.ra, QLabel(":"), self.rb, self.anchor, self.flip):
            h.addWidget(wdg)
        h.addStretch()
        self.ratio.currentIndexChanged.connect(self._sync)
        if allow_crop:
            form.addRow("비율 자르기", h)

        self.meta = QCheckBox("촬영 정보(EXIF·GPS 위치)·색상 프로파일 유지  — 공유용이면 끄세요")
        self.meta.setChecked(s.keep_metadata)
        form.addRow("", self.meta)

        h = QHBoxLayout()
        self.out = QLineEdit(out_dir)
        self.out.setPlaceholderText("비우면 원본과 같은 폴더")
        b = QPushButton("찾아보기…")
        b.clicked.connect(lambda: self.out.setText(
            QFileDialog.getExistingDirectory(None, "저장 폴더", self.out.text()) or self.out.text()))
        h.addWidget(self.out)
        h.addWidget(b)
        form.addRow("저장 폴더", h)
        self.over = QCheckBox("같은 이름이 있으면 덮어쓰기 (끄면 이름_1 로 저장)")
        self.over.setChecked(s.overwrite)
        form.addRow("", self.over)
        self.raw = QCheckBox("RAW 는 원본 크기로 현상 (느림, 끄면 내장 미리보기·½ 현상 사용)")
        form.addRow("", self.raw)
        self._sync()

    def _sync(self):
        png = self.fmt.currentIndex() == 1
        m = self.mode.currentIndex()
        self.level.setVisible(m == 0)
        self.q.setVisible(m == 1)
        r = self.rmode.currentData()
        self.long.setVisible(r == "long")
        self.w.setVisible(r in ("width", "fit", "cover"))
        self.h.setVisible(r in ("height", "fit", "cover"))
        self.pct.setVisible(r == "percent")
        custom = self.ratio.currentData() == "custom"
        self.ra.setVisible(custom)
        self.rb.setVisible(custom)
        on = self.ratio.currentData() is not None
        self.anchor.setEnabled(on)
        self.flip.setEnabled(on)
        self.q.setToolTip("PNG 에서는 색상 줄이기 품질" if png else "WebP 품질")

    def settings(self) -> core.Settings:
        s = core.Settings()
        s.out_format = "png" if self.fmt.currentIndex() == 1 else "webp"
        s.mode = ["smart", "quality", "lossless"][self.mode.currentIndex()]
        s.smart_level = ["best", "balanced", "small"][self.level.currentIndex()]
        s.quality = self.q.value()
        s.resize_mode = self.rmode.currentData()
        s.long_side, s.width, s.height = self.long.value(), self.w.value(), self.h.value()
        s.percent = self.pct.value()
        s.no_upscale = self.noup.isChecked()
        s.keep_metadata = self.meta.isChecked()
        s.output_dir = self.out.text().strip() or None
        s.overwrite = self.over.isChecked()
        r = self.ratio.currentData()
        if self.allow_crop and r is not None:
            s.crop_ratio = (self.ra.value(), self.rb.value()) if r == "custom" else r
        s.crop_anchor = "smart" if self.anchor.currentIndex() == 1 else "center"
        s.crop_flip_portrait = self.flip.isChecked()
        return s


# ------------------------------------------------------------------ 일괄 변환 창
class WebpDialog(_RunDialog):
    def __init__(self, parent, items, marked, current, default_out):
        super().__init__(parent, "WebP · PNG 최적화 변환")
        self.resize(900, 760)
        self.target = _TargetChooser(items, marked, current)
        self.r_cur = self.target.r_all.__class__(f"지금 보는 이미지만 ({items[current].display})")
        self.target.g.addButton(self.r_cur)
        self.target.layout().insertWidget(0, self.r_cur)
        self.items, self.current = items, current
        (self.target.r_mark if marked else self.r_cur).setChecked(True)
        self.form.addRow("대상", self.target)
        self.sf = SettingsForm(self.form, load_settings(), default_out)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["파일", "원본", "결과", "절감", "설명"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.layout().insertWidget(1, self.table, 1)
        self.stat = QLabel()
        self.layout().insertWidget(3, self.stat)
        self._pending = []
        self._flush = QTimer(self, interval=150)
        self._flush.timeout.connect(self._drain)
        self.run_btn.setText("변환 시작")

    def selected(self):
        if self.r_cur.isChecked():
            return [self.items[self.current]]
        return self.target.selected()

    def make_task(self):
        items = self.selected()
        if not items:
            return None
        s = self.sf.settings()
        if any(it.source.is_archive for it in items) and not s.output_dir:
            QMessageBox.information(self, "WebP", "압축파일 안의 이미지는 저장 폴더를 지정해야 합니다.")
            return None
        warn = []
        lossy = {".jpg", ".jpeg", ".jfif", ".webp", ".heic", ".heif", ".avif"} | F.RAW_EXT
        if (s.out_format == "png" or s.mode == "lossless") and s.resize_mode == "none" \
                and any(it.ext in lossy for it in items):
            warn.append("· JPG·RAW 같은 손실 원본을 크기 그대로 PNG/무손실로 저장하면 용량이 커집니다.")
        if s.overwrite:
            warn.append("· 같은 이름의 파일을 덮어씁니다.")
        if s.keep_metadata:
            warn.append("· 촬영 위치(GPS)가 결과 파일에 남습니다. 인터넷에 올릴 거라면 메타데이터 유지를 끄세요.")
        if warn and QMessageBox.question(self, "확인", "\n".join(warn) + "\n\n계속할까요?") != QMessageBox.Yes:
            return None
        save_settings(s)
        self.table.setRowCount(0)
        self.t0, self.n, self.total_in, self.total_out = time.time(), len(items), 0, 0
        self._flush.start()
        return Task(run_batch, items, s, full_raw=self.sf.raw.isChecked(),
                    on_result=lambda r: self._pending.append(r))

    def _drain(self):
        batch, self._pending = self._pending[:400], self._pending[400:]
        for r in batch:
            row = self.table.rowCount()
            self.table.insertRow(row)
            name = r.src.name
            if r.error:
                vals = [name, core.human(r.orig_bytes), "실패", "", r.error]
            else:
                self.total_in += r.orig_bytes
                self.total_out += r.new_bytes
                ratio = (1 - r.new_bytes / r.orig_bytes) * 100 if r.orig_bytes else 0
                vals = [name, core.human(r.orig_bytes), f"{core.human(r.new_bytes)}  {r.new_size[0]}×{r.new_size[1]}",
                        f"-{ratio:.0f}%" if ratio >= 0 else f"+{-ratio:.0f}%", r.detail]
            for c, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                if r.error or (not r.error and r.new_bytes > r.orig_bytes) or core.UNREACHABLE_NOTE in (r.detail or ""):
                    cell.setForeground(QColor(220, 90, 60))
                if r.dst:
                    cell.setToolTip(str(r.dst))
                self.table.setItem(row, c, cell)
        if batch:
            self.table.scrollToBottom()
            done = self.table.rowCount()
            dt = max(0.001, time.time() - self.t0)
            speed = done / dt
            remain = (self.n - done) / speed if speed else 0
            saved = (1 - self.total_out / self.total_in) * 100 if self.total_in else 0
            self.stat.setText(f"{done}/{self.n}장   {speed:.1f}장/초   남은 시간 약 {remain:.0f}초   "
                              f"{core.human(self.total_in)} → {core.human(self.total_out)} ({saved:.0f}% 절감)")

    def on_done(self, results):
        self._drain()
        self._flush.stop()
        fails = sum(1 for r in results if r.error)
        self.stat.setText(self.stat.text() + f"   완료{'  실패 ' + str(fails) + '장' if fails else ''}")
        if len(results) == 1 and results[0].dst:
            self.parent().toast(f"저장: {results[0].dst.name}")


# ------------------------------------------------------------------ 보이는 영역 저장
def save_visible_region(viewer):
    """뷰어에 보이는 영역(확대·이동 상태 그대로)을 현재 WebP 설정으로 저장"""
    v = viewer.view
    q = v.current_qimage()
    if q is None:
        return
    from PySide6.QtGui import QTransform
    from .qtutil import qimage_to_pil
    t = QTransform().rotate(v.rotation).scale(-1 if v.flip_h else 1, -1 if v.flip_v else 1)
    if not t.isIdentity():
        q = q.transformed(t)
    s_ = v.cur_scale()
    W, H = q.width() * s_, q.height() * s_
    cx, cy = v.width() / 2 + v.offset.x(), v.height() / 2 + v.offset.y()
    left, top = cx - W / 2, cy - H / 2
    box = (max(0.0, -left / W), max(0.0, -top / H),
           min(1.0, (v.width() - left) / W), min(1.0, (v.height() - top) / H))
    full = box[0] <= 0.002 and box[1] <= 0.002 and box[2] >= 0.998 and box[3] >= 0.998
    it = viewer.items[viewer.idx]
    s = load_settings()
    s.crop_ratio = None
    ext = ".png" if s.out_format == "png" else ".webp"
    start = os.path.dirname(it.name) if it.local_path() and not it.source.is_archive else \
        os.path.dirname(viewer.source.path) if viewer.source.is_archive else os.path.expanduser("~")
    name = os.path.splitext(it.display)[0] + ("" if full else "_crop") + ext
    out, _ = QFileDialog.getSaveFileName(viewer, "보이는 영역 저장", os.path.join(start, name), f"*{ext}")
    if not out:
        return
    img = qimage_to_pil(q)
    if img.getextrema()[3][0] == 255:
        img = img.convert("RGB")

    def job(progress=None, cancel=None):
        meta = None
        lp = it.local_path()
        if lp and it.ext in core.SUPPORTED_EXTS and s.keep_metadata:
            try:
                meta = Image.open(lp)
            except Exception:
                meta = None
        data, detail, size = core.encode_image(img, s, crop="none" if full else box,
                                               lossless_source=it.ext in core.LOSSLESS_SOURCE_EXTS | _LOSSLESS_LIKE,
                                               metadata_from=meta)
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, out)
        return f"{os.path.basename(out)}  {size[0]}×{size[1]}  {core.human(len(data))}  ({detail})"
    task = Task(job)
    task.finished.connect(lambda msg: viewer.toast("저장: " + msg, 4000))
    task.failed.connect(lambda e: QMessageBox.warning(viewer, "저장 실패", e))
    viewer._region_task = task
    viewer.toast("저장 중…", 60000)
    task.start()
