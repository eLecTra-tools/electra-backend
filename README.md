# eLecTra

Turns lecture recordings into LaTeX/PDF notes: `electra` extracts the audio, transcribes it with
Whisper, finds the slides each part of the lecture talks about, and has an LLM command-line tool
(Claude Code, Gemini CLI, agy, or any other) write the notes, which are then compiled and checked.

The desktop app (library, PDF viewer, video player, courses) is a separate repository that lives in
`gui/` and runs this `electra` for its *New transcription* page.

## Setup

```sh
git clone electra-backend.bundle eLecTra        # or the repository's URL
git clone electra-gui.bundle eLecTra/gui        # the app, optional
cd eLecTra
./install.sh --model    # links electra into ~/.local/bin, checks the tools, downloads the Whisper model
electra --configure     # choose the notes writer (the GUI's Settings does the same)
```

Tools (macOS): `brew install ffmpeg whisper-cpp ghostscript python`, and a TeX distribution with
`pdflatex` (MacTeX or BasicTeX). The Whisper model `ggml-base.en.bin` is looked up in
`$WHISPER_CPP_FOLDER/models`, `~/programming/whisper.cpp/models`, `./models`,
`/usr/local/share/whisper/models` and `~/.cache/whisper/models` (where `install.sh --model` puts it).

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
| `slide_indexer.sh` | extracts the slides' text into an index (Ghostscript) |
| `slide_matcher.py` | picks the slides each lecture talks about |
| `llm_config.py` | the notes writer: chosen once, saved in `~/.config/eLecTra/config` |
| `latex_validator.py` | cleans the LaTeX, compiles it and asks the LLM to fix errors |
| `player_template.html` | a page that plays the recording at the notes' timestamps |
| `test_iteration.py` | checks `latex_validator.py` on sample documents (`python3 test_iteration.py`) |

The app and `electra` share `~/.config/eLecTra/config` (notes writer, how course recordings and
documents are read), so either one can set it. The app runs `electra` through a login shell, so it
must be in the `PATH` of your shell profile; its Settings can point to another command instead.

This folder is also a fine place to transcribe in, so `.gitignore` tracks only the files above.
