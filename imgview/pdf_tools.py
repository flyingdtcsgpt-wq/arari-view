"""PDF 처리 (UI 와 무관) - PyMuPDF

- 글자 추가 / 기존 글자 수정 / 이미지 넣기 / 지우기 / 형광펜
- 페이지 회전·삭제·순서·빈 페이지·이미지 페이지·다른 PDF 합치기·추출
- 텍스트 추출, OCR 글자층(검색 가능한 PDF) 추가
- 이미지 여러 장 → PDF
"""
import io
import os
import sys

from PIL import Image

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from . import ocr


# ------------------------------------------------------------------ 글꼴
def assets_dir():
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    return os.path.join(base, "assets")


BUNDLED_FONTS = [("프리텐다드", "Pretendard-Regular.otf"), ("프리텐다드 굵게", "Pretendard-Bold.otf"),
                 ("본고딕 (Noto Sans KR)", "NotoSansKR-Regular.otf"), ("본고딕 굵게", "NotoSansKR-Bold.otf"),
                 ("본명조 (Noto Serif KR)", "NotoSerifKR-Regular.otf"), ("본명조 굵게", "NotoSerifKR-Bold.otf"),
                 ("나눔고딕", "NanumGothic-Regular.ttf"), ("나눔고딕 굵게", "NanumGothic-Bold.ttf"),
                 ("나눔명조", "NanumMyeongjo-Regular.ttf"), ("나눔명조 굵게", "NanumMyeongjo-Bold.ttf"),
                 ("나눔스퀘어 네오", "NanumSquareNeo-Regular.ttf"), ("나눔스퀘어 네오 굵게", "NanumSquareNeo-Bold.ttf")]


def font_choices():
    """(표시 이름, 파일 경로 또는 None=PDF 엔진 내장) - 앱에 넣은 무료 폰트(OFL) 먼저, 그다음 시스템 폰트"""
    out = []
    fdir = os.path.join(assets_dir(), "fonts")
    for n, f in BUNDLED_FONTS:
        p = os.path.join(fdir, f)
        if os.path.exists(p):
            out.append((n, p))
    cands = []
    if sys.platform == "win32":
        w = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        cands = [("맑은 고딕 (시스템)", os.path.join(w, "malgun.ttf")),
                 ("맑은 고딕 굵게 (시스템)", os.path.join(w, "malgunbd.ttf")),
                 ("Arial (시스템)", os.path.join(w, "arial.ttf")),
                 ("Times New Roman (시스템)", os.path.join(w, "times.ttf"))]
    elif sys.platform == "darwin":
        cands = [("애플고딕 (시스템)", "/System/Library/Fonts/Supplemental/AppleGothic.ttf"),
                 ("애플명조 (시스템)", "/System/Library/Fonts/Supplemental/AppleMyungjo.ttf"),
                 ("Arial (시스템)", "/System/Library/Fonts/Supplemental/Arial.ttf")]
    out += [(n, p) for n, p in cands if os.path.exists(p)]
    out.append(("기본 한글 (PDF 엔진 내장)", None))
    return out


_FONT_CACHE = {}


def _font(path):
    key = path or "<cjk>"
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = fitz.Font(fontfile=path) if path else fitz.Font("cjk")
    return _FONT_CACHE[key]


def _font_name(path):
    return "MV" + str(abs(hash(path or "cjk")) % 100000)


def default_font():
    return font_choices()[0][1]


def _ensure_font(page, path):
    name = _font_name(path)
    page.insert_font(fontname=name, fontbuffer=_font(path).buffer)
    return name


# ------------------------------------------------------------------ 좌표
def to_unrotated(page, rect):
    """화면(회전된 페이지) 좌표 → PDF 내부(회전 전) 좌표"""
    return fitz.Rect(rect) * page.derotation_matrix


def to_rotated(page, rect):
    return fitz.Rect(rect) * page.rotation_matrix


