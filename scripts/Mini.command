#!/bin/bash
set -eu
cd "$(dirname "$0")"
bundle="$HOME/.orca/Zivora Mini.app"
app="$bundle/Contents/MacOS/ZivoraMini"
mkdir -p "$bundle/Contents/MacOS"
if [[ ! -x "$app" || ../desktop/Mini.swift -nt "$app" || ./Mini.command -nt "$app" ]]; then
  swiftc -target "$(uname -m)-apple-macosx14.0" ../desktop/Mini.swift -o "$app"
  cp ../desktop/Info.plist "$bundle/Contents/"
fi
mkdir -p "$bundle/Contents/Resources/motion"
cp ../web/grok/motion/{open-bot.js,LICENSE.open-bot-avatar,player.js,spec.js,pet.html,pet.js} "$bundle/Contents/Resources/motion/"
open "$bundle" --args "${OPENMUSE_DATA_DIR:-$HOME/.orca/demo-data}/openmuse.db" "${ZIVORA_PORT:-18875}"
