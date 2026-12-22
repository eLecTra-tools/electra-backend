# eLecTra

Turns lecture recordings into LaTeX/PDF notes: `electra` extracts the audio, transcribes it with
Whisper, finds the slides each part of the lecture talks about, and has an LLM command-line tool
(Claude Code, Gemini CLI, agy, or any other) write the notes, which are then compiled and checked.

The desktop app (library, PDF viewer, video player, courses) is a separate repository that lives in
`gui/` and runs this `electra` for its *New transcription* page.

## Setup

**To use it**, install the eLecTra app from its repository's Releases page: it has all of this inside.

**From source** (macOS), with the app's repository in `gui/`:

```sh
git clone <this repository> eLecTra && cd eLecTra
git clone <the app's repository> gui               # optional
brew install ffmpeg whisper.cpp ghostscript python
./install.sh           # links electra into ~/.local/bin, checks the tools
electra --setup        # downloads LaTeX and the speech model, if missing, into ~/Library/eLecTra
electra --configure    # choose the notes writer (the app's Settings does the same)
```

A LaTeX already installed (MacTeX, BasicTeX) is used as it is. The Whisper model `ggml-base.en.bin` is
looked up in `$WHISPER_CPP_FOLDER/models`, `~/Library/eLecTra/models`, `~/programming/whisper.cpp/models`,
`./models`, `/usr/local/share/whisper/models` and `~/.cache/whisper/models`.

The app: `cd gui && brew install raylib mupdf && make && make install`, then `electra-gui`.

## Usage

```sh
electra -c "Distributed Systems" -s ~/slides/ds -o ~/notes lecture1.mp4 lecture2.mp4
electra --help
```

Each video gives `<name>.pdf` in the output folder; the transcription (`.txt`, timestamped `.vtt`
and `_timed.txt`), the prompt and the LaTeX source go to `generated/<name>/`.

## How the pieces fit

| File | Role |
|------|------|
| `eLecTra.sh` | the `electra` command: the pipeline, run per video, pipelined across videos |
| `environment.sh` | where the tools are: inside the app, in `~/Library/eLecTra`, or on the `PATH` |
| `setup.sh` | `electra --setup` / `--check`: downloads LaTeX (TinyTeX) and the speech model |
| `slide_indexer.sh` | extracts the slides' text into an index (Ghostscript) |
| `slide_matcher.py` | picks the slides each lecture talks about |
| `llm_config.py` | the notes writer: chosen once, saved in `~/.config/eLecTra/config` |
| `latex_validator.py` | cleans the LaTeX, compiles it and asks the LLM to fix errors |
| `player_template.html` | a page that plays the recording at the notes' timestamps |
| `test_iteration.py` | checks `latex_validator.py` on sample documents (`python3 test_iteration.py`) |

The app and `electra` share `~/.config/eLecTra/config` (notes writer, how course recordings and
documents are read), so either one can set it. The app runs `electra` through a login shell, so it
must be in the `PATH` of your shell profile; its form can name another command instead. (The released
app has its own copy of this repository inside.)

`.gitignore` tracks only the files above, so transcribing in this folder does not touch the repository.
