"""자체 점검 - 빌드된 실행 파일이 실제로 동작하는지 확인 (CI 에서 사용)

  ArariView --selftest 보고서.txt [추가로 열어 볼 파일 ...]

모든 형식 열기, 압축파일, 중복 찾기, 일괄 변환, 움짤, WebP 최적화, PDF 편집, 글자 인식을 점검한다.
핵심 기능이 하나라도 실패하면 종료 코드 1. (글자 인식은 OS 에 따라 없을 수 있어 경고만)
"""
import os
import sys
import tempfile
import time
import traceback
import zipfile


def run(report_path, extra=()):
    lines, fails, warns = [], [], []

    def log(s):
        lines.append(s)
        print(s, flush=True)

    def check(name, fn, critical=True):
        t = time.time()
        try:
            r = fn()
            log(f"[OK]   {name} ({time.time() - t:.2f}s) {r if r is not None else ''}")
        except Exception as e:
            (fails if critical else warns).append(name)
            log(f"[{'FAIL' if critical else 'WARN'}] {name}: {type(e).__name__}: {e}")
            if critical:
                log(traceback.format_exc())

    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841
    from PIL import Image, ImageDraw, ImageFont
    from . import formats as F
    from . import tools as T
    from . import pdf_tools as P
    from . import webp_core as core
    from . import ocr
    log(f"ArariView selftest  python {sys.version.split()[0]}  {sys.platform}  frozen={getattr(sys, 'frozen', False)}")

    d = tempfile.mkdtemp(prefix="arari_selftest_")
    img_dir = os.path.join(d, "imgs")
    os.makedirs(img_dir)

    def pic(w, h, c):
        im = Image.new("RGB", (w, h), c)
        ImageDraw.Draw(im).ellipse((w * .2, h * .2, w * .8, h * .8), fill=(255, 255, 0))
        return im

    def make_samples():
        a = pic(1600, 1200, (30, 90, 200))
        a.save(os.path.join(img_dir, "a.jpg"), quality=92)
        a.resize((800, 600)).save(os.path.join(img_dir, "a_small.jpg"), quality=80)
        pic(400, 300, (200, 40, 40)).save(os.path.join(img_dir, "b.png"))
        Image.new("RGBA", (64, 64), (0, 255, 0, 100)).save(os.path.join(img_dir, "alpha.png"))
        fr = [pic(120, 120, (i * 20, 80, 160)) for i in range(8)]
        fr[0].save(os.path.join(img_dir, "anim.gif"), save_all=True, append_images=fr[1:], duration=80, loop=0)
        fr[0].save(os.path.join(img_dir, "anim.webp"), save_all=True, append_images=fr[1:], duration=80, loop=0)
        pic(500, 400, (9, 9, 9)).save(os.path.join(img_dir, "multi.tif"), save_all=True,
                                      append_images=[pic(500, 400, (90, 90, 90))])
        pic(300, 200, (10, 120, 10)).save(os.path.join(img_dir, "c.bmp"))
        with open(os.path.join(img_dir, "v.svg"), "w") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
                    '<rect width="200" height="100" fill="tomato"/></svg>')
        try:
            pic(600, 400, (0, 120, 0)).save(os.path.join(img_dir, "h.heic"))
        except Exception as e:
            warns.append("HEIC 저장")
            log(f"[WARN] HEIC 샘플 생성 불가: {e}")
        from psd_tools import PSDImage
        PSDImage.frompil(pic(320, 240, (120, 0, 120))).save(os.path.join(img_dir, "p.psd"))
        doc = P.fitz.open()
        for i in range(2):
            doc.new_page().insert_text((72, 72), f"PDF page {i + 1}", fontsize=24)
        doc.save(os.path.join(img_dir, "doc.pdf"))
        doc.close()
        # 한글 이름(CP949) ZIP
        class CP(zipfile.ZipInfo):
            def _encodeFilenameFlags(self):
                return self.filename.encode("cp949"), self.flag_bits & ~0x800
        with zipfile.ZipFile(os.path.join(d, "만화.zip"), "w") as z:
            for k in range(3):
                z.writestr(CP(f"폴더/{k + 1:02d}_페이지.jpg"), open(os.path.join(img_dir, "a.jpg"), "rb").read())
        return len(os.listdir(img_dir))
    check("샘플 만들기", make_samples)

    items = []

    def decode_all():
        nonlocal items
        items = F.FolderSource(img_dir).items()
        for p in extra:
            if os.path.isfile(p):
                items.append(F.Item(F.FolderSource(os.path.dirname(os.path.abspath(p))), os.path.abspath(p),
                                    os.path.getsize(p)))
        out = []
        for it in items:
            dd = F.decode(it)
            assert dd.images and dd.images[0].size[0] > 0, it.display
            F.decode_small(it, 128)
            out.append(f"{it.ext}:{dd.images[0].size[0]}x{dd.images[0].size[1]}" + (f"/{len(dd.images)}f" if dd.animated else ""))
        return " ".join(out)
    check("모든 형식 열기", decode_all)

    for p in extra:
        if F.ext_of(p) in F.RAW_EXT:
            check(f"RAW 원본 현상 {os.path.basename(p)}",
                  lambda p=p: F.decode(F.Item(F.FolderSource(os.path.dirname(p)), p), full_raw=2).images[0].size)
            check(f"RAW 촬영 정보 {os.path.basename(p)}",
                  lambda p=p: F.read_exif(F.Item(F.FolderSource(os.path.dirname(p)), p)))

    def archive():
        src = F.open_source(os.path.join(d, "만화.zip"))
        names = [i.name for i in src.items()]
        assert names[0] == "폴더/01_페이지.jpg", names
        F.decode(src.items()[0])
        return names
    check("압축파일 (한글 이름)", archive)

    def rar_tool():
        import rarfile
        return f"unrar={bool(__import__('shutil').which('unrar'))} tar_tool={rarfile.BSDTAR_TOOL}"
    check("RAR 해제 도구", rar_tool, critical=False)

    check("유사 이미지 찾기", lambda: [[i.display for i, _ in g] for g in T.find_duplicates(items, "similar", 7)])
    check("일괄 JPG 변환", lambda: T.batch_convert(items, os.path.join(d, "out"), resize_mode="long",
                                                  resize_value=800) or "오류 없음")
    check("움짤 만들기", lambda: os.path.getsize(T.make_animation(items[:3], os.path.join(d, "x.gif"),
                                                                    resize_value=200)))

    def webp():
        from .webp_dialog import run_batch
        rs = run_batch(items, core.Settings(output_dir=os.path.join(d, "webp"), resize_mode="long", long_side=640))
        bad = [r.src.name + ": " + r.error for r in rs if r.error]
        assert not bad, bad
        rs = run_batch(items[:3], core.Settings(output_dir=os.path.join(d, "png"), out_format="png"))
        core.stop_png_pool()
        bad = [r.src.name + ": " + r.error for r in rs if r.error]
        assert not bad, bad
        return f"oxipng={core.HAS_OXIPNG} imagequant={core.HAS_IMAGEQUANT}"
    check("WebP·PNG 최적화", webp)

    def pdf():
        doc = P.fitz.open(os.path.join(img_dir, "doc.pdf"))
        page = doc[0]
        fonts = P.font_choices()
        assert fonts[0][1], "내장 글꼴 없음"
        P.add_text(page, (72, 120, 0, 0), "아라리뷰 한글 테스트", 18, (0, 0, 0), fonts[0][1])
        ln = P.text_line_at(page, (80, 65))
        P.replace_line(page, ln, "수정된 글자")
        P.add_image(page, (300, 300, 450, 400), pic(200, 100, (1, 2, 3)))
        P.erase(page, (300, 500, 400, 550))
        P.highlight(page, (60, 100, 300, 140))
        out = os.path.join(d, "edited.pdf")
        P.save(doc, out)
        doc.close()
        t = P.fitz.open(out)[0].get_text()
        assert "아라리뷰" in t and "수정된" in t, t
        return f"{len(fonts)}개 글꼴, {os.path.getsize(out)} bytes"
    check("PDF 편집", pdf)

    def ocr_test():
        name = ocr.engine_name()
        if not name:
            raise RuntimeError("사용 가능한 글자 인식 엔진 없음")
        fp = P.font_choices()[0][1]
        im = Image.new("RGB", (1400, 260), "white")
        dr = ImageDraw.Draw(im)
        dr.text((40, 30), "Hello ArariView 2026", font=ImageFont.truetype(fp, 64), fill="black")
        dr.text((40, 140), "안녕하세요 글자 인식", font=ImageFont.truetype(fp, 64), fill="black")
        text = ocr.lines_to_text(ocr.recognize(im))
        assert "Hello" in text or "ArariView" in text, repr(text)
        return f"{name}: {text!r}" + (" / 안내: 한국어 인식 데이터 없음" if ocr.LAST_NOTE else "")
    check("글자 인식 (OS 내장)", ocr_test, critical=False)

    check("탐색기 메뉴 모듈", lambda: __import__("imgview.shell", fromlist=["x"]).available())

    log(f"\n결과: 실패 {len(fails)}  경고 {len(warns)}")
    if fails:
        log("실패: " + ", ".join(fails))
    if warns:
        log("경고: " + ", ".join(warns))
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 1 if fails else 0
