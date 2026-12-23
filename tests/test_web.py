"""Полнота английского перевода панели: новый русский текст без перевода роняет тест."""

import re
from pathlib import Path

from bs4 import BeautifulSoup

from app.i18n import EN_ERRORS

APP = Path(__file__).parent.parent / "app"
WEB = APP / "web"
CYRILLIC = re.compile(r"[а-яё]", re.IGNORECASE)
STRING = r'"((?:[^"\\\n]|\\.)*)"'


def _dictionary(name: str) -> dict[str, str]:
    source = (WEB / "i18n.js").read_text(encoding="utf-8")
    body = re.search(rf"const {name} = \{{\n(.*?)\n\}};", source, re.DOTALL)[1]
    pairs = re.findall(rf"^\s*{STRING}:\s*{STRING},$", body, re.MULTILINE)
    assert len(pairs) == len(re.findall(r'",$', body, re.MULTILINE)) == len(dict(pairs))
    return dict(pairs)


def test_dictionaries_are_translated():
    for name in ("EN", "EN_SERVER"):
        for ru, en in _dictionary(name).items():
            assert CYRILLIC.search(ru)
            assert en and not CYRILLIC.search(en), ru
            assert sorted(re.findall(r"\{\w+\}", ru)) == sorted(re.findall(r"\{\w+\}", en)), ru


def test_every_panel_text_has_translation():
    script = re.sub(r"(^|\s)//.*$", "", (WEB / "app.js").read_text(encoding="utf-8"), flags=re.MULTILINE)
    page = BeautifulSoup((WEB / "index.html").read_text(encoding="utf-8"), "lxml")
    texts = set(re.findall(STRING, script)) | {text.strip() for text in page.find_all(string=True)}
    texts |= {node["aria-label"] for node in page.select("[aria-label]")}
    used = {text for text in texts if CYRILLIC.search(text)}
    assert used == set(_dictionary("EN"))
    # Русский текст в шаблонных строках словарь не поймает
    assert not CYRILLIC.search(re.sub(STRING, "", script))


def test_telegram_and_panel_translate_errors_the_same_way():
    assert EN_ERRORS.items() <= _dictionary("EN_SERVER").items()


def test_every_server_message_has_translation():
    raised = re.compile(
        r'(?:HTTPException\(\d+, |ClaimerError\(|SourceError\(|ValueError\(|error=|"detail": |\bor )f?"([^"]*)"'
    )
    files = [APP / "main.py", APP / "models.py", APP / "claim_service.py", APP / "scanner.py"]
    for folder in ("api", "claimers", "sources"):
        files += (APP / folder).glob("*.py")
    messages = [text for file in files for text in raised.findall(file.read_text(encoding="utf-8"))]
    assert "лицензия не выдана" in messages and "пустой ответ ASF" in messages
    for message in messages:
        left = message
        for ru, en in _dictionary("EN_SERVER").items():
            left = left.replace(ru, en)
        assert not CYRILLIC.search(left), message
