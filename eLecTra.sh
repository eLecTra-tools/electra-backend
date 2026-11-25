#!/bin/bash
# Usage:
#   electra [options] -c "<course name>" <video1> [video2 ...]
#   electra [options] <video-file> "<course name>"
#
# Options:
#   -o, -d, --output, --dest, --output-dir <dir>
#       Destination folder for the results (default: current directory)
#   -c, --course <course name>
#       Course name (e.g. "Distributed Systems")
#   -s, --slides, --slides-dir <dir>
#       Directory containing all course slide PDFs
#   --sequential
#       Disable pipelined parallelism; process each video end-to-end
#   --configure
#       Choose the LLM command-line tool (saved in ~/.config/eLecTra/config)
#   -h, --help
#       Display this help message
#
# Pipeline:
#   1. ffmpeg      -> 16 kHz mono 16-bit WAV
#   2. whisper-cli -> plain-text transcription
#   2.5 slide match -> extract relevant slide slice (if slides provided)
#   3. build prompt (course name + relevant slides + transcription)
#   4. configured LLM CLI (claude, gemini, agy, ...) -> LaTeX source
#   5. pdflatex    -> PDF

set -euo pipefail

# Resolve symlinks (e.g. ~/.local/bin/electra) so helper scripts are found next to the real file
SCRIPT_PATH="${BASH_SOURCE[0]}"
while [[ -L "$SCRIPT_PATH" ]]; do
    link_target="$(readlink "$SCRIPT_PATH")"
    [[ "$link_target" == /* ]] || link_target="$(dirname "$SCRIPT_PATH")/$link_target"
    SCRIPT_PATH="$link_target"
done
SCRIPT_DIR="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
INDEXER_BIN="${SCRIPT_DIR}/slide_indexer.sh"
MATCHER_BIN="${SCRIPT_DIR}/slide_matcher.py"
VALIDATOR_BIN="${SCRIPT_DIR}/latex_validator.py"
LLM_BIN="${SCRIPT_DIR}/llm_config.py"

usage() {
    cat <<'EOF'
Usage:
  electra [options] -c "<course name>" <video1> [video2 ...]
  electra [options] <video-file> "<course name>"

Options:
  -o, -d, --output, --dest, --output-dir <dir>
      Destination folder for generated results.
      When specified, final PDFs are saved directly in <dir>, and all intermediate
      files (WAV, TXT, VTT, prompt, TeX, logs) are saved in '<dir>/generated/<video-title>/'.
  -c, --course <course name>
      Course name for context in transcription formatting.
  -s, --slides, --slides-dir <dir>
      Directory containing course slide PDFs. Automatically indexed with cache reuse,
      and dynamically matched to each video's transcription. A '.links.tsv' file in it
      (lines "<path relative to dir>\t<URL>") makes slide badges link to those URLs
      instead of the files (documents fetched on demand from WeBeep by eLecTra).
  -f, --force, --rebuild
      Force rebuild of all pipeline stages, bypassing smart timestamp cache.
  -fl, --force-latex, --rebuild-latex
      Force rebuild of LaTeX generation and PDF compilation only, reusing existing
      Whisper transcriptions and slide matches without re-transcribing.
  --skip-latex, --no-latex
      Skip LaTeX generation and PDF compilation entirely (only performs audio
      extraction, Whisper transcription, and slide matching).
  --sequential
      Run each video fully sequentially (no parallel background processing).
  --configure
      Choose the command-line tool used to call the LLM (claude, gemini, agy or a
      custom command). The choice is saved in ~/.config/eLecTra/config and is
      asked automatically on the first run.
  -h, --help
      Show this help message.

Inputs from eLecTra's Courses view:
  - A 16 kHz mono 16-bit WAV is transcribed as it is (no conversion copy).
  - '<input without extension>.url' holds the address video badges link to, in place of the
    input file (a recording whose sound was read from the stream, e.g. a Webex recording).

Pipeline Parallelism & Smart Cache:
  - Files are organized into dedicated subfolders per video: '<dir>/generated/<video-title>/'.
  - Every pipeline stage (WAV extraction, Whisper transcription, slide matching, prompt
    building, LaTeX generation, PDF compilation) checks input/output timestamps to avoid
    redundant computation.
  - Final PDFs contain clickable hyperlinks to both course slides (#page=N) and video
    recording timestamps (#t=seconds) for each section/subsection.
  - A validation and repair loop automatically diagnoses LaTeX errors and figure/TikZ layout issues.

Examples:
  # Process a single video (classic positional syntax)
  electra lecture01.mp4 "Distributed Systems"

  # Process multiple videos into an output folder (with localized subfolders)
  electra -o out -c "Distributed Systems" lecture01.mp4 lecture02.mp4
  electra -o out -c "Distributed Systems" *.mp4

  # Process with course slides folder
  electra -o out -c "Distributed Systems" -s ./slides *.mp4

  # Force rebuild everything from scratch
  electra -f -o out -c "Distributed Systems" -s ./slides *.mp4

  # Change the LLM command-line tool
  electra --configure
EOF
    exit "${1:-0}"
}

DEST_DIR=""
DEST_SPECIFIED=0
COURSE=""
SLIDES_DIR=""
POSITIONAL=()
PIPELINED=1
FORCE_REBUILD=0
FORCE_LATEX=0
SKIP_LATEX=0
CONFIGURE=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        -o|--output|--output-dir|-d|--dest|--destination)
            if [[ $# -lt 2 ]]; then
                echo "Error: $1 requires a directory argument" >&2
                usage 1
            fi
            DEST_DIR="$2"
            DEST_SPECIFIED=1
            shift 2
            ;;
        --output=*|--output-dir=*|--dest=*|--destination=*)
            DEST_DIR="${1#*=}"
            DEST_SPECIFIED=1
            shift
            ;;
        -c|--course)
            if [[ $# -lt 2 ]]; then
                echo "Error: $1 requires a course name argument" >&2
                usage 1
            fi
            COURSE="$2"
            shift 2
            ;;
        --course=*)
            COURSE="${1#*=}"
            shift
            ;;
        -s|--slides|--slides-dir)
            if [[ $# -lt 2 ]]; then
                echo "Error: $1 requires a directory path" >&2
                usage 1
            fi
            SLIDES_DIR="$2"
            shift 2
            ;;
        --slides=*|--slides-dir=*)
            SLIDES_DIR="${1#*=}"
            shift
            ;;
        -f|--force|--rebuild)
            FORCE_REBUILD=1
            shift
            ;;
        -fl|--force-latex|--rebuild-latex)
            FORCE_LATEX=1
            shift
            ;;
        --skip-latex|--no-latex)
            SKIP_LATEX=1
            shift
            ;;
        --sequential|--no-parallel)
            PIPELINED=0
            shift
            ;;
        --configure|--config)
            CONFIGURE=1
            shift
            ;;
        -h|--help)
            usage 0
            ;;
        --)
            shift
            while [[ $# -gt 0 ]]; do
                POSITIONAL+=("$1")
                shift
            done
            break
            ;;
        -*)
            echo "Error: unknown option '$1'" >&2
            usage 1
            ;;
        *)
            POSITIONAL+=("$1")
            shift
            ;;
    esac
done

# Choose the LLM CLI: explicitly with --configure, or on first run
if [[ $CONFIGURE -eq 1 ]]; then
    "$LLM_BIN" --configure
    # --configure alone just updates the configuration
    [[ ${#POSITIONAL[@]} -eq 0 ]] && exit 0
fi

if [[ $DEST_SPECIFIED -eq 1 ]]; then
    # Strip trailing slashes from DEST_DIR unless it is "/"
    while [[ "$DEST_DIR" != "/" && "$DEST_DIR" == */ ]]; do
        DEST_DIR="${DEST_DIR%/}"
    done
    [[ -z "$DEST_DIR" ]] && DEST_DIR="."
    GEN_DIR="${DEST_DIR}/generated"
