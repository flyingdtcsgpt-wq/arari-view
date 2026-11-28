"""ArariView - 이미지 / RAW / PSD / PDF / 압축파일 뷰어

사용법:
  python arariview.py [파일 | 폴더 | 압축파일]
  python arariview.py --register      탐색기 우클릭 메뉴 등록 (Windows)
  python arariview.py --unregister    우클릭 메뉴 제거
"""
import os
import sys

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication


class App(QApplication):
    """macOS Finder 의 '다음으로 열기' 는 인자가 아니라 FileOpen 이벤트로 들어온다"""
    def __init__(self, argv):
        super().__init__(argv)
        self.window = None
        self.pending = None

    def event(self, e):
        if e.type() == QEvent.FileOpen:
            path = e.file() or e.url().toLocalFile()
            if self.window:
                self.window.open_path(path)
            else:
                self.pending = path
            return True
        return super().event(e)


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-psn_")]   # macOS 가 붙이는 인자 제거
    if args and args[0] == "--selftest":
        from imgview.selftest import run
        sys.exit(run(args[1] if len(args) > 1 else "selftest.txt", args[2:]))
    if args and args[0] in ("--register", "--unregister"):
        from imgview import shell
        (shell.register if args[0] == "--register" else shell.unregister)()
        print("완료")
        return
    app = App(sys.argv)
    app.setApplicationName("ArariView")
    app.setOrganizationName("ArariView")
    # 화면 글꼴: 프리텐다드 (앱에 포함, OFL)
    from PySide6.QtGui import QFont, QFontDatabase
    fid = QFontDatabase.addApplicationFont(resource(os.path.join("fonts", "Pretendard-Regular.otf")))
    QFontDatabase.addApplicationFont(resource(os.path.join("fonts", "Pretendard-Bold.otf")))
    fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
    if fams:
        f = QFont(fams[0])
        f.setPointSizeF(app.font().pointSizeF())
        app.setFont(f)
    if os.path.exists(resource("icon.png")):
        app.setWindowIcon(QIcon(resource("icon.png")))
    from imgview.viewer import Viewer
    w = Viewer()
    app.window = w
    w.show()
    target = args[0] if args else None
    QTimer.singleShot(0, lambda: w.open_path(target or app.pending) if (target or app.pending) else None)
    sys.exit(app.exec())


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()   # PNG 최적화 프로세스 풀이 실행 파일에서 창을 또 띄우지 않도록
    main()
