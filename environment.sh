# environment.sh - where electra finds its tools; sourced by eLecTra.sh and setup.sh (SCRIPT_DIR set)
#
# Inside eLecTra.app (Contents/Resources/backend) the tools come with the app: ffmpeg, whisper-cli and
# gs in Contents/Helpers, Python in Contents/Resources/python. What `electra --setup` downloads
# (LaTeX, the speech model) is in ~/Library/eLecTra. A LaTeX the user installed comes first.
ELECTRA_HOME="${ELECTRA_HOME:-$HOME/Library/eLecTra}"
ELECTRA_TEX_BIN="$ELECTRA_HOME/TinyTeX/bin/universal-darwin"

if [[ -x "$SCRIPT_DIR/../../Helpers/ffmpeg" ]]; then
    PATH="$(cd "$SCRIPT_DIR/../../Helpers" && pwd):$PATH"
    export ELECTRA_PYTHON="$SCRIPT_DIR/../python/bin/python3"
    export PYTHONDONTWRITEBYTECODE=1   # nothing is written into the signed app
fi
PATH="$PATH:/Library/TeX/texbin:$ELECTRA_TEX_BIN:/opt/homebrew/bin:/usr/local/bin"
export PATH ELECTRA_HOME

# Prints the path of the speech model, or fails
electra_find_model() {
    local c
    for c in "${WHISPER_CPP_FOLDER:+${WHISPER_CPP_FOLDER%/}/models/ggml-base.en.bin}" \
             "$ELECTRA_HOME/models/ggml-base.en.bin" \
             "$HOME/programming/whisper.cpp/models/ggml-base.en.bin" \
             "$SCRIPT_DIR/models/ggml-base.en.bin" \
             "models/ggml-base.en.bin" \
             "/usr/local/share/whisper/models/ggml-base.en.bin" \
             "$HOME/.cache/whisper/models/ggml-base.en.bin"; do
        [[ -n "$c" && -f "$c" ]] && { printf '%s\n' "$c"; return 0; }
    done
    return 1
}
