#!/bin/bash
# slide_indexer.sh - Index PDF slide decks with smart cache reuse and invalidation
#
# Usage:
#   ./slide_indexer.sh [options] <slides-dir>
#
# Options:
#   -o, --output <file>    Path to output index JSON (default: <slides-dir>/.slides_index.json)
#   -f, --force            Force rebuild even if cache is fresh
#   -v, --verbose          Print detailed slide extraction output
#   -q, --quiet            Suppress non-error messages
#   -h, --help             Show this help message

set -euo pipefail

usage() {
    cat <<'EOF'
Usage:
  ./slide_indexer.sh [options] <slides-dir>

Options:
  -o, --output <file>    Path to output index file (default: <slides-dir>/.slides_index.json).
  -f, --force            Force re-indexing even if cache is up to date.
  -v, --verbose          Show detailed extraction progress per slide.
  -q, --quiet            Suppress non-error messages.
  -h, --help             Show this help message.

Cache Logic:
  - Cache reuse: If a valid index exists and no slide PDF has changed, the index is loaded instantly.
  - Smart invalidation: Automatically rebuilds if a PDF was added, removed, or modified.

Examples:
  ./slide_indexer.sh /path/to/slides
  ./slide_indexer.sh -o out/generated/slides_index.json /path/to/slides
  ./slide_indexer.sh -f /path/to/slides
EOF
    exit "${1:-0}"
}

OUTPUT_FILE=""
FORCE=0
VERBOSE=0
QUIET=0
SLIDES_DIR=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        -o|--output)
            [[ $# -lt 2 ]] && { echo "Error: $1 requires a file path" >&2; exit 1; }
            OUTPUT_FILE="$2"
            shift 2
            ;;
        --output=*)
            OUTPUT_FILE="${1#*=}"
            shift
            ;;
        -f|--force)
            FORCE=1
            shift
            ;;
        -v|--verbose)
            VERBOSE=1
            shift
            ;;
        -q|--quiet)
            QUIET=1
            shift
            ;;
        -h|--help)
            usage 0
            ;;
        -*)
            echo "Error: unknown option '$1'" >&2
            usage 1
            ;;
        *)
            if [[ -z "$SLIDES_DIR" ]]; then
                SLIDES_DIR="$1"
            else
                echo "Error: unexpected extra argument '$1'" >&2
                usage 1
            fi
            shift
            ;;
    esac
done

if [[ -z "$SLIDES_DIR" ]]; then
    echo "Error: slides directory not specified" >&2
    usage 1
fi

if [[ ! -d "$SLIDES_DIR" ]]; then
    echo "Error: directory '$SLIDES_DIR' does not exist" >&2
    exit 1
fi

# Locate Ghostscript and Python 3
command -v gs >/dev/null 2>&1 || { echo "Error: 'gs' (Ghostscript) not found in PATH" >&2; exit 1; }

PYTHON_BIN=""
for p in ${ELECTRA_PYTHON:+"$ELECTRA_PYTHON"} /usr/bin/python3 /opt/homebrew/bin/python3 python3; do
    if command -v "$p" >/dev/null 2>&1; then
        PYTHON_BIN="$p"
        break
    fi
done

if [[ -z "$PYTHON_BIN" ]]; then
    echo "Error: python3 not found in PATH" >&2
    exit 1
fi

if [[ -z "$OUTPUT_FILE" ]]; then
    OUTPUT_FILE="${SLIDES_DIR%/}/.slides_index.json"
fi

"$PYTHON_BIN" - "$SLIDES_DIR" "$OUTPUT_FILE" "$FORCE" "$VERBOSE" "$QUIET" << 'PY_EOF'
import sys, os, json, re, tempfile, subprocess, time

slides_dir = os.path.abspath(sys.argv[1])
output_file = os.path.abspath(sys.argv[2])
force = sys.argv[3] == "1"
verbose = sys.argv[4] == "1"
quiet = sys.argv[5] == "1"

def log(msg):
    if not quiet:
        print(f"[slide_indexer] {msg}")

def natural_sort_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]

def find_pdf_files(s_dir):
    pdfs = []
    for root, _, files in os.walk(s_dir):
        for f in files:
            if f.lower().endswith(".pdf") and not f.startswith("."):
                pdfs.append(os.path.join(root, f))
    return sorted(pdfs, key=lambda p: natural_sort_key(os.path.basename(p)))

pdfs = find_pdf_files(slides_dir)
if not pdfs:
    print(f"Error: no PDF slide decks found in '{slides_dir}'", file=sys.stderr)
    sys.exit(1)

