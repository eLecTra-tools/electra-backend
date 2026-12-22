#!/bin/bash
# slide_matcher.sh / slide_matcher.py - Match lecture transcript against course slide catalog
# Usage:
#   python3 slide_matcher.py --index <slides_index.json> --transcript <transcript.txt> [options]

""":"
PYTHON_BIN=""
for p in ${ELECTRA_PYTHON:+"$ELECTRA_PYTHON"} /usr/bin/python3 /opt/homebrew/bin/python3 python3; do
    if command -v "$p" >/dev/null 2>&1; then
        PYTHON_BIN="$p"
        break
    fi
done
exec "$PYTHON_BIN" "$0" "$@"
"""

import sys, os, json, re, math, argparse, subprocess
from collections import Counter
from llm_config import run_llm

STOPWORDS = set("""
a about above after again against all am an and any are aren't as at be because been before
being below between both but by can can't cannot could couldn't did didn't do does doesn't
doing don't down during each few for from further had hadn't has hasn't have haven't having
he he'd he'll he's her here here's hers herself him himself his how how's i i'd i'll i'm i've
if in into is isn't it it's its itself let's me more most mustn't my myself no nor not of off
on once only or other ought our ours ourselves out over own same shan't she she'd she'll she's
should shouldn't so some such than that that's the their theirs them themselves then there
there's these they they'd they'll they're they've this those through to too under until up
very was wasn't we we'd we'll we're we've were weren't what what's when when's where where's
which while who who's whom why why's with won't would wouldn't you you'd you'll you're you've
your yours yourself yourselves okay ok so right now well today also like just then lecture
professor class see look say said one two first second going talk talking discussed
""".split())

def tokenize(text):
    words = re.findall(r'[a-zA-Z0-9_\-\$]{3,}', text.lower())
    return [w for w in words if w not in STOPWORDS]

