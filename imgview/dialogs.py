"""일괄 변환 / 움짤 만들기 / 중복 찾기 대화상자"""
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QPushButton, QRadioButton, QSpinBox, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget, QButtonGroup)

from .formats import FolderSource, Item, human_size
from .qtutil import Task
from .tools import FORMATS, batch_convert, find_duplicates, make_animation

RESIZE_MODES = [("원본 크기 유지", "none"), ("최대 가로", "width"), ("최대 세로", "height"),
                ("긴 변 최대", "long"), ("짧은 변 최대", "short")]


def resize_row(default_mode="none", default_px=1920):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    combo = QComboBox()
    for label, key in RESIZE_MODES:
        combo.addItem(label, key)
    combo.setCurrentIndex([k for _, k in RESIZE_MODES].index(default_mode))
    spin = QSpinBox()
    spin.setRange(16, 20000)
    spin.setValue(default_px)
    spin.setSuffix(" px")
    spin.setEnabled(default_mode != "none")
    combo.currentIndexChanged.connect(lambda: spin.setEnabled(combo.currentData() != "none"))
    h.addWidget(combo)
    h.addWidget(spin)
    note = QLabel("(작은 이미지는 확대하지 않음)")
    note.setStyleSheet("color:gray")
    h.addWidget(note)
    h.addStretch()
    return w, combo, spin


class _TargetChooser(QWidget):
    """대상: 전체 / 표시한 파일 / 범위"""
    def __init__(self, items, marked, current):
        super().__init__()
        self.items, self.marked = items, marked
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.g = QButtonGroup(self)
        self.r_all = QRadioButton(f"현재 목록 전체 ({len(items)}장)")
        self.r_mark = QRadioButton(f"표시(M)한 파일 ({len(marked)}장)")
        self.r_range = QRadioButton("범위")
        for r in (self.r_all, self.r_mark, self.r_range):
            self.g.addButton(r)
            v.addWidget(r)
        self.r_mark.setEnabled(bool(marked))
        hb = QHBoxLayout()
        self.a, self.b = QSpinBox(), QSpinBox()
        for s in (self.a, self.b):
            s.setRange(1, max(1, len(items)))
        self.a.setValue(current + 1)
        self.b.setValue(min(len(items), current + 30))
        hb.addSpacing(24)
        hb.addWidget(self.a)
        hb.addWidget(QLabel("번째 ~"))
        hb.addWidget(self.b)
        hb.addWidget(QLabel("번째"))
        hb.addStretch()
        v.addLayout(hb)

    def selected(self) -> list[Item]:
        if self.r_mark.isChecked():
            return list(self.marked)
        if self.r_range.isChecked():
            a, b = sorted((self.a.value(), self.b.value()))
            return self.items[a - 1:b]
        return list(self.items)


class _RunDialog(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(560)
        self.task = None
        self.form = QFormLayout()
        self.bar = QProgressBar()
        self.bar.hide()
        self.buttons = QDialogButtonBox()
        self.run_btn = self.buttons.addButton("시작", QDialogButtonBox.AcceptRole)
        self.close_btn = self.buttons.addButton("닫기", QDialogButtonBox.RejectRole)
        self.run_btn.clicked.connect(self._start)
        self.close_btn.clicked.connect(self._close)
        v = QVBoxLayout(self)
        v.addLayout(self.form)
        v.addWidget(self.bar)
        v.addWidget(self.buttons)

    def _start(self):
        task = self.make_task()
        if task is None:
            return
        self.task = task
        self.bar.setValue(0)
        self.bar.show()
        self.run_btn.setEnabled(False)
        self.close_btn.setText("취소")
        task.progress.connect(lambda a, b: (self.bar.setMaximum(max(1, b)), self.bar.setValue(a)))
        task.finished.connect(self._done)
        task.failed.connect(self._fail)
        task.start()

    def _reset(self):
        self.task = None
        self.run_btn.setEnabled(True)
        self.close_btn.setText("닫기")

    def _done(self, result):
        cancelled = self.task.cancelled if self.task else False
        self._reset()
        if not cancelled:
            self.on_done(result)

    def _fail(self, msg):
        self._reset()
        QMessageBox.warning(self, "오류", msg)

    def _close(self):
        if self.task:
            self.task.cancel()
        else:
            self.reject()


# ------------------------------------------------------------------ 일괄 변환
class BatchDialog(_RunDialog):
    def __init__(self, parent, items, marked, current, default_out):
        super().__init__(parent, "일괄 변환")
        self.target = _TargetChooser(items, marked, current)
        self.form.addRow("대상", self.target)
        (self.target.r_mark if marked else self.target.r_all).setChecked(True)
        h = QHBoxLayout()
        self.out = QLineEdit(default_out)
        b = QPushButton("찾아보기…")
        b.clicked.connect(self._browse)
        h.addWidget(self.out)
        h.addWidget(b)
        self.form.addRow("저장 폴더", h)
        self.fmt = QComboBox()
        self.fmt.addItems(list(FORMATS))
        self.form.addRow("형식", self.fmt)
        self.q = QSpinBox()
        self.q.setRange(1, 100)
        self.q.setValue(92)
        self.form.addRow("품질 (JPG/WebP)", self.q)
        w, self.rmode, self.rpx = resize_row("long", 1920)
        self.form.addRow("크기", w)
        self.raw = QComboBox()
        self.raw.addItems(["내장 미리보기 사용 (빠름)", "RAW 실제 현상 (고화질, 느림)"])
        self.form.addRow("RAW 처리", self.raw)
        self.exif = QCheckBox("촬영 정보(EXIF) 유지")
        self.exif.setChecked(True)
        self.form.addRow("", self.exif)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "저장 폴더", self.out.text())
        if d:
            self.out.setText(d)

    def make_task(self):
        items = self.target.selected()
        if not items:
            QMessageBox.information(self, "일괄 변환", "변환할 파일이 없습니다.")
            return None
        self.count = len(items)
        return Task(batch_convert, items, self.out.text(), fmt=self.fmt.currentText(),
                    quality=self.q.value(), resize_mode=self.rmode.currentData(),
                    resize_value=self.rpx.value(), full_raw=self.raw.currentIndex() == 1,
                    keep_exif=self.exif.isChecked())

    def on_done(self, errors):
        msg = f"{self.count - len(errors)}장 변환 완료\n{self.out.text()}"
        if errors:
            msg += f"\n\n실패 {len(errors)}장:\n" + "\n".join(errors[:15])
        QMessageBox.information(self, "일괄 변환", msg)


