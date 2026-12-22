#!/bin/bash
# setup.sh - downloads what electra needs and does not come with it, into ~/Library/eLecTra (no
# administrator password): LaTeX (TinyTeX) and the Whisper speech model
#
#   electra --setup [--all]   download what is missing (--all: also what is installed elsewhere).
#                             Progress is printed as "PROGRESS <0-100> <what>"
#   electra --check           print "missing <latex|model> <MB>" for each; fails if anything is
#   ELECTRA_HOME              another folder than ~/Library/eLecTra
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/environment.sh"

# A fixed release, complete enough for the notes: TeX's own package manager is not needed
TEX_URL="https://github.com/rstudio/tinytex-releases/releases/download/v2026.12.04/TinyTeX-darwin-v2026.12.04.tar.xz"
TEX_SHA="c6b2be2473875aca88d46377b02747ec894e74622179c47c5211841be5be6e73"
TEX_BYTES=210202068
MODEL_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin"
MODEL_SHA="a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"
MODEL_BYTES=147964211

need_tex=0
need_model=0
command -v pdflatex >/dev/null 2>&1 || need_tex=1
electra_find_model >/dev/null || need_model=1

if [[ "${1:-}" == "--check" ]]; then
    [[ $need_tex == 0 ]] || echo "missing latex $((TEX_BYTES / 1000000))"
    [[ $need_model == 0 ]] || echo "missing model $((MODEL_BYTES / 1000000))"
    exit $((need_tex || need_model))
fi
if [[ "${2:-}" == "--all" ]]; then
    [[ -x "$ELECTRA_TEX_BIN/pdflatex" ]] || need_tex=1
    [[ -f "$ELECTRA_HOME/models/ggml-base.en.bin" ]] || need_model=1
fi

total=$((need_tex * TEX_BYTES + need_model * MODEL_BYTES))
done_bytes=0

# download <url> <sha256> <bytes> <file> <what>: an interrupted one goes on where it stopped
download() {
    local url="$1" sha="$2" bytes="$3" file="$4" what="$5" have pid
    mkdir -p "$(dirname "$file")"
    have=$(stat -f %z "$file.part" 2>/dev/null || echo 0)
    if ((have < bytes)); then
        curl -fsSL --retry 3 --connect-timeout 20 -C - -o "$file.part" "$url" &
        pid=$!
        # shellcheck disable=SC2064
        trap "kill $pid 2>/dev/null" EXIT
        while kill -0 $pid 2>/dev/null; do
            have=$(stat -f %z "$file.part" 2>/dev/null || echo 0)
            echo "PROGRESS $(((done_bytes + have) * 95 / total)) Downloading $what ($((have / 1000000)) of $((bytes / 1000000)) MB)"
            sleep 1
        done
        trap - EXIT
        wait $pid || { echo "Error: could not download $what. Check the connection and try again." >&2; exit 1; }
    fi
    echo "PROGRESS $(((done_bytes + bytes) * 95 / total)) Checking $what"
    if [[ "$(shasum -a 256 "$file.part" | cut -d' ' -f1)" != "$sha" ]]; then
        rm -f "$file.part"
        echo "Error: the download of $what is damaged. Try again." >&2
        exit 1
    fi
    mv -f "$file.part" "$file"
    done_bytes=$((done_bytes + bytes))
}

if [[ $total == 0 ]]; then
    echo "PROGRESS 100 Everything is here already"
    exit 0
fi
mkdir -p "$ELECTRA_HOME"
free_mb=$(df -m "$ELECTRA_HOME" | awk 'NR == 2 { print $4 }')
need_mb=$((need_tex * 1200 + need_model * 200))
if ((free_mb < need_mb)); then
    echo "Error: not enough disk space: $need_mb MB are needed, $free_mb MB are free." >&2
    exit 1
fi

[[ $need_model == 0 ]] || download "$MODEL_URL" "$MODEL_SHA" "$MODEL_BYTES" "$ELECTRA_HOME/models/ggml-base.en.bin" "the speech model"

if [[ $need_tex == 1 ]]; then
    archive="$ELECTRA_HOME/tinytex.tar.xz"
    download "$TEX_URL" "$TEX_SHA" "$TEX_BYTES" "$archive" "LaTeX"
    echo "PROGRESS 96 Unpacking LaTeX"
    tmp="$(mktemp -d "$ELECTRA_HOME/unpack.XXXXXX")"
    tar -xf "$archive" -C "$tmp"
    found="$(find "$tmp" -maxdepth 1 -mindepth 1 -type d | head -1)"   # .TinyTeX or TinyTeX
    if [[ -e "$ELECTRA_HOME/TinyTeX" ]]; then mv "$ELECTRA_HOME/TinyTeX" "$tmp/previous"; fi   # one that did not work
    mv "$found" "$ELECTRA_HOME/TinyTeX"
    rm -f "$archive"
    rm -rf "${tmp:?}"
    "$ELECTRA_TEX_BIN/pdflatex" --version >/dev/null || { echo "Error: LaTeX does not run on this Mac." >&2; exit 1; }
fi
echo "PROGRESS 100 Ready"
