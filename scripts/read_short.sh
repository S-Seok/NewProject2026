#!/bin/zsh
# 유튜브 쇼츠 한 편을 글로 옮긴다 (사용자 Mac 전용). 사용: zsh scripts/read_short.sh <영상 ID>
# 결과: ~/Downloads/shorts_read/<ID>/ 에 info.txt(제목·설명), audio.txt(받아쓰기), frames.jpg(화면 모음)
# 영상·음성 파일은 끝나면 지운다. 쿠키·로그인은 쓰지 않는다.
set -e
ID="$1"; [ -z "$ID" ] && { echo "영상 ID가 필요합니다"; exit 1; }
OUT="$HOME/Downloads/shorts_read/$ID"; mkdir -p "$OUT"; cd "$OUT"
/opt/homebrew/bin/yt-dlp -q -f "bv*[height<=720]+ba/b[height<=720]" --merge-output-format mp4 -o video.mp4 \
  --print-to-file "%(title)s | %(channel)s | %(upload_date)s | %(duration)s초
%(description)s" info.txt -- "https://www.youtube.com/shorts/$ID"
/opt/homebrew/bin/ffmpeg -loglevel error -y -i video.mp4 -ar 16000 -ac 1 audio.wav
/opt/homebrew/bin/whisper-cli -m "$HOME/.local/share/whisper/ggml-large-v3-turbo.bin" -l ko -np -otxt -of audio audio.wav >/dev/null
/opt/homebrew/bin/ffmpeg -loglevel error -y -i video.mp4 -vf "fps=1/3,scale=270:-1,tile=6x4" -frames:v 1 frames.jpg
rm -f video.mp4 audio.wav
echo "완료: $OUT"
