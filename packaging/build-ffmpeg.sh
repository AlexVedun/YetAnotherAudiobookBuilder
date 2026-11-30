#!/usr/bin/env bash
set -euo pipefail

version=8.1.3
checksum=7138d28c96d9d3e3af4ee3d8cad72741f8ffb40da90c1112235dea3ecd3178a3
work="$(pwd)/build/ffmpeg"
mkdir -p "$work/bin"
archive="$work/ffmpeg-$version.tar.xz"
if [[ ! -f "$archive" ]]; then
    curl --fail --location --retry 3 "https://ffmpeg.org/releases/ffmpeg-$version.tar.xz" -o "$archive.part"
    mv "$archive.part" "$archive"
fi
actual="$(openssl dgst -sha256 -r "$archive" | cut -d ' ' -f 1)"
if [[ "$actual" != "$checksum" ]]; then
    echo "FFmpeg source checksum mismatch: $archive" >&2
    exit 1
fi
tar -xJf "$archive" -C "$work"
cd "$work/ffmpeg-$version"

flags=()
suffix=""
case "$(uname -s)" in
    Darwin)
        export MACOSX_DEPLOYMENT_TARGET=12.0
        ;;
    MINGW*|MSYS*)
        suffix=.exe
        flags+=(--target-os=mingw32 --extra-ldflags=-static)
        ;;
esac
if ! command -v nasm >/dev/null && ! command -v yasm >/dev/null; then
    flags+=(--disable-x86asm)
fi

./configure --disable-autodetect --disable-network --disable-doc --disable-debug \
    --disable-ffplay --disable-avdevice "${flags[@]}"
make -j"${FFMPEG_JOBS:-4}" "ffmpeg$suffix" "ffprobe$suffix"
cp "ffmpeg$suffix" "ffprobe$suffix" COPYING.LGPLv2.1 "$work/bin/"
