"""Build Kash's DaisyUI stylesheet: only the parts the templates use.

DaisyUI's ready-made full.css is ~2.9 MB (every component, 32 themes). Kash uses a dozen
components and the light/dark themes, so this keeps:

- every rule that doesn't need a class (base styles, :root, the light and dark themes);
- every selector whose classes all appear somewhere in the templates, the web Python
  code or the static JavaScript (classes inside :not()/:is()/:where()/:has() don't
  count, so state selectors are kept);
- every @keyframes / @font-face, and @media / @supports blocks that still have rules.

Other themes and selectors needing an unused class are dropped. Selector order is kept,
so the cascade is unchanged.

    uv run python scripts/trim_daisyui.py      (also run by ./scripts/build_css.sh)

The full file is downloaded once into .cache/ (pinned to DAISYUI_VERSION).
"""

import re
import sys
import urllib.request
from pathlib import Path

DAISYUI_VERSION = "4.12.10"
SOURCE_URL = f"https://cdn.jsdelivr.net/npm/daisyui@{DAISYUI_VERSION}/dist/full.min.css"
THEMES = {"light", "dark"}

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "kash" / "web"
CACHE = ROOT / ".cache" / f"daisyui-{DAISYUI_VERSION}-full.min.css"
OUTPUT = WEB / "static" / "css" / "daisyui.min.css"

CLASS = re.compile(r"\.((?:[A-Za-z0-9_-]|\\.)+)")
OTHER_THEME = re.compile(r"\[data-theme=['\"]?([\w-]+)['\"]?\]")


def used_tokens() -> set[str]:
    """Every word that could be a class name in the templates, web code and scripts."""
    tokens: set[str] = set()
    sources = [
        *(WEB / "templates").rglob("*.html"),
        *WEB.rglob("*.py"),
        *(WEB / "static" / "js").glob("kash*.js"),
    ]
    for path in sources:
        tokens.update(re.findall(r"[A-Za-z0-9_:/.\[\]%!-]+", path.read_text()))
    return tokens


def find_block_end(css: str, start: int) -> int:
    """Index just past the "}" matching the "{" at ``start`` (strings skipped)."""
    depth, i, quote = 0, start, ""
    while i < len(css):
        ch = css[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced braces")


def split_top_level(selector_list: str) -> list[str]:
    """Split "a, b:is(c, d)" on commas outside brackets and parentheses."""
    parts, depth, current = [], 0, ""
    for ch in selector_list:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    parts.append(current)
    return parts


def strip_groups(selector: str) -> str:
    """The selector without (...) and [...] contents: what an element itself must have."""
    out, depth = "", 0
    for ch in selector:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0:
            out += ch
    return out


def keep_selector(selector: str, used: set[str]) -> bool:
    themes = OTHER_THEME.findall(selector)
    if any(theme not in THEMES for theme in themes):
        return False
    if "theme-controller" in selector and "theme-controller" not in used:
        return False
    required = (c.replace("\\", "") for c in CLASS.findall(strip_groups(selector)))
    return all(name in used for name in required)


def trim(css: str, used: set[str]) -> str:
    out, i = [], 0
    while i < len(css):
        if css[i].isspace():
            i += 1
            continue
        brace = css.find("{", i)
        semicolon = css.find(";", i)
        if css[i] == "@" and semicolon != -1 and (brace == -1 or semicolon < brace):
            out.append(css[i : semicolon + 1])  # @charset / @import
            i = semicolon + 1
            continue
        if brace == -1:
            break
        end = find_block_end(css, brace)
        prelude, body = css[i:brace].strip(), css[brace + 1 : end - 1]
        if prelude.startswith(("@media", "@supports", "@layer", "@container")):
            inner = trim(body, used)
            if inner:
                out.append(f"{prelude}{{{inner}}}")
        elif prelude.startswith("@"):
            out.append(css[i:end])  # @keyframes, @font-face, ...
        else:
            selectors = [s for s in split_top_level(prelude) if keep_selector(s.strip(), used)]
            if selectors:
                out.append(f"{','.join(s.strip() for s in selectors)}{{{body}}}")
        i = end
    return "".join(out)


def main() -> None:
    if not CACHE.exists():
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading DaisyUI {DAISYUI_VERSION} full.css...")
        with urllib.request.urlopen(SOURCE_URL) as response:
            CACHE.write_bytes(response.read())
    source = re.sub(r"/\*.*?\*/", "", CACHE.read_text(), flags=re.S)
    trimmed = trim(source, used_tokens())
    header = (
        f"/* DaisyUI {DAISYUI_VERSION} (MIT), only what Kash uses: built by "
        "scripts/trim_daisyui.py from full.css. Don't edit by hand. */\n"
    )
    OUTPUT.write_text(header + trimmed + "\n")
    size = f"{len(source) // 1024} KB -> {len(trimmed) // 1024} KB"
    print(f"Built {OUTPUT.relative_to(ROOT)}: {size}")


if __name__ == "__main__":
    sys.exit(main())
