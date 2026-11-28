"""추가 기능: 자세한 정보(히스토그램·GPS), 파일 이름 일괄 변경, 골라낸 사진 복사·이동"""
import os
import shutil

import numpy as np
from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import formats as F
from .qtutil import qimage_to_pil


# ================================================================== 자세한 정보
class Histogram(QWidget):
    def __init__(self, qimg):
        super().__init__()
        self.setMinimumHeight(140)
        im = qimage_to_pil(qimg).convert("RGB")
        im.thumbnail((512, 512))
        a = np.asarray(im)
        self.h = [np.bincount(a[..., c].ravel(), minlength=256).astype(float) for c in range(3)]
        lum = (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]).astype(np.uint8)
        self.h.append(np.bincount(lum.ravel(), minlength=256).astype(float))
        top = max(np.percentile(np.concatenate(self.h), 99.5), 1)
        self.h = [np.minimum(x / top, 1.0) for x in self.h]

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(30, 30, 30))
        W, H = self.width(), self.height()
        p.setRenderHint(QPainter.Antialiasing)
        for vals, col in zip(self.h, [QColor(255, 60, 60, 110), QColor(60, 220, 60, 110),
                                      QColor(70, 120, 255, 110), QColor(230, 230, 230, 90)]):
            path = QPainterPath()
            path.moveTo(0, H)
            for i, v in enumerate(vals):
                path.lineTo(i * W / 255, H - v * (H - 4))
            path.lineTo(W, H)
            p.fillPath(path, col)
        p.setPen(QPen(QColor(90, 90, 90)))
        for k in (1, 2, 3):
            p.drawLine(int(W * k / 4), 0, int(W * k / 4), H)


class InfoDialog(QDialog):
    def __init__(self, parent, item, qimg, shown):
        super().__init__(parent)
        self.setWindowTitle(f"자세한 정보 — {item.display}")
        self.resize(640, 720)
        v = QVBoxLayout(self)
        rows = [("파일", item.name), ("크기", F.human_size(item.size))]
        if shown and shown.orig_size and shown.orig_size[0]:
            w, h = shown.orig_size
            rows.append(("해상도", f"{w} × {h}  ({w * h / 1e6:.1f} MP)"))
        if item.mtime:
            import datetime
            rows.append(("수정 시간", datetime.datetime.fromtimestamp(item.mtime).strftime("%Y-%m-%d %H:%M:%S")))
        if item.pair is not None:
            rows.append(("RAW 짝", f"{item.pair.name}  ({F.human_size(item.pair.size)})"))
        tags, gps = F.exif_all(item)
        if qimg is not None:
            v.addWidget(QLabel("히스토그램 (빨강·초록·파랑·밝기)"))
            v.addWidget(Histogram(qimg))
        if gps:
            hb = QHBoxLayout()
            hb.addWidget(QLabel(f"촬영 위치: {gps[0]:.6f}, {gps[1]:.6f}"))
            b1 = QPushButton("구글 지도")
            b1.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://www.google.com/maps?q={gps[0]},{gps[1]}")))
            b2 = QPushButton("카카오맵")
            b2.clicked.connect(lambda: QDesktopServices.openUrl(
                QUrl(f"https://map.kakao.com/link/map/촬영위치,{gps[0]},{gps[1]}")))
            hb.addWidget(b1)
            hb.addWidget(b2)
            hb.addStretch()
            v.addLayout(hb)
        t = QTableWidget(len(rows) + len(tags), 2)
        t.setHorizontalHeaderLabels(["항목", "값"])
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        t.verticalHeader().hide()
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        for i, (k, val) in enumerate(rows + tags):
            t.setItem(i, 0, QTableWidgetItem(k))
            t.setItem(i, 1, QTableWidgetItem(val))
        v.addWidget(t, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)


# ================================================================== 이름 일괄 변경
RENAME_HELP = ("{이름} 원래 이름   {번호} 1,2,3…   {번호:03} 001,002…   {날짜} 촬영일 20261128   "
               "{시간} 153012   {카메라} 촬영 카메라   {확장자} jpg")


def _camera(item):
    lines = F.read_exif(item)
    return (lines[0].split()[-1] if lines else "").replace("/", "_")


def _ext(item):
    return os.path.splitext(item.name)[1]     # 원래 대소문자 유지 (.JPG / .ARW)


def make_name(pattern, item, n, dt, cam):
    import re
    stem = os.path.splitext(item.display)[0]

    def num(m):
        w = m.group(1)
        return f"{n:0{int(w)}d}" if w else str(n)
    out = re.sub(r"\{번호(?::0?(\d+))?\}", num, pattern)
    out = (out.replace("{이름}", stem).replace("{날짜}", dt.strftime("%Y%m%d"))
           .replace("{시간}", dt.strftime("%H%M%S")).replace("{카메라}", cam)
           .replace("{확장자}", item.ext[1:]))
    for ch in '\\/:*?"<>|':
        out = out.replace(ch, "_")
    return out.strip() or stem


