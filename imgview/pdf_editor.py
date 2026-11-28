"""PDF 편집기 창"""
import os

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QListView, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressDialog, QPushButton, QScrollArea, QSpinBox,
                               QSplitter, QToolBar, QVBoxLayout, QWidget, QCheckBox)

from . import formats as F
from . import pdf_tools as P
from .qtutil import Task, pil_to_qimage

fitz = P.fitz
UNDO_LIMIT = 30

TOOLS = [("hand", "✋ 이동", "페이지 보기 (스크롤)"),
         ("text", "T 글자 추가", "클릭하거나 상자를 그려서 글자 넣기"),
         ("edit", "✎ 글자 수정", "기존 글자 줄을 클릭해서 고치기"),
         ("image", "🖼 이미지 넣기", "이미지(사진·서명·도장)를 고른 뒤 넣을 자리를 드래그"),
         ("erase", "▭ 지우기", "드래그한 영역의 글자·그림을 지우고 흰색으로"),
         ("highlight", "🖍 형광펜", "글자 위를 드래그"),
         ("ocrbox", "🔍 영역 글자 인식", "드래그한 영역의 글자를 인식해서 복사")]


# ====================================================================== 글자 입력 창
class TextDialog(QDialog):
    def __init__(self, parent, title, text="", size=14, color=(0, 0, 0), font_index=0):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(460, 260)
        f = QFormLayout(self)
        self.edit = QPlainTextEdit(text)
        f.addRow(self.edit)
        self.font = QComboBox()
        self.fonts = P.font_choices()
        for n, _ in self.fonts:
            self.font.addItem(n)
        self.font.setCurrentIndex(min(font_index, len(self.fonts) - 1))
        f.addRow("글꼴", self.font)
        self.size = QSpinBox()
        self.size.setRange(4, 200)
        self.size.setValue(int(round(size)))
        self.size.setSuffix(" pt")
        f.addRow("크기", self.size)
        self.color = QColor.fromRgbF(*color)
        self.cbtn = QPushButton()
        self._paint_btn()
        self.cbtn.clicked.connect(self._pick)
        f.addRow("색", self.cbtn)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)
        self.edit.setFocus()
        self.edit.selectAll()

    def _paint_btn(self):
        self.cbtn.setStyleSheet(f"background:{self.color.name()}; min-height:20px")

    def _pick(self):
        c = QColorDialog.getColor(self.color, self)
        if c.isValid():
            self.color = c
            self._paint_btn()

    def values(self):
        return (self.edit.toPlainText(), self.size.value(),
                (self.color.redF(), self.color.greenF(), self.color.blueF()),
                self.fonts[self.font.currentIndex()][1], self.font.currentIndex())


class TextResultDialog(QDialog):
    def __init__(self, parent, title, text, default_name="text.txt"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 600)
        v = QVBoxLayout(self)
        self.edit = QPlainTextEdit(text)
        v.addWidget(self.edit)
        h = QHBoxLayout()
        b1 = QPushButton("모두 복사")
        b1.clicked.connect(lambda: (QApplication.clipboard().setText(self.edit.toPlainText()),
                                    b1.setText("복사했습니다")))
        b2 = QPushButton("텍스트 파일로 저장…")
        b2.clicked.connect(lambda: self._save(default_name))
        b3 = QPushButton("닫기")
        b3.clicked.connect(self.accept)
        for b in (b1, b2):
            h.addWidget(b)
        h.addStretch()
        h.addWidget(b3)
        v.addLayout(h)

    def _save(self, name):
        p, _ = QFileDialog.getSaveFileName(self, "저장", name, "텍스트 (*.txt)")
        if p:
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.edit.toPlainText())


