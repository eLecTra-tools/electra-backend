#!/bin/bash
# llm_config.sh / llm_config.py - Manage and invoke the user's preferred LLM command-line tool
# Usage:
#   llm_config.py --configure        Interactively choose the LLM CLI and save it
#   llm_config.py --ensure           Run --configure only if no configuration exists yet
#   llm_config.py --show             Print the current configuration
#   llm_config.py --binary           Print the executable name of the configured CLI
#   llm_config.py --run < prompt     Send the prompt on stdin to the LLM and print its reply
#
# Configuration file: ${XDG_CONFIG_HOME:-~/.config}/eLecTra/config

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

import sys, os, argparse, shlex, shutil, subprocess

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "eLecTra")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config")

# Prompt modes:
#   stdin -> prompt is piped to the command's standard input (no argument size limit)
#   arg   -> prompt is appended as the last command-line argument
PRESETS = {
    "claude": {"command": 'claude -p --tools ""', "mode": "stdin",
               "desc": "Claude Code (claude -p, tools disabled)"},
    "gemini": {"command": "gemini -p", "mode": "arg",
               "desc": "Gemini CLI (gemini -p <prompt>)"},
    "agy":    {"command": "agy --prompt", "mode": "arg",
               "desc": "agy (agy --prompt <prompt>)"},
}

# Above this size an argv-passed prompt risks hitting the OS argument limit
ARG_PROMPT_WARN_BYTES = 120000

class LLMConfigError(Exception):
    pass

def load_config():
    """Return the saved configuration as a dict, or None if it does not exist."""
    if not os.path.isfile(CONFIG_PATH):
        return None
    cfg = {}
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            cfg[key.strip()] = value.strip()
    if not cfg.get("LLM_COMMAND"):
        return None   # the file holds other settings (eLecTra's), but no LLM was chosen yet
    cfg.setdefault("LLM_PROMPT_MODE", "arg")
    if cfg["LLM_PROMPT_MODE"] not in ("stdin", "arg"):
        raise LLMConfigError(f"LLM_PROMPT_MODE in {CONFIG_PATH} must be 'stdin' or 'arg'")
    return cfg

def save_config(name, command, mode):
    """Writes the LLM keys; the file's other lines (eLecTra's settings, comments) are kept."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    values = {"LLM_CLI": name, "LLM_COMMAND": command, "LLM_PROMPT_MODE": mode}
    lines = []
    if os.path.isfile(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    else:
        lines = ["# eLecTra configuration (edit by hand, run 'electra --configure', or use the app's Settings)",
                 "# LLM_PROMPT_MODE: 'stdin' pipes the prompt to the command,",
                 "#                  'arg' appends it as the last argument."]
    out, done = [], set()
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in values:
            if key not in done:
                out.append(f"{key}={values[key]}")
                done.add(key)
            continue
        out.append(line)
    out += [f"{k}={v}" for k, v in values.items() if k not in done]
    tmp = CONFIG_PATH + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, CONFIG_PATH)

def get_config():
    cfg = load_config()
    if cfg is None:
        raise LLMConfigError(f"no LLM configured ({CONFIG_PATH} not found); run 'electra --configure'")
    return cfg

def command_argv(cfg):
    argv = shlex.split(cfg["LLM_COMMAND"])
    if not argv:
        raise LLMConfigError(f"LLM_COMMAND in {CONFIG_PATH} is empty")
    return argv

def run_llm(prompt, timeout=None):
    """Send prompt to the configured LLM CLI. Returns a subprocess.CompletedProcess with text stdout/stderr."""
    cfg = get_config()
    argv = command_argv(cfg)
    if cfg["LLM_PROMPT_MODE"] == "stdin":
        return subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=timeout)
    if len(prompt.encode("utf-8")) > ARG_PROMPT_WARN_BYTES:
        print(f"[llm] Warning: prompt is {len(prompt)} chars; it may exceed the OS limit for a single argument. "
              f"Consider a CLI that supports LLM_PROMPT_MODE=stdin.", file=sys.stderr)
    return subprocess.run(argv + [prompt], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)

def prompt_user(question, default=None):
    suffix = f" [{default}]" if default else ""
    answer = input(f"{question}{suffix}: ").strip()
    return answer or (default or "")

def configure():
    if not sys.stdin.isatty():
        raise LLMConfigError("interactive configuration requires a terminal; run 'electra --configure'")

    current = load_config()
    names = list(PRESETS)
    default_choice = "1"
    print("eLecTra: choose the command-line tool used to call the LLM.")
    for i, name in enumerate(names, 1):
        p = PRESETS[name]
        found = "" if shutil.which(shlex.split(p["command"])[0]) else "  (not found in PATH)"
        print(f"  {i}) {name:<7} {p['desc']}{found}")
        if current and current.get("LLM_CLI") == name:
            default_choice = str(i)
    custom_idx = len(names) + 1
    print(f"  {custom_idx}) custom  Any other command")
    if current and current.get("LLM_CLI") not in PRESETS:
        default_choice = str(custom_idx)

    while True:
        choice = prompt_user("Selection", default_choice)
        if choice.isdigit() and 1 <= int(choice) <= custom_idx:
            break
        print(f"Please enter a number between 1 and {custom_idx}.")

    idx = int(choice)
    if idx <= len(names):
        name = names[idx - 1]
        command, mode = PRESETS[name]["command"], PRESETS[name]["mode"]
    else:
        name = "custom"
        prev_cmd = current.get("LLM_COMMAND") if current and current.get("LLM_CLI") == "custom" else None
        while True:
            command = prompt_user("Command to run (e.g. 'mycli --prompt')", prev_cmd)
            if command and shlex.split(command):
                break
            print("The command cannot be empty.")
        while True:
            mode = prompt_user("Pass the prompt via 'stdin' or as the last 'arg'", "stdin").lower()
            if mode in ("stdin", "arg"):
                break
            print("Please answer 'stdin' or 'arg'.")

    binary = shlex.split(command)[0]
    if not shutil.which(binary):
        print(f"Warning: '{binary}' is not currently in PATH.", file=sys.stderr)

    save_config(name, command, mode)
    print(f"Saved LLM configuration to {CONFIG_PATH}: {command} (prompt via {mode})")

def main():
    parser = argparse.ArgumentParser(description="Manage and invoke the eLecTra LLM command-line tool")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--configure", action="store_true", help="Interactively choose the LLM CLI")
    group.add_argument("--ensure", action="store_true", help="Configure only if no configuration exists")
    group.add_argument("--show", action="store_true", help="Print the current configuration")
    group.add_argument("--binary", action="store_true", help="Print the configured executable name")
    group.add_argument("--run", action="store_true", help="Read a prompt from stdin and print the LLM reply")
    args = parser.parse_args()

    try:
        if args.configure:
            configure()
        elif args.ensure:
            if load_config() is None:
                print(f"No LLM configuration found at {CONFIG_PATH}.")
                configure()
        elif args.show:
            cfg = get_config()
            print(f"Config file: {CONFIG_PATH}")
            for key in ("LLM_CLI", "LLM_COMMAND", "LLM_PROMPT_MODE"):
                print(f"{key}={cfg.get(key, '')}")
        elif args.binary:
            print(command_argv(get_config())[0])
        elif args.run:
            res = run_llm(sys.stdin.read())
            sys.stdout.write(res.stdout)
            sys.stderr.write(res.stderr)
            return res.returncode
    except LLMConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nConfiguration aborted.", file=sys.stderr)
        return 130
    return 0

if __name__ == "__main__":
    sys.exit(main())