# ------------------------------------------------------------------ 움짤 만들기
class GifDialog(_RunDialog):
    def __init__(self, parent, items, marked, current, default_dir):
        super().__init__(parent, "움짤 만들기 (GIF / WebP / APNG)")
        self.default_dir = default_dir
        self.target = _TargetChooser(items, marked, current)
        (self.target.r_mark if marked else self.target.r_range).setChecked(True)
        self.form.addRow("프레임", self.target)
        self.fps = QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(10)
        self.fps.setSuffix(" 장/초")
        self.form.addRow("속도", self.fps)
        self.keep = QCheckBox("움직이는 이미지는 원래 속도 유지")
        self.keep.setChecked(True)
        self.form.addRow("", self.keep)
        w, self.rmode, self.rpx = resize_row("long", 640)
        self.form.addRow("크기", w)
        self.fmt = QComboBox()
        self.fmt.addItems(["GIF (.gif)", "WebP (.webp, 고화질·작은 용량)", "APNG (.png)"])
        self.form.addRow("형식", self.fmt)
        self.loop = QCheckBox("무한 반복")
        self.loop.setChecked(True)
        self.pp = QCheckBox("왕복 재생 (앞으로 → 뒤로)")
        self.form.addRow("", self.loop)
        self.form.addRow("", self.pp)
        note = QLabel("기존 GIF·WebP 를 넣으면 모든 프레임이 이어 붙습니다 (크기 줄이기·형식 변환에도 사용 가능).")
        note.setWordWrap(True)
        note.setStyleSheet("color:gray")
        self.form.addRow(note)

    def make_task(self):
        items = self.target.selected()
        if not items:
            QMessageBox.information(self, "움짤", "프레임으로 쓸 이미지가 없습니다.")
            return None
        ext = [".gif", ".webp", ".png"][self.fmt.currentIndex()]
        name = os.path.splitext(items[0].display)[0] + "_anim" + ext
        out, _ = QFileDialog.getSaveFileName(self, "저장", os.path.join(self.default_dir, name),
                                             f"*{ext}")
        if not out:
            return None
        if not out.lower().endswith(ext):
            out += ext
        return Task(make_animation, items, out, fps=self.fps.value(),
                    resize_mode=self.rmode.currentData(), resize_value=self.rpx.value(),
                    loop=self.loop.isChecked(), pingpong=self.pp.isChecked(),
                    keep_durations=self.keep.isChecked())

    def on_done(self, path):
        if path:
            QMessageBox.information(self, "움짤", f"저장했습니다\n{path}\n({human_size(os.path.getsize(path))})")
            self.parent().open_path(path)


