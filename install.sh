#!/bin/bash
# From source (the released app needs none of this). Set up the electra command: link it into ~/.local/bin (where the eLecTra GUI finds it), check the
# tools it needs, and optionally download the Whisper model.
#
#   ./install.sh            link and check
#   ./install.sh --model    also download ggml-base.en.bin (~140 MB) to ~/.cache/whisper/models
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
MODEL_DIR="${HOME}/.cache/whisper/models"
MODEL_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin"

chmod +x "$HERE"/eLecTra.sh "$HERE"/slide_indexer.sh "$HERE"/slide_matcher.py "$HERE"/latex_validator.py "$HERE"/llm_config.py

mkdir -p "$BIN_DIR"
ln -sfn "$HERE/eLecTra.sh" "$BIN_DIR/electra"
echo "electra -> $HERE/eLecTra.sh (in $BIN_DIR)"
case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "  note: $BIN_DIR is not in your PATH; add it in your shell profile (the GUI runs electra through a login shell)" ;;
esac

missing=0
check() {   # check <command> <what it is for> <how to install on macOS>
    if command -v "$1" >/dev/null 2>&1; then
        printf '  ok       %-12s %s\n' "$1" "$2"
    else
        printf '  MISSING  %-12s %s  (%s)\n' "$1" "$2" "$3"
        missing=1
    fi
}
echo "Tools:"
check ffmpeg      "audio extraction"       "brew install ffmpeg"
check whisper-cli "transcription"          "brew install whisper-cpp"
check gs          "slide indexing"         "brew install ghostscript"
check python3     "slide matching, LaTeX"  "brew install python"
check pdflatex    "notes PDF"              "brew install --cask mactex-no-gui, or basictex"

model=""
WHISPER_CPP_FOLDER="${WHISPER_CPP_FOLDER:-/nonexistent}"
for c in "${WHISPER_CPP_FOLDER%/}/models/ggml-base.en.bin" "$HOME/programming/whisper.cpp/models/ggml-base.en.bin" \
         "$HERE/models/ggml-base.en.bin" "/usr/local/share/whisper/models/ggml-base.en.bin" "$MODEL_DIR/ggml-base.en.bin"; do
    [[ -f "$c" ]] && { model="$c"; break; }
done
if [[ -z "$model" && "${1:-}" == "--model" ]]; then
    mkdir -p "$MODEL_DIR"
    echo "Downloading the Whisper model to $MODEL_DIR ..."
    curl -fL --progress-bar -o "$MODEL_DIR/ggml-base.en.bin.part" "$MODEL_URL"
    mv "$MODEL_DIR/ggml-base.en.bin.part" "$MODEL_DIR/ggml-base.en.bin"
    model="$MODEL_DIR/ggml-base.en.bin"
fi
if [[ -n "$model" ]]; then
    printf '  ok       %-12s %s\n' "model" "$model"
else
    printf '  MISSING  %-12s %s\n' "model" "ggml-base.en.bin: run ./install.sh --model"
    missing=1
fi

if [[ ! -f "${XDG_CONFIG_HOME:-$HOME/.config}/eLecTra/config" ]] || ! grep -q '^LLM_COMMAND=.' "${XDG_CONFIG_HOME:-$HOME/.config}/eLecTra/config" 2>/dev/null; then
    echo "Notes writer: not chosen yet. Run 'electra --configure' or pick it in the GUI's Settings."
fi
[[ $missing == 0 ]] && echo "Ready." || echo "Install what is missing, then run ./install.sh again."
