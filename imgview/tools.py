"""중복 검사, 일괄 변환, 움짤(GIF/WebP) 만들기 - UI 와 무관한 처리 로직"""
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

from .formats import Decoded, Item, decode, decode_small


# ============================================================ 중복/유사 이미지
def dhash(im: Image.Image, n=8) -> int:
    g = np.asarray(im.convert("L").resize((n + 1, n), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return v


def find_duplicates(items: list[Item], mode="similar", threshold=6, progress=None, cancel=None):
    """
    mode = "exact"   : 바이트가 완전히 같은 파일
    mode = "similar" : 지각 해시(dHash) 거리가 threshold 이하
    반환: [[(item, (w,h)), ...], ...]  - 그룹마다 파일 크기 큰 순 정렬
    """
    n = len(items)
    dims = [None] * n
    done = [0]

    def tick():
        done[0] += 1
        if progress:
            progress(done[0], n)

    groups = []
    if mode == "exact":
        by_size = {}
        for i, it in enumerate(items):
            by_size.setdefault(it.size, []).append(i)
        cand = [g for g in by_size.values() if len(g) > 1]
        total = sum(len(g) for g in cand)
        done[0] = n - total

        def md5(i):
            if cancel and cancel():
                return i, None
            try:
                h = hashlib.md5(items[i].read()).hexdigest()
            except Exception:
                h = None
            tick()
            return i, h
        with ThreadPoolExecutor(4) as ex:
            hashes = dict(ex.map(md5, [i for g in cand for i in g]))
        by_hash = {}
        for i, h in hashes.items():
            if h:
                by_hash.setdefault(h, []).append(i)
        groups = [g for g in by_hash.values() if len(g) > 1]
    else:
        hh = np.zeros(n, dtype=np.uint64)          # 가로 dHash
        hv = np.zeros(n, dtype=np.uint64)          # 세로 dHash
        col = np.zeros((n, 48), dtype=np.float32)  # 4x4 RGB 평균 색
        asp = np.zeros(n, dtype=np.float32)        # 가로/세로 비율
        ok = np.zeros(n, dtype=bool)

        def work(i):
            if cancel and cancel():
                return
            try:
                im, orig = decode_small(items[i], 64)
                rgb = im.convert("RGB")
                hh[i] = np.uint64(dhash(rgb))
                hv[i] = np.uint64(dhash(rgb.transpose(Image.Transpose.TRANSPOSE)))
                col[i] = np.asarray(rgb.resize((4, 4), Image.Resampling.BOX), dtype=np.float32).flatten()
                asp[i] = orig[0] / max(1, orig[1]) if orig and orig[1] else im.width / max(1, im.height)
                dims[i] = orig
                ok[i] = True
            except Exception:
                pass
            tick()
        with ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 2))) as ex:
            list(ex.map(work, range(n)))
        idx = np.nonzero(ok)[0]
        H, V, C, A = hh[idx], hv[idx], col[idx], asp[idx]
        color_tol = 14 + threshold * 2.0      # 평균 색 차이 허용치 (0~255)
        parent = list(range(len(idx)))

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        for a in range(len(idx) - 1):
            d = np.bitwise_count(H[a + 1:] ^ H[a]) + np.bitwise_count(V[a + 1:] ^ V[a])
            cd = np.abs(C[a + 1:] - C[a]).mean(axis=1)
            ad = np.abs(np.log(A[a + 1:] / max(A[a], 1e-6)))
            match = (d <= threshold * 2) & (cd <= color_tol) & (ad < 0.08)
            for b in np.nonzero(match)[0] + a + 1:
                ra, rb = find(a), find(int(b))
                if ra != rb:
                    parent[rb] = ra
        tmp = {}
        for a in range(len(idx)):
            tmp.setdefault(find(a), []).append(int(idx[a]))
        groups = [g for g in tmp.values() if len(g) > 1]

    out = []
    for g in groups:
        # 더 좋은 화질(파일 크기 큰 것, 동률이면 해상도 큰 것)부터
        g.sort(key=lambda i: (items[i].size, (dims[i] or (0, 0))[0] * (dims[i] or (0, 0))[1]), reverse=True)
        out.append([(items[i], dims[i]) for i in g])
    out.sort(key=lambda g: g[0][0].size, reverse=True)
    return out


# ============================================================ 크기 조절
def resize_to(im: Image.Image, mode: str, value: int) -> Image.Image:
    """mode: none | width | height | long | short"""
    if mode == "none" or not value:
        return im
    w, h = im.size
    if mode == "width":
        k = value / w
    elif mode == "height":
        k = value / h
    elif mode == "long":
        k = value / max(w, h)
    else:
        k = value / min(w, h)
    if k >= 1:
        return im       # 확대는 하지 않음
    return im.resize((max(1, round(w * k)), max(1, round(h * k))), Image.Resampling.LANCZOS)