# ------------------------------------------------------------------ 중복 찾기
class DupesDialog(_RunDialog):
    viewGroups = Signal(list, int)     # 크기순 재생목록, 시작 인덱스

    def __init__(self, parent, source, items):
        super().__init__(parent, "중복 / 유사 이미지 찾기")
        self.resize(900, 640)
        self.source, self.items = source, items
        self.groups = []
        self.mode = QComboBox()
        self.mode.addItems(["유사 이미지 (크기·형식이 달라도 같은 사진)", "완전히 같은 파일"])
        self.form.addRow("방식", self.mode)
        self.sens = QComboBox()
        self.sens.addItems(["엄격 (거의 같은 것만)", "보통", "느슨 (비슷한 구도까지)"])
        self.sens.setCurrentIndex(1)
        self.mode.currentIndexChanged.connect(lambda i: self.sens.setEnabled(i == 0))
        self.form.addRow("민감도", self.sens)
        self.sub = QCheckBox("하위 폴더까지 포함")
        self.sub.setEnabled(isinstance(source, FolderSource))
        self.form.addRow("", self.sub)
        self.run_btn.setText("검사 시작")

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["파일", "파일 크기", "해상도", "위치"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(self._dbl)
        self.layout().insertWidget(2, self.tree, 1)
        hb = QHBoxLayout()
        self.b_view = QPushButton("크기순으로 보기")
        self.b_sel = QPushButton("그룹마다 가장 큰 것만 남기고 체크")
        self.b_del = QPushButton("체크한 파일 휴지통으로")
        self.b_view.clicked.connect(lambda: self._view(0))
        self.b_sel.clicked.connect(self._select_worse)
        self.b_del.clicked.connect(self._delete)
        for b in (self.b_view, self.b_sel, self.b_del):
            b.setEnabled(False)
            hb.addWidget(b)
        hb.addStretch()
        self.layout().insertLayout(3, hb)

    def make_task(self):
        items = FolderSource(self.source.path, recursive=True).items() \
            if self.sub.isChecked() and self.sub.isEnabled() else self.items
        mode = "similar" if self.mode.currentIndex() == 0 else "exact"
        th = [3, 7, 12][self.sens.currentIndex()]
        return Task(find_duplicates, items, mode=mode, threshold=th)

    def on_done(self, groups):
        self.groups = groups
        self.tree.clear()
        total = 0
        for gi, g in enumerate(groups):
            top = QTreeWidgetItem([f"그룹 {gi + 1}  ({len(g)}장)", "", "", ""])
            top.setFirstColumnSpanned(False)
            self.tree.addTopLevelItem(top)
            for k, (it, dims) in enumerate(g):
                total += 1
                c = QTreeWidgetItem([("★ " if k == 0 else "   ") + it.display, human_size(it.size),
                                     f"{dims[0]}×{dims[1]}" if dims else "",
                                     os.path.dirname(it.name)])
                c.setData(0, Qt.UserRole, (gi, k))
                if it.local_path() and not it.source.is_archive:
                    c.setFlags(c.flags() | Qt.ItemIsUserCheckable)
                    c.setCheckState(0, Qt.Unchecked)
                top.addChild(c)
            top.setExpanded(True)
        for b in (self.b_view, self.b_sel, self.b_del):
            b.setEnabled(bool(groups))
        if not groups:
            QMessageBox.information(self, "중복 찾기", "중복/유사 이미지가 없습니다.")
        else:
            self.setWindowTitle(f"중복 / 유사 이미지 찾기 — {len(groups)}개 그룹, {total}장")

    def playlist(self):
        out = []
        n = len(self.groups)
        for gi, g in enumerate(self.groups):
            for k, (it, dims) in enumerate(g):
                res = f"{dims[0]}×{dims[1]}" if dims else ""
                best = "  ★가장 큼" if k == 0 else ""
                out.append(Item(it.source, it.name, it.size,
                                tag=f"중복 그룹 {gi + 1}/{n}  ·  {k + 1}/{len(g)}  ·  {human_size(it.size)}  {res}{best}"))
        return out

    def _view(self, start):
        self.viewGroups.emit(self.playlist(), start)

    def _dbl(self, node, _col):
        d = node.data(0, Qt.UserRole)
        if d is None:
            return
        gi, k = d
        self._view(sum(len(g) for g in self.groups[:gi]) + k)

    def _checked_nodes(self):
        out = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                c = top.child(j)
                if c.flags() & Qt.ItemIsUserCheckable and c.checkState(0) == Qt.Checked:
                    out.append(c)
        return out

    def _select_worse(self):
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                c = top.child(j)
                if c.flags() & Qt.ItemIsUserCheckable:
                    c.setCheckState(0, Qt.Checked if j > 0 else Qt.Unchecked)

    def _delete(self):
        nodes = self._checked_nodes()
        if not nodes:
            return
        if QMessageBox.question(self, "삭제", f"체크한 {len(nodes)}개 파일을 휴지통으로 보낼까요?") != QMessageBox.Yes:
            return
        try:
            from send2trash import send2trash
        except ImportError:
            QMessageBox.warning(self, "삭제", "send2trash 모듈이 필요합니다.")
            return
        fails = []
        for c in nodes:
            gi, k = c.data(0, Qt.UserRole)
            it = self.groups[gi][k][0]
            try:
                send2trash(it.name)
                c.setDisabled(True)
                c.setCheckState(0, Qt.Unchecked)
                c.setText(0, "🗑 " + c.text(0).strip())
            except Exception as e:
                fails.append(f"{it.display}: {e}")
        if fails:
            QMessageBox.warning(self, "삭제 실패", "\n".join(fails[:15]))
        self.parent().refresh_after_delete()
