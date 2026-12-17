"""Links from the deployment files into this repo (Dockerfile label, Unraid template, docs).

Published images keep their Unraid icon URL for good, and installed Unraid templates keep
theirs, so a file they link to must not move or disappear.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = "https://raw.githubusercontent.com/Fahmula/kash/main/"


def test_raw_links_point_at_files_in_this_repo() -> None:
    for name in ("Dockerfile", "unraid/my-kash.xml", "docs/DEPLOYMENT.md"):
        links = re.findall(re.escape(RAW) + r"([^\"<`\s\\]+)", (ROOT / name).read_text())
        assert links, f"{name} has no link into this repo"
        for path in links:
            assert (ROOT / path).is_file(), f"{name} links {path}, which isn't in the repo"


def test_the_image_and_the_unraid_template_use_the_same_icon() -> None:
    label = re.search(r'net\.unraid\.docker\.icon="([^"]+)"', (ROOT / "Dockerfile").read_text())
    icon = re.search(r"<Icon>([^<]+)</Icon>", (ROOT / "unraid/my-kash.xml").read_text())
    assert label and icon and label[1] == icon[1]
    assert label[1].startswith(RAW) and label[1].endswith(".png")