else
    DEST_DIR="."
    GEN_DIR="."
fi

INPUT_FILES=()
num_pos=${#POSITIONAL[@]}

if [[ -n "$COURSE" ]]; then
    # Course set via flag; all positional args are files
    if [[ $num_pos -gt 0 ]]; then
        INPUT_FILES=("${POSITIONAL[@]}")
    fi
elif [[ $num_pos -eq 2 && -f "${POSITIONAL[0]}" ]]; then
    # Classic syntax: electra <file> "<course name>"
    INPUT_FILES=("${POSITIONAL[0]}")
    COURSE="${POSITIONAL[1]}"
elif [[ $num_pos -ge 2 && ! -f "${POSITIONAL[0]}" && -f "${POSITIONAL[1]}" ]]; then
    # Course name first: electra "<course name>" file1 file2 ...
    COURSE="${POSITIONAL[0]}"
    INPUT_FILES=("${POSITIONAL[@]:1}")
elif [[ $num_pos -ge 2 && -f "${POSITIONAL[0]}" && ! -f "${POSITIONAL[$((num_pos - 1))]}" ]]; then
    # Course name last: electra file1 file2 ... "<course name>"
    COURSE="${POSITIONAL[$((num_pos - 1))]}"
    INPUT_FILES=("${POSITIONAL[@]:0:$((num_pos - 1))}")
fi

# Expand leading ~ in paths
DEST_DIR="${DEST_DIR/#\~/$HOME}"
SLIDES_DIR="${SLIDES_DIR/#\~/$HOME}"
for i in "${!INPUT_FILES[@]}"; do
    INPUT_FILES[$i]="${INPUT_FILES[$i]/#\~/$HOME}"
done

if [[ -z "$COURSE" ]]; then
    echo "Error: course name not specified" >&2
    echo "Please provide a course name with -c \"<course name>\" or as an argument." >&2
    echo "" >&2
    usage 1
fi

if [[ ${#INPUT_FILES[@]} -eq 0 ]]; then
    echo "Error: no input video files specified" >&2
    echo "" >&2
    usage 1
fi

# Validate that all input files exist
missing_count=0
for f in "${INPUT_FILES[@]}"; do
    if [[ ! -f "$f" ]]; then
        echo "Error: input file '$f' not found" >&2
        missing_count=$((missing_count + 1))
    fi
done

if (( missing_count > 0 )); then
    exit 1
fi

# Ask for the LLM CLI on first run (only needed when LaTeX is generated)
if [[ "$SKIP_LATEX" -eq 0 ]]; then
    "$LLM_BIN" --ensure
    LLM_TOOL="$("$LLM_BIN" --binary)"
fi

# Ensure required tools are in PATH
for tool in ffmpeg whisper-cli ${LLM_TOOL:-} pdflatex; do
    command -v "$tool" >/dev/null 2>&1 || { echo "Error: '$tool' not found in PATH" >&2; exit 1; }
done

# Ensure destination and generated directories exist
mkdir -p "$DEST_DIR"
if [[ "$GEN_DIR" != "$DEST_DIR" ]]; then
    mkdir -p "$GEN_DIR"
fi

# Install HTML5 video player into DEST_DIR and GEN_DIR
if [[ -f "${SCRIPT_DIR}/player_template.html" ]]; then
    cp -f "${SCRIPT_DIR}/player_template.html" "${DEST_DIR}/player.html"
    if [[ "$GEN_DIR" != "$DEST_DIR" ]]; then
        cp -f "${SCRIPT_DIR}/player_template.html" "${GEN_DIR}/player.html"
    fi
fi

# Index course slides if a slides directory was specified
SLIDES_INDEX=""
if [[ -n "$SLIDES_DIR" ]]; then
    if [[ ! -d "$SLIDES_DIR" ]]; then
        # Check if slides path was specified relative to the input video's directory
        if [[ ${#INPUT_FILES[@]} -gt 0 ]]; then
            video_dir="$(dirname "${INPUT_FILES[0]}")"
            candidate_dir="${video_dir}/${SLIDES_DIR}"
            candidate_parent="${video_dir}/../${SLIDES_DIR}"
            if [[ -d "$candidate_dir" ]]; then
                echo "Notice: '$SLIDES_DIR' not found in current directory; using '$candidate_dir'" >&2
                SLIDES_DIR="$candidate_dir"
            elif [[ -d "$candidate_parent" ]]; then
                echo "Notice: '$SLIDES_DIR' not found in current directory; using '$candidate_parent'" >&2
                SLIDES_DIR="$candidate_parent"
            fi
        fi
    fi

    if [[ ! -d "$SLIDES_DIR" ]]; then
        echo "Error: slides directory '$SLIDES_DIR' does not exist" >&2
        if [[ ${#INPUT_FILES[@]} -gt 0 ]]; then
            echo "Tip: If slides are in the same folder as the course videos, use the full path, e.g.:" >&2
            echo "     -s \"$(dirname "${INPUT_FILES[0]}")/../slides\"" >&2
        fi
        exit 1
    fi

    if [[ ! -x "$INDEXER_BIN" ]]; then
        echo "Error: slide indexer script '$INDEXER_BIN' not found or not executable" >&2
        exit 1
    fi

    SLIDES_INDEX="${SLIDES_DIR%/}/.slides_index.json"

    # Ensure all slide PDFs are readable by all processes and strip macOS quarantine flags
    chmod -R a+rX "$SLIDES_DIR" 2>/dev/null || true
    xattr -dr com.apple.quarantine "$SLIDES_DIR" 2>/dev/null || true

    echo ">>> [Slides] Checking slide catalog..."
    "$INDEXER_BIN" -o "$SLIDES_INDEX" "$SLIDES_DIR"
fi

# Locate Whisper GGML model
MODEL_PATH=""
if [[ -n "${WHISPER_CPP_FOLDER:-}" && -f "${WHISPER_CPP_FOLDER%/}/models/ggml-base.en.bin" ]]; then
    MODEL_PATH="${WHISPER_CPP_FOLDER%/}/models/ggml-base.en.bin"
else
    for candidate in \
        "${HOME}/programming/whisper.cpp/models/ggml-base.en.bin" \
        "${SCRIPT_DIR}/models/ggml-base.en.bin" \
        "models/ggml-base.en.bin" \
        "/usr/local/share/whisper/models/ggml-base.en.bin" \
        "${HOME}/.cache/whisper/models/ggml-base.en.bin"; do
        if [[ -f "$candidate" ]]; then
            MODEL_PATH="$candidate"
            break
        fi
    done
fi

if [[ -z "$MODEL_PATH" || ! -f "$MODEL_PATH" ]]; then
    echo "Error: Whisper model 'ggml-base.en.bin' not found." >&2
    echo "Checked locations:" >&2
    echo "  - \${WHISPER_CPP_FOLDER}/models/ggml-base.en.bin" >&2
    echo "  - ${HOME}/programming/whisper.cpp/models/ggml-base.en.bin" >&2
    echo "  - ${SCRIPT_DIR}/models/ggml-base.en.bin" >&2
    echo "  - ./models/ggml-base.en.bin" >&2
    echo "Please set WHISPER_CPP_FOLDER=/path/to/whisper.cpp or download the model." >&2
    exit 1
fi

# Tracking arrays for background jobs
bg_pids=()
bg_videos=()
bg_bases=()

# Smart cache validation helper: returns 0 (true) if target exists and is newer than all dependencies
is_up_to_date() {
    local target="$1"
    shift
    [[ "$FORCE_REBUILD" -eq 1 ]] && return 1
    [[ -s "$target" ]] || return 1
    for dep in "$@"; do
        if [[ -e "$dep" && "$dep" -nt "$target" ]]; then
            return 1
        fi
    done
    return 0
}

cleanup() {
    local exit_code=$?
    trap - INT TERM EXIT
    if [[ ${#bg_pids[@]} -gt 0 ]]; then
        echo "" >&2
        echo "Aborting: cleaning up background processes..." >&2
        for pid in "${bg_pids[@]}"; do
            kill "$pid" 2>/dev/null || true
        done
    fi
    exit "$exit_code"
}
trap cleanup INT TERM

# Step 1 & 2: Audio extraction and Whisper transcription (localized in GEN_DIR/<base>/)
process_transcription() {
    local input="$1"
    local gen_dir="$2"
    local model_path="$3"
    local base="$4"

    local video_gen_dir="${gen_dir}/${base}"
    mkdir -p "$video_gen_dir"
    local target_base="${video_gen_dir}/${base}"
    local wav="${target_base}.wav"
    local txt="${target_base}.txt"
    local vtt="${target_base}.vtt"
    local timed_txt="${target_base}_timed.txt"

    # 1. Convert to 16-bit, 16 kHz, mono WAV. A WAV that already is one (the sound eLecTra reads
    #    from a streamed recording) is transcribed as it is, without a copy.
    case "$input" in
        *.wav|*.WAV)
            if [[ "$(ffprobe -v error -select_streams a:0 -show_entries stream=codec_name,sample_rate,channels \
                    -of csv=p=0 "$input" 2>/dev/null)" == "pcm_s16le,16000,1" ]]; then
                wav="$input"
            fi
            ;;
    esac
    if [[ "$wav" == "$input" ]]; then
        echo "[$base] >>> [1/5] Input is already a 16 kHz mono WAV, using it directly."
    elif is_up_to_date "$wav" "$input"; then
        echo "[$base] >>> [1/5] Audio WAV up-to-date (cached), skipping conversion."
    else
        echo "[$base] >>> [1/5] Converting to WAV..."
        ffmpeg -y -i "$input" -ar 16000 -ac 1 -c:a pcm_s16le "$wav"
        if [[ ! -s "$wav" ]]; then
            echo "[$base] Error: WAV file '$wav' was not created or is empty" >&2
            exit 1
        fi
    fi

    # 2. Transcribe (whisper-cli appends .txt and .vtt to --output-file)
    if is_up_to_date "$txt" "$wav"; then
        echo "[$base] >>> [2/5] Transcription up-to-date (cached), skipping Whisper."
    else
        echo "[$base] >>> [2/5] Transcribing..."
        whisper-cli -m "$model_path" -f "$wav" --output-txt --output-vtt --output-file "$target_base" --temperature 0.4
        if [[ ! -s "$txt" ]]; then
            echo "[$base] Error: transcription '$txt' is missing or empty" >&2
            exit 1
        fi
    fi

    # 2.1 Format timed transcript if VTT was generated
    if [[ -f "$vtt" ]] && ! is_up_to_date "$timed_txt" "$vtt"; then
        if [[ -x "$VALIDATOR_BIN" ]]; then
            "$VALIDATOR_BIN" --format-vtt "$vtt" --output "$timed_txt" >/dev/null 2>&1 || true
        fi
    fi
}

# Step 3, 4, 5: Post-whisper prompt, LaTeX generation, and PDF compilation
# Intermediate files go into GEN_DIR/<base>/; the final PDF is placed in DEST_DIR.
process_post_whisper() {
    local course="$1"
    local dest_dir="$2"
    local gen_dir="$3"
    local base="$4"
    local slides_index="${5:-}"
    local video_input="${6:-}"

    local video_gen_dir="${gen_dir}/${base}"
    mkdir -p "$video_gen_dir"
    local target_base="${video_gen_dir}/${base}"
    local txt="${target_base}.txt"
    local vtt="${target_base}.vtt"
    local timed_txt="${target_base}_timed.txt"
    local prompt_file="${target_base}_prompt.txt"
    local tex="${target_base}.tex"
    local final_pdf="${dest_dir}/${base}.pdf"
    local slides_block_file="${target_base}_slides.txt"
    local match_info_file="${target_base}_match.json"

    # Compute absolute file path to video file for clickable video badges (required for macOS Preview)
    local abs_video_path=""
    if [[ -n "$video_input" && -f "$video_input" ]]; then
        abs_video_path="$(cd "$(dirname "$video_input")" && pwd)/$(basename "$video_input")"
    fi
    # Where the video badges point: the recording file, or the address written next to the input
    # in "<input without extension>.url" (a recording eLecTra streamed: the badges open it online)
    local video_uri="" video_link_file="${video_input%.*}.url"
    if [[ -n "$video_input" && -s "$video_link_file" ]]; then
        video_uri="$(head -n 1 "$video_link_file" | tr -d '\r\n')"
    elif [[ -n "$abs_video_path" ]]; then
        video_uri="file://${abs_video_path}"
    fi

    # Ensure relative links (../slides and ../videos) resolve from within video_gen_dir
    local slides_dir_name="slides"
    if [[ -n "$slides_index" && -f "$slides_index" ]]; then
        local slides_base_dir
        slides_base_dir="$(dirname "$slides_index")"
        slides_dir_name="$(basename "$slides_base_dir")"
        if [[ ! -e "${gen_dir}/${slides_dir_name}" ]]; then
            ln -sf "$slides_base_dir" "${gen_dir}/${slides_dir_name}" 2>/dev/null || true
        fi
    fi
    if [[ -n "$video_input" && -f "$video_input" && "$video_uri" == file://* ]]; then
        local video_base_dir
        video_base_dir="$(dirname "$video_input")"
        local video_dir_name
        video_dir_name="$(basename "$video_base_dir")"
        if [[ ! -e "${gen_dir}/${video_dir_name}" ]]; then
            ln -sf "$video_base_dir" "${gen_dir}/${video_dir_name}" 2>/dev/null || true
        fi
    fi

    # Match lecture to slide catalog if slides index is available
    if [[ -n "$slides_index" && -f "$slides_index" && -f "$MATCHER_BIN" ]]; then
        if is_up_to_date "$slides_block_file" "$txt" "$slides_index" "$MATCHER_BIN"; then
            echo "[$base] >>> Slide match up-to-date (cached), skipping matching."
        else
            echo "[$base] >>> Matching lecture to slide catalog..."
            "$MATCHER_BIN" \
                --index "$slides_index" \
                --transcript "$txt" \
                --dest-dir "$dest_dir" \
                --output "$slides_block_file" \
                --json-output "$match_info_file" \
                --quiet || true
        fi
    fi

    # Select transcription: prefer timestamped transcript for video linking if available
    local lesson_file="$txt"
    if [[ -s "$timed_txt" ]]; then
        lesson_file="$timed_txt"
    fi

    # 3. Build the prompt
    local prompt_deps=("$lesson_file")
    [[ -s "$slides_block_file" ]] && prompt_deps+=("$slides_block_file")
    prompt_deps+=("${BASH_SOURCE[0]}")

    if is_up_to_date "$prompt_file" "${prompt_deps[@]}"; then
        echo "[$base] >>> [3/5] Prompt up-to-date (cached), skipping prompt generation."
    else
        echo "[$base] >>> [3/5] Building prompt..."
        local course_tex="${course//_/\\_}"
        course_tex="${course_tex//&/\\&}"
        local base_tex="${base//_/\\_}"
        base_tex="${base_tex//&/\\&}"
        {
            printf 'This is the complete transcription of a %s lecture at PoliMi.\n\n' "$course"

            if [[ -n "$video_uri" ]]; then
                printf 'Video recording URI for hyperlinks (<video_uri>):\n'
                printf '%s\n\n' "$video_uri"
            fi

            if [[ -s "$slides_block_file" ]]; then
                cat "$slides_block_file"
                printf '\n\n'
            fi

            printf '<lesson>\n'
            cat "$lesson_file"
            printf '\n</lesson>\n\n'

            if [[ -s "$slides_block_file" ]]; then
                cat <<PROMPT_SLIDES_EOF
Task: Turn the transcription into a complete, high-quality LaTeX book that preserves everything the professor said, rewritten in clear, grammatically correct language, with clickable hyperlinks to the course slides and video recording timestamps.

Use this EXACT, FIXED document structure and preamble:
\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage[a4paper, left=1.8cm, right=1.8cm, top=2.2cm, bottom=2.2cm]{geometry}
\usepackage{amsmath,amssymb,amsthm}
\usepackage{etoolbox}
\usepackage{parskip}
\usepackage{microtype}
\usepackage{xcolor}
\usepackage{tcolorbox}
\tcbuselibrary{skins,breakable}
\usepackage{graphicx}
\usepackage{adjustbox}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,positioning,shapes,calc,fit,backgrounds,trees,decorations.pathreplacing}
\usepackage[colorlinks=true, linkcolor=blue, urlcolor=teal]{hyperref}
\hypersetup{extension=}

% Predefined theorem environments:
\theoremstyle{definition}
\newtheorem{definition}{Definition}[chapter]
\newtheorem{example}{Example}[chapter]

\theoremstyle{plain}
\newtheorem{theorem}{Theorem}[chapter]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}
\newtheorem{corollary}[theorem]{Corollary}

\theoremstyle{remark}
\newtheorem*{remark}{Remark}
\newtheorem*{note}{Note}

% Predefined exam essential box (Red):
\newtcolorbox{examessential}[1][]{
  enhanced,
  colback=red!5!white,
  colframe=red!75!black,
  fonttitle=\bfseries,
  title={Exam Essential\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}

% Predefined summary box (Blue):
\newtcolorbox{summarybox}[1][]{
  enhanced,
  colback=blue!5!white,
  colframe=blue!75!black,
  fonttitle=\bfseries,
  title={Summary\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}

\title{\textbf{${course_tex}}\\\\[0.5em]\Large Lecture Notes: ${base_tex}}
\author{}
\date{}

\begin{document}

\frontmatter
\maketitle
\tableofcontents

\mainmatter

% Content chapters begin here: \chapter{...}

\end{document}

Rules:
1. STRICT DOCUMENT STRUCTURE:
   - Follow the exact fixed skeleton above.
   - NEVER create a custom \begin{titlepage} ... \end{titlepage}. Always use \maketitle.
   - Do NOT import, declare, or define any extra packages or environments in the preamble. Use ONLY the predefined environments above.

2. FIDELITY & COMPLETENESS:
   - Primary content: Use information in <lesson> as the authoritative record. Follow the chronological order of the lecture, structured into chapters (\chapter), sections (\section), and subsections (\subsection).
   - Do not summarize or skip anything. Keep every explanation, technical detail, formula, anecdote, joke, student question/answer, and piece of advice. Shorter is NOT better.
   - Slide Grounding: Use <relevant_slides> as the ground truth for technical terms, formulas, acronyms, and topic sequencing.

3. CLICKABLE REFERENCES:
   - Right below every \section and \subsection heading, insert clickable badges:
     * If matched in <relevant_slides>, copy the exact snippet provided:
       \noindent\href{<slide_link_target>}{\small\color{blue}\textbf{[Slide N: Title]}}\quad\href{<video_uri>}{\small\color{teal}\textbf{[Video MM:SS]}}\par\smallskip
     * If no slide matches:
       \noindent\href{<video_uri>}{\small\color{teal}\textbf{[Video MM:SS]}}\par\smallskip
     (Use the exact timestamp MM:SS from <lesson> where that section begins).

4. DEFINITIONS & HIGHLIGHTS:
   - For technical definitions: use \begin{definition}[Term Name] ... \end{definition}.
   - When the professor highlights exam requirements, study tips, or key rules: use \begin{examessential}[Topic] ... \end{examessential}.
   - For section summaries: use \begin{summarybox}[Topic] ... \end{summarybox}.
   - If a bracketed title contains commas or citations, wrap it in braces: e.g. \begin{definition}[{Machine Learning (Tom Mitchell, 1997)}].

5. SAFE FORMATTING & MACROS (CRITICAL):
   - NEVER wrap multiple paragraphs or blank lines inside \textbf{...} or \textit{...} (this breaks pdflatex with \text@command errors). \textbf and \textit must only be used on short inline phrases within a single paragraph. For block text or section intros, use standard paragraphs or \paragraph{Heading:}.
   - Never write excessively long single-line equations that overflow page margins; break long equations or pipelines with align* or split using \\.
   - Prefer standard LaTeX environments (itemize, enumerate, tabular, equation*) for structured information.
   - If using TikZ for diagrams, keep them simple and always wrap them in:
     \begin{center}\resizebox{\linewidth}{!}{\begin{tikzpicture} ... \end{tikzpicture}}\end{center}
     CRITICAL TikZ Rules:
     * NEVER use periods or decimal/fractional numbers in node names (e.g. NEVER write (h\y) when \y in {0.5, 1.5} because TikZ treats the dot as an anchor separator). Node names MUST be alphanumeric and integer-indexed (e.g. (h1), (h2)). When looping over float positions, use: \foreach \y [count=\k] in {0.5, 1.5, ...} \node (h\k) at (1.5, \y) {}; and reference (h\k).
     * Every node referenced in \draw or \path must be explicitly defined in that same tikzpicture.

6. OUTPUT:
   - Output ONLY compilable LaTeX code starting with \documentclass and ending with \end{document}.
   - No markdown code fences, no conversational commentary.
PROMPT_SLIDES_EOF
            else
                cat <<PROMPT_NORMAL_EOF
Task: Turn the transcription into a complete, high-quality LaTeX book that preserves everything the professor said, rewritten in clear, grammatically correct language, with clickable hyperlinks to video recording timestamps.

Use this EXACT, FIXED document structure and preamble:
\documentclass[11pt,a4paper,oneside]{book}
\usepackage[utf8]{inputenc}
\usepackage[a4paper, left=1.8cm, right=1.8cm, top=2.2cm, bottom=2.2cm]{geometry}
\usepackage{amsmath,amssymb,amsthm}
\usepackage{etoolbox}
\usepackage{parskip}
\usepackage{microtype}
\usepackage{xcolor}
\usepackage{tcolorbox}
\tcbuselibrary{skins,breakable}
\usepackage{graphicx}
\usepackage{adjustbox}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,positioning,shapes,calc,fit,backgrounds,trees,decorations.pathreplacing}
\usepackage[colorlinks=true, linkcolor=blue, urlcolor=teal]{hyperref}
\hypersetup{extension=}

% Predefined theorem environments:
\theoremstyle{definition}
\newtheorem{definition}{Definition}[chapter]
\newtheorem{example}{Example}[chapter]

\theoremstyle{plain}
\newtheorem{theorem}{Theorem}[chapter]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}
\newtheorem{corollary}[theorem]{Corollary}

\theoremstyle{remark}
\newtheorem*{remark}{Remark}
\newtheorem*{note}{Note}

% Predefined exam essential box (Red):
\newtcolorbox{examessential}[1][]{
  enhanced,
  colback=red!5!white,
  colframe=red!75!black,
  fonttitle=\bfseries,
  title={Exam Essential\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}

% Predefined summary box (Blue):
\newtcolorbox{summarybox}[1][]{
  enhanced,
  colback=blue!5!white,
  colframe=blue!75!black,
  fonttitle=\bfseries,
  title={Summary\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}

\title{\textbf{${course_tex}}\\\\[0.5em]\Large Lecture Notes: ${base_tex}}
\author{}
\date{}

\begin{document}

\frontmatter
\maketitle
\tableofcontents

\mainmatter

% Content chapters begin here: \chapter{...}

\end{document}

Rules:
1. STRICT DOCUMENT STRUCTURE:
   - Follow the exact fixed skeleton above.
   - NEVER create a custom \begin{titlepage} ... \end{titlepage}. Always use \maketitle.
   - Do NOT import, declare, or define any extra packages or environments in the preamble. Use ONLY the predefined environments above.

2. FIDELITY & COMPLETENESS:
   - Primary content: Use information in <lesson> as the authoritative record. Follow the chronological order of the lecture, structured into chapters (\chapter), sections (\section), and subsections (\subsection).
   - Do not summarize or skip anything. Keep every explanation, technical detail, formula, anecdote, joke, student question/answer, and piece of advice. Shorter is NOT better.

3. CLICKABLE REFERENCES:
   - Right below every \section and \subsection heading, insert the clickable video reference badge:
     \noindent\href{<video_uri>}{\small\color{teal}\textbf{[Video MM:SS]}}\par\smallskip
     (Use the exact timestamp MM:SS from <lesson> where that section begins).

4. DEFINITIONS & HIGHLIGHTS:
   - For technical definitions: use \begin{definition}[Term Name] ... \end{definition}.
   - When the professor highlights exam requirements, study tips, or key rules: use \begin{examessential}[Topic] ... \end{examessential}.
   - For section summaries: use \begin{summarybox}[Topic] ... \end{summarybox}.
   - If a bracketed title contains commas or citations, wrap it in braces: e.g. \begin{definition}[{Machine Learning (Tom Mitchell, 1997)}].

5. SAFE FORMATTING & MACROS (CRITICAL):
   - NEVER wrap multiple paragraphs or blank lines inside \textbf{...} or \textit{...} (this breaks pdflatex with \text@command errors). \textbf and \textit must only be used on short inline phrases within a single paragraph. For block text or section intros, use standard paragraphs or \paragraph{Heading:}.
   - Never write excessively long single-line equations that overflow page margins; break long equations or pipelines with align* or split using \\.
   - Prefer standard LaTeX environments (itemize, enumerate, tabular, equation*) for structured information.
   - If using TikZ for diagrams, keep them simple and always wrap them in:
     \begin{center}\resizebox{\linewidth}{!}{\begin{tikzpicture} ... \end{tikzpicture}}\end{center}
     CRITICAL TikZ Rules:
     * NEVER use periods or decimal/fractional numbers in node names (e.g. NEVER write (h\y) when \y in {0.5, 1.5} because TikZ treats the dot as an anchor separator). Node names MUST be alphanumeric and integer-indexed (e.g. (h1), (h2)). When looping over float positions, use: \foreach \y [count=\k] in {0.5, 1.5, ...} \node (h\k) at (1.5, \y) {}; and reference (h\k).
     * Every node referenced in \draw or \path must be explicitly defined in that same tikzpicture.

6. OUTPUT:
   - Output ONLY compilable LaTeX code starting with \documentclass and ending with \end{document}.
   - No markdown code fences, no conversational commentary.
PROMPT_NORMAL_EOF
            fi
        } > "$prompt_file"
    fi

    if [[ "$SKIP_LATEX" -eq 1 ]]; then
        echo "[$base] >>> Skipping LaTeX generation & PDF compilation (--skip-latex)."
        return 0
    fi

    # 4. Generate LaTeX with the configured LLM CLI
    if [[ "$FORCE_LATEX" -eq 0 ]] && is_up_to_date "$tex" "$prompt_file"; then
        echo "[$base] >>> [4/5] LaTeX source up-to-date (cached), skipping ${LLM_TOOL} generation."
    else
        echo "[$base] >>> [4/5] Generating LaTeX with ${LLM_TOOL}..."
        local raw
        raw="$("$LLM_BIN" --run < "$prompt_file")"

        printf '%s\n' "$raw" \
            | sed -E '/^[[:space:]]*```[a-zA-Z]*[[:space:]]*$/d' \
            | awk '/\\documentclass/{p=1} p{print} /\\end\{document\}/{if(p) exit}' \
            > "$tex"

        if [[ ! -s "$tex" ]]; then
            echo "[$base] Warning: no \\documentclass found, saving raw output instead." >&2
            printf '%s\n' "$raw" > "$tex"
        fi
    fi

    # 5. Compile and validate PDF (with self-correction loop)
    if [[ "$FORCE_LATEX" -eq 0 ]] && is_up_to_date "$final_pdf" "$tex" "$VALIDATOR_BIN"; then
        echo "[$base] >>> [5/5] Final PDF up-to-date (cached), skipping compilation."
        echo "[$base] Done: $final_pdf"
    else
        echo "[$base] >>> [5/5] Compiling and validating PDF..."
        if [[ -x "$VALIDATOR_BIN" ]]; then
            "$VALIDATOR_BIN" \
                --tex "$tex" \
                --gen-dir "$video_gen_dir" \
                --dest-pdf "$final_pdf" \
                --prompt "$prompt_file" \
                --slides-dir-name "$slides_dir_name" \
                --dest-dir "$dest_dir" \
                --max-retries 2
        else
            rm -f "${video_gen_dir}/${base}.pdf" "$final_pdf"
            pdflatex -interaction=nonstopmode -output-directory="$video_gen_dir" "$tex" >/dev/null || true
            pdflatex -interaction=nonstopmode -output-directory="$video_gen_dir" "$tex" >/dev/null || true
            if [[ -f "${video_gen_dir}/${base}.pdf" ]]; then
                mv -f "${video_gen_dir}/${base}.pdf" "$final_pdf"
                echo "[$base] Done: $final_pdf"
            else
                echo "[$base] Error: PDF generation failed." >&2
                exit 1
            fi
        fi
    fi
}

total=${#INPUT_FILES[@]}
idx=0
succeeded=()
failed=()

for video in "${INPUT_FILES[@]}"; do
    idx=$((idx + 1))
    filename="$(basename "$video")"
    base="${filename%.*}"

    # Ensure input video file is readable and strip macOS quarantine flags
    chmod a+rX "$video" 2>/dev/null || true
    xattr -d com.apple.quarantine "$video" 2>/dev/null || true

    if (( total > 1 )); then
        echo ""
        echo "============================================================"
        echo "Processing [$idx/$total]: $video"
        echo "============================================================"
    fi

    # Run ffmpeg & Whisper (saving outputs into GEN_DIR)
    set +e
    (
        set -euo pipefail
        process_transcription "$video" "$GEN_DIR" "$MODEL_PATH" "$base"
    )
    status=$?
    set -e

    if [[ $status -eq 130 ]]; then
        echo "Interrupted by user." >&2
        exit 130
    elif [[ $status -ne 0 ]]; then
        echo "Error: Transcription failed for '$video' (exit code: $status)" >&2
        failed+=("$video")
        continue
    fi

    # Transcription succeeded!
    if (( PIPELINED == 1 && total > 1 )); then
        echo "[$base] >>> Whisper finished. Handoff to LaTeX/PDF generation in background."
        (
            set -euo pipefail
            process_post_whisper "$COURSE" "$DEST_DIR" "$GEN_DIR" "$base" "$SLIDES_INDEX" "$video"
        ) &
        bg_pids+=("$!")
        bg_videos+=("$video")
        bg_bases+=("$base")
    else
        set +e
        (
            set -euo pipefail
            process_post_whisper "$COURSE" "$DEST_DIR" "$GEN_DIR" "$base" "$SLIDES_INDEX" "$video"
        )
        post_status=$?
        set -e
        if [[ $post_status -eq 130 ]]; then
            echo "Interrupted by user." >&2
            exit 130
        elif [[ $post_status -eq 0 ]]; then
            succeeded+=("$video")
        else
            echo "Error: Post-transcription failed for '$video' (exit code: $post_status)" >&2
            failed+=("$video")
        fi
    fi
done

# Wait for background post-whisper jobs if running pipelined
if [[ ${#bg_pids[@]} -gt 0 ]]; then
    echo ""
    echo "============================================================"
    echo "All Whisper transcriptions finished."
    echo "Waiting for remaining LaTeX / PDF generation jobs to finish..."
    echo "============================================================"
    for i in "${!bg_pids[@]}"; do
        pid="${bg_pids[$i]}"
        video="${bg_videos[$i]}"
        base="${bg_bases[$i]}"
        set +e
        wait "$pid"
        st=$?
        set -e
        if [[ $st -eq 0 ]]; then
            succeeded+=("$video")
        else
            echo "Error: LaTeX/PDF generation failed for '$video' (exit code: $st)" >&2
            failed+=("$video")
        fi
    done
fi

if (( total > 1 )); then
    echo ""
    echo "============================================================"
    echo "Batch Summary:"
    echo "  Total videos: $total"
    echo "  Succeeded:    ${#succeeded[@]}"
    echo "  Failed:       ${#failed[@]}"
    if (( ${#failed[@]} > 0 )); then
        echo "  Failed files:"
        for f in "${failed[@]}"; do
            echo "    - $f"
        done
        echo "============================================================"
        exit 1
    fi
    echo "============================================================"
elif (( ${#failed[@]} > 0 )); then
    exit 1
fi
