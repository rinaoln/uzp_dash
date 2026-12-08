"""Общий шаблон вкладок ГОСБ. Исходную разметку строят те же функции отчёта."""
import json
import re


# Шапки остаются в документе для поиска, навигации и тура. Отдельные строки
# таблиц и элементы SVG повторяются даже у подразделений с разным числом строк.
_CARD = re.compile(r'(<dialog class="gd gp" id="([^"]+)">.*?</nav>)(.*?)(</div></dialog>)', re.S)
_SCRIPT = re.compile(r'<script\b[^>]*>.*?</script>', re.S)
_BLOCK = re.compile(r'(?=<(?:tr|section|path|rect|text|circle|line)\b)')
_NUMBER = re.compile(r'([0-9]+(?:[.,\u202f][0-9]+)*)')


def share_cards(html: str) -> str:
    """Разделяем оформление и значения без округления или повторного расчёта."""
    templates = {}
    cards = {}

    def store(match):
        header, key, panes, closing = match.groups()
        # Регистрация детализации оттока выполняется при загрузке, как и раньше.
        scripts = _SCRIPT.findall(panes)
        layout, values = [], []
        for block in _BLOCK.split(_SCRIPT.sub('', panes)):
            if not block:
                continue
            parts = _NUMBER.split(block)
            template = tuple(parts[::2])
            layout.append(templates.setdefault(template, len(templates)))
            values.extend(parts[1::2])
        cards[key] = [layout, values]
        return header + closing + "".join(scripts)

    html = _CARD.sub(store, html)
    if not cards:
        return html
    payload = json.dumps([list(templates), cards], ensure_ascii=False, separators=(',', ':'))
    # Текст шаблонов не должен завершать script при разборе HTML.
    payload = payload.replace('<', r'\u003c')
    data = '<script type="application/json" id="gosb-templates">' + payload + '</script>'
    body, closing, tail = html.rpartition('</body>')
    return body + data + closing + tail