# ====================================================================== 페이지 화면
class PageCanvas(QWidget):
    rectDone = Signal(QRectF, bool)      # PDF 좌표(회전된 화면 기준) 사각형, 클릭만 했는지

    def __init__(self, editor):
        super().__init__()
        self.ed = editor
        self.img: QImage | None = None
        self.zoom = 1.5
        self.tool = "hand"
        self._start = None
        self._cur = None
        self.hover_line = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_page_image(self, img, zoom):
        self.img, self.zoom = img, zoom
        self.setFixedSize(img.width() + 40, img.height() + 40)
        self.update()

    def to_pdf(self, p: QPointF):
        return QPointF((p.x() - 20) / self.zoom, (p.y() - 20) / self.zoom)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(70, 70, 70))
        if self.img:
            p.fillRect(QRectF(23, 23, self.img.width(), self.img.height()), QColor(0, 0, 0, 90))
            p.drawImage(20, 20, self.img)
        if self.hover_line is not None:
            r = self.hover_line
            p.setPen(QPen(QColor(40, 120, 255), 1.5))
            p.setBrush(QColor(40, 120, 255, 40))
            p.drawRect(QRectF(20 + r.x0 * self.zoom, 20 + r.y0 * self.zoom,
                              r.width * self.zoom, r.height * self.zoom))
        if self._start and self._cur:
            col = {"erase": QColor(230, 60, 60), "highlight": QColor(240, 200, 0)}.get(self.tool, QColor(40, 120, 255))
            p.setPen(QPen(col, 1.5, Qt.DashLine))
            fill = QColor(col)
            fill.setAlpha(40)
            p.setBrush(fill)
            p.drawRect(QRectF(self._start, self._cur).normalized())

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.tool != "hand":
            self._start = self._cur = e.position()
        elif e.button() == Qt.LeftButton:
            self._pan = (e.globalPosition(), self.ed.scroll.horizontalScrollBar().value(),
                         self.ed.scroll.verticalScrollBar().value())
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._start:
            self._cur = e.position()
            self.update()
        elif getattr(self, "_pan", None):
            g, h, v = self._pan
            d = e.globalPosition() - g
            self.ed.scroll.horizontalScrollBar().setValue(int(h - d.x()))
            self.ed.scroll.verticalScrollBar().setValue(int(v - d.y()))
        elif self.tool == "edit":
            ln = self.ed.line_at(self.to_pdf(e.position()))
            r = ln["bbox"] if ln else None
            if r != self.hover_line:
                self.hover_line = r
                self.update()

    def mouseReleaseEvent(self, e):
        self._pan = None
        self.unsetCursor()
        if not self._start:
            return
        a, b = self.to_pdf(self._start), self.to_pdf(e.position())
        click = (self._start - e.position()).manhattanLength() < 5
        self._start = self._cur = None
        self.update()
        self.rectDone.emit(QRectF(a, b).normalized(), click)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.ed.set_zoom(self.ed.zoom * (1.15 if e.angleDelta().y() > 0 else 1 / 1.15))
        else:
            sb = self.ed.scroll.verticalScrollBar()
            if e.angleDelta().y() < 0 and sb.value() >= sb.maximum():
                self.ed.go_page(self.ed.cur + 1)
            elif e.angleDelta().y() > 0 and sb.value() <= sb.minimum():
                self.ed.go_page(self.ed.cur - 1, bottom=True)
            else:
                e.ignore()


