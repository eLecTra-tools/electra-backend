#!/bin/bash
# latex_validator.sh / latex_validator.py - Validate and compile LaTeX with self-correction loop
# Usage:
#   latex_validator.py --tex <file.tex> --gen-dir <dir> [--dest-pdf <dest.pdf>] [--prompt <prompt.txt>] [--max-retries 2]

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

import sys, os, re, argparse, subprocess, shutil
from llm_config import run_llm

def parse_vtt_to_timed_text(vtt_path, out_path):
    """Convert WebVTT file to a clean timestamped transcript: [MM:SS] text..."""
    if not os.path.isfile(vtt_path):
        return False
    with open(vtt_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    lines = content.splitlines()
    timed_segments = []
    time_pattern = re.compile(r'(\d{2}:)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(\d{2}:)?(\d{2}):(\d{2})\.(\d{3})')

    current_time = None
    current_text = []

    for line in lines:
        line = line.strip()
        if not line or line == "WEBVTT" or line.startswith("NOTE"):
            continue
        m = time_pattern.search(line)
        if m:
            if current_time and current_text:
                timed_segments.append(f"[{current_time}] {' '.join(current_text)}")
                current_text = []
            h = m.group(1).rstrip(":") if m.group(1) else ""
            m_str = m.group(2)
            s_str = m.group(3)
            if h and int(h) > 0:
                current_time = f"{int(h):02d}:{m_str}:{s_str}"
            else:
                current_time = f"{m_str}:{s_str}"
        elif current_time:
            # Strip cues like <c> </c>
            clean_line = re.sub(r'<[^>]+>', '', line)
            if clean_line:
                current_text.append(clean_line)

    if current_time and current_text:
        timed_segments.append(f"[{current_time}] {' '.join(current_text)}")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(timed_segments) + "\n")
    return True

def fix_tikz_calc_positioning(text):
    """Auto-repair invalid TikZ positioning syntax like: below=1.8cm of $(A!0.5!B)$
    TikZ positioning 'of' only accepts node or coordinate names, not calc expressions.
    This replaces it with an explicit coordinate definition and references that coordinate.
    """
    pattern = re.compile(r'((?:below|above|left|right)(?:=[^,\]]*)?)\s+of\s+\$\(?([a-zA-Z0-9_]+)!([0-9.]+)!([a-zA-Z0-9_]+)\)?\$')

    matches = list(pattern.finditer(text))
    if not matches:
        return text

    # Insert coordinates before each match (working in reverse order to keep indices valid)
    for m in reversed(matches):
        nodeA = m.group(2)
        factor = m.group(3)
        nodeB = m.group(4)
        coord_name = f"{nodeA}_{nodeB}_mid"
        coord_def = f"\\path ($({nodeA})!{factor}!({nodeB})$) coordinate ({coord_name});\n    "
        line_start = text.rfind("\n", 0, m.start())
        if line_start != -1:
            text = text[:line_start+1] + "    " + coord_def + text[line_start+1:]

    # Replace the 'of $(...)' with 'of coord_name'
    text = pattern.sub(lambda m: f"{m.group(1)} of {m.group(2)}_{m.group(4)}_mid", text)
    return text

def fix_tikz_decimal_node_loops(text):
    r"""Auto-repair invalid TikZ loops using decimal coordinates as node names:
    \foreach \y in {0.5,1.5,2.5,3.5} \node (h\y) ...
    In TikZ, node names cannot contain dots because '.' is the anchor separator.
    (h0.5) is interpreted as node 'h0' with anchor '5', causing '! Package pgf Error: No shape named `h0' is known.'
    This converts decimal loops to:
    \foreach \y [count=\yidx] in {0.5,1.5,2.5,3.5} \node (h\yidx) ...
    and updates any subsequent connection loops iterating over the same floats.
    """
    def repl_loop(m):
        full_match = m.group(0)
        opt1 = m.group(1) or ''
        var = m.group(2)
        opt2 = m.group(3) or ''
        items = m.group(4)
        body = m.group(5)

        if re.search(r'\d+\.\d+', items):
            pattern_str = r'\(([a-zA-Z0-9_-]*)\\' + var + r'(?![a-zA-Z])([a-zA-Z0-9_-]*)\)'
            node_pattern = re.compile(pattern_str)
            if node_pattern.search(body):
                idx_var = var + 'idx'
                combined_opts = (opt1 + ' ' + opt2).strip()
                if 'count=' not in combined_opts:
                    new_opt = f'[count=\\{idx_var}]'
                else:
                    new_opt = f'[{combined_opts}]' if combined_opts else ''

                new_body = node_pattern.sub(r'(\1\\' + idx_var + r'\2)', body)
                return f'\\foreach \\{var} {new_opt} in {{{items}}}{new_body}'
        return full_match

    loop_regex = re.compile(
        r'\\foreach\s*(?:\[([^\]]*)\])?\s*\\([a-zA-Z]+)\s*(?:\[([^\]]*)\])?\s*in\s*\{([^}]+)\}((?:(?!\\foreach)[^;{}]|(?:\{[^{}]*\}))*;|(?:(?!\\foreach)[^{}]|\{[^{}]*\})*)',
        re.DOTALL
    )
    prev = None
    curr = text
    for _ in range(5):
        if prev == curr:
            break
        prev = curr
        curr = loop_regex.sub(repl_loop, curr)
    return curr

def fix_missing_tikz_nodes(tikz_block, missing_names):
    r"""Define missing dummy coordinates in a TikZ diagram so pdflatex does not crash with
    '! Package pgf Error: No shape named `...' is known.'
    """
    if not missing_names:
        return tikz_block
    seen = set()
    unique_names = [n for n in missing_names if not (n in seen or seen.add(n))]
    coords = "\n".join([f"  \\coordinate ({name}) at (0,0);" for name in unique_names])
    return re.sub(
        r'(\\begin\{tikzpicture\}(?:\[[^\]]*\])?)',
        lambda m: m.group(1) + '\n' + coords,
        tikz_block,
        count=1
    )

