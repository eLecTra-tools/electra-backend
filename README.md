> An AI-assisted project with no real purpose and no guarantee, made just for fun to test the abilities and skills of Claude Opus and Antigravity models

# eLecTra backend

`electra` turns lecture recordings into PDF notes: Whisper transcribes them, an AI command-line tool (Claude Code, Gemini CLI, ...) writes the LaTeX.

The [macOS app](https://github.com/eLecTra-tools/electra-frontend) already includes it. To use it on its own:

```sh
brew install ffmpeg whisper.cpp ghostscript python
./install.sh           # adds the electra command
electra --setup        # downloads LaTeX and the speech model if missing
electra --configure    # chooses the AI tool

electra -c "Distributed Systems" -s slides/ -o notes/ lecture.mp4
```

`electra --help` lists all options.

License: [AGPL-3.0](LICENSE)
