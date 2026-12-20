"""Check local Markdown links and images without contacting external services."""

from functools import cache
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
# Inline destinations, reference definitions and HTML links used in the docs.
LINK = re.compile(r'''(?:\]\(\s*|^\s*\[[^\]]+\]:\s*|(?:href|src)=["'])<?([^\s)"'<>]+)''')


@cache
def lines(path):
    """Skip fenced examples while retaining heading text."""
    fence = None
    result = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        marker = re.match(r"^\s*(```+|~~~+)", line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = None
        elif not fence:
            result.append((number, line))
    return result


@cache
def anchors(path):
    result = set()
    for _, line in lines(path):
        match = re.match(r"^#{1,6}\s+(.+)$", line)
        if match:
            title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", match[1])
            base = re.sub(r"[^\w -]", "", title.strip().lower()).replace(" ", "-")
            anchor = base
            index = 0
            while anchor in result:
                index += 1
                anchor = f"{base}-{index}"
            result.add(anchor)
    return result


def check(path, link):
    url = urlsplit(link)
    if url.scheme in {"http", "https", "mailto"} or url.netloc:
        return
    target = (path.parent / unquote(url.path)).resolve() if url.path else path
    if url.scheme or not target.is_relative_to(ROOT) or not target.exists():
        raise ValueError("missing or non-repository destination")
    if url.fragment and target.suffix == ".md" and unquote(url.fragment) not in anchors(target):
        raise ValueError("unknown heading")


def main():
    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), *(ROOT / ".github").rglob("*.md")]
    errors = 0
    for page in sorted(pages):
        for number, line in lines(page):
            for link in LINK.findall(re.sub(r"`[^`]*`", "", line)):
                try:
                    check(page, link)
                except ValueError as exc:
                    print(f"{page.relative_to(ROOT)}:{number} {exc}")
                    errors += 1
    if errors:
        raise SystemExit(f"{errors} broken links")
    print(f"Checked local links in {len(pages)} Markdown files.")


if __name__ == "__main__":
    main()