class RenameDialog(QDialog):
    def __init__(self, parent, items):
        super().__init__(parent)
        self.items = [i for i in items if i.local_path() and not i.source.is_archive]
        self.setWindowTitle(f"파일 이름 일괄 변경 ({len(self.items)}개)")
        self.resize(820, 640)
        v = QVBoxLayout(self)
        f = QFormLayout()
        self.pattern = QComboBox()
        self.pattern.setEditable(True)
        self.pattern.addItems(["{날짜}_{시간}", "{날짜}_{번호:03}", "{이름}_{번호:03}", "{카메라}_{날짜}_{시간}",
                               "여행_{번호:03}"])
        f.addRow("규칙", self.pattern)
        hint = QLabel(RENAME_HELP)
        hint.setWordWrap(True)
        hint.setStyleSheet("color:gray")
        f.addRow(hint)
        self.start = QLineEdit("1")
        f.addRow("시작 번호", self.start)
        v.addLayout(f)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["지금 이름", "바뀔 이름"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        v.addWidget(self.table, 1)
        note = QLabel("RAW+JPG 짝은 같은 이름으로 함께 바뀝니다. 촬영 날짜가 없으면 파일 수정 시간을 씁니다.")
        note.setStyleSheet("color:gray")
        v.addWidget(note)
        bb = QDialogButtonBox()
        self.ok = bb.addButton("이름 바꾸기", QDialogButtonBox.AcceptRole)
        bb.addButton("취소", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.apply)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._meta = {}
        self.pattern.editTextChanged.connect(self.preview)
        self.start.textChanged.connect(self.preview)
        self.preview()

    def _info(self, it):
        if it.key not in self._meta:
            self._meta[it.key] = (F.exif_datetime(it.pair or it) if it.pair is not None else F.exif_datetime(it),
                                  _camera(it.pair or it))
        return self._meta[it.key]

    def plan(self):
        try:
            n0 = int(self.start.text() or 1)
        except ValueError:
            n0 = 1
        pat = self.pattern.currentText()
        out, used = [], set()
        for k, it in enumerate(self.items):
            dt, cam = self._info(it)
            stem = make_name(pat, it, n0 + k, dt, cam)
            folder = os.path.dirname(it.name)
            base, j = stem, 1
            while True:
                taken = any(os.path.join(folder, base + _ext(x)).lower() in used for x in [it] + ([it.pair] if it.pair else []))
                exists = any(os.path.exists(os.path.join(folder, base + _ext(x))) and
                             os.path.normcase(os.path.join(folder, base + _ext(x))) != os.path.normcase(x.name)
                             for x in [it] + ([it.pair] if it.pair else []))
                if not taken and not exists:
                    break
                base = f"{stem}_{j}"
                j += 1
            for x in [it] + ([it.pair] if it.pair else []):
                dst = os.path.join(folder, base + _ext(x))
                used.add(dst.lower())
                out.append((x, dst))
        return out

    def preview(self):
        plan = self.plan()
        self.table.setRowCount(len(plan))
        for r, (x, dst) in enumerate(plan):
            self.table.setItem(r, 0, QTableWidgetItem(os.path.basename(x.name)))
            self.table.setItem(r, 1, QTableWidgetItem(os.path.basename(dst)))

    def apply(self):
        plan = [(x, d) for x, d in self.plan() if os.path.normcase(x.name) != os.path.normcase(d)]
        # 서로 이름을 맞바꾸는 경우를 위해 임시 이름을 거쳐서 변경
        tmp, fails = [], []
        for k, (x, d) in enumerate(plan):
            t = os.path.join(os.path.dirname(x.name), f".arari_tmp_{k}{x.ext}")
            try:
                os.rename(x.name, t)
                tmp.append((t, d, x.name))
            except OSError as e:
                fails.append(f"{os.path.basename(x.name)}: {e}")
        for t, d, orig in tmp:
            try:
                os.rename(t, d)
            except OSError as e:
                os.rename(t, orig)
                fails.append(f"{os.path.basename(orig)}: {e}")
        if fails:
            QMessageBox.warning(self, "이름 변경", "일부 실패:\n" + "\n".join(fails[:15]))
        self.renamed = {orig: d for t, d, orig in tmp}
        self.accept()


# ================================================================== 골라낸 사진 복사·이동
def copy_or_move(items, dst_dir, move=False, progress=None, cancel=None):
    """items 와 RAW 짝을 dst_dir 로. 같은 이름이 있으면 _1, _2 … 반환: (성공 수, 실패 목록)"""
    os.makedirs(dst_dir, exist_ok=True)
    files = []
    for it in items:
        files.append(it)
        if it.pair is not None:
            files.append(it.pair)
    ok, fails = 0, []
    for k, it in enumerate(files):
        if cancel and cancel():
            break
        base, ext = os.path.splitext(it.display)
        dst = os.path.join(dst_dir, it.display)
        j = 1
        while os.path.exists(dst):
            dst = os.path.join(dst_dir, f"{base}_{j}{ext}")
            j += 1
        try:
            lp = it.local_path() if not it.source.is_archive else None
            if lp and move:
                shutil.move(lp, dst)
            elif lp:
                shutil.copy2(lp, dst)
            else:
                with open(dst, "wb") as f:
                    f.write(it.read())
            ok += 1
        except Exception as e:
            fails.append(f"{it.display}: {e}")
        if progress:
            progress(k + 1, len(files))
    return ok, fails