# ====================================================================== 편집기
class PdfEditor(QMainWindow):
    saved = Signal(str)

    def __init__(self, path=None, data=None, title=None, page=0, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(1300, 900)
        self.path = path
        self.undo_stack, self.redo_stack = [], []
        self.dirty = False
        self.cur = 0
        self.zoom = 1.5
        self.fit_width = True
        self.font_index = 0
        self.pending_image = None
        if path:
            with open(path, "rb") as f:
                data = f.read()
        ft = "pdf"
        if path and F.ext_of(path) in (".xps", ".oxps", ".epub"):
            ft = F.ext_of(path)[1:]
        if data:
            src = fitz.open(stream=data, filetype=ft)
            self.doc = src if src.is_pdf else fitz.open("pdf", src.convert_to_pdf())
        else:
            self.doc = fitz.open()
            self.doc.new_page()
        self.title = title or (os.path.basename(path) if path else "새 PDF")
        if path and F.ext_of(path) != ".pdf":
            self.path = None      # AI·XPS 등은 PDF 로 '다른 이름으로 저장'
            self.title = os.path.splitext(self.title)[0] + ".pdf"
            self.src_dir = os.path.dirname(path)
        else:
            self.src_dir = os.path.dirname(path) if path else os.path.expanduser("~")

        # 왼쪽: 페이지 목록
        self.pages = QListWidget()
        self.pages.setViewMode(QListView.IconMode)
        self.pages.setFlow(QListView.TopToBottom)
        self.pages.setWrapping(False)
        self.pages.setIconSize(QSize(140, 180))
        self.pages.setSpacing(6)
        self.pages.setMovement(QListView.Snap)
        self.pages.setDragDropMode(QAbstractItemView.InternalMove)
        self.pages.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.pages.setFixedWidth(190)
        self.pages.setStyleSheet("QListWidget{background:#2b2b2b;color:#ddd}")
        self.pages.currentRowChanged.connect(lambda r: r >= 0 and r != self.cur and self.go_page(r))
        self.pages.model().rowsMoved.connect(self._rows_moved)
        self.pages.setContextMenuPolicy(Qt.ActionsContextMenu)

        self.canvas = PageCanvas(self)
        self.canvas.rectDone.connect(self._on_rect)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.canvas)
        self.scroll.setAlignment(Qt.AlignHCenter)
        self.scroll.setStyleSheet("QScrollArea{background:#464646;border:none}")
        sp = QSplitter()
        sp.addWidget(self.pages)
        sp.addWidget(self.scroll)
        sp.setStretchFactor(1, 1)
        self.setCentralWidget(sp)
        self.hint = QLabel()
        self.statusBar().addWidget(self.hint, 1)
        self.pos_label = QLabel()
        self.statusBar().addPermanentWidget(self.pos_label)
        self._build_toolbar()
        self.refresh_thumbs()
        self.go_page(page)
        self.set_tool("hand")
        self._update_title()

    # ---------------------------------------------------------- 도구 막대
    def _build_toolbar(self):
        tb = QToolBar("파일")
        tb.setMovable(False)
        self.addToolBar(tb)

        def act(bar, text, fn, key=None, tip=None, menu_to=None):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            if tip:
                a.setToolTip(tip + (f"  ({key})" if key else ""))
            a.triggered.connect(fn)
            bar.addAction(a)
            if menu_to is not None:
                menu_to.addAction(a)
            return a
        act(tb, "열기", self.open_file, "Ctrl+O")
        act(tb, "저장", self.save, "Ctrl+S")
        act(tb, "다른 이름으로", self.save_as, "Ctrl+Shift+S")
        tb.addSeparator()
        act(tb, "↶ 실행 취소", self.undo, "Ctrl+Z")
        act(tb, "↷ 다시", self.redo, "Ctrl+Y")
        tb.addSeparator()
        act(tb, "－", lambda: self.set_zoom(self.zoom / 1.2), "Ctrl+-")
        act(tb, "＋", lambda: self.set_zoom(self.zoom * 1.2), "Ctrl+=")
        act(tb, "폭 맞춤", self.zoom_fit_width, "Ctrl+0")
        tb.addSeparator()
        act(tb, "텍스트 추출", self.extract_text, "Ctrl+T", "문서 전체 글자 추출 (스캔 페이지는 자동 글자 인식)")
        act(tb, "글자 인식층 추가", self.ocr_layer, None, "스캔 PDF 를 검색·복사 가능한 PDF 로")

        self.addToolBarBreak()
        tools = QToolBar("도구")
        tools.setMovable(False)
        self.addToolBar(tools)
        grp = QActionGroup(self)
        self.tool_actions = {}
        for i, (key, label, tip) in enumerate(TOOLS):
            a = QAction(label, self, checkable=True)
            a.setToolTip(tip + f"  ({i + 1})")
            a.setShortcut(QKeySequence(str(i + 1)))
            a.triggered.connect(lambda _=False, k=key: self.set_tool(k))
            grp.addAction(a)
            tools.addAction(a)
            self.tool_actions[key] = a
        tools.addSeparator()
        pm = self.pages
        act(tools, "↻ 회전", lambda: self.rotate_pages(90), "Ctrl+R", "선택한 페이지 회전", pm)
        act(tools, "🗑 페이지 삭제", self.delete_pages, "Delete", "선택한 페이지 삭제", pm)
        act(tools, "＋ 빈 페이지", self.add_blank, None, "현재 페이지 뒤에 빈 페이지", pm)
        act(tools, "＋ 이미지 페이지", self.add_image_pages, None, "이미지들을 페이지로 추가", pm)
        act(tools, "＋ PDF 합치기", self.merge_pdf, None, "다른 PDF 를 현재 페이지 뒤에", pm)
        act(tools, "선택 페이지 추출", self.extract_pages, None, "선택한 페이지만 새 PDF 로", pm)
        act(tools, "이미지로 내보내기", self.export_images, None, "선택한 페이지를 PNG/JPG 로", pm)

    def set_tool(self, key):
        if key == "image" and self.canvas.tool != "image":
            if not self._choose_image():
                key = "hand"
        self.canvas.tool = key
        self.canvas.hover_line = None
        self.canvas.update()
        self.tool_actions[key].setChecked(True)
        self.canvas.setCursor(Qt.OpenHandCursor if key == "hand" else
                              Qt.IBeamCursor if key in ("text", "edit") else Qt.CrossCursor)
        self.hint.setText(dict((k, t) for k, _, t in TOOLS)[key] +
                          ("   ·   Ctrl+Z 실행 취소" if key != "hand" else "   ·   Ctrl+휠 확대/축소, 페이지 목록은 끌어서 순서 변경"))

    def _choose_image(self):
        exts = " ".join(f"*{e}" for e in sorted(F.IMAGE_EXT - F.DOC_EXT))
        p, _ = QFileDialog.getOpenFileName(self, "넣을 이미지", self.src_dir, f"이미지 ({exts})")
        if not p:
            return False
        try:
            src = F.FolderSource(os.path.dirname(p))
            self.pending_image = F.decode(F.Item(src, p), full_raw=1, max_frames=1).images[0]
            return True
        except Exception as e:
            QMessageBox.warning(self, "이미지", str(e))
            return False

    # ---------------------------------------------------------- 표시
    def _update_title(self):
        self.setWindowTitle(("● " if self.dirty else "") + f"{self.title} — PDF 편집 - ArariView")

    def render_current(self):
        page = self.doc[self.cur]
        if self.fit_width:
            w = max(200, self.scroll.viewport().width() - 60)
            self.zoom = w / page.rect.width
        pix = page.get_pixmap(matrix=fitz.Matrix(self.zoom, self.zoom), alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
        self.canvas.set_page_image(img, self.zoom)
        self.pos_label.setText(f"{self.cur + 1} / {self.doc.page_count} 쪽   {self.zoom * 100 / (96 / 72):.0f}%")

    def refresh_thumbs(self, only=None):
        rows = range(self.doc.page_count) if only is None else only
        if only is None:
            self.pages.blockSignals(True)
            self.pages.clear()
            for i in range(self.doc.page_count):
                it = QListWidgetItem(f"{i + 1}")
                it.setData(Qt.UserRole, i)
                it.setTextAlignment(Qt.AlignHCenter)
                self.pages.addItem(it)
            self.pages.blockSignals(False)
        for i in rows:
            page = self.doc[i]
            z = 140 / max(page.rect.width, page.rect.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
            img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
            self.pages.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    def go_page(self, i, bottom=False):
        if not 0 <= i < self.doc.page_count:
            return
        self.cur = i
        self.render_current()
        self.pages.blockSignals(True)
        self.pages.setCurrentRow(i)
        self.pages.blockSignals(False)
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum() if bottom else 0)

    def set_zoom(self, z):
        self.fit_width = False
        self.zoom = max(0.2, min(8.0, z))
        self.render_current()

    def zoom_fit_width(self):
        self.fit_width = True
        self.render_current()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit_width and hasattr(self, "canvas"):
            self.render_current()

    # ---------------------------------------------------------- 실행 취소
    def checkpoint(self):
        self.undo_stack.append((self.doc.tobytes(), self.cur))
        self.undo_stack = self.undo_stack[-UNDO_LIMIT:]
        self.redo_stack.clear()

    def _restore(self, data, cur):
        self.doc.close()
        self.doc = fitz.open(stream=data, filetype="pdf")
        self.refresh_thumbs()
        self.go_page(min(cur, self.doc.page_count - 1))
        self.dirty = True
        self._update_title()

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append((self.doc.tobytes(), self.cur))
            self._restore(*self.undo_stack.pop())

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append((self.doc.tobytes(), self.cur))
            self._restore(*self.redo_stack.pop())

    def changed(self, pages=None, structure=False):
        self.dirty = True
        self._update_title()
        if structure:
            self.refresh_thumbs()
        else:
            self.refresh_thumbs(pages if pages is not None else [self.cur])
        self.render_current()

    # ---------------------------------------------------------- 페이지 위 편집
    def line_at(self, pt):
        try:
            return P.text_line_at(self.doc[self.cur], (pt.x(), pt.y()))
        except Exception:
            return None

    def _on_rect(self, r: QRectF, click):
        page = self.doc[self.cur]
        rect = (r.left(), r.top(), r.right(), r.bottom())
        tool = self.canvas.tool
        try:
            if tool == "text":
                d = TextDialog(self, "글자 추가", font_index=self.font_index)
                if d.exec() != QDialog.Accepted:
                    return
                text, size, color, font, self.font_index = d.values()
                if not text.strip():
                    return
                self.checkpoint()
                P.add_text(page, rect if not click else (r.left(), r.top(), r.left(), r.top()),
                           text, size, color, font)
            elif tool == "edit":
                ln = P.text_line_at(page, (r.center().x(), r.center().y()) if not click else (r.left(), r.top()))
                if not ln:
                    self.hint.setText("그 자리에 고칠 글자가 없습니다 (스캔 PDF 는 '지우기' 후 '글자 추가'를 쓰세요)")
                    return
                d = TextDialog(self, f"글자 수정  (원래 글꼴: {ln['font']})", ln["text"], ln["size"], ln["color"],
                               self.font_index)
                if d.exec() != QDialog.Accepted:
                    return
                text, size, color, font, self.font_index = d.values()
                self.checkpoint()
                P.replace_line(page, ln, text.replace("\n", " "), size, color, font)
                self.canvas.hover_line = None
            elif tool == "image":
                if self.pending_image is None and not self._choose_image():
                    return
                self.checkpoint()
                P.add_image(page, rect, self.pending_image)
                self.hint.setText("이미지를 넣었습니다. 같은 이미지를 또 넣으려면 다시 드래그, 다른 이미지는 도구를 다시 누르세요.")
            elif tool == "erase":
                if click:
                    return
                self.checkpoint()
                P.erase(page, rect)
            elif tool == "highlight":
                if click:
                    return
                self.checkpoint()
                P.highlight(page, rect)
            elif tool == "ocrbox":
                if click:
                    return
                self._ocr_region(page, r)
                return
            else:
                return
        except Exception as e:
            QMessageBox.warning(self, "편집 실패", f"{type(e).__name__}: {e}")
            return
        self.changed()

    def _ocr_region(self, page, r):
        from . import ocr
        zoom = 300 / 72
        clip = fitz.Rect(r.left(), r.top(), r.right(), r.bottom()) * page.derotation_matrix
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        text = page.get_textbox(clip).strip()
        try:
            if not text:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                text = ocr.lines_to_text(ocr.recognize(img))
                if ocr.LAST_NOTE:
                    text = f"[안내] {ocr.LAST_NOTE}\n\n{text}"
        except Exception as e:
            QMessageBox.warning(self, "글자 인식", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        TextResultDialog(self, "영역 글자", text or "(글자를 찾지 못했습니다)").exec()

    # ---------------------------------------------------------- 페이지 작업
    def selected_pages(self):
        rows = sorted(self.pages.row(i) for i in self.pages.selectedItems())
        return rows or [self.cur]

    def _rows_moved(self, *_):
        order = [self.pages.item(i).data(Qt.UserRole) for i in range(self.pages.count())]
        if order == list(range(len(order))):
            return
        self.checkpoint()
        cur_old = self.cur
        self.doc.select(order)
        self.refresh_thumbs()
        self.go_page(order.index(cur_old))
        self.dirty = True
        self._update_title()

    def rotate_pages(self, deg):
        sel = self.selected_pages()
        self.checkpoint()
        for i in sel:
            self.doc[i].set_rotation((self.doc[i].rotation + deg) % 360)
        self.changed(sel)

    def delete_pages(self):
        sel = self.selected_pages()
        if len(sel) >= self.doc.page_count:
            QMessageBox.information(self, "삭제", "모든 페이지를 지울 수는 없습니다.")
            return
        if QMessageBox.question(self, "삭제", f"{len(sel)}쪽을 삭제할까요?") != QMessageBox.Yes:
            return
        self.checkpoint()
        self.doc.delete_pages(sel)
        self.changed(structure=True)
        self.go_page(min(sel[0], self.doc.page_count - 1))

    def add_blank(self):
        self.checkpoint()
        P.insert_blank(self.doc, self.cur + 1, self.doc[self.cur])
        self.changed(structure=True)
        self.go_page(self.cur + 1)

    def add_image_pages(self):
        exts = " ".join(f"*{e}" for e in sorted(F.IMAGE_EXT - F.DOC_EXT))
        files, _ = QFileDialog.getOpenFileNames(self, "페이지로 넣을 이미지", self.src_dir, f"이미지 ({exts})")
        if not files:
            return
        a4 = QMessageBox.question(self, "페이지 크기", "A4 크기에 맞춰 넣을까요?\n(아니오: 이미지 크기 그대로)") == QMessageBox.Yes
        self.checkpoint()
        at = self.cur + 1
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for k, p in enumerate(sorted(files, key=lambda x: F.natural_key(os.path.basename(x)))):
                img = F.decode(F.Item(F.FolderSource(os.path.dirname(p)), p), full_raw=1, max_frames=1).images[0]
                P.insert_image_page(self.doc, at + k, img, a4)
        finally:
            QApplication.restoreOverrideCursor()
        self.changed(structure=True)
        self.go_page(at)

    def merge_pdf(self):
        files, _ = QFileDialog.getOpenFileNames(self, "합칠 PDF", self.src_dir, "PDF (*.pdf *.ai)")
        if not files:
            return
        self.checkpoint()
        at = self.cur + 1
        for p in files:
            with open(p, "rb") as f:
                other = fitz.open(stream=f.read(), filetype="pdf")
            self.doc.insert_pdf(other, start_at=at)
            at += other.page_count
            other.close()
        self.changed(structure=True)
        self.go_page(self.cur + 1)

    def extract_pages(self):
        sel = self.selected_pages()
        out, _ = QFileDialog.getSaveFileName(self, "선택 페이지 저장",
                                             os.path.join(self.src_dir, os.path.splitext(self.title)[0] +
                                                          f"_{sel[0] + 1}-{sel[-1] + 1}.pdf"), "PDF (*.pdf)")
        if not out:
            return
        new = fitz.open()
        for i in sel:
            new.insert_pdf(self.doc, from_page=i, to_page=i)
        P.save(new, out)
        new.close()
        self.hint.setText(f"저장했습니다: {out}")

    def export_images(self):
        sel = self.selected_pages()
        d = QFileDialog.getExistingDirectory(self, "이미지 저장 폴더", self.src_dir)
        if not d:
            return
        base = os.path.splitext(self.title)[0]
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i in sel:
                P.render_page(self.doc[i], 200 / 72).save(os.path.join(d, f"{base}_{i + 1:03d}.png"))
        finally:
            QApplication.restoreOverrideCursor()
        self.hint.setText(f"{len(sel)}쪽을 PNG(200dpi)로 저장했습니다: {d}")

    # ---------------------------------------------------------- 글자
    def _run(self, title, fn, done):
        dlg = QProgressDialog(title, "취소", 0, 100, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(300)
        t = Task(fn)
        t.progress.connect(lambda a, b: (dlg.setMaximum(b), dlg.setValue(a)))
        t.finished.connect(lambda r: (dlg.close(), done(r)))
        t.failed.connect(lambda e: (dlg.close(), QMessageBox.warning(self, title, e)))
        dlg.canceled.connect(t.cancel)
        self._task = t
        t.start()

    def extract_text(self):
        data = self.doc.tobytes()

        def fn(progress=None, cancel=None):
            d = fitz.open(stream=data, filetype="pdf")
            try:
                return P.extract_text(d, progress=progress, cancel=cancel)
            finally:
                d.close()
        self._run("텍스트 추출 중…", fn,
                  lambda t: TextResultDialog(self, "텍스트 추출", t, os.path.splitext(self.title)[0] + ".txt").exec())

    def ocr_layer(self):
        sel = self.selected_pages()
        scope = list(range(self.doc.page_count)) if len(sel) <= 1 else sel
        data = self.doc.tobytes()

        def fn(progress=None, cancel=None):
            d = fitz.open(stream=data, filetype="pdf")
            n = P.add_ocr_layer(d, scope, only_empty=True, progress=progress, cancel=cancel)
            return n, d.tobytes()

        def done(r):
            n, newdata = r
            if not n:
                QMessageBox.information(self, "글자 인식층", "글자가 없는(스캔) 페이지가 없거나 글자를 찾지 못했습니다.")
                return
            self.checkpoint()
            self.doc.close()
            self.doc = fitz.open(stream=newdata, filetype="pdf")
            self.changed(structure=True)
            QMessageBox.information(self, "글자 인식층", f"{n}쪽에 글자 인식층을 넣었습니다.\n이제 검색·복사가 됩니다. 저장하세요.")
        self._run("글자 인식 중…", fn, done)

    # ---------------------------------------------------------- 파일
    def open_file(self):
        if not self.maybe_save():
            return
        p, _ = QFileDialog.getOpenFileName(self, "PDF 열기", self.src_dir, "PDF·AI (*.pdf *.ai *.xps *.epub)")
        if p:
            w = PdfEditor(p, parent=self.parent())
            w.saved.connect(self.saved)
            w.show()
            self.dirty = False
            self.close()

    def save(self):
        if not self.path:
            return self.save_as()
        try:
            P.save(self.doc, self.path)
        except Exception as e:
            QMessageBox.warning(self, "저장 실패", str(e))
            return False
        self.dirty = False
        self._update_title()
        self.hint.setText(f"저장했습니다: {self.path}")
        self.saved.emit(self.path)
        return True

    def save_as(self):
        p, _ = QFileDialog.getSaveFileName(self, "다른 이름으로 저장", os.path.join(self.src_dir, self.title), "PDF (*.pdf)")
        if not p:
            return False
        if not p.lower().endswith(".pdf"):
            p += ".pdf"
        self.path, self.title, self.src_dir = p, os.path.basename(p), os.path.dirname(p)
        return self.save()

    def maybe_save(self):
        if not self.dirty:
            return True
        r = QMessageBox.question(self, "저장", "바뀐 내용을 저장할까요?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def closeEvent(self, e):
        if self.maybe_save():
            self.doc.close()
            e.accept()
        else:
            e.ignore()
