#!/usr/bin/env bash
# Sign a local -PzivoraDemo release build using the developer's test certificate.
# The GGUF is not compressed or extracted.
set -euo pipefail
cd "$(dirname "$0")/.."
sdk="${ANDROID_HOME:?set ANDROID_HOME}/build-tools/36.0.0"
apk=android/app/build/outputs/apk/release/app-release-unsigned.apk
model="${1:?pass the MiniCPM5-2B-Q4_K_M.gguf path}"
out="${2:-android/app/build/outputs/apk/release/Zivora.apk}"
"$sdk/aapt" dump badging "$apk" | grep "^package: name='com.phonework.grokbot.zivora'" >/dev/null || { echo "Build with -PzivoraDemo first"; exit 1; }
echo "ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd  $model" | shasum -a 256 -c -
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/assets"
ln -s "$(cd "$(dirname "$model")" && pwd)/$(basename "$model")" "$work/assets/assistant.gguf"
cp "$apk" "$work/base.apk"
(cd "$work" && zip -0q base.apk assets/assistant.gguf)
"$sdk/zipalign" -P 16 -f 32 "$work/base.apk" "$work/aligned.apk"
rm "$work/base.apk"
"$sdk/apksigner" sign --alignment-preserved true --v4-signing-enabled false --ks "$HOME/.android/debug.keystore" --ks-key-alias androiddebugkey \
  --ks-pass pass:android --key-pass pass:android --out "$out" "$work/aligned.apk"
"$sdk/apksigner" verify "$out"
"$sdk/zipalign" -c -P 16 32 "$out"
ls -lh "$out"