def match_slice_local(index_data, transcript_text):
    toc = index_data.get("toc", [])
    decks = index_data.get("decks", [])
    if not toc:
        return None, None

    tokens = tokenize(transcript_text)
    if len(tokens) < 10:
        return 1, len(toc)

    # Build slide tokens
    slide_tokens = {}
    for d in decks:
        for s in d.get("slides", []):
            g = s["global_index"]
            t_toks = tokenize(s.get("title", ""))
            c_toks = tokenize(s.get("content", ""))
            slide_tokens[g] = Counter(t_toks * 3 + c_toks)

    # Document frequency for IDF
    df = Counter()
    for g, c in slide_tokens.items():
        for w in c:
            df[w] += 1

    total_slides = len(slide_tokens)
    def idf(w):
        return math.log(1.0 + total_slides / (1.0 + df.get(w, 0)))

    # Divide transcript into 5 time windows
    num_windows = 5
    win_len = max(20, len(tokens) // num_windows)
    window_slides = []

    for w_i in range(num_windows):
        start_w = w_i * win_len
        end_w = min(len(tokens), (w_i + 1) * win_len) if w_i < num_windows - 1 else len(tokens)
        win_tokens = Counter(tokens[start_w:end_w])

        best_g = None
        best_score = -1.0
        for g, s_counter in slide_tokens.items():
            score = sum(win_tokens[w] * count * idf(w) for w, count in s_counter.items())
            if score > best_score:
                best_score = score
                best_g = g
        window_slides.append((best_g, best_score))

    # Candidate start from first 2 windows
    first_candidates = [g for g, sc in window_slides[:2] if sc > 0 and g is not None]
    start_g = min(first_candidates) if first_candidates else 1

    # Candidate end from last 2 windows
    last_candidates = [g for g, sc in window_slides[-2:] if sc > 0 and g is not None]
    end_g = max(last_candidates) if last_candidates else len(toc)

    if end_g < start_g:
        end_g = min(len(toc), start_g + 15)

    return start_g, end_g

def try_llm_refinement(index_data, transcript_text, start_g, end_g):
    """Optionally query the configured LLM CLI to verify or refine the boundary."""
    toc = index_data.get("toc", [])
    if not toc:
        return start_g, end_g

    # Create a compact window of candidate slides around the local guess (+- 5 slides)
    cand_start = max(1, start_g - 5)
    cand_end = min(len(toc), end_g + 5)
    
    cand_lines = []
    for s_idx in range(cand_start, cand_end + 1):
        item = toc[s_idx - 1]
        cand_lines.append(f"[{item['global_index']}] {item['deck']} #{item['slide_number']}: {item['title']}")
    cand_str = "\n".join(cand_lines)

    words = transcript_text.split()
    head_text = " ".join(words[:800])
    tail_text = " ".join(words[-800:]) if len(words) > 800 else ""

    prompt = f"""You are aligning a lecture transcript with course slides.

Candidate slide range:
<slides>
{cand_str}
</slides>

Beginning of lecture:
<start>
{head_text}
</start>

End of lecture:
<end>
{tail_text}
</end>

Identify the exact starting and ending global slide index for today's lecture.
Respond ONLY with JSON: {{"start": <int>, "end": <int>}}
"""
    try:
        res = run_llm(prompt, timeout=15)
        if res.returncode == 0:
            match = re.search(r'\{[^{}]*"start"\s*:\s*(\d+)[^{}]*"end"\s*:\s*(\d+)[^{}]*\}', res.stdout)
            if match:
                s = int(match.group(1))
                e = int(match.group(2))
                if 1 <= s <= e <= len(toc):
                    return s, e
    except Exception:
        pass

    return start_g, end_g

def escape_latex(text):
    rep = {
        '\\': r'\textbackslash{}',
        '&': r'\&',
        '%': r'\%',
        '$': r'\$',
        '#': r'\#',
        '_': r'\_',
        '{': r'\{',
        '}': r'\}',
        '~': r'\textasciitilde{}',
        '^': r'\textasciicircum{}'
    }
    return "".join(rep.get(ch, ch) for ch in text)

def load_link_map(index_path):
    """Web addresses of the decks, from '.links.tsv' next to the index: '<rel path>\t<URL>' lines.
    eLecTra writes it when the course's documents are fetched on demand: the notes then link to
    the document online (WeBeep) instead of a temporary copy."""
    links = {}
    path = os.path.join(os.path.dirname(os.path.abspath(index_path)), ".links.tsv")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) == 2 and parts[0] and parts[1].startswith(("http://", "https://")):
                    links[parts[0]] = parts[1]
    except OSError:
        pass
    return links

def latex_url(url):
    """A URL as \\href's argument, safe even inside other commands."""
    return url.replace("\\", "/").replace("%", "\\%").replace("&", "\\&").replace("#", "\\#")

def format_relevant_slides(index_data, start_g, end_g, dest_dir=None, link_map=None):
    decks = index_data.get("decks", [])
    selected_slides = []
    deck_path_map = {}
    deck_url_map = {}
    for d in decks:
        deck_path_map[d.get("filename")] = d.get("path")
        if link_map and d.get("rel_path") in link_map:
            deck_url_map[d.get("filename")] = link_map[d.get("rel_path")]
        for s in d.get("slides", []):
            if start_g <= s["global_index"] <= end_g:
                selected_slides.append(s)

    lines = ["<relevant_slides>"]
    for s in selected_slides:
        title = s.get("title", f"Slide {s['slide_number']}")
        content = s.get("content", "").strip()
        deck_filename = s.get("deck", "")
        deck_full_path = deck_path_map.get(deck_filename, "")

        # Compute clickable link target (absolute file:// URI with #page=N for direct page navigation)
        slide_page = s.get('slide_number', 1)
        if deck_filename in deck_url_map:
            link_target = f"{latex_url(deck_url_map[deck_filename])}#page={slide_page}"
        elif deck_full_path:
            abs_deck = os.path.abspath(deck_full_path)
            link_target = f"file://{abs_deck}#page={slide_page}"
        elif dest_dir:
            abs_deck = os.path.abspath(os.path.join(dest_dir, deck_filename))
            link_target = f"file://{abs_deck}#page={slide_page}"
        else:
            link_target = f"file://{os.path.abspath(deck_filename)}#page={slide_page}"

        escaped_title = escape_latex(title)
        latex_snippet = (
            r"\noindent\href{" + link_target + r"}"
            r"{\small\color{blue}\textbf{[Slide " + str(s['slide_number']) + r": " + escaped_title + r"]}}\par\smallskip"
        )

        lines.append(f"[Slide {deck_filename} #{s['slide_number']}: {title}]")
        lines.append(f"Link target: {link_target}")
        lines.append(f"LaTeX reference snippet: {latex_snippet}")
        if content:
            lines.append(content)
        lines.append("")
    lines.append("</relevant_slides>")
    return "\n".join(lines), selected_slides

