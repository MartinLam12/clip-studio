#!/usr/bin/env bash
# Generate the render test fixtures with FFmpeg test sources (docs/SPEC.md "Test plan > Fixtures").
#
# Usage: scripts/make_fixtures.sh [out_dir]      (default: <repo>/tmp/fixtures)
#
# All sources are 1920x1080, 60 fps (like Twitch 1080p60 sections), H.264 yuv420p,
# AAC 48 kHz stereo unless noted. Nothing here is committed; out_dir is gitignored.
#
#   bars.mp4            10 s  testsrc2 with eight solid markers, each a colour unlike the bar under it:
#                             corners (240x135): top-left white, top-right red,
#                               bottom-left green, bottom-right blue;
#                             quadrant centres (120x120 at 480/1440, 270/810): top-left black,
#                               top-right yellow, bottom-left magenta, bottom-right cyan.
#                             440 Hz tone.
#   flash_beep.mp4      15 s  black; white full frame (6 frames) and a 1 kHz beep together for
#                             100 ms starting at 3.0, 7.5 and 12.0 s. Silence otherwise.
#   silent.mp4          30 s  testsrc2, no audio stream at all.
#   facecam_layout.mp4  60 s  testsrc2 "gameplay" with a 400x300 smptebars "facecam".
#                             0-30 s at x=1490,y=760 (the SPEC ClipSpec example face box);
#                             30-60 s at x=40,y=40. 440 Hz tone.
#
# fixtures.json in out_dir records these facts for tests.
# Everything is written into out_dir/.tmp first and renamed into place only after all
# files succeeded, so a failed run never leaves a mix of old and new fixtures.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out_dir="${1:-$repo_root/tmp/fixtures}"
work="$out_dir/.tmp"
rm -rf "$work"
mkdir -p "$work"

command -v ffmpeg >/dev/null || { echo "ffmpeg not found on PATH" >&2; exit 1; }

W=1920
H=1080
FPS=60
venc=(-c:v libx264 -preset veryfast -crf 23 -pix_fmt yuv420p -r "$FPS")
aenc=(-c:a aac -b:a 160k -ar 48000 -ac 2)
common=(-hide_banner -loglevel error -y)

# 1. Colour bars with corner and quadrant-centre markers (crop mapping).
cw=$((W / 8)); ch=$((H / 8))          # corner marker size
q=120                                 # quadrant marker size
qx1=$((W / 4 - q / 2)); qx2=$((3 * W / 4 - q / 2))
qy1=$((H / 4 - q / 2)); qy2=$((3 * H / 4 - q / 2))
box() { printf 'drawbox=x=%s:y=%s:w=%s:h=%s:color=%s:t=fill' "$@"; }
bars_vf="[0:v]$(box 0 0 $cw $ch white),$(box $((W - cw)) 0 $cw $ch red),\
$(box 0 $((H - ch)) $cw $ch lime),$(box $((W - cw)) $((H - ch)) $cw $ch blue),\
$(box $qx1 $qy1 $q $q black),$(box $qx2 $qy1 $q $q yellow),\
$(box $qx1 $qy2 $q $q magenta),$(box $qx2 $qy2 $q $q cyan)[v]"
ffmpeg "${common[@]}" \
    -f lavfi -i "testsrc2=size=${W}x${H}:rate=${FPS}" \
    -f lavfi -i "sine=frequency=440:sample_rate=48000" \
    -filter_complex "$bars_vf" \
    -map "[v]" -map 1:a -t 10 "${venc[@]}" "${aenc[@]}" -movflags +faststart \
    "$work/bars.mp4"

