"""The page scripts, read as text: there is no JavaScript engine in the tests, so this catches what a renamed or
removed helper would break only when somebody opens the page."""

import re
from pathlib import Path

import pytest

WEB = Path(__file__).parents[1] / "src" / "wattdisco" / "web"
IMPORT = re.compile(r'import\s*\{([^}]*)\}\s*from\s*"[./]*([\w-]+\.js)"')
PAGES = sorted([*WEB.glob("*.js"), *WEB.glob("*.html")])


def script(page: Path) -> str:
    text = page.read_text(encoding="utf-8")
    if page.suffix == ".html":
        text = "\n".join(re.findall(r'<script type="module">(.*?)</script>', text, re.S))
    return text


def exports(name: str) -> set[str]:
    text = (WEB / name).read_text(encoding="utf-8")
    names = set(re.findall(r"^export (?:async )?(?:function\*?|const|let|class) ([\w$]+)", text, re.M))
    for group in re.findall(r"^export \{([^}]*)\}", text, re.M):
        names |= {part.split(" as ")[-1].strip() for part in group.split(",")}
    return names


def imports(text: str):
    """(file, name there, name here) of every import."""
    for group, file in IMPORT.findall(text):
        for part in filter(None, (p.strip() for p in group.split(","))):
            there, _, here = part.partition(" as ")
            yield file, there, here or there


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_import_exists_and_is_used(page):
    text = script(page)
    code = re.sub(r"//[^\n]*|/\*.*?\*/", "", IMPORT.sub("", text), flags=re.S)
    for file, there, here in imports(text):
        assert there in exports(file), f"{page.name} imports {there}, which {file} does not export"
        assert re.search(rf"(?<![\w$]){re.escape(here)}(?![\w$])", code), f"{page.name} never uses {here}"


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_id_a_script_looks_up_is_on_the_page(page):
    """`$("name")` with a plain name must be an id in the page itself (or one its script makes)."""
    if page.suffix != ".html":
        return
    html = page.read_text(encoding="utf-8")
    known = set(re.findall(r'\bid="([\w-]+)"', html)) | set(re.findall(r'\bid[:=] ?"([\w-]+)"', html))
    known |= {i for group in re.findall(r"\.id = [`\"]([\w-]+)", html) for i in [group]}
    missing = {i for i in re.findall(r'\$\("([\w-]+)"\)', script(page)) if i not in known}
    assert not missing, f"{page.name} looks up ids that are not there: {sorted(missing)}"
