#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
dir=android/app/src/main/assets/semantic
mkdir -p "$dir"
cd "$dir"
base=https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781
curl -fL --retry 3 --retry-all-errors "$base/onnx/model_int8.onnx?download=true" -o bge.onnx
curl -fL --retry 3 --retry-all-errors "$base/vocab.txt" -o vocab.txt
ocr=https://huggingface.co/nakamura196/ppocrv5-mobile-web-onnx/resolve/dc7e2271c00d961a4c0a38dcebe23beb735ba33e
for file in PP-OCRv5_mobile_det.onnx PP-OCRv5_mobile_rec.onnx PP-OCRv5_mobile_rec.dict.json; do
  curl -fL --retry 3 --retry-all-errors "$ocr/$file?download=true" -o "$file"
done
shasum -a 256 -c <<'SUM'
6bdf743af375b13fbbeeb47a91a40063af5bfb7a7f197f6df8cb990dc827e5d6  PP-OCRv5_mobile_det.onnx
1205c2e14cc3ecaf7a57fe14736521ded32489603c40d98e36fe4212a70d8be5  PP-OCRv5_mobile_rec.onnx
02c0a0121c577dfa211f11de21084e3abd23478a77ea4fbdf71ee7a3e990a717  PP-OCRv5_mobile_rec.dict.json
b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5  bge.onnx
45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c  vocab.txt
SUM
