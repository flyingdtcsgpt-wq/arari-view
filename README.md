# ArariView — 이미지·RAW·만화 뷰어

반디뷰처럼 빠르게 넘겨 보는 이미지 뷰어. Windows / macOS.

## 열 수 있는 것
| 종류 | 형식 |
|---|---|
| 일반 이미지 | JPG, PNG, GIF, WebP, BMP, TIFF(여러 페이지), HEIC/HEIF, AVIF, ICO, TGA, JPEG2000, SVG 등 |
| 움직이는 이미지 | GIF, WebP, APNG (재생·정지·한 프레임씩) |
| 카메라 RAW | 소니 ARW/SRF/SR2, 캐논 CR2/CR3/CRW, 니콘 NEF/NRW, 후지 RAF, 올림푸스 ORF, 파나소닉 RW2, 라이카 RWL/DNG, 펜탁스 PEF, 삼성 SRW, 시그마 X3F, 핫셀 3FR/FFF, 페이즈원 IIQ 등 40여 종 |
| 디자인·문서 | PSD/PSB, AI, PDF, XPS, EPUB |
| 압축파일 | ZIP, CBZ, RAR, CBR, 7Z, CB7 (한글·일본어 파일명 깨짐 자동 복구) |

RAW는 파일 안의 미리보기 JPEG을 바로 띄워서 JPG만큼 빠릅니다. 미리보기가 작은 기종은 뒤에서 자동으로 고화질 현상으로 바꾸고, `Z`를 누르면 원본 크기로 현상합니다.

## 주요 기능
- **넘기기**: 휠·방향키·스페이스, 마지막 장에서 한 번 더 누르면 다음 압축파일/폴더, `Ctrl+←/→`로 압축파일끼리 이동
- **장수 표시**: `12 / 230 (남은 218장)`, 아래 슬라이더를 끌어 고속 탐색, `T` 썸네일 격자, `Ctrl+G` 번호로 이동
- **보기 방식**: 화면 맞춤(`0`) · 폭 맞춤(`2`) · 높이 맞춤(`3`) · 원본(`1`) · 작은 이미지도 확대(`E`) · 배율 유지(`K`)
- **두 쪽 보기**(`D`), 만화 오른쪽→왼쪽(`Shift+D`), 표지 한 쪽(`Shift+C`)
- 슬라이드쇼(`S`), 회전(`R`/`L`), 반전(`H`/`V`), 배경색(`B`), 정렬(이름·날짜·크기·형식·무작위)
- **중복·유사 이미지 찾기**(`Ctrl+D`): 같은 사진의 다른 크기·형식까지, **파일 크기 큰 것(고화질)부터 정렬**해서 보기, 나머지 일괄 휴지통
- **일괄 변환**(`Ctrl+B`): JPG/PNG/WebP/TIFF, 최대 가로·세로·긴 변·짧은 변 지정
- **WebP·PNG 최적화**(`Ctrl+E`): [webp-converter](https://github.com/flyingdtcsgpt-wq/webp-converter) 엔진 그대로 — 스마트 최적화(SSIM), 비율 자르기, 메타데이터 선택. RAW·PSD·PDF·압축파일 속 이미지도 변환
- **보이는 영역만 저장**(`Ctrl+Shift+E`): 확대·이동한 화면 그대로 잘라서 WebP로
- **움짤 만들기**(`Ctrl+A`): 여러 장 → GIF/WebP/APNG, 속도·크기·왕복 재생, 움짤 다른 형식으로 저장(`Ctrl+S`)
- **글자 추출**(`Ctrl+T`): 사진·스캔·PDF에서 글자 뽑기 (Windows·Mac 내장 글자 인식, 한국어). 확대 중이면 보이는 영역만
- **PDF 편집**(`Ctrl+P`): 글자 추가·기존 글자 수정, 이미지(사진·서명·도장) 넣기, 지우기, 형광펜, 영역 글자 인식,
  페이지 회전·삭제·순서 바꾸기(끌기)·빈 페이지·이미지 페이지·PDF 합치기·선택 페이지 추출·이미지로 내보내기,
  스캔 PDF 에 글자 인식층 넣기(검색·복사 가능), 실행 취소
- **이미지들로 PDF 만들기**(`Ctrl+Shift+P`): 이미지 크기 그대로 또는 A4 맞춤
- 글꼴 포함: 프리텐다드(화면 글꼴), 본고딕·본명조, 나눔고딕·나눔명조·나눔스퀘어 네오 (모두 OFL)
- **RAW+JPG 짝 묶기**: 같이 찍은 RAW·JPG 는 한 장으로 보이고, 지우기·복사·이동은 함께
- **골라낸 사진 복사·이동**(`Ctrl+Shift+C` / `Ctrl+Shift+X`), **파일 이름 일괄 변경**(`F2`, 촬영 날짜·카메라·번호)
- **자세한 정보**(`Ctrl+I`): 전체 EXIF, 히스토그램, GPS 가 있으면 구글 지도·카카오맵
- **이어 보기**: 압축파일·폴더를 다시 열면 보던 곳부터, **폴더 자동 새로고침**(새 사진 바로 반영), **클립보드 이미지 보기**(`Ctrl+V`)
- 탐색기 우클릭 메뉴 "ArariView 로 보기", macOS Finder "다음으로 열기"
- 모든 단축키: `F1`, 전체 메뉴: 우클릭

## 설치
**Windows**: `ArariView-Setup.exe` 실행 → 설치 중 "탐색기 우클릭 메뉴" 체크
**macOS** (Apple Silicon M1 이상): `ArariView-mac-apple-silicon.dmg` 열고 Applications로 끌기. 처음 실행 때 "확인되지 않은 개발자" 경고가 나오면 앱을 **우클릭 → 열기**.

### 직접 빌드
- Windows: Python 3.11+ 설치 후 `build_windows.bat` (Inno Setup 6이 있으면 설치 파일까지)
- macOS: `./build_mac.sh` → `dist/ArariView.dmg`
- GitHub에 올리면 `.github/workflows/build.yml`이 Windows 설치 파일과 Mac DMG(Apple Silicon)를 자동으로 만듭니다. `v1.0.0` 태그를 푸시하면 Releases에 게시.

### 소스로 바로 실행
```
pip install -r requirements.txt
python arariview.py [파일·폴더·압축파일]
```

## 라이선스
ArariView 는 **AGPLv3** 입니다 (PDF 엔진 PyMuPDF 가 AGPLv3). 개인·회사 내부에서 쓰는 것은 자유롭고,
남에게 배포할 때는 소스를 함께 공개해야 합니다. 비공개 상용판은 PyMuPDF·libimagequant 교체(또는 상용 라이선스)가 필요합니다.
자세한 목록: `THIRD_PARTY_NOTICES.txt`