def check_cache_validity():
    if force:
        return False, "Forced rebuild requested"
    if not os.path.exists(output_file):
        return False, "Cache does not exist"
    try:
        with open(output_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return False, f"Cache file corrupted or unreadable ({e})"

    if not isinstance(data, dict) or "decks" not in data or "metadata" not in data:
        return False, "Cache format is outdated or invalid"

    cached_files = data.get("metadata", {}).get("files", {})
    current_files = {os.path.relpath(p, slides_dir): os.path.getmtime(p) for p in pdfs}

    if set(cached_files.keys()) != set(current_files.keys()):
        added = set(current_files.keys()) - set(cached_files.keys())
        removed = set(cached_files.keys()) - set(current_files.keys())
        details = []
        if added:
            details.append(f"added {len(added)}")
        if removed:
            details.append(f"removed {len(removed)}")
        return False, f"Slide deck files changed ({', '.join(details)})"

    cache_mtime = os.path.getmtime(output_file)
    for rel_path, mtime in current_files.items():
        cached_mtime = cached_files.get(rel_path, 0)
        if mtime > cached_mtime or mtime > cache_mtime:
            return False, f"'{rel_path}' was modified"

    return True, data

cache_valid, cache_result = check_cache_validity()

if cache_valid:
    total_slides = cache_result.get("metadata", {}).get("total_slides", 0)
    total_decks = cache_result.get("metadata", {}).get("total_decks", len(pdfs))
    log(f"Cache is up to date: {output_file} ({total_slides} slides across {total_decks} decks)")
    sys.exit(0)

reason = cache_result
log(f"Indexing slides in '{slides_dir}' ({reason})...")

decks_data = []
all_toc = []
global_slide_idx = 0
files_metadata = {}

for idx, pdf_path in enumerate(pdfs, 1):
    rel_path = os.path.relpath(pdf_path, slides_dir)
    filename = os.path.basename(pdf_path)
    file_mtime = os.path.getmtime(pdf_path)
    files_metadata[rel_path] = file_mtime

    log(f"  [{idx}/{len(pdfs)}] Extracting: {filename}...")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_pattern = os.path.join(tmpdir, "page_%04d.txt")
        cmd = [
            "gs",
            "-dBATCH",
            "-dNOPAUSE",
            "-sDEVICE=txtwrite",
            f"-sOutputFile={out_pattern}",
            pdf_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            print(f"Warning: gs error extracting {filename}: {res.stderr.strip()}", file=sys.stderr)

        page_files = sorted(
            [os.path.join(tmpdir, f) for f in os.listdir(tmpdir) if f.startswith("page_") and f.endswith(".txt")]
        )

        deck_slides = []
        for p_idx, p_file in enumerate(page_files, 1):
            global_slide_idx += 1
            try:
                with open(p_file, "r", encoding="utf-8", errors="replace") as pf:
                    raw_text = pf.read()
            except Exception:
                raw_text = ""

            lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
            if lines:
                title = lines[0]
                content = "\n".join(lines[1:]) if len(lines) > 1 else ""
            else:
                title = f"Slide {p_idx}"
                content = ""

            slide_entry = {
                "deck": filename,
                "deck_rel_path": rel_path,
                "slide_number": p_idx,
                "global_index": global_slide_idx,
                "title": title,
                "content": content
            }
            deck_slides.append(slide_entry)

            all_toc.append({
                "global_index": global_slide_idx,
                "deck": filename,
                "slide_number": p_idx,
                "title": title
            })

            if verbose:
                log(f"      Slide {p_idx}: {title[:60]}")

        deck_entry = {
            "filename": filename,
            "rel_path": rel_path,
            "path": pdf_path,
            "mtime": file_mtime,
            "slide_count": len(deck_slides),
            "slides": deck_slides
        }
        decks_data.append(deck_entry)

index_payload = {
    "version": 1,
    "metadata": {
        "slides_dir": slides_dir,
        "indexed_at": int(time.time()),
        "total_decks": len(decks_data),
        "total_slides": global_slide_idx,
        "files": files_metadata
    },
    "decks": decks_data,
    "toc": all_toc
}

out_dir = os.path.dirname(output_file)
if out_dir:
    os.makedirs(out_dir, exist_ok=True)

tmp_out = f"{output_file}.tmp.{os.getpid()}"
with open(tmp_out, "w", encoding="utf-8") as f:
    json.dump(index_payload, f, indent=2, ensure_ascii=False)
os.replace(tmp_out, output_file)

log(f"Successfully indexed {global_slide_idx} slides across {len(decks_data)} decks -> {output_file}")
PY_EOF