def fix_tcolorbox_options(tex_content):
    """Auto-repair invalid tcolorbox option syntax, such as bare titles with commas:
    \begin{tcolorbox}[title=Definition: Machine Learning (Tom Mitchell, 1997)]
    pgfkeys splits on the comma unless title value is wrapped in braces {title={...}}.
    Also wraps bare titles where author omitted 'title=' completely:
    \begin{tcolorbox}[Definition: Machine Learning (Tom Mitchell, 1997)] -> [title={...}]
    For custom boxes like examessential where [1][] is the title argument, strips any
    redundant 'title=' to avoid 'Exam Essential: title={...}'.
    """
    known_flags = r"enhanced|breakable|center\s+title|drop\s+shadow|sharp\s+corners|boxrule"
    flag_set = {"enhanced", "breakable", "skins", "raster", "fit", "blank", "empty"}

    def fix_bracket(m):
        env_name = m.group(1)
        bracket = m.group(2)
        stripped = bracket.strip()

        # For custom macro boxes (examessential, summarybox, etc.) where arg #1 is subtitle
        if env_name != "tcolorbox":
            tm = re.match(r"^title\s*=\s*\{?([\s\S]*?)\}?$", stripped)
            if tm:
                stripped = tm.group(1).strip()
            # If stripped contains comma, wrap in braces for LaTeX optional argument safety
            if "," in stripped and not (stripped.startswith("{") and stripped.endswith("}")):
                stripped = f"{{{stripped}}}"
            return f"\\begin{{{env_name}}}[{stripped}]"

        # Standard tcolorbox handling
        stripped_keys = {k.strip() for k in stripped.split(",")} if stripped else set()
        if "=" not in stripped and stripped and not stripped_keys.issubset(flag_set):
            return f"\\begin{{{env_name}}}[title={{{stripped}}}]"

        if re.search(r"\btitle=", bracket):
            def repl(tm):
                val = tm.group(1).strip()
                if not (val.startswith("{") and val.endswith("}")):
                    return tm.group(0).replace(tm.group(1), f"{{{val}}}", 1)
                return tm.group(0)

            next_option = r"(?:,\s*(?:[a-zA-Z0-9_ -]+\s*=|" + known_flags + r"\b)|$)"
            pattern = re.compile(r"\btitle=([^{][^\]]*?)" + next_option, re.DOTALL)
            bracket = pattern.sub(repl, bracket)

        return f"\\begin{{{env_name}}}[{bracket}]"

    # Match \begin{tcolorbox}[...] and \begin{examessential}[...] and other box environments
    tex_content = re.sub(r"\\begin\{(tcolorbox|examessential|[a-zA-Z0-9_]*box[a-zA-Z0-9_]*)\}\[([\s\S]*?)\]", fix_bracket, tex_content)
    return tex_content

