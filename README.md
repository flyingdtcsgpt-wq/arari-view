# MoaView — 이미지·RAW·만화 뷰어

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
- 탐색기 우클릭 메뉴 "MoaView 로 보기", macOS Finder "다음으로 열기"
- 모든 단축키: `F1`, 전체 메뉴: 우클릭

## 설치
**Windows**: `MoaView-Setup.exe` 실행 → 설치 중 "탐색기 우클릭 메뉴" 체크
**macOS**: `MoaView-mac-*.dmg` 열고 Applications로 끌기. 처음 실행 때 "확인되지 않은 개발자" 경고가 나오면 앱을 **우클릭 → 열기**.

### 직접 빌드
- Windows: Python 3.11+ 설치 후 `build_windows.bat` (Inno Setup 6이 있으면 설치 파일까지)
- macOS: `./build_mac.sh` → `dist/MoaView.dmg`
- GitHub에 올리면 `.github/workflows/build.yml`이 Windows 설치 파일과 Mac DMG(Apple Silicon·Intel)를 자동으로 만듭니다. `v1.0.0` 태그를 푸시하면 Releases에 게시.

### 소스로 바로 실행
```
pip install -r requirements.txt
python moaview.py [파일·폴더·압축파일]
```

## 라이선스 참고
`imagequant`(PNG 색상 줄이기)에 포함된 libimagequant는 GPLv3입니다. 비공개 상용 배포라면 requirements에서 빼면 됩니다(자동으로 Pillow 양자화로 대체). py7zr은 LGPL, PyInstaller로 만든 실행 파일 배포에는 제한이 없습니다.
