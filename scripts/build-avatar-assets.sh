#!/usr/bin/env bash
# Deterministic delivery assets. Preserve full-size source artwork and alignment.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p frontend/src/assets/rem-options/display
for pose in indigo-android-open indigo-android indigo-android-wave indigo-android-sleep; do
  for size in 224 336; do
    magick "frontend/src/assets/rem-options/$pose.png" -resize "${size}x${size}" -strip "frontend/src/assets/rem-options/display/$pose-$size.png"
  done
done
# A Rem's round picture (RemPicture.jsx): the seated rat's head, ears to chin, centred in a
# square so the circle's middle falls on the face at every size. The head sits at x 470-1000,
# y 100-570 of the 1254 px artwork; this 680 px square is centred on it.
magick frontend/src/assets/rem-options/indigo-android-open.png -crop 680x680+400+5 +repage -resize 128x128 -strip \
  frontend/src/assets/rem-options/display/indigo-android-open-face-128.png
