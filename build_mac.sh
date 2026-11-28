#!/bin/bash
# === MoaView macOS 빌드 ===  (준비물: Python 3.11 이상)
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt pyinstaller
pyinstaller moaview.spec --noconfirm --clean
# 서명 없는 앱이 "손상됨"으로 뜨지 않도록 임시 서명
codesign --force --deep --sign - dist/MoaView.app || true
# DMG 만들기
rm -f dist/MoaView.dmg
mkdir -p dist/dmg && rm -rf dist/dmg/* && cp -R dist/MoaView.app dist/dmg/ && ln -s /Applications dist/dmg/Applications
hdiutil create -volname MoaView -srcfolder dist/dmg -ov -format UDZO dist/MoaView.dmg
echo "[완료] dist/MoaView.app , dist/MoaView.dmg"
