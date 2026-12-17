#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../mobile"
: "${ANDROID_HOME:?Set ANDROID_HOME to your Android SDK with platform 36}"
npm ci --no-audit --no-fund
npm run build
npx --no-install cap copy android
name=sherpa-onnx-static-link-onnxruntime-1.13.8.aar
aar=android/app/libs/$name
mkdir -p android/app/libs
if [[ -n "${SHERPA_AAR:-}" ]]; then
    cp "$SHERPA_AAR" "$aar"
elif [[ ! -f "$aar" ]]; then
    curl -fL --retry 2 "https://github.com/k2-fsa/sherpa-onnx/releases/download/v1.13.8/$name" -o "$aar.part"
    mv "$aar.part" "$aar"
fi
echo "b22c3fc1b6a45666d28892bb2f7694beeb77a8362d7ebd77c1a5431ec9435471  $aar" | shasum -a 256 -c -
cd android
bash gradlew -PzivoraDemo :engine-core:test :app:testDebugUnitTest :app:assembleDebug "$@"
