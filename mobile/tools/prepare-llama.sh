#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
out="$PWD/android/app/src/main/jniLibs/arm64-v8a"
src="$PWD/android/app/src/main/cpp/pocket.cpp"
mkdir -p "$out"
ndk="${ANDROID_NDK_HOME:-${ANDROID_HOME:?set ANDROID_HOME}/ndk/28.2.13676358}"
case "$(uname)" in Darwin) os=darwin;; Linux) os=linux;; esac
bin="$ndk/toolchains/llvm/prebuilt/$os-x86_64/bin"
cache="${LLAMA_CACHE:-$PWD/android/app/build/llama-b13269}"
mkdir -p "$cache"; cd "$cache"
if ! test -f llama.tgz; then
  curl -fL --retry 3 --retry-all-errors https://github.com/ggml-org/llama.cpp/releases/download/b13269/llama-b13269-bin-android-arm64.tar.gz -o llama.tgz
fi
if ! test -f ll-source.tgz; then
  curl -fL --retry 3 --retry-all-errors https://codeload.github.com/ggml-org/llama.cpp/tar.gz/refs/tags/b13269 -o ll-source.tgz
fi
shasum -a 256 -c <<'SUM'
f12a4841b4fe8ca1317ea5f884d6b459424edafdf85f2a961e592f8b26eb5b6e  llama.tgz
0da32fdfc51202ce86b6d6fdf26ae02289b19306f078e237780cc26c67716dd4  ll-source.tgz
SUM
tar xzf ll-source.tgz llama.cpp-b13269/include llama.cpp-b13269/ggml/include llama.cpp-b13269/common
tar xzf llama.tgz llama-b13269/LICENSE llama-b13269/lib{ggml,ggml-base,llama,llama-common}.so $(tar tzf llama.tgz | grep '/libggml-cpu-android.*\.so$')
cp llama-b13269/lib{ggml,ggml-base,llama,llama-common}.so llama-b13269/libggml-cpu-android*.so "$out/"
"$bin/aarch64-linux-android30-clang++" -std=c++17 -O3 -fPIC -shared -static-libstdc++ \
  -Illama.cpp-b13269/include -Illama.cpp-b13269/ggml/include -Illama.cpp-b13269/common "$src" \
  -L"$out" -Wl,-z,defs -Wl,-z,max-page-size=16384 -lllama-common -lllama -lggml -lggml-base -o "$out/libpocket.so"
"$bin/llvm-strip" --strip-unneeded "$out"/*.so