# ------------------------------------------------------------------ 편집
def add_text(page, rect_view, text, size=14, color=(0, 0, 0), font_path=None, align=0):
    """회전된 화면 좌표 rect 에 글자 상자 추가. 넘치면 상자를 늘림."""
    name = _ensure_font(page, font_path)
    r = fitz.Rect(rect_view)
    W, H = page.rect.width, page.rect.height
    if r.width < 20:
        r.x1 = min(W - 10, r.x0 + max(200, size * max(len(l) for l in text.splitlines() or [""]) * 1.05))
        if r.width < 20:
            r.x0 = max(0, r.x1 - 200)
    if r.height < size * 1.5:
        r.y1 = r.y0 + size * 1.4 * (text.count("\n") + 1) + 4
    for _ in range(30):
        rr = to_unrotated(page, r)
        rc = page.insert_textbox(rr, text, fontname=name, fontsize=size, color=color,
                                 align=align, rotate=page.rotation)
        if rc >= 0:
            return True
        r.y1 += size * 1.3
        if r.y1 > H * 3:
            break
    return False


def text_line_at(page, pt_view):
    """화면 좌표 점에 있는 글자 줄 → dict(text, bbox(화면좌표), size, color, origin, font)"""
    p = fitz.Point(pt_view) * page.derotation_matrix
    d = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
    best = None
    for b in d.get("blocks", []):
        for ln in b.get("lines", []):
            bb = fitz.Rect(ln["bbox"])
            if fitz.Rect(bb.x0 - 2, bb.y0 - 2, bb.x1 + 2, bb.y1 + 2).contains(p):
                spans = [s for s in ln["spans"] if s["text"].strip()]
                if not spans:
                    continue
                s0 = spans[0]
                c = s0["color"]
                best = {"text": "".join(s["text"] for s in ln["spans"]).strip(),
                        "bbox_unrot": bb, "bbox": bb * page.rotation_matrix,
                        "size": round(s0["size"], 1),
                        "color": ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255),
                        "origin": fitz.Point(s0["origin"]), "font": s0["font"], "dir": ln.get("dir", (1, 0))}
                break
        if best:
            break
    return best


def replace_line(page, line, new_text, size=None, color=None, font_path=None):
    """기존 글자 줄을 지우고(배경은 유지) 같은 자리에 새 글자를 씀"""
    bb = fitz.Rect(line["bbox_unrot"])
    page.add_redact_annot(bb, fill=False)
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                          graphics=getattr(fitz, "PDF_REDACT_LINE_ART_NONE", 0))
    if not new_text:
        return
    name = _ensure_font(page, font_path)
    page.insert_text(line["origin"], new_text, fontname=name, fontsize=size or line["size"],
                     color=color or line["color"], rotate=page.rotation)


def erase(page, rect_view, fill=(1, 1, 1)):
    """영역의 글자·그림·선을 실제로 지우고 색으로 채움 (가리기)"""
    page.add_redact_annot(to_unrotated(page, rect_view), fill=fill)
    page.apply_redactions()


def highlight(page, rect_view, color=(1, 0.92, 0.2)):
    r = to_unrotated(page, rect_view)
    words = [fitz.Rect(w[:4]) for w in page.get_text("words") if fitz.Rect(w[:4]).intersects(r)]
    annot = page.add_highlight_annot([w.quad for w in words]) if words else page.add_highlight_annot(r)
    annot.set_colors(stroke=color)
    annot.update()


def image_bytes(pil: Image.Image) -> bytes:
    """PDF 에 넣을 이미지 데이터 (투명 있으면 PNG, 없으면 JPEG 92)"""
    buf = io.BytesIO()
    if pil.mode in ("RGBA", "LA") or (pil.mode == "P" and "transparency" in pil.info):
        pil.convert("RGBA").save(buf, "PNG", optimize=False)
    else:
        pil.convert("RGB").save(buf, "JPEG", quality=92, subsampling=0)
    return buf.getvalue()


def add_image(page, rect_view, pil: Image.Image):
    r = fitz.Rect(rect_view)
    if r.width < 10 or r.height < 10:     # 클릭만 했으면 페이지 폭 40% 크기
        w = page.rect.width * 0.4
        h = w * pil.height / pil.width
        r = fitz.Rect(r.x0, r.y0, r.x0 + w, r.y0 + h)
    page.insert_image(to_unrotated(page, r), stream=image_bytes(pil), keep_proportion=True,
                      rotate=-page.rotation % 360 if page.rotation else 0)


