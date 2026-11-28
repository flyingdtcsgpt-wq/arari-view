"""파일 형식, 소스(폴더/압축파일), 디코딩"""
import io
import os
import re
import shutil
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageOps, ImageSequence

Image.MAX_IMAGE_PIXELS = None

try:
    import rawpy
except ImportError:
    rawpy = None
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass
try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None
try:
    from psd_tools import PSDImage
except ImportError:
    PSDImage = None
try:
    import rarfile
    import shutil as _sh
    import sys as _sys
    # unrar 이 없으면 Windows 10+/macOS 기본 내장 tar(libarchive) 로 RAR 해제
    if not _sh.which("unrar") and _sys.platform in ("win32", "darwin") and _sh.which("tar"):
        rarfile.BSDTAR_TOOL = "tar"
except ImportError:
    rarfile = None
try:
    import py7zr
except ImportError:
    py7zr = None
try:
    import exifread
    import logging
    logging.getLogger("exifread").setLevel(logging.CRITICAL)
except ImportError:
    exifread = None

# LibRaw 가 지원하는 대부분의 카메라 RAW
RAW_EXT = {
    ".arw", ".srf", ".sr2",                 # Sony
    ".cr2", ".cr3", ".crw",                 # Canon
    ".nef", ".nrw",                         # Nikon
    ".raf",                                 # Fujifilm
    ".orf",                                 # Olympus / OM System
    ".rw2", ".rwl",                         # Panasonic / Leica
    ".dng",                                 # Adobe DNG (Leica, Pentax, 스마트폰 등)
    ".pef", ".ptx",                         # Pentax
    ".srw",                                 # Samsung
    ".x3f",                                 # Sigma
    ".3fr", ".fff",                         # Hasselblad
    ".iiq", ".cap", ".eip",                 # Phase One
    ".erf",                                 # Epson
    ".kdc", ".dcr", ".dcs", ".k25",         # Kodak
    ".mrw",                                 # Minolta
    ".mos",                                 # Leaf
    ".mef",                                 # Mamiya
    ".raw", ".rwz",                         # 기타 (Leica, Panasonic, Rawzor)
    ".gpr",                                 # GoPro
    ".bay",                                 # Casio
    ".ari",                                 # ARRI
}
PIL_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".apng", ".bmp", ".dib", ".gif",
           ".webp", ".tif", ".tiff", ".ico", ".tga", ".dds", ".pcx", ".ppm", ".pgm",
           ".pbm", ".pnm", ".jp2", ".j2k", ".jpf", ".heic", ".heif", ".avif", ".hif",
           ".qoi", ".sgi", ".icns", ".jxl"}
PSD_EXT = {".psd", ".psb"}
DOC_EXT = {".pdf", ".ai", ".xps", ".oxps", ".epub"}
SVG_EXT = {".svg"}
ANIM_EXT = {".gif", ".webp", ".png", ".apng"}
ARCHIVE_EXT = {".zip", ".cbz", ".rar", ".cbr", ".7z", ".cb7"}
IMAGE_EXT = RAW_EXT | PIL_EXT | PSD_EXT | DOC_EXT | SVG_EXT

DOC_RENDER_PX = 3000   # PDF/AI 페이지 렌더링 긴 변


