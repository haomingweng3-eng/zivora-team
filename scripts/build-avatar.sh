#!/bin/bash
# Rebuild the checked-in runtime from the pinned MIT source. Requires esbuild.
set -eu
cd "$(dirname "$0")/.."
src="$1"
rev=e10afe49d46da8ffcc6545f5d6e8ba1de4ea8c5d
test "$(git -C "$src" rev-parse HEAD)" = "$rev"
core="$(cd "$src/packages/core/src" && pwd)"
esbuild --bundle --minify --global-name=OpenBot --target=safari16 --outfile=web/grok/motion/open-bot.js --banner:js="/*! open-bot-avatar 0.5.2 MIT © Dominik Scholz. See LICENSE.open-bot-avatar. https://github.com/DominikScholz/open-bot-avatar/tree/$rev */" <<EOF
export {avatarFrame,planeMatrix} from "$core/render.ts"
export {paintEye} from "$core/dom/eye.ts"
export {stateDefinition, DONE_TURN_S} from "$core/motion.ts"
export {createAnimator} from "$core/animator.ts"
export {validateAvatar} from "$core/validate.ts"
EOF