# 2. Flash + beep (A/V sync). Video bounds sit half a frame early so float rounding of t can't
# add or drop a frame: frames 180-185, 450-455, 720-725 are white. Audio uses exact bounds.
hf="0.008333"
v_on="(gte(t,3-$hf)*lt(t,3.1-$hf)+gte(t,7.5-$hf)*lt(t,7.6-$hf)+gte(t,12-$hf)*lt(t,12.1-$hf))"
a_on="(gte(t,3)*lt(t,3.1)+gte(t,7.5)*lt(t,7.6)+gte(t,12)*lt(t,12.1))"
ffmpeg "${common[@]}" \
    -f lavfi -i "color=c=black:size=${W}x${H}:rate=${FPS}" \
    -f lavfi -i "aevalsrc=exprs='0.8*sin(2*PI*1000*t)*${a_on}':sample_rate=48000" \
    -filter_complex "[0:v]drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='${v_on}'[v]" \
    -map "[v]" -map 1:a -t 15 "${venc[@]}" "${aenc[@]}" -movflags +faststart \
    "$work/flash_beep.mp4"

# 3. Silent video: no audio stream.
ffmpeg "${common[@]}" \
    -f lavfi -i "testsrc2=size=${W}x${H}:rate=${FPS}" \
    -map 0:v -t 30 "${venc[@]}" -an -movflags +faststart \
    "$work/silent.mp4"

# 4. Facecam overlay with a layout change at 30 s.
ffmpeg "${common[@]}" \
    -f lavfi -i "testsrc2=size=${W}x${H}:rate=${FPS}" \
    -f lavfi -i "smptebars=size=400x300:rate=${FPS}" \
    -f lavfi -i "sine=frequency=440:sample_rate=48000" \
    -filter_complex "[0:v][1:v]overlay=x='if(lt(t,30),1490,40)':y='if(lt(t,30),760,40)':shortest=1[v]" \
    -map "[v]" -map 2:a -t 60 "${venc[@]}" "${aenc[@]}" -movflags +faststart \
    "$work/facecam_layout.mp4"

cat >"$work/fixtures.json" <<EOF
{
  "width": ${W},
  "height": ${H},
  "fps": ${FPS},
  "bars": {
    "file": "bars.mp4", "duration_s": 10, "audio": true,
    "markers": {
      "top_left": {"x": 0, "y": 0, "w": ${cw}, "h": ${ch}, "rgb": [255, 255, 255]},
      "top_right": {"x": $((W - cw)), "y": 0, "w": ${cw}, "h": ${ch}, "rgb": [255, 0, 0]},
      "bottom_left": {"x": 0, "y": $((H - ch)), "w": ${cw}, "h": ${ch}, "rgb": [0, 255, 0]},
      "bottom_right": {"x": $((W - cw)), "y": $((H - ch)), "w": ${cw}, "h": ${ch}, "rgb": [0, 0, 255]},
      "q_top_left": {"x": ${qx1}, "y": ${qy1}, "w": ${q}, "h": ${q}, "rgb": [0, 0, 0]},
      "q_top_right": {"x": ${qx2}, "y": ${qy1}, "w": ${q}, "h": ${q}, "rgb": [255, 255, 0]},
      "q_bottom_left": {"x": ${qx1}, "y": ${qy2}, "w": ${q}, "h": ${q}, "rgb": [255, 0, 255]},
      "q_bottom_right": {"x": ${qx2}, "y": ${qy2}, "w": ${q}, "h": ${q}, "rgb": [0, 255, 255]}
    }
  },
  "flash_beep": {
    "file": "flash_beep.mp4", "duration_s": 15, "audio": true,
    "events_s": [3.0, 7.5, 12.0], "event_length_s": 0.1, "beep_hz": 1000
  },
  "silent": {"file": "silent.mp4", "duration_s": 30, "audio": false},
  "facecam_layout": {
    "file": "facecam_layout.mp4", "duration_s": 60, "audio": true,
    "layout_change_s": 30,
    "facecam_before": {"x": 1490, "y": 760, "w": 400, "h": 300},
    "facecam_after": {"x": 40, "y": 40, "w": 400, "h": 300}
  }
}
EOF

for f in bars.mp4 flash_beep.mp4 silent.mp4 facecam_layout.mp4 fixtures.json; do
    mv -f "$work/$f" "$out_dir/$f"
    echo "wrote $out_dir/$f"
done
rmdir "$work"
