"""Облегчённая версия портфеля из той же сборки данных."""

import re

NOTICE = "Версия без выгрузок. Чтобы скачать Excel или PDF, откройте стандартную версию на ФИР в папке «Система управления»."

# Эти блоки создаёт генератор отчёта. Данные для экранных таблиц и фильтров
# (включая интерактивную матрицу) остаются в документе.
_EXPORT_DATA = re.compile(
    r'<script type="application/octet-stream" id="(?:d-decline-|d-out-)[^"]+">[^<]*</script>'
    r'<script>window\.(?:annualDeclines|__OFD)=.*?</script>',
    re.S,
)
_EXPORT_CODE = re.compile(r'<script id="portfolio-(?:xlsx|matrix-export)">.*?</script>', re.S)
_EXPORT_BUTTONS = re.compile(r'<button\b[^>]*\bclass="(?:lvl-pdf|gd-export|xls-btn|of-detail)"[^>]*>[^<]*</button>')


def without_exports(html: str) -> str:
    html = _EXPORT_DATA.sub("", html)
    html = _EXPORT_CODE.sub("", html)
    html = _EXPORT_BUTTONS.sub("", html)
    html = html.replace('<div class="xls-bar"></div>', '')
    html = html.replace('<body>', '<body data-no-exports>')
    html = html.replace(
        '<div class="rep-meta">',
        f'<div class="rep-meta"><strong class="no-export-notice">{NOTICE}</strong> ',
        1,
    )
    return re.sub(
        r'(<section class="hlp-step" data-title="Выгрузки">).*?(</section>)',
        lambda match: f'{match[1]}<p class="hlp-tip">{NOTICE}</p>{match[2]}',
        html,
        count=1,
        flags=re.S,
    )