def main():
    parser = argparse.ArgumentParser(description="Match lecture transcript to course slides")
    parser.add_argument("--index", required=True, help="Path to slides_index.json")
    parser.add_argument("--transcript", required=True, help="Path to lecture transcript .txt")
    parser.add_argument("--dest-dir", help="Path to destination directory (to construct relative slide links)")
    parser.add_argument("--output", help="Path to output formatted relevant_slides.txt")
    parser.add_argument("--json-output", help="Path to output match metadata JSON")
    parser.add_argument("--no-llm", action="store_true", help="Disable LLM refinement and use local matcher only")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress logging")
    args = parser.parse_args()

    if not os.path.exists(args.index):
        print(f"Error: index file '{args.index}' not found", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(args.transcript):
        print(f"Error: transcript file '{args.transcript}' not found", file=sys.stderr)
        sys.exit(1)

    with open(args.index, "r", encoding="utf-8") as f:
        index_data = json.load(f)

    with open(args.transcript, "r", encoding="utf-8", errors="replace") as f:
        transcript_text = f.read()

    start_g, end_g = match_slice_local(index_data, transcript_text)

    if start_g is None or end_g is None:
        if not args.quiet:
            print("[slide_matcher] No matching slides found in index.")
        if args.output:
            os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
            with open(args.output, "w", encoding="utf-8") as f:
                f.write("")
        if args.json_output:
            os.makedirs(os.path.dirname(os.path.abspath(args.json_output)), exist_ok=True)
            with open(args.json_output, "w", encoding="utf-8") as f:
                json.dump({"slide_count": 0, "matched": False}, f, indent=2)
        sys.exit(0)

    if not args.no_llm:
        start_g, end_g = try_llm_refinement(index_data, transcript_text, start_g, end_g)

    formatted_text, selected = format_relevant_slides(index_data, start_g, end_g, args.dest_dir, load_link_map(args.index))

    toc = index_data.get("toc", [])
    start_info = toc[start_g - 1] if 1 <= start_g <= len(toc) else {}
    end_info = toc[end_g - 1] if 1 <= end_g <= len(toc) else {}

    match_meta = {
        "start_global_index": start_g,
        "end_global_index": end_g,
        "start_deck": start_info.get("deck"),
        "start_slide": start_info.get("slide_number"),
        "start_title": start_info.get("title"),
        "end_deck": end_info.get("deck"),
        "end_slide": end_info.get("slide_number"),
        "end_title": end_info.get("title"),
        "slide_count": len(selected)
    }

    if not args.quiet:
        print(f"[slide_matcher] Matched {len(selected)} slides: "
              f"'{start_info.get('deck')}' #{start_info.get('slide_number')} -> "
              f"'{end_info.get('deck')}' #{end_info.get('slide_number')}")

    if args.output:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(formatted_text + "\n")

    if args.json_output:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_output)), exist_ok=True)
        with open(args.json_output, "w", encoding="utf-8") as f:
            json.dump(match_meta, f, indent=2, ensure_ascii=False)

    if not args.output:
        print(formatted_text)

if __name__ == "__main__":
    main()
