"""Guard against stale CSS: every class used in templates must exist.

Tailwind only ships the classes it finds in the templates. If this test fails,
run ``./scripts/build_css.sh`` and commit the updated tailwind.min.css.
"""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "src" / "kash" / "web"
CSS = WEB / "static" / "css"

# Provided by the vendored DaisyUI stylesheet, not by Tailwind.
DAISYUI = re.compile(
    r"^(?:[a-z-]+:)*(?:(?:badge|btn|checkbox|input|modal|select|textarea|toggle)(?:-[a-z0-9-]+)?"
    r"|(?:bg|text|border|divide)-base-(?:100|200|300|content)(?:/\d+)?)$"
)
# Hooks for JavaScript / HTMX, not styles.
JS_HOOKS = {
    "action-row",
    "condition-row",
    "group-container",
    "group-content",
    "htmx-indicator",  # styled by HTMX itself
    "kash-slice",  # dashboard donut: JavaScript hooks for the hover highlight
    "kash-legend",
    "kc-narrow",  # dashboard Customize panel
    "kc-wider",
    "kc-tabs",
    "kash-sheet-footer",
    "rule-existing",
    "rule-new",
    "rule-section",
    "tx-modal-next",
}
JINJA = re.compile(r"\{[{%].*?[%}]\}")


def _escape(cls: str) -> str:
    return "." + re.sub(r"([:\[\]/.%()!#,])", r"\\\1", cls)


def _template_classes() -> set[str]:
    found: set[str] = set()
    for path in (WEB / "templates").rglob("*.html"):
        for match in re.finditer(r'class="([^"]*)"', path.read_text()):
            found.update(JINJA.sub(" ", match.group(1)).split())
    return found


def test_tailwind_css_is_v3_build() -> None:
    css = (CSS / "tailwind.min.css").read_text()
    if not css.strip():  # placeholder checkouts without built assets
        return
    assert "tailwindcss v3" in css


def test_every_template_class_is_defined() -> None:
    css = (CSS / "tailwind.min.css").read_text() + (CSS / "app.css").read_text()
    if "tailwindcss v3" not in css:
        return
    missing = sorted(
        c
        for c in _template_classes()
        if c not in JS_HOOKS and not DAISYUI.match(c) and _escape(c) not in css
    )
    assert not missing, (
        "Classes missing from tailwind.min.css; run ./scripts/build_css.sh: " + ", ".join(missing)
    )


def test_every_daisyui_class_is_in_the_trimmed_daisyui() -> None:
    """daisyui.min.css keeps only what the templates use (scripts/trim_daisyui.py)."""
    daisy = (CSS / "daisyui.min.css").read_text()
    if "trim_daisyui" not in daisy:  # the full, untrimmed file has everything
        return
    others = (CSS / "tailwind.min.css").read_text() + (CSS / "app.css").read_text()
    missing = sorted(
        c
        for c in _template_classes()
        if DAISYUI.match(c) and _escape(c) not in daisy and _escape(c) not in others
    )
    assert not missing, (
        "DaisyUI classes missing from daisyui.min.css; run ./scripts/build_css.sh: "
        + ", ".join(missing)
    )
