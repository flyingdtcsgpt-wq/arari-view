"""Windows 탐색기 우클릭 메뉴 등록 (관리자 권한 불필요, 현재 사용자만)"""
import os
import sys

from .formats import ARCHIVE_EXT, IMAGE_EXT

MENU_KEY = "ArariView"
MENU_TEXT = "ArariView 로 보기"


def available():
    return sys.platform == "win32"


def _command():
    if getattr(sys, "frozen", False):          # PyInstaller 로 만든 exe
        exe = sys.executable
        return exe, f'"{exe}" "%1"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    main = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "arariview.py"))
    return pyw, f'"{pyw}" "{main}" "%1"'


def _targets():
    base = r"Software\Classes"
    for ext in sorted(IMAGE_EXT | ARCHIVE_EXT):
        yield rf"{base}\SystemFileAssociations\{ext}\shell\{MENU_KEY}"
    yield rf"{base}\Directory\shell\{MENU_KEY}"


def register():
    import winreg
    icon, cmd = _command()
    for key in _targets():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, MENU_TEXT)
            winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, icon)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key + r"\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
    # '연결 프로그램' 목록에도 표시
    app = rf"Software\Classes\Applications\{os.path.basename(icon)}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app + r"\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app + r"\SupportedTypes") as k:
        for ext in IMAGE_EXT | ARCHIVE_EXT:
            winreg.SetValueEx(k, ext, 0, winreg.REG_SZ, "")
    _notify()


def unregister():
    import winreg
    for key in _targets():
        for sub in (key + r"\command", key):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass
    _notify()


def _notify():
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
    except Exception:
        pass