def ext_of(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


# ======================================================================= 소스
@dataclass(eq=False)
class Item:
    source: "Source"
    name: str           # 폴더: 전체 경로 / 압축파일: 내부 경로
    size: int = 0
    tag: str = ""       # 중복 그룹 표시 등
    mtime: float = 0.0
    pair: "Item" = None  # RAW+JPG 동시 촬영의 짝 (RAW 파일)

    @property
    def display(self) -> str:
        return os.path.basename(self.name.replace("\\", "/"))

    @property
    def ext(self) -> str:
        return ext_of(self.name)

    @property
    def key(self):
        return (self.source.path, self.name)

    def local_path(self):
        return self.source.local_path(self)

    def read(self) -> bytes:
        return self.source.read(self)

    def open(self):
        """경로(str) 또는 파일 객체"""
        p = self.local_path()
        return p if p else io.BytesIO(self.read())


class Source:
    path = ""
    title = ""
    is_archive = False

    def items(self) -> list[Item]:
        return []

    def local_path(self, item):
        return None

    def read(self, item) -> bytes:
        raise NotImplementedError

    def close(self):
        pass


class FolderSource(Source):
    def __init__(self, folder, recursive=False):
        self.path = os.path.abspath(folder)
        self.title = os.path.basename(self.path) or self.path
        self.recursive = recursive

    def items(self):
        out = []
        if self.recursive:
            for root, dirs, files in os.walk(self.path):
                dirs.sort(key=natural_key)
                for f in files:
                    if ext_of(f) in IMAGE_EXT:
                        p = os.path.join(root, f)
                        try:
                            st = os.stat(p)
                            out.append(Item(self, p, st.st_size, mtime=st.st_mtime))
                        except OSError:
                            pass
            out.sort(key=lambda it: natural_key(os.path.relpath(it.name, self.path)))
        else:
            try:
                with os.scandir(self.path) as it:
                    for e in it:
                        if e.is_file() and ext_of(e.name) in IMAGE_EXT:
                            st = e.stat()
                            out.append(Item(self, e.path, st.st_size, mtime=st.st_mtime))
            except OSError:
                pass
            out.sort(key=lambda i: natural_key(i.display))
        return out

    def local_path(self, item):
        return item.name

    def read(self, item):
        with open(item.name, "rb") as f:
            return f.read()


class ListSource(Source):
    """임의의 Item 목록 (중복 검사 결과 등)"""
    def __init__(self, title, items):
        self.path = "::list::" + title
        self.title = title
        self._items = items

    def items(self):
        return self._items


def _safe_size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0


def _fix_zip_name(info: zipfile.ZipInfo) -> str:
    """UTF-8 플래그가 없는 한국어(CP949)/일본어(CP932) 압축파일 이름 복원"""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for enc in ("utf-8", "cp949", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return info.filename


class ArchiveSource(Source):
    is_archive = True

    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.title = os.path.basename(self.path)
        self.kind = {".zip": "zip", ".cbz": "zip", ".rar": "rar", ".cbr": "rar",
                     ".7z": "7z", ".cb7": "7z"}[ext_of(path)]
        self._local = threading.local()
        self._members = {}     # 표시 이름 -> 실제 멤버
        self._tmp = None
        self._items = self._list()

    def _handle(self):
        h = getattr(self._local, "h", None)
        if h is None:
            if self.kind == "zip":
                h = zipfile.ZipFile(self.path)
            else:
                if rarfile is None:
                    raise RuntimeError("rarfile 모듈이 필요합니다")
                h = rarfile.RarFile(self.path)
            self._local.h = h
        return h

    def _list(self):
        out = []
        if self.kind == "7z":
            if py7zr is None:
                raise RuntimeError("py7zr 모듈이 필요합니다")
            # 7z 는 대부분 솔리드 압축이라 임시 폴더에 한 번에 풀어 둔다
            self._tmp = tempfile.mkdtemp(prefix="imgview_")
            with py7zr.SevenZipFile(self.path) as z:
                names = [n for n in z.getnames() if ext_of(n) in IMAGE_EXT]
                z.extract(path=self._tmp, targets=names)
            for n in names:
                p = os.path.join(self._tmp, n)
                if os.path.isfile(p):
                    self._members[n] = p
                    out.append(Item(self, n, _safe_size(p)))
        elif self.kind == "zip":
            for info in self._handle().infolist():
                if info.is_dir():
                    continue
                name = _fix_zip_name(info)
                if ext_of(name) in IMAGE_EXT:
                    self._members[name] = info
                    out.append(Item(self, name, info.file_size, mtime=_zip_time(info)))
        else:
            for info in self._handle().infolist():
                if info.is_dir() or ext_of(info.filename) not in IMAGE_EXT:
                    continue
                self._members[info.filename] = info
                out.append(Item(self, info.filename, info.file_size))
        out.sort(key=lambda i: natural_key(i.name))
        return out

    def items(self):
        return list(self._items)

    def local_path(self, item):
        return self._members[item.name] if self.kind == "7z" else None

    def read(self, item):
        if self.kind == "7z":
            with open(self._members[item.name], "rb") as f:
                return f.read()
        return self._handle().read(self._members[item.name])

    def close(self):
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None


def _zip_time(info):
    import time
    try:
        return time.mktime(info.date_time + (0, 0, -1))
    except Exception:
        return 0.0


def sort_items(items, mode="name", reverse=False):
    import random
    if mode == "random":
        items = list(items)
        random.shuffle(items)
        return items
    key = {"name": lambda i: natural_key(i.name),
           "date": lambda i: (i.mtime, natural_key(i.name)),
           "size": lambda i: (i.size, natural_key(i.name)),
           "type": lambda i: (i.ext, natural_key(i.name))}[mode]
    return sorted(items, key=key, reverse=reverse)


def open_source(path: str) -> Source:
    if os.path.isdir(path):
        return FolderSource(path)
    if ext_of(path) in ARCHIVE_EXT:
        return ArchiveSource(path)
    return FolderSource(os.path.dirname(os.path.abspath(path)))


def sibling_containers(container: str) -> list[str]:
    """같은 폴더 안의 압축파일 / 하위 폴더 목록 (압축파일끼리 이동용)"""
    parent = os.path.dirname(container.rstrip("\\/"))
    out = []
    try:
        with os.scandir(parent) as it:
            for e in it:
                if e.is_file() and ext_of(e.name) in ARCHIVE_EXT:
                    out.append(e.path)
                elif e.is_dir() and _has_images(e.path):
                    out.append(e.path)
    except OSError:
        pass
    out.sort(key=lambda p: natural_key(os.path.basename(p)))
    return out


def _has_images(folder):
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.is_file() and ext_of(e.name) in IMAGE_EXT:
                    return True
    except OSError:
        pass
    return False


# ======================================================================= 디코딩
@dataclass
class Decoded:
    images: list            # PIL.Image 목록 (애니메이션이면 여러 장)
    durations: list | None = None
    pages: int = 1
    page: int = 0
    orig_size: tuple = (0, 0)
    exif: bytes | None = None
    info: dict = field(default_factory=dict)

    @property
    def animated(self):
        return self.durations is not None and len(self.images) > 1


_FLIP = {3: Image.Transpose.ROTATE_180, 5: Image.Transpose.ROTATE_90, 6: Image.Transpose.ROTATE_270}


def _norm(im: Image.Image) -> Image.Image:
    if im.mode in ("RGB", "RGBA"):
        return im
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        a = np.asarray(im, dtype=np.float32)
        a = (a / max(1.0, a.max()) * 255).astype(np.uint8)
        return Image.fromarray(a).convert("RGB")
    has_alpha = "A" in im.getbands() or im.mode == "P" and "transparency" in im.info
    return im.convert("RGBA" if has_alpha else "RGB")


def decode(item: Item, full_raw=0, page=0, max_frames=3000, fast=False) -> Decoded:
    """full_raw: RAW 처리 단계 0/1/2 (True 는 2 로 취급)
    fast: 뷰어 전용. 아주 큰 JPEG 은 화면 크기로 먼저 빠르게 디코딩 (info["small_preview"])"""
    e = item.ext
    if e in RAW_EXT:
        return _decode_raw(item, 2 if full_raw is True else full_raw)
    if e in DOC_EXT:
        return _decode_doc(item, page)
    if e in PSD_EXT:
        return _decode_psd(item)
    if e in SVG_EXT:
        return _decode_svg(item)
    return _decode_pil(item, page, max_frames, fast and not full_raw)


def _decode_raw(item, level):
    """level 0: 내장 미리보기 / 1: 절반 크기 현상(빠름) / 2: 원본 크기 현상"""
    if rawpy is None:
        raise RuntimeError("rawpy 모듈이 필요합니다")
    level = int(level)
    with rawpy.imread(item.open()) as raw:
        flip = raw.sizes.flip
        size = (raw.sizes.width, raw.sizes.height)
        if flip in (5, 6):
            size = size[::-1]
        if level == 0:
            try:
                th = raw.extract_thumb()
                if th.format == rawpy.ThumbFormat.JPEG:
                    im = Image.open(io.BytesIO(th.data))
                    im.load()
                    exif = im.info.get("exif")
                else:
                    im, exif = Image.fromarray(th.data), None
                if flip in _FLIP:
                    im = im.transpose(_FLIP[flip])
                small = max(im.size) < 2000 and max(size) > max(im.size) * 1.3
                return Decoded([_norm(im)], orig_size=size, exif=exif,
                               info={"raw": 0, "small_preview": small})
            except Exception:
                level = 1   # 미리보기가 없거나 지원 안 되면 현상
        rgb = raw.postprocess(use_camera_wb=True, output_bps=8, half_size=level < 2)
        return Decoded([Image.fromarray(np.ascontiguousarray(rgb))], orig_size=size,
                       info={"raw": level})


def _decode_doc(item, page):
    if fitz is None:
        raise RuntimeError("PyMuPDF 모듈이 필요합니다")
    p = item.local_path()
    ft = "pdf" if item.ext == ".ai" else item.ext[1:]
    doc = fitz.open(p, filetype=ft) if p else fitz.open(stream=item.read(), filetype=ft)
    try:
        n = doc.page_count
        page = max(0, min(n - 1, page))
        pg = doc[page]
        r = pg.rect
        zoom = DOC_RENDER_PX / max(r.width, r.height, 1)
        pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        return Decoded([im], pages=n, page=page, orig_size=(int(r.width), int(r.height)))
    finally:
        doc.close()


def _decode_psd(item):
    if PSDImage is None:
        raise RuntimeError("psd-tools 모듈이 필요합니다")
    psd = PSDImage.open(item.open())
    im = None
    try:
        im = psd.topil()          # 파일에 저장된 합성 이미지 (빠름)
    except Exception:
        pass
    if im is None:
        im = psd.composite()      # 레이어 합성 (느림)
    return Decoded([_norm(im)], orig_size=(psd.width, psd.height))


def _decode_svg(item):
    from PySide6.QtCore import QByteArray, QSize
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    r = QSvgRenderer(QByteArray(item.read()))
    if not r.isValid():
        raise RuntimeError("SVG 를 읽을 수 없습니다")
    s = r.defaultSize()
    if s.isEmpty():
        s = QSize(1000, 1000)
    k = max(1.0, 2000 / max(s.width(), s.height()))
    w, h = int(s.width() * k), int(s.height() * k)
    img = QImage(w, h, QImage.Format_RGBA8888)
    img.fill(0)
    p = QPainter(img)
    r.render(p)
    p.end()
    im = Image.frombuffer("RGBA", (w, h), bytes(img.constBits()), "raw", "RGBA", img.bytesPerLine(), 1)
    return Decoded([im.copy()], orig_size=(s.width(), s.height()))


FAST_JPEG_PX = 16_000_000     # 이보다 큰 JPEG 은 먼저 축소 디코딩 (2400만 화소 카메라 JPG 등)
FAST_JPEG_LONG = 3000


def _decode_pil(item, page, max_frames, fast=False):
    im = Image.open(item.open())
    n = getattr(im, "n_frames", 1)
    if im.format == "MPO":
        n = 1       # 카메라 JPG 의 내장 미리보기(MPF)는 페이지가 아님
    exif = im.info.get("exif")
    if fast and n == 1 and im.format in ("JPEG", "MPO") and im.size[0] * im.size[1] > FAST_JPEG_PX:
        w, h = im.size
        k = FAST_JPEG_LONG / max(w, h)
        im.draft("RGB", (int(w * k), int(h * k)))     # 1/2·1/4 크기로 바로 디코딩 (매우 빠름)
        if im.size != (w, h):
            try:
                swap = im.getexif().get(0x0112, 1) in (5, 6, 7, 8)
            except Exception:
                swap = False
            im = ImageOps.exif_transpose(im)
            return Decoded([_norm(im)], orig_size=(h, w) if swap else (w, h), exif=exif,
                           info={"small_preview": True})
    if n > 1 and item.ext in ANIM_EXT:
        frames, durs = [], []
        for i, fr in enumerate(ImageSequence.Iterator(im)):
            if i >= max_frames:
                break
            durs.append(max(20, int(fr.info.get("duration", 100) or 100)))
            frames.append(fr.convert("RGBA"))
        return Decoded(frames, durs, orig_size=im.size, exif=exif)
    if n > 1:   # 다중 페이지 TIFF 등
        page = max(0, min(n - 1, page))
        im.seek(page)
    im = ImageOps.exif_transpose(im)
    return Decoded([_norm(im)], pages=n, page=page, orig_size=im.size, exif=exif)


def decode_small(item: Item, size=256):
    """썸네일/유사도 비교용 축소 이미지 (PIL, 원본 크기)"""
    e = item.ext
    if e in RAW_EXT and rawpy is not None:
        with rawpy.imread(item.open()) as raw:
            flip = raw.sizes.flip
            orig = (raw.sizes.width, raw.sizes.height)
            if flip in (5, 6):
                orig = orig[::-1]
            try:
                th = raw.extract_thumb()
                im = Image.open(io.BytesIO(th.data)) if th.format == rawpy.ThumbFormat.JPEG \
                    else Image.fromarray(th.data)
                im.draft("RGB", (size, size))
            except Exception:
                im = Image.fromarray(raw.postprocess(half_size=True, output_bps=8))
            if flip in _FLIP:
                im = im.transpose(_FLIP[flip])
    elif e in PIL_EXT:
        im = Image.open(item.open())
        orig = im.size
        im.draft("RGB", (size, size))    # JPEG 은 축소 디코딩으로 매우 빠름
        im = ImageOps.exif_transpose(im)
        if orig and im.size[0] < im.size[1] and orig[0] > orig[1] or \
                im.size[0] > im.size[1] and orig[0] < orig[1]:
            orig = orig[::-1]
    elif e in PSD_EXT and PSDImage is not None:
        psd = PSDImage.open(item.open())
        orig = (psd.width, psd.height)
        im = None
        try:
            im = psd.thumbnail()
        except Exception:
            pass
        if im is None:
            im = psd.topil() or psd.composite()
    else:
        d = decode(item, max_frames=1)
        im, orig = d.images[0], d.orig_size
    im = _norm(im)
    im.thumbnail((size, size), Image.Resampling.BILINEAR)
    return im, orig


def read_exif(item: Item) -> list[str]:
    if exifread is None or item.ext in DOC_EXT | SVG_EXT | PSD_EXT:
        return []
    try:
        src = item.open()
        f = open(src, "rb") if isinstance(src, str) else src
        with f:
            tags = exifread.process_file(f, details=False)
    except Exception:
        return []

    def g(*keys):
        for k in keys:
            if k in tags:
                v = str(tags[k]).strip()
                if v and v != "0":
                    return v
        return None

    lines = []
    cam = " ".join(x for x in (g("Image Make"), g("Image Model")) if x)
    if cam:
        lines.append(cam)
    lens = g("EXIF LensModel", "MakerNote LensModel")
    if lens:
        lines.append(lens)
    parts = []
    if (fl := g("EXIF FocalLength")):
        parts.append(f"{_num(fl)}mm")
    if (fn := g("EXIF FNumber")):
        parts.append(f"f/{_num(fn)}")
    if (ex := g("EXIF ExposureTime")):
        parts.append(f"{ex}s")
    if (iso := g("EXIF ISOSpeedRatings", "EXIF PhotographicSensitivity")):
        parts.append(f"ISO {iso}")
    if parts:
        lines.append("   ".join(parts))
    if (dt := g("EXIF DateTimeOriginal", "Image DateTime")):
        lines.append(dt)
    return lines


def _num(s):
    try:
        v = float(s.split("/")[0]) / float(s.split("/")[1]) if "/" in s else float(s)
        return f"{v:g}" if v >= 10 else f"{v:.1f}".rstrip("0").rstrip(".")
    except Exception:
        return s


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


# ======================================================================= 메모리 이미지 (클립보드 등)
class MemorySource(Source):
    def __init__(self, title, blobs: dict):
        self.path = "::mem::" + title
        self.title = title
        self.blobs = blobs

    def items(self):
        return [Item(self, n, len(b)) for n, b in self.blobs.items()]

    def read(self, item):
        return self.blobs[item.name]


# ======================================================================= RAW+JPG 짝
PAIR_VIEW_EXT = {".jpg", ".jpeg", ".heic", ".heif", ".hif"}


def pair_raw_jpg(items):
    """같은 폴더·같은 이름의 RAW 와 JPG(HEIF) → JPG 하나로 묶고 item.pair 에 RAW"""
    by = {}
    for it in items:
        if it.source.is_archive:
            continue
        by.setdefault(os.path.splitext(it.name)[0].lower(), []).append(it)
    drop = set()
    for group in by.values():
        if len(group) < 2:
            continue
        raws = [g for g in group if g.ext in RAW_EXT]
        views = [g for g in group if g.ext in PAIR_VIEW_EXT]
        if raws and views:
            views[0].pair = raws[0]
            drop.add(id(raws[0]))
    return [it for it in items if id(it) not in drop]


def exif_datetime(item):
    """촬영 날짜 (EXIF), 없으면 파일 수정 시간"""
    import datetime
    if exifread is not None and item.ext not in DOC_EXT | SVG_EXT:
        try:
            src = item.open()
            f = open(src, "rb") if isinstance(src, str) else src
            with f:
                tags = exifread.process_file(f, details=False, stop_tag="DateTimeOriginal")
            v = str(tags.get("EXIF DateTimeOriginal") or tags.get("Image DateTime") or "")
            if v.strip():
                return datetime.datetime.strptime(v.strip()[:19], "%Y:%m:%d %H:%M:%S")
        except Exception:
            pass
    return datetime.datetime.fromtimestamp(item.mtime or 0)


def exif_all(item):
    """자세한 정보 창용 전체 태그 [(이름, 값)] 과 GPS (위도, 경도)"""
    if exifread is None:
        return [], None
    try:
        src = item.open()
        f = open(src, "rb") if isinstance(src, str) else src
        with f:
            tags = exifread.process_file(f, details=False)
    except Exception:
        return [], None
    rows = [(k, str(v)[:200]) for k, v in sorted(tags.items())
            if k not in ("JPEGThumbnail", "TIFFThumbnail") and not k.startswith("Thumbnail")]
    gps = None
    try:
        def deg(v):
            d, m, s_ = [float(x.num) / float(x.den or 1) for x in v.values]
            return d + m / 60 + s_ / 3600
        lat, lon = deg(tags["GPS GPSLatitude"]), deg(tags["GPS GPSLongitude"])
        if str(tags.get("GPS GPSLatitudeRef", "N")).startswith("S"):
            lat = -lat
        if str(tags.get("GPS GPSLongitudeRef", "E")).startswith("W"):
            lon = -lon
        gps = (lat, lon)
    except Exception:
        pass
    return rows, gps


def thumb_cache_key(item):
    import hashlib
    if item.source.is_archive:
        try:
            st = os.stat(item.source.path)
            base = f"{item.source.path}|{st.st_mtime}|{item.name}|{item.size}"
        except OSError:
            return None
    elif item.local_path():
        base = f"{item.name}|{item.size}|{item.mtime}"
    else:
        return None
    return hashlib.sha1(base.encode("utf-8", "replace")).hexdigest()
