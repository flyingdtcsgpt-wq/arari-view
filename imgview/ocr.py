"""글자 인식(OCR) - OS 내장 엔진 우선

- Windows 10/11 : Windows.Media.Ocr  (설치 필요 없음, 한국어 언어팩의 OCR 사용)
- macOS 13+    : Vision 프레임워크  (설치 필요 없음, 한국어 지원)
- 그 밖        : Tesseract (설치되어 있을 때)

recognize(PIL 이미지) -> [OcrLine(text, (x0, y0, x1, y1))]  좌표는 이미지 픽셀
"""
import io
import shutil
import sys
from dataclasses import dataclass

from PIL import Image


@dataclass
class OcrLine:
    text: str
    box: tuple   # x0, y0, x1, y1 (픽셀)


class OcrError(RuntimeError):
    pass


# 마지막 인식에 대한 안내 (예: 한국어 인식 데이터가 없어 영어로만 인식함)
LAST_NOTE = ""
WIN_KO_HELP = ("이 PC 에는 Windows 한국어 글자 인식 데이터가 없어 영어로만 인식했습니다.\n"
               "설정 → 시간 및 언어 → 언어 및 지역 → 한국어 → 언어 옵션 → '광학 문자 인식' 설치 후 다시 해 보세요.")


# ------------------------------------------------------------------ Windows
def _win_available():
    if sys.platform != "win32":
        return False
    try:
        from winrt.windows.media.ocr import OcrEngine  # noqa: F401
        return True
    except Exception:
        return False


def _win_recognize(img: Image.Image, lang="ko"):
    import asyncio
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    global LAST_NOTE
    engine = None
    for code in (lang, "ko-KR", "ko"):
        try:
            if OcrEngine.is_language_supported(Language(code)):
                engine = OcrEngine.try_create_from_language(Language(code))
                break
        except Exception:
            pass
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is not None and lang.startswith("ko"):
            LAST_NOTE = WIN_KO_HELP
    if engine is None:
        raise OcrError("Windows 글자 인식을 사용할 수 없습니다.\n설정 → 시간 및 언어 → 언어 → 한국어 → 옵션에서 "
                       "'광학 문자 인식'을 설치하세요.")

    # 엔진 최대 크기 제한에 맞춤
    limit = int(getattr(OcrEngine, "max_image_dimension", 10000) or 10000)
    k = min(1.0, limit / max(img.size))
    if k < 1.0:
        img = img.resize((int(img.width * k), int(img.height * k)), Image.Resampling.LANCZOS)
    r, g, b, a = img.convert("RGBA").split()
    data = Image.merge("RGBA", (b, g, r, a)).tobytes()     # BGRA8
    dw = DataWriter()
    dw.write_bytes(data)
    bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8,
                                                 img.width, img.height, BitmapAlphaMode.PREMULTIPLIED)

    async def run():
        return await engine.recognize_async(bmp)
    result = asyncio.run(run())
    out = []
    for line in result.lines:
        rects = [w.bounding_rect for w in line.words]
        if not rects:
            continue
        x0 = min(r.x for r in rects) / k
        y0 = min(r.y for r in rects) / k
        x1 = max(r.x + r.width for r in rects) / k
        y1 = max(r.y + r.height for r in rects) / k
        out.append(OcrLine(line.text, (x0, y0, x1, y1)))
    return out


# ------------------------------------------------------------------ macOS
def _mac_available():
    if sys.platform != "darwin":
        return False
    try:
        import Vision  # noqa: F401
        return True
    except Exception:
        return False


def _mac_recognize(img: Image.Image, lang="ko"):
    import Vision
    from Foundation import NSData
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    raw = buf.getvalue()
    data = NSData.dataWithBytes_length_(raw, len(raw))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(True)
    try:
        req.setRecognitionLanguages_(["ko-KR", "en-US"] if lang.startswith("ko") else ["en-US"])
    except Exception:
        pass
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise OcrError(f"macOS 글자 인식 실패: {err}")
    W, H = img.size
    out = []
    for obs in req.results() or []:
        cands = obs.topCandidates_(1)
        if not cands:
            continue
        bb = obs.boundingBox()      # 0~1, 원점이 왼쪽 아래
        x0 = bb.origin.x * W
        y0 = (1 - bb.origin.y - bb.size.height) * H
        out.append(OcrLine(str(cands[0].string()), (x0, y0, x0 + bb.size.width * W, y0 + bb.size.height * H)))
    out.sort(key=lambda l: (round(l.box[1] / max(1, (l.box[3] - l.box[1]) * 0.6)), l.box[0]))
    return out


# ------------------------------------------------------------------ Tesseract
def _tess_cmd():
    p = shutil.which("tesseract")
    if p:
        return p
    for c in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", "/opt/homebrew/bin/tesseract",
              "/usr/local/bin/tesseract"):
        if shutil.os.path.exists(c):
            return c
    return None


def _tess_available():
    try:
        import pytesseract  # noqa: F401
    except Exception:
        return False
    return _tess_cmd() is not None


def _tess_recognize(img: Image.Image, lang="ko"):
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd = _tess_cmd()
    langs = pytesseract.get_languages(config="")
    want = "kor+eng" if lang.startswith("ko") and "kor" in langs else "eng"
    d = pytesseract.image_to_data(img.convert("RGB"), lang=want, output_type=pytesseract.Output.DICT)
    lines = {}
    for i, t in enumerate(d["text"]):
        if not t.strip() or float(d["conf"][i]) < 0:
            continue
        k = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        if k not in lines:
            lines[k] = [[t], [x, y, x + w, y + h]]
        else:
            lines[k][0].append(t)
            b = lines[k][1]
            lines[k][1] = [min(b[0], x), min(b[1], y), max(b[2], x + w), max(b[3], y + h)]
    return [OcrLine(" ".join(ws), tuple(b)) for ws, b in lines.values()]


# ------------------------------------------------------------------ 공통
ENGINES = [("Windows 내장 OCR", _win_available, _win_recognize),
           ("macOS 내장 OCR (Vision)", _mac_available, _mac_recognize),
           ("Tesseract", _tess_available, _tess_recognize)]


def engine_name():
    for name, ok, _ in ENGINES:
        if ok():
            return name
    return None


def recognize(img: Image.Image, lang="ko") -> list[OcrLine]:
    global LAST_NOTE
    LAST_NOTE = ""
    # 너무 작은 글자는 인식이 안 되므로 작은 이미지는 키워서 인식
    scale = 1.0
    if max(img.size) < 1500:
        scale = min(3.0, 1500 / max(1, max(img.size)))
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.Resampling.LANCZOS)
    errors = []
    for name, ok, fn in ENGINES:
        if not ok():
            continue
        try:
            lines = fn(img, lang)
            return [OcrLine(l.text, tuple(v / scale for v in l.box)) for l in lines]
        except OcrError:
            raise
        except Exception as e:
            errors.append(f"{name}: {e}")
    if errors:
        raise OcrError("글자 인식 실패\n" + "\n".join(errors))
    if sys.platform == "darwin":
        raise OcrError("macOS 글자 인식(Vision)을 쓸 수 없습니다. macOS 13 이상이 필요합니다.")
    if sys.platform == "win32":
        raise OcrError("Windows 글자 인식 모듈을 불러올 수 없습니다.")
    raise OcrError("글자 인식 엔진이 없습니다. Tesseract 를 설치하세요 (tesseract-ocr, tesseract-ocr-kor).")


def lines_to_text(lines: list[OcrLine]) -> str:
    return "\n".join(l.text for l in lines)
