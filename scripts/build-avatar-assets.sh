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
# A Rem's round picture (RemPicture.jsx on the desktop, RemPicture in the phone's RemPeople.kt): the
# seated rat's head, ears to chin, centred in a square so the circle's middle falls on the face at every
# size. The head sits at x 470-1000, y 100-570 of the 1254 px artwork; this 680 px square is centred on it.
magick frontend/src/assets/rem-options/indigo-android-open.png -crop 680x680+400+5 +repage -resize 128x128 -strip \
  frontend/src/assets/rem-options/display/indigo-android-open-face-128.png
# The phone's copy: the same square with the desktop's black key already applied (RemPicture.jsx's
# feColorMatrix: alpha = 10.625 * (r + g + b) - 3.75), since Compose has no such filter, and larger
# for dense screens.
magick frontend/src/assets/rem-options/indigo-android-open.png -crop 680x680+400+5 +repage \
  \( +clone -fx "10.625*(r+g+b)-3.75" \) -alpha off -compose CopyOpacity -composite -resize 192x192 -strip \
  PNG32:mobile/android/app/src/main/res/drawable-nodpi/rem_picture.png
