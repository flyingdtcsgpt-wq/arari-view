# PyInstaller 설정 - Windows / macOS 공용
#   pyinstaller arariview.spec --noconfirm
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

sys.path.insert(0, ".")
from imgview.formats import IMAGE_EXT, ARCHIVE_EXT, RAW_EXT

datas = [("assets", "assets")] + collect_data_files("rawpy") + collect_data_files("pillow_heif")
binaries = collect_dynamic_libs("rawpy") + collect_dynamic_libs("pillow_heif")

# PyMuPDF 의 AI/OCR 부가기능, 쓰지 않는 Qt 모듈 등은 제외 (용량 절감)
excludes = ["onnxruntime", "networkx", "pymupdf4llm", "pymupdf_layout", "pymupdf.layout",
            "tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml",
            "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtPdf"]

hidden = ["pillow_heif", "imgview.shell", "imgview.selftest", "fontTools.subset", "pytesseract"]
if sys.platform == "win32":
    hidden += collect_submodules("winrt")          # Windows 내장 OCR
if sys.platform == "darwin":
    hidden += ["Vision", "Foundation", "objc"]      # macOS 내장 OCR

a = Analysis(["arariview.py"], pathex=["."], binaries=binaries, datas=datas,
             hiddenimports=hidden, excludes=excludes)
# 불필요한 대용량 파일 제거 (PyMuPDF AI 레이아웃 모델, 개발용 헤더, Qt 번역 등)
_DROP = ("pymupdf/layout", "pymupdf\\layout", "mupdf-devel", "Qt/translations", "Qt\\translations",
         "QtWebEngine", "Qt6Pdf", "Qt6Quick", "Qt6Qml")
a.datas = [d for d in a.datas if not any(x in d[0] for x in _DROP)]
a.binaries = [b for b in a.binaries if not any(x in b[0] for x in _DROP)]
pyz = PYZ(a.pure)
icon = "assets/icon.ico" if sys.platform == "win32" else "assets/icon.icns"
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ArariView", console=False,
          icon=icon, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ArariView", upx=False)

if sys.platform == "darwin":
    exts = sorted(e[1:] for e in IMAGE_EXT | ARCHIVE_EXT)
    app = BUNDLE(
        coll, name="ArariView.app", icon="assets/icon.icns", bundle_identifier="app.arariview.viewer",
        info_plist={
            "CFBundleName": "ArariView",
            "CFBundleDisplayName": "ArariView",
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
            # Finder '다음으로 열기' 목록에 표시
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName": "Image / RAW / Archive",
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "CFBundleTypeExtensions": exts + [e.upper() for e in exts],
                "LSItemContentTypes": ["public.image", "public.camera-raw-image", "com.adobe.pdf",
                                       "com.adobe.photoshop-image", "public.zip-archive",
                                       "public.folder"],
            }],
        },
    )
