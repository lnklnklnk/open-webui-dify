"""Check repository sources or a freshly extracted archive before rendering a tool."""

from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PRIVATE_DIRS = {"build", "dist", "dify-workflows", ".venv", "__pycache__"}
PRIVATE_SUFFIXES = (
    ".crt", ".cer", ".der", ".pem", ".key", ".p12", ".pfx", ".har", ".log",
    ".sqlite", ".sqlite3", ".db", ".pyc", ".zip", ".tar", ".tar.gz", ".tgz",
)


def sources():
    if (ROOT / ".git").exists():
        names = subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=ROOT, text=True,
        )
        return [ROOT / name for name in names.split("\0") if name]
    return [path for path in ROOT.rglob("*") if path.is_file() or path.is_symlink()]


def check(path):
    name = path.name.lower()
    if (path.is_symlink() or not path.is_file()
            or PRIVATE_DIRS.intersection(part.lower() for part in path.relative_to(ROOT).parts)
            or name.startswith(".env") or name.endswith(PRIVATE_SUFFIXES)
            or re.search(r"\.(sqlite3?|db)-(shm|wal|journal)$", name)):
        raise SystemExit("Unexpected private or generated file. Check the source file list locally.")
    if path.suffix == ".py":
        source = path.read_text(encoding="utf-8")
        if re.search(r"^_SITE\s*=", source, re.MULTILINE) and path != ROOT / "dify_workflows.py":
            raise SystemExit("Unexpected second tool template or rendered copy.")


def main():
    paths = sources()
    for path in paths:
        check(path)
    for required in (
        "LICENSE", "README.md", "dify_workflows.py", "configure.py", "SECURITY.md",
        "tests/test_schemas.py", "tests/webui-0.14.3.json",
    ):
        if ROOT / required not in paths:
            raise SystemExit(f"Missing source file {required}")
    tool = (ROOT / "dify_workflows.py").read_text(encoding="utf-8")
    if re.findall(r"^_SITE\s*=.*$", tool, re.MULTILINE) != ["_SITE = {}"]:
        raise SystemExit("The distribution must contain the unconfigured tool template.")
    print(f"Checked {len(paths)} source files.")


if __name__ == "__main__":
    main()