# ============================================================ 일괄 변환
FORMATS = {"JPG": (".jpg", "JPEG"), "PNG": (".png", "PNG"), "WebP": (".webp", "WEBP"),
           "TIFF": (".tif", "TIFF")}


def batch_convert(items, out_dir, fmt="JPG", quality=92, resize_mode="none", resize_value=0,
                  full_raw=False, keep_exif=True, overwrite=False, progress=None, cancel=None):
    ext, pil_fmt = FORMATS[fmt]
    os.makedirs(out_dir, exist_ok=True)
    errors, done = [], [0]
    used = set()

    def target(it):
        base = os.path.splitext(it.display)[0]
        p = os.path.join(out_dir, base + ext)
        k = 1
        while (not overwrite and os.path.exists(p)) or p.lower() in used:
            p = os.path.join(out_dir, f"{base} ({k}){ext}")
            k += 1
        used.add(p.lower())
        return p

    jobs = [(it, target(it)) for it in items]

    def work(job):
        it, out = job
        if cancel and cancel():
            return
        try:
            d: Decoded = decode(it, full_raw=2 if full_raw else 0, max_frames=1)
            if d.info.get("small_preview"):      # 내장 미리보기가 작으면 현상해서 사용
                exif = d.exif
                d = decode(it, full_raw=1)
                d.exif = d.exif or exif
            im = resize_to(d.images[0], resize_mode, resize_value)
            kw = {}
            if pil_fmt == "JPEG":
                if im.mode != "RGB":
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    bg.paste(im, mask=im.getchannel("A") if "A" in im.getbands() else None)
                    im = bg
                kw = {"quality": quality, "subsampling": 0 if quality >= 90 else 2, "optimize": True}
            elif pil_fmt == "WEBP":
                kw = {"quality": quality, "method": 4}
            elif pil_fmt == "PNG":
                kw = {"optimize": False, "compress_level": 6}
            if keep_exif and d.exif and pil_fmt in ("JPEG", "WEBP", "PNG"):
                kw["exif"] = d.exif
            im.save(out, pil_fmt, **kw)
        except Exception as e:
            errors.append(f"{it.display}: {e}")
        done[0] += 1
        if progress:
            progress(done[0], len(jobs))

    with ThreadPoolExecutor(max(2, min(6, os.cpu_count() or 2))) as ex:
        list(ex.map(work, jobs))
    return errors


# ============================================================ 움짤 만들기
def make_animation(sources, out_path, fps=10, resize_mode="long", resize_value=640,
                   loop=True, pingpong=False, keep_durations=True, quality=80,
                   progress=None, cancel=None):
    """
    sources: Item 목록. 움직이는 이미지(GIF 등)는 모든 프레임을 이어 붙인다.
    out_path 확장자로 형식 결정 (.gif / .webp / .png(APNG))
    """
    frames, durs = [], []
    base_ms = max(10, round(1000 / max(0.1, fps)))
    for i, it in enumerate(sources):
        if cancel and cancel():
            return None
        d = decode(it)
        for k, im in enumerate(d.images):
            frames.append(resize_to(im.convert("RGBA"), resize_mode, resize_value))
            durs.append(d.durations[k] if (d.animated and keep_durations) else base_ms)
        if progress:
            progress(i + 1, len(sources) + 1)
    if not frames:
        raise RuntimeError("프레임이 없습니다")

    # 모든 프레임을 첫 프레임 크기에 맞춤 (가운데 정렬)
    W, H = frames[0].size
    fixed = []
    for im in frames:
        if im.size != (W, H):
            im = im.copy()
            im.thumbnail((W, H), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            canvas.paste(im, ((W - im.width) // 2, (H - im.height) // 2))
            im = canvas
        fixed.append(im)
    frames = fixed
    if pingpong and len(frames) > 2:
        frames = frames + frames[-2:0:-1]
        durs = durs + durs[-2:0:-1]

    ext = os.path.splitext(out_path)[1].lower()
    first, rest = frames[0], frames[1:]
    common = dict(save_all=True, append_images=rest, duration=durs)
    if loop:
        common["loop"] = 0          # 무한 반복 (생략하면 1회 재생)
    if ext == ".gif":
        has_alpha = any(im.getextrema()[3][0] < 255 for im in frames)
        if not has_alpha:
            first = first.convert("RGB")
            common["append_images"] = [im.convert("RGB") for im in rest]
        first.save(out_path, "GIF", optimize=False, disposal=2, **common)
    elif ext == ".webp":
        first.save(out_path, "WEBP", quality=quality, method=4, **common)
    else:
        first.save(out_path, "PNG", **common)
    if progress:
        progress(len(sources) + 1, len(sources) + 1)
    return out_path
