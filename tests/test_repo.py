"""Repo hygiene: no broken relative links, required files present, no secrets committed."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _local_targets(text: str):
    for m in re.finditer(r"!?\[[^\]]*\]\(([^)\s]+)\)", text):
        t = m.group(1)
        if not re.match(r"^(https?:|mailto:|#)", t):
            yield t.split("#")[0]


def test_readme_relative_links_and_images_exist():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)  # commented-out images are not rendered, so they cannot be broken
    missing = [t for t in _local_targets(text) if t and not (ROOT / t).exists()]
    assert missing == [], f"broken links in README.md: {missing}"


def test_readme_has_no_markdown_link_inside_a_url_or_code_block():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not re.search(r"\[https?://[^\]]+\]\(https?://", text), "a URL is wrapped as a markdown link"


def test_index_html_local_assets_exist():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    for t in re.findall(r'(?:href|src)="([^"#:]+)"', html):
        assert (ROOT / t).exists(), t


def test_readme_eval_markers_present():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "<!-- EVAL_TABLE_START -->" in text and "<!-- EVAL_TABLE_END -->" in text


def test_required_deploy_files_exist():
    for f in ("api/debug.py", "requirements.txt", "vercel.json", "index.html", "app.js", "styles.css", "LICENSE"):
        assert (ROOT / f).exists(), f


def test_no_env_file_or_key_like_strings_are_tracked():
    try:
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return  # not a git checkout
    assert not [f for f in files if Path(f).name == ".env"]
    pattern = re.compile(r"bc_live_[A-Za-z0-9]{12,}|sk-[A-Za-z0-9]{20,}")
    for f in files:
        p = ROOT / f
        if p.suffix in {".py", ".md", ".js", ".html", ".json", ".txt", ".yml"} and p.is_file() and "tests/" not in f:
            assert not pattern.search(p.read_text(encoding="utf-8", errors="ignore")), f