# ------------------------------------------------------------------ 페이지
def insert_blank(doc, at, like=None):
    w, h = (like.rect.width, like.rect.height) if like is not None else fitz.paper_size("a4")
    doc.new_page(pno=at, width=w, height=h)


def insert_image_page(doc, at, pil: Image.Image, fit_a4=False):
    if fit_a4:
        W, H = fitz.paper_size("a4") if pil.height >= pil.width else fitz.paper_size("a4-l")
        page = doc.new_page(pno=at, width=W, height=H)
        m = 24
        page.insert_image(fitz.Rect(m, m, W - m, H - m), stream=image_bytes(pil), keep_proportion=True)
    else:
        # 이미지 크기 그대로 (72dpi 기준, 너무 크면 긴 변 1500pt 로)
        k = min(1.0, 1500 / max(pil.size))
        W, H = pil.width * k, pil.height * k
        page = doc.new_page(pno=at, width=W, height=H)
        page.insert_image(page.rect, stream=image_bytes(pil))
    return page


def images_to_pdf(pils, out_path, fit_a4=False, progress=None, cancel=None):
    doc = fitz.open()
    for i, get in enumerate(pils):
        if cancel and cancel():
            return None
        insert_image_page(doc, -1, get(), fit_a4)
        if progress:
            progress(i + 1, len(pils))
    doc.save(out_path, garbage=3, deflate=True)
    doc.close()
    return out_path


def render_page(page, zoom=2.0, alpha=False) -> Image.Image:
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=alpha)
    mode = "RGBA" if alpha else "RGB"
    return Image.frombytes(mode, (pix.width, pix.height), pix.samples)


# ------------------------------------------------------------------ 글자
def extract_text(doc, pages=None, ocr_empty=True, progress=None, cancel=None):
    """문서 텍스트. 글자가 없는(스캔) 페이지는 OCR."""
    pages = list(range(doc.page_count)) if pages is None else pages
    out = []
    for n, i in enumerate(pages):
        if cancel and cancel():
            break
        t = doc[i].get_text("text", sort=True).strip()
        if not t and ocr_empty:
            img = render_page(doc[i], 300 / 72)
            t = ocr.lines_to_text(ocr.recognize(img))
            t = "[글자 인식]\n" + t if t else ""
        out.append(f"===== {i + 1} 쪽 =====\n{t}")
        if progress:
            progress(n + 1, len(pages))
    return "\n\n".join(out)


def add_ocr_layer(doc, pages=None, only_empty=True, progress=None, cancel=None):
    """스캔 페이지에 보이지 않는 글자층을 넣어 검색·복사 가능하게"""
    pages = list(range(doc.page_count)) if pages is None else pages
    done = 0
    for n, i in enumerate(pages):
        if cancel and cancel():
            break
        page = doc[i]
        if only_empty and page.get_text("text").strip():
            continue
        zoom = 300 / 72
        img = render_page(page, zoom)
        lines = ocr.recognize(img)
        if lines:
            fp = default_font()
            name = _ensure_font(page, fp)
            font = _font(fp)
            for l in lines:
                x0, y0, x1, y1 = (v / zoom for v in l.box)
                h = max(1.0, y1 - y0)
                size = h * 0.85
                tl = font.text_length(l.text, fontsize=size)
                if tl > 0 and (x1 - x0) > 0:
                    size = min(size, size * (x1 - x0) / tl)
                pt = fitz.Point(x0, y1 - h * 0.18) * page.derotation_matrix
                page.insert_text(pt, l.text, fontname=name, fontsize=max(1, size),
                                 render_mode=3, rotate=page.rotation)   # 3 = 보이지 않는 글자
            done += 1
        if progress:
            progress(n + 1, len(pages))
    return done


def save(doc, path):
    """글꼴은 쓴 글자만 남기고(용량 절약) 임시 파일에 저장 후 교체 (중간에 꺼져도 원본 보존).
    문서는 파일이 아니라 메모리(stream)로 열어 두므로 같은 파일에 덮어쓸 수 있다."""
    try:
        doc.subset_fonts()
    except Exception:
        pass
    tmp = path + ".tmp"
    doc.save(tmp, garbage=3, deflate=True)
    os.replace(tmp, path)
    return path