PLAYER_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Lecture Video Player</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            background-color: #0f172a;
            color: #f8fafc;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            padding: 20px;
        }
        .container {
            width: 100%;
            max-width: 1100px;
            background: #1e293b;
            border-radius: 12px;
            overflow: hidden;
            box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.5), 0 8px 10px -6px rgba(0, 0, 0, 0.5);
        }
        .header {
            padding: 16px 24px;
            background: #0f172a;
            border-bottom: 1px solid #334155;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .title {
            font-size: 1.1rem;
            font-weight: 600;
            color: #38bdf8;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .badge {
            background: #0284c7;
            color: white;
            padding: 4px 10px;
            border-radius: 9999px;
            font-size: 0.85rem;
            font-weight: 500;
        }
        .video-wrapper {
            position: relative;
            background: #000;
            width: 100%;
        }
        video {
            width: 100%;
            max-height: 75vh;
            display: block;
        }
        .controls {
            padding: 14px 24px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            flex-wrap: wrap;
            background: #1e293b;
        }
        .speed-buttons {
            display: flex;
            gap: 6px;
        }
        .btn {
            background: #334155;
            color: #e2e8f0;
            border: none;
            padding: 6px 12px;
            border-radius: 6px;
            cursor: pointer;
            font-size: 0.85rem;
            text-decoration: none;
            transition: background 0.15s;
        }
        .btn:hover { background: #475569; }
        .btn.active { background: #38bdf8; color: #0f172a; font-weight: 600; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div id="videoTitle" class="title">Lecture Video</div>
            <div style="display: flex; gap: 8px; align-items: center;">
                <div id="timeBadge" class="badge">Timestamp: 00:00</div>
                <a id="rawVideoLink" class="btn" href="#" target="_blank">Direct File &nearr;</a>
            </div>
        </div>
        <div class="video-wrapper">
            <video id="player" controls autoplay playsinline></video>
        </div>
        <div class="controls">
            <div style="font-size: 0.85rem; color: #94a3b8;">
                Playback Speed:
                <span class="speed-buttons" style="display: inline-flex; margin-left: 8px;">
                    <button class="btn" onclick="setSpeed(1.0, this)">1x</button>
                    <button class="btn" onclick="setSpeed(1.25, this)">1.25x</button>
                    <button class="btn" onclick="setSpeed(1.5, this)">1.5x</button>
                    <button class="btn" onclick="setSpeed(2.0, this)">2x</button>
                </span>
            </div>
            <div style="font-size: 0.8rem; color: #64748b;">
                Tip: Space to play/pause &bull; &larr; / &rarr; to seek 5s
            </div>
        </div>
    </div>

    <script>
        function parseTimestamp(val) {
            if (!val) return 0;
            val = val.trim();
            if (!isNaN(val)) return parseFloat(val);
            const parts = val.split(':').map(Number);
            if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
            if (parts.length === 2) return parts[0] * 60 + parts[1];
            return 0;
        }

        function formatTime(seconds) {
            const h = Math.floor(seconds / 3600);
            const m = Math.floor((seconds % 3600) / 60);
            const s = Math.floor(seconds % 60);
            if (h > 0) {
                return `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
            }
            return `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
        }

        const video = document.getElementById('player');
        const videoTitle = document.getElementById('videoTitle');
        const timeBadge = document.getElementById('timeBadge');

        const urlParams = new URLSearchParams(window.location.search);
        let hash = window.location.hash.substring(1);
        let hashParams = new URLSearchParams(hash.includes('=') ? hash : '');

        let videoSrc = urlParams.get('v') || hashParams.get('v') || urlParams.get('src') || '';
        let targetTime = urlParams.get('t') || hashParams.get('t') || (hash.startsWith('t=') ? hash.substring(2) : '');

        if (!targetTime && hash && !isNaN(hash)) {
            targetTime = hash;
        }

        const seekSeconds = parseTimestamp(targetTime);

        if (videoSrc) {
            video.src = videoSrc;
            const filename = decodeURIComponent(videoSrc.split('/').pop().split('?')[0]);
            videoTitle.textContent = filename || "Lecture Video";
            const rawLink = document.getElementById('rawVideoLink');
            if (rawLink) rawLink.href = videoSrc;
        }

        if (seekSeconds > 0) {
            timeBadge.textContent = "Jumped to: " + formatTime(seekSeconds);
        } else {
            timeBadge.textContent = "Starting at beginning";
        }

        let seekDone = false;
        function doSeek() {
            if (!seekDone && seekSeconds > 0 && video.duration) {
                video.currentTime = seekSeconds;
                seekDone = true;
                video.play().catch(() => {});
            }
        }

        if (video.readyState >= 1) {
            doSeek();
        }

        video.addEventListener('loadedmetadata', doSeek);
        video.addEventListener('canplay', doSeek);
        video.addEventListener('timeupdate', () => {
            if (seekDone || seekSeconds === 0) {
                timeBadge.textContent = "Current: " + formatTime(video.currentTime);
            }
        });

        function setSpeed(speed, btn) {
            video.playbackRate = speed;
            document.querySelectorAll('.btn').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
        }

        window.addEventListener('keydown', (e) => {
            if (e.code === 'Space') {
                e.preventDefault();
                video.paused ? video.play() : video.pause();
            } else if (e.code === 'ArrowRight') {
                video.currentTime = Math.min(video.duration || Infinity, video.currentTime + 5);
            } else if (e.code === 'ArrowLeft') {
                video.currentTime = Math.max(0, video.currentTime - 5);
            }
        });
    </script>
</body>
</html>
"""

def sanitize_hyperlinks(tex_content, dest_dir=None, slides_dir_name="slides"):
    r"""Sanitize video and slide hyperlinks to comply with PDF spec and browser/macOS compatibility.
    1. Video links: rewrites to HTML5 video player wrapper (player.html?v=...&t=MM:SS) so Chrome, Safari,
       and desktop viewers seek directly to the exact timestamp upon click.
    2. Slide links: ensures #page=N is preserved so viewers jump directly to the referenced slide.
    """
    import urllib.parse

    # Ensure player.html is generated in dest_dir
    player_path = None
    if dest_dir:
        try:
            player_file = os.path.join(dest_dir, "player.html")
            if not os.path.isfile(player_file):
                with open(player_file, "w", encoding="utf-8") as f:
                    f.write(PLAYER_HTML_TEMPLATE)
            player_path = os.path.abspath(player_file)
        except Exception:
            pass

    def resolve_target_path(raw_path):
        clean = raw_path.strip()
        while True:
            if clean.startswith("file:"):
                clean = clean[5:]
            elif clean.startswith("run:"):
                clean = clean[4:]
            elif clean.startswith("//"):
                clean = clean[1:]
            else:
                break

        # Strip URL query strings and fragments
        clean = re.sub(r"[?&].*$", "", clean)
        clean = re.sub(r"#(?:t|page)=[0-9:]+", "", clean)
        clean = clean.split("#")[0].strip()
        clean = urllib.parse.unquote(clean)

        # Remap hallucinated directories (e.g. lessons -> slides)
        clean = re.sub(r"/(?:lessons|lesson)/", "/" + slides_dir_name + "/", clean)
        clean = re.sub(r"(^|\.\./|\./)(?:lessons|lesson)/", r"\g<1>" + slides_dir_name + "/", clean)

        # If relative and dest_dir is provided, make absolute
        if dest_dir and not os.path.isabs(clean):
            abs_path = os.path.normpath(os.path.join(dest_dir, clean))
        else:
            abs_path = os.path.abspath(clean)

        return abs_path

    # 1. Fix video links (rewritten to player.html with &t=MM:SS for precise HTML5 seeking)
    def fix_video_links(text):
        pattern = re.compile(r'\\href\{((?:file:|run:)?(?:[^}]+?\.(?:mp4|mkv|mov|avi|webm)|[^}]+?player\.html[^}]*?)(?:#[^}]*)?)\}', re.IGNORECASE)
        def repl(m):
            raw_url = m.group(1)
            if re.match(r'https?://', raw_url, re.IGNORECASE):   # a web address is not a local file
                return m.group(0)
            actual_video = raw_url
            if "player.html" in raw_url:
                vm = re.search(r'[?&]v=((?:file:|run:)?//?[^&]+)', raw_url)
                if vm:
                    actual_video = vm.group(1)
                else:
                    vm2 = re.search(r'[?&]v=([^&]+)', raw_url)
                    if vm2:
                        actual_video = vm2.group(1)

            post = text[m.end():m.end()+150]
            tm = re.search(r'\[Video\s*(?:Timestamp\s*)?([0-9:]+)\]', post)
            timestamp = tm.group(1) if tm else ""
            if not timestamp:
                tm2 = re.search(r'[?&]t=([0-9:]+)', raw_url)
                if tm2:
                    timestamp = tm2.group(1)
                else:
                    hm = re.search(r'#(?:t=)?([0-9:]+)', raw_url)
                    if hm: timestamp = hm.group(1)

            abs_vid = resolve_target_path(actual_video)
            if player_path and os.path.isfile(player_path):
                target = f"file://{player_path}?v=file://{abs_vid}"
                if timestamp:
                    target += f"&t={timestamp}"
            else:
                target = f"file://{abs_vid}#t={timestamp}" if timestamp else f"file://{abs_vid}"
            return r"\href{" + target + "}"
        return pattern.sub(repl, text)

    # 1b. Recordings online (streamed by eLecTra, e.g. Webex): the address with #t=MM:SS
    def fix_online_video_links(text):
        pattern = re.compile(r'\\href\{(https?://[^}]*?\.webex\.com/[^}#]*?)(?:\\?#[^}]*)?\}', re.IGNORECASE)
        def repl(m):
            post = text[m.end():m.end()+150]
            tm = re.search(r'\[Video\s*(?:Timestamp\s*)?([0-9:]+)\]', post)
            target = m.group(1) + (f"#t={tm.group(1)}" if tm else "")
            return r"\href{" + target + "}"
        return pattern.sub(repl, text)

    # 2. Fix slide links (appends #page=N for direct page navigation)
    def fix_slide_links(text):
        pattern = re.compile(r'\\href(?:\[page=\d+\])?\{((?:file:|run:)?(?:[^}#]+?\.pdf)(?:#[^}]*)?)\}', re.IGNORECASE)
        def repl(m):
            raw_url = m.group(1)
            if re.match(r'https?://', raw_url, re.IGNORECASE):   # a document online (WeBeep): left as given
                return m.group(0)
            base_url = re.sub(r'#.*$', '', raw_url)
            post = text[m.end():m.end()+150]
            sm = re.search(r'\[Slide\s*(\d+)', post)
            slide_num = sm.group(1) if sm else ""
            if not slide_num:
                pm = re.search(r'#(?:page=)?(\d+)', raw_url)
                if pm: slide_num = pm.group(1)

            abs_slide = resolve_target_path(base_url)
            target = f"file://{abs_slide}#page={slide_num}" if slide_num else f"file://{abs_slide}"
            return r"\href{" + target + "}"
        return pattern.sub(repl, text)

    tex_content = fix_video_links(tex_content)
    tex_content = fix_online_video_links(tex_content)
    tex_content = fix_slide_links(tex_content)
    return tex_content

STANDARD_LATEX_ENVS = {
    "document", "itemize", "enumerate", "description", "figure", "figure*",
    "table", "table*", "tabular", "tabular*", "tabularx", "tabulary",
    "center", "flushleft", "flushright", "equation", "equation*", "align", "align*",
    "gather", "gather*", "multline", "multline*", "split", "alignat", "alignat*",
    "tikzpicture", "tcolorbox", "tcblisting", "minipage", "quote", "quotation",
    "verse", "verbatim", "verbatim*", "array", "matrix", "pmatrix", "bmatrix",
    "vmatrix", "cases", "proof", "titlepage", "abstract", "appendices", "appendix",
    "thebibliography", "theindex", "filecontents", "filecontents*", "adjustbox",
    "wrapfigure", "wraptable", "subcaption", "subfigure", "subtable", "lstlisting"
}

def auto_define_missing_environments(preamble, body):
    """Scan body for all \begin{env} and ensure any non-standard environment is defined in preamble."""
    used_envs = set(re.findall(r"\\begin\{([a-zA-Z0-9_*]+)\}", body))
    missing = used_envs - STANDARD_LATEX_ENVS

    injections = []
    has_amsthm = "amsthm" in preamble

    thm_envs = {
        "definition": ("Definition", "definition"),
        "example": ("Example", "definition"),
        "exercise": ("Exercise", "definition"),
        "theorem": ("Theorem", "plain"),
        "lemma": ("Lemma", "plain"),
        "corollary": ("Corollary", "plain"),
        "proposition": ("Proposition", "plain"),
        "claim": ("Claim", "plain"),
        "property": ("Property", "plain"),
        "remark": ("Remark", "remark"),
        "note": ("Note", "remark"),
        "solution": ("Solution", "remark")
    }

    thm_needed = []
    box_needed = []

    for env in sorted(missing):
        # Check if already defined in preamble
        if re.search(r"\\(?:newenvironment|newtheorem|newtcolorbox|declaretheorem)\*?\{" + re.escape(env) + r"\}", preamble):
            continue
        if re.search(r"\b" + re.escape(env) + r"/\.style\b", preamble):
            continue

        if env in thm_envs:
            thm_needed.append(env)
        elif env == "examessential":
            injections.append(r"""\newtcolorbox{examessential}[1][]{
  enhanced,
  colback=red!5!white,
  colframe=red!75!black,
  fonttitle=\bfseries,
  title={Exam Essential\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}""")
        elif env == "summarybox":
            injections.append(r"""\newtcolorbox{summarybox}[1][]{
  enhanced,
  colback=blue!5!white,
  colframe=blue!75!black,
  fonttitle=\bfseries,
  title={Summary\ifstrempty{#1}{}{: #1}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}""")
        elif env.endswith("box") or env.startswith("box") or "box" in env.lower():
            title_name = env.replace("_", " ").capitalize()
            box_needed.append(f"""\\newtcolorbox{{{env}}}[1][]{{
  enhanced,
  colback=blue!5!white,
  colframe=blue!75!black,
  fonttitle=\\bfseries,
  title={{{title_name}\\ifstrempty{{#1}}{{}}{{: #1}}}},
  arc=2mm,
  boxrule=0.8mm,
  breakable
}}""")

    if thm_needed and not has_amsthm and r"\usepackage{amsthm}" not in "\n".join(injections):
        injections.append(r"\usepackage{amsthm}")

    if thm_needed:
        for style in ["plain", "definition", "remark"]:
            envs_for_style = [e for e in thm_needed if thm_envs[e][1] == style]
            if envs_for_style:
                injections.append(f"\\theoremstyle{{{style}}}")
                for env in envs_for_style:
                    cap = thm_envs[env][0]
                    if style == "remark":
                        injections.append(f"\\newtheorem*{{{env}}}{{{cap}}}")
                    else:
                        injections.append(f"\\newtheorem{{{env}}}{{{cap}}}[chapter]")

    injections.extend(box_needed)

    # Strip any erroneous \newtcolorbox{titlepage} definition
    preamble = re.sub(r'\\newtcolorbox\{titlepage\}[\s\S]*?breakable\s*\}\n?', '', preamble)

    if injections:
        preamble = preamble.rstrip() + "\n% Auto-defined missing environments\n" + "\n".join(injections) + "\n"

    return preamble

def fix_multiparagraph_commands(tex):
    r"""Convert multi-paragraph \textbf{...} and \textit{...} into {\bfseries ...} and {\itshape ...}
    to prevent 'Paragraph ended before \text@command was complete' errors.
    """
    cmd_map = {
        "textbf": "bfseries",
        "textit": "itshape",
        "textsl": "slshape",
        "textsc": "scshape",
        "textsf": "sffamily",
        "texttt": "ttfamily"
    }

    for cmd, switch in cmd_map.items():
        pattern = re.compile(r'\\' + cmd + r'\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}', re.DOTALL)
        def repl(m):
            inner = m.group(1)
            if re.search(r'\n\s*\n', inner):
                return f"{{\\{switch} {inner}}}"
            return m.group(0)

        prev = None
        while prev != tex:
            prev = tex
            tex = pattern.sub(repl, tex)

    return tex

def sanitize_latex_source(tex_content, dest_dir=None, slides_dir_name="slides"):
    """Ensure essential packages and libraries are present and clean up common TikZ & link issues."""
    doc_idx = tex_content.find(r"\begin{document}")
    if doc_idx == -1:
        return sanitize_hyperlinks(tex_content, dest_dir=dest_dir, slides_dir_name=slides_dir_name)

    preamble = tex_content[:doc_idx]
    body = tex_content[doc_idx:]

    required_packages = [
        (r"\\usepackage(?:\[.*?\])?\{amsmath\}", r"\usepackage{amsmath,amssymb}"),
        (r"\\usepackage(?:\[.*?\])?\{amsthm\}", r"\usepackage{amsthm}"),
        (r"\\usepackage(?:\[.*?\])?\{etoolbox\}", r"\usepackage{etoolbox}"),
        (r"\\usepackage(?:\[.*?\])?\{parskip\}", r"\usepackage{parskip}"),
        (r"\\usepackage(?:\[.*?\])?\{microtype\}", r"\usepackage{microtype}"),
        (r"\\usepackage(?:\[.*?\])?\{xcolor\}", r"\usepackage{xcolor}"),
        (r"\\usepackage(?:\[.*?\])?\{tcolorbox\}", "\\usepackage{tcolorbox}\n\\tcbuselibrary{skins,breakable}"),
        (r"\\usepackage(?:\[.*?\])?\{graphicx\}", r"\usepackage{graphicx}"),
        (r"\\usepackage(?:\[.*?\])?\{adjustbox\}", r"\usepackage{adjustbox}"),
        (r"\\usepackage(?:\[.*?\])?\{tikz\}", r"\usepackage{tikz}"),
        (r"\\usetikzlibrary", r"\usetikzlibrary{arrows.meta,positioning,shapes,calc,fit,backgrounds,trees,decorations.pathreplacing}"),
        (r"\\usepackage(?:\[.*?\])?\{hyperref\}", r"\usepackage[colorlinks=true, linkcolor=blue, urlcolor=teal, extension=]{hyperref}")
    ]

    injections = []
    for pattern, pkg_line in required_packages:
        if not re.search(pattern, preamble):
            injections.append(pkg_line)

    if injections:
        last_pkg = list(re.finditer(r"\\(?:usepackage|usetikzlibrary|tcbuselibrary)(?:\[.*?\])?\{.*?\}\n?", preamble))
        if last_pkg:
            pos = last_pkg[-1].end()
            preamble = preamble[:pos] + "% Injected required preamble packages\n" + "\n".join(injections) + "\n" + preamble[pos:]
        else:
            docclass_m = re.search(r"\\documentclass(?:\[.*?\])?\{.*?\}\n?", preamble)
            pos = docclass_m.end() if docclass_m else 0
            preamble = preamble[:pos] + "% Injected required preamble packages\n" + "\n".join(injections) + "\n" + preamble[pos:]

    # Normalize geometry to wide text width (1.8cm left/right margins)
    wide_geom = r"\usepackage[a4paper, left=1.8cm, right=1.8cm, top=2.2cm, bottom=2.2cm]{geometry}"
    if re.search(r"\\usepackage(?:\[.*?\])?\{geometry\}", preamble):
        preamble = re.sub(r"\\usepackage(?:\[.*?\])?\{geometry\}", lambda _: wide_geom, preamble)
    else:
        docclass_m = re.search(r"\\documentclass(?:\[.*?\])?\{.*?\}\n?", preamble)
        if docclass_m:
            preamble = preamble[:docclass_m.end()] + wide_geom + "\n" + preamble[docclass_m.end():]
        else:
            preamble = wide_geom + "\n" + preamble

    # Ensure hypersetup extension= is present once in preamble and deduplicated
    if "extension=" not in preamble:
        preamble = preamble.rstrip() + "\n\\hypersetup{extension=}\n"
    preamble = re.sub(r'(\\hypersetup\{extension=\}\s*)+', r'\\hypersetup{extension=}\n', preamble)

    # Auto-define any missing math/box environments in preamble (e.g. definition, theorem, examessential)
    preamble = auto_define_missing_environments(preamble, body)

    # Fix multi-paragraph text formatting commands breaking \text@command
    cleaned_body = fix_multiparagraph_commands(body)
    cleaned_body = re.sub(r'\\hypersetup\{extension=\}\s*', '', cleaned_body)

    # Ensure titlepage does not conflict with \maketitle
    if r"\maketitle" in cleaned_body and r"\begin{titlepage}" in cleaned_body:
        cleaned_body = re.sub(r'\\begin\{titlepage\}[\s\S]*?\\end\{titlepage\}', '', cleaned_body)
    elif r"\begin{titlepage}" in cleaned_body:
        cleaned_body = re.sub(r'\\begin\{titlepage\}[\s\S]*?\\end\{titlepage\}', r'\\maketitle', cleaned_body)

    # Fix invalid TikZ calc expressions in positioning (e.g. below=1.8cm of $(sec1!0.5!sec2)$)
    cleaned_body = fix_tikz_calc_positioning(cleaned_body)

    # Fix TikZ loops using decimal coordinates as node names (e.g. (h\y) with \y in {0.5, 1.5})
    cleaned_body = fix_tikz_decimal_node_loops(cleaned_body)

    # Fix tcolorbox bare titles with commas breaking pgfkeys
    cleaned_body = fix_tcolorbox_options(cleaned_body)

    # Sanitize video and slide hyperlinks
    cleaned_body = sanitize_hyperlinks(cleaned_body, dest_dir=dest_dir, slides_dir_name=slides_dir_name)

    # Wrap bare \begin{tikzpicture} in \resizebox{\linewidth}{!}{...} if not already wrapped
    if r"\begin{tikzpicture}" in cleaned_body:
        pattern = re.compile(r"\\begin\{tikzpicture\}(?:\[.*?\])?[\s\S]*?\\end\{tikzpicture\}")
        matches = list(pattern.finditer(cleaned_body))
        for m in reversed(matches):
            start = m.start()
            end = m.end()
            pre = cleaned_body[:start]

            # Check if immediately preceded by \resizebox{...}{!}{ or \adjustbox{...}{
            if re.search(r"\\(?:resizebox|adjustbox)\*?\{[^{}]*\}\s*\{[^{}]*\}\s*\{\s*$", pre, flags=re.DOTALL):
                continue

            block = m.group(0)
            is_centered = bool(re.search(r"(?:\\begin\{center\}|\\centering)\s*$", pre, flags=re.DOTALL))

            if is_centered:
                wrapped = r"\resizebox{\linewidth}{!}{" + "\n" + block + "\n" + r"}"
            else:
                wrapped = r"\begin{center}" + "\n" + r"\resizebox{\linewidth}{!}{" + "\n" + block + "\n" + r"}" + "\n" + r"\end{center}"

            cleaned_body = cleaned_body[:start] + wrapped + cleaned_body[end:]

    return preamble + cleaned_body

def extract_pdflatex_errors(log_path):
    """Parse pdflatex log to find compilation errors and problematic line numbers."""
    if not os.path.isfile(log_path):
        return "Log file not found."

    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        log_text = f.read()

    lines = log_text.splitlines()
    error_blocks = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("! "):
            err_lines = [line]
            j = i + 1
            while j < min(len(lines), i + 12):
                if lines[j].startswith("l."):
                    err_lines.append(lines[j])
                    if j + 1 < len(lines):
                        err_lines.append(lines[j + 1])
                    break
                elif lines[j].startswith("!"):
                    break
                elif lines[j].strip():
                    err_lines.append(lines[j])
                j += 1
            error_blocks.append("\n".join(err_lines))
            i = j
        i += 1

    if not error_blocks:
        fatal = [l for l in lines if "Fatal error" in l or "Emergency stop" in l]
        if fatal:
            return "\n".join(fatal)
        return "pdflatex exited with failure but no explicit '! ' error marker was found."

    return "\n\n".join(error_blocks[:5])

def extract_offending_tikz_block(tex_content, error_line_num):
    r"""Locate the \begin{tikzpicture}...\end{tikzpicture} surrounding error_line_num."""
    lines = tex_content.splitlines(keepends=True)
    if error_line_num < 1 or error_line_num > len(lines):
        return None, None, None

    # Search backwards for \begin{tikzpicture} or preceding \end{tikzpicture}
    start_line = None
    end_line = None
    for idx in range(min(error_line_num - 1, len(lines) - 1), -1, -1):
        if r"\begin{tikzpicture}" in lines[idx]:
            start_line = idx
            break
        if r"\end{tikzpicture}" in lines[idx]:
            # When wrapped in \resizebox{...}{...}, errors are reported at closing '}' or '\end{center}'
            if idx >= error_line_num - 6:
                end_line = idx
                for bidx in range(end_line - 1, -1, -1):
                    if r"\begin{tikzpicture}" in lines[bidx]:
                        start_line = bidx
                        break
                break
            else:
                break

    if start_line is None:
        return None, None, None

    # Search forwards for \end{tikzpicture} if not already found
    if end_line is None:
        for idx in range(start_line, len(lines)):
            if r"\end{tikzpicture}" in lines[idx]:
                end_line = idx
                break

    if end_line is None:
        return None, None, None

    block = "".join(lines[start_line:end_line + 1])
    return block, start_line, end_line

def extract_offending_tcolorbox_block(tex_content, error_line_num):
    r"""Locate the \begin{...box...}...\end{...box...} surrounding error_line_num."""
    lines = tex_content.splitlines(keepends=True)
    if error_line_num < 1 or error_line_num > len(lines):
        return None, None, None

    box_pattern = re.compile(r"\\begin\{(tcolorbox|examessential|[a-zA-Z0-9_]*box[a-zA-Z0-9_]*)\}")
    start_line = None
    env_name = "tcolorbox"
    for idx in range(min(error_line_num - 1, len(lines) - 1), -1, -1):
        m = box_pattern.search(lines[idx])
        if m:
            start_line = idx
            env_name = m.group(1)
            break
        if idx < error_line_num - 20:
            break

    if start_line is None:
        return None, None, None

    end_pattern = re.compile(r"\\end\{" + re.escape(env_name) + r"\}")
    end_line = None
    for idx in range(start_line, min(len(lines), start_line + 50)):
        if end_pattern.search(lines[idx]):
            end_line = idx
            break

    if end_line is None:
        return None, None, None

    block = "".join(lines[start_line:end_line + 1])
    return block, start_line, end_line

def query_llm_repair(tex_content, errors_text, prompt_file=None):
    """Ask the configured LLM CLI to fix the LaTeX source based on compilation errors.
    Prioritizes fast localized TikZ/tcolorbox repair if the error is inside a diagram or box.
    """
    line_m = re.search(r'l\.(\d+)', errors_text)
    if line_m:
        err_line = int(line_m.group(1))

        # Check if error is related to pgfkeys or tcolorbox
        if "/tcb/" in errors_text or "pgfkeys" in errors_text:
            print(f"[latex_validator] Targeted auto-repair: pgfkeys/tcolorbox error at line {err_line}...")
            lines = tex_content.splitlines(keepends=True)
            window_start = max(0, err_line - 10)
            window_end = min(len(lines), err_line + 10)
            window_text = "".join(lines[window_start:window_end])
            fixed_window = fix_tcolorbox_options(window_text)
            if fixed_window != window_text:
                new_content = "".join(lines[:window_start]) + fixed_window + "".join(lines[window_end:])
                return new_content

            tcb_block, start_idx, end_idx = extract_offending_tcolorbox_block(tex_content, err_line)
            if tcb_block:
                print(f"[latex_validator] Targeted repair: error is in tcolorbox at lines {start_idx+1}-{end_idx+1}...")
                tcb_prompt = f"""You are a LaTeX expert. A tcolorbox block failed compilation in pdflatex.

ERROR:
------
{errors_text}

BROKEN BLOCK:
-------------
{tcb_block}

RULES:
1. Wrap all title strings and key values in braces: title={{...}}.
2. Never leave commas unbraced inside options [...].
3. Output ONLY the fixed \\begin{{...}} ... \\end{{...}} block, without markdown commentary.
"""
                try:
                    res = run_llm(tcb_prompt, timeout=60)
                    if res.returncode == 0 and res.stdout.strip():
                        raw = res.stdout.strip()
                        m = re.search(r'(\\begin\{[a-zA-Z0-9_]+\}[\s\S]*?\\end\{[a-zA-Z0-9_]+\})', raw)
                        if m:
                            repaired_block = fix_tcolorbox_options(m.group(1))
                            lines = tex_content.splitlines(keepends=True)
                            new_content = "".join(lines[:start_idx]) + repaired_block + "\n" + "".join(lines[end_idx + 1:])
                            return new_content
                except Exception as e:
                    print(f"[latex_validator] Targeted tcolorbox repair failed: {e}", file=sys.stderr)

        # 1. Check if error is inside a TikZ diagram
        tikz_block, start_idx, end_idx = extract_offending_tikz_block(tex_content, err_line)
        if tikz_block:
            missing_nodes = re.findall(r"No shape named `([^']+)' is known", errors_text)
            print(f"[latex_validator] Targeted repair: error is in TikZ diagram at lines {start_idx+1}-{end_idx+1}...")

            # Fast deterministic repair first (decimal loops, calc positioning, missing shapes)
            det_fixed = fix_tikz_decimal_node_loops(tikz_block)
            det_fixed = fix_tikz_calc_positioning(det_fixed)
            if missing_nodes:
                det_fixed = fix_missing_tikz_nodes(det_fixed, missing_nodes)
            if det_fixed != tikz_block:
                print(f"[latex_validator] Deterministic TikZ repair applied (fixed node loops / missing shapes).")
                lines = tex_content.splitlines(keepends=True)
                new_content = "".join(lines[:start_line_target(lines, start_idx)]) + det_fixed + "\n" + "".join(lines[end_idx + 1:])
                return new_content

            tikz_prompt = f"""You are a LaTeX and TikZ expert. A TikZ diagram failed compilation in pdflatex.

ERROR:
------
{errors_text}

BROKEN TIKZ DIAGRAM:
--------------------
{tikz_block}

RULES:
1. Fix all syntax and coordinate errors.
2. If positioning relative to the midpoint of two nodes A and B, define a coordinate first:
   \\path ($(A)!0.5!(B)$) coordinate (AB_mid);
   and then use: below=of AB_mid. Do NOT put calc expressions inside 'of $(...)$'.
3. Always ensure multiline nodes have 'text width=...' and 'align=center'.
4. NEVER use decimal numbers or dots in node names (e.g. (h0.5)). Always use integer indices (e.g. \\foreach [count=\\k] \\y in {{0.5, 1.5}} \\node (h\\k) ...).
5. Every node referenced in \\draw or \\path must be defined within the diagram.
6. Output ONLY the fixed \\begin{{tikzpicture}} ... \\end{{tikzpicture}} block, without any markdown commentary.
"""
            try:
                res = run_llm(tikz_prompt, timeout=120)
                if res.returncode == 0 and res.stdout.strip():
                    raw = res.stdout.strip()
                    m = re.search(r'(\\begin\{tikzpicture\}[\s\S]*?\\end\{tikzpicture\})', raw)
                    if m:
                        repaired_tikz = m.group(1)
                        # Auto-sanitize repaired tikz as well
                        repaired_tikz = fix_tikz_calc_positioning(repaired_tikz)
                        repaired_tikz = fix_tikz_decimal_node_loops(repaired_tikz)
                        lines = tex_content.splitlines(keepends=True)
                        new_content = "".join(lines[:start_line_target(lines, start_idx)]) + repaired_tikz + "\n" + "".join(lines[end_idx + 1:])
                        return new_content
            except Exception as e:
                print(f"[latex_validator] Targeted TikZ repair failed: {e}", file=sys.stderr)

            # Deterministic fallback for missing nodes if the LLM returned no code
            if missing_nodes:
                print(f"[latex_validator] Applying fallback dummy coordinates for missing shapes: {missing_nodes}")
                fallback_tikz = fix_missing_tikz_nodes(tikz_block, missing_nodes)
                if fallback_tikz != tikz_block:
                    lines = tex_content.splitlines(keepends=True)
                    new_content = "".join(lines[:start_line_target(lines, start_idx)]) + fallback_tikz + "\n" + "".join(lines[end_idx + 1:])
                    return new_content

    # 2. Fall back to full document repair with generous 600s timeout
    prompt = f"""You are a LaTeX expert fixing compilation errors in a generated LaTeX document.

COMPILATION ERRORS:
-------------------
{errors_text}

FIGURE / GRAPH GUIDELINES:
--------------------------
1. Node Positioning: Never use cramped or overlapping absolute coordinates. Use relative positioning from TikZ positioning library (e.g., 'right=1.5cm of nodeA', 'below=1.5cm of nodeA') with adequate spacing ('node distance=1.5cm and 2cm').
2. Node Text: Always set 'align=center' and explicit 'text width=...' on any node containing multi-word labels or line breaks so text stays inside node boundaries.
3. Scaling: Wrap every \\begin{{tikzpicture}} in \\resizebox{{\\linewidth}}{{!}}{{\\begin{{tikzpicture}} ... \\end{{tikzpicture}}}} to guarantee it fits the page margins.
4. Preamble: Ensure all required packages (tikz, graphicx, adjustbox, tcolorbox, hyperref, amsmath) and libraries (arrows.meta, positioning, shapes, calc) are included.
5. In positioning 'of ...', only use valid node/coordinate names. To position below the midpoint of A and B, first define: \\path ($(A)!0.5!(B)$) coordinate (AB_mid); and then use 'below=of AB_mid'.

ORIGINAL LATEX DOCUMENT:
------------------------
{tex_content}

Fix all errors and return ONLY the complete, compilable LaTeX code starting with \\documentclass and ending with \\end{{document}}. Do not include markdown commentary.
"""
    try:
        res = run_llm(prompt, timeout=600)
        if res.returncode == 0 and res.stdout.strip():
            raw = res.stdout.strip()
            m = re.search(r'(\\documentclass[\s\S]*?\\end\{document\})', raw)
            if m:
                return m.group(1)
            clean = re.sub(r'^[ \t]*```[a-zA-Z]*[ \t]*\n', '', raw, flags=re.MULTILINE)
            clean = re.sub(r'\n[ \t]*```[ \t]*$', '', clean, flags=re.MULTILINE)
            return clean
    except Exception as e:
        print(f"[latex_validator] LLM repair call failed: {e}", file=sys.stderr)

    return None

def start_line_target(lines, idx):
    return idx

def compile_pdf(tex_path, gen_dir):
    """Run pdflatex non-interactively on tex_path in gen_dir."""
    cmd = [
        "pdflatex",
        "-interaction=nonstopmode",
        f"-output-directory={gen_dir}",
        tex_path
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode

def main():
    parser = argparse.ArgumentParser(description="LaTeX validator and compiler with self-correction")
    parser.add_argument("--tex", help="Path to .tex file")
    parser.add_argument("--gen-dir", help="Directory where pdflatex outputs intermediate and PDF files")
    parser.add_argument("--dest-pdf", help="Final destination path for the compiled PDF")
    parser.add_argument("--prompt", help="Path to original prompt file")
    parser.add_argument("--max-retries", type=int, default=2, help="Maximum number of LLM repair attempts")
    parser.add_argument("--format-vtt", help="Path to .vtt file to format into timed transcript")
    parser.add_argument("--output", help="Output path for formatted timed transcript")
    parser.add_argument("--slides-dir-name", default="slides", help="Directory name for course slides (default: slides)")
    parser.add_argument("--dest-dir", help="Destination directory to resolve relative file paths against")
    args = parser.parse_args()

    # Handle VTT formatting utility mode if requested
    if args.format_vtt:
        if not args.output:
            print("Error: --output required when using --format-vtt", file=sys.stderr)
            sys.exit(1)
        ok = parse_vtt_to_timed_text(args.format_vtt, args.output)
        sys.exit(0 if ok else 1)

    if not args.tex or not args.gen_dir:
        print("Error: --tex and --gen-dir are required", file=sys.stderr)
        sys.exit(1)

    tex_path = os.path.abspath(args.tex)
    gen_dir = os.path.abspath(args.gen_dir)
    os.makedirs(gen_dir, exist_ok=True)

    base = os.path.splitext(os.path.basename(tex_path))[0]
    gen_pdf = os.path.join(gen_dir, f"{base}.pdf")
    log_path = os.path.join(gen_dir, f"{base}.log")

    if not os.path.isfile(tex_path):
        print(f"Error: LaTeX file '{tex_path}' not found", file=sys.stderr)
        sys.exit(1)

    dest_dir = args.dest_dir or (os.path.dirname(os.path.abspath(args.dest_pdf)) if args.dest_pdf else os.getcwd())

    # 1. Sanitize LaTeX source (preamble packages, TikZ wrapping, and hyperlinks)
    with open(tex_path, "r", encoding="utf-8", errors="replace") as f:
        tex_content = f.read()

    sanitized = sanitize_latex_source(tex_content, dest_dir=dest_dir, slides_dir_name=args.slides_dir_name)
    if sanitized != tex_content:
        with open(tex_path, "w", encoding="utf-8") as f:
            f.write(sanitized)
        tex_content = sanitized

    # 2. First pass compilation
    print(f"[{base}] Compiling LaTeX document (Pass 1)...")
    code = compile_pdf(tex_path, gen_dir)

    # 3. Validation & Repair loop
    attempt = 0
    while (code != 0 or not os.path.isfile(gen_pdf)) and attempt < args.max_retries:
        attempt += 1
        errors = extract_pdflatex_errors(log_path)
        print(f"[{base}] pdflatex failed on attempt {attempt}. Diagnosed errors:\n{errors}", file=sys.stderr)
        print(f"[{base}] Requesting LLM repair (attempt {attempt}/{args.max_retries})...")

        repaired_tex = query_llm_repair(tex_content, errors, args.prompt)
        if repaired_tex:
            repaired_tex = sanitize_latex_source(repaired_tex, dest_dir=dest_dir, slides_dir_name=args.slides_dir_name)
            with open(tex_path, "w", encoding="utf-8") as f:
                f.write(repaired_tex)
            tex_content = repaired_tex
            print(f"[{base}] Retrying compilation with repaired LaTeX...")
            code = compile_pdf(tex_path, gen_dir)
        else:
            print(f"[{base}] Repair query returned no code; aborting repair loop.", file=sys.stderr)
            break

    if code != 0 or not os.path.isfile(gen_pdf):
        print(f"[{base}] Error: Compilation failed after {attempt} repair attempts. See log: {log_path}", file=sys.stderr)
        sys.exit(1)

    # 4. Second pass compilation to resolve Table of Contents, hyperlinks, and references
    print(f"[{base}] Resolving references (Pass 2)...")
    compile_pdf(tex_path, gen_dir)

    # 5. Move to final destination PDF if specified
    if args.dest_pdf:
        dest_pdf = os.path.abspath(args.dest_pdf)
        os.makedirs(os.path.dirname(dest_pdf), exist_ok=True)
        if gen_pdf != dest_pdf:
            shutil.copy2(gen_pdf, dest_pdf)
        print(f"[{base}] Successfully compiled: {dest_pdf}")
    else:
        print(f"[{base}] Successfully compiled: {gen_pdf}")

    sys.exit(0)

if __name__ == "__main__":
    main()
