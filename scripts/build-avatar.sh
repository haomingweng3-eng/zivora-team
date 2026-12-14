#!/bin/bash
# Rebuild the checked-in runtime from the pinned MIT source. Requires esbuild.
set -eu
cd "$(dirname "$0")/.."
src="$1"
rev=e10afe49d46da8ffcc6545f5d6e8ba1de4ea8c5d
test "$(git -C "$src" rev-parse HEAD)" = "$rev"
core="$(cd "$src/packages/core/src" && pwd)"
root="$(cd "$src" && pwd)"
esbuild --alias:open-bot-avatar="$core/index.ts" --loader:.md=text --define:import.meta.env.BASE_URL='"/"' --bundle --minify --global-name=OpenBot --target=safari16 --outfile=web/grok/motion/open-bot.js --banner:js="/*! open-bot-avatar 0.5.2 MIT © Dominik Scholz. See LICENSE.open-bot-avatar. https://github.com/DominikScholz/open-bot-avatar/tree/$rev */" <<EOF
export {avatarFrame,planeMatrix} from "$core/render.ts"
export {paintEye} from "$core/dom/eye.ts"
export {stateDefinition, DONE_TURN_S} from "$core/motion.ts"
export {createAnimator} from "$core/animator.ts"
export {parseHex,autoEyeColor,toHex,contrast,tint,shade} from "$core/color.ts"
export {PALETTE,defaultColor} from "$root/apps/site/src/studio/look.ts"
export {buildBrief} from "$root/apps/site/src/studio/brief.ts"
export {parseImport} from "$root/apps/site/src/studio/parseImport.ts"
import bunny from "$root/gallery/bunny.json"
import cat from "$root/gallery/cat.json"
import cloud from "$root/gallery/cloud.json"
import ghost from "$root/gallery/ghost.json"
import rocket from "$root/gallery/rocket.json"
export const gallery=[bunny,cat,cloud,ghost,rocket]
export {validateAvatar} from "$core/validate.ts"
EOF
