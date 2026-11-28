# 모바일 앱(Android / iOS) 계획 메모

지금 데스크톱판은 Python + Qt. 모바일은 **Flutter 하나로 Android·iOS 동시**가 가장 현실적이다.

| 기능 | 모바일 구현 |
|---|---|
| JPG/PNG/GIF/WebP/HEIC | OS 기본 디코더 (Flutter `Image`, iOS는 HEIC 기본) |
| RAW 미리보기 | RAW 안의 JPEG 미리보기만 추출 (TIFF/IFD 파싱, Dart로 직접 구현 가능) → 빠르고 앱이 가벼움. 본격 현상은 LibRaw를 FFI로 |
| PDF | `pdfx`(OS PDF 엔진) |
| PSD | 파일 안의 합성 미리보기 읽기 |
| ZIP/CBZ | `archive` 패키지, RAR은 unrar 네이티브 라이브러리 |
| 중복 찾기 | dHash + 색상 + 비율 (imgview/tools.py 알고리즘 그대로 이식) |
| WebP 최적화 | libwebp 네이티브 + webp-converter 가이드 §11 수치 이식 |
| 만화 보기 | 두 쪽 보기는 태블릿 가로 화면에서만, 오른쪽→왼쪽 넘기기 |

순서 제안: ① 폴더·ZIP 만화 보기 + 이미지 뷰어 → ② RAW 미리보기 → ③ PDF → ④ 변환·중복 찾기
iOS는 파일 앱 연동(Document Picker), Android는 SAF(저장소 접근 프레임워크) 권한 처리가 필요.
