"""Сборка apple-страницы дэша tb_health.

Отчёт двухуровневый и живёт в одном файле: вкладка СБ (единица разбора — ТБ) и по
вкладке на каждый ТБ (единица — ГОСБ). Структура уровня одна и та же: вердикт области,
из чего сложился прогноз, матрица «единица × сегмент», карточки единиц с оверлеем
разбора и — только на уровне ТБ — интерактивный список организаций к работе.
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from ...registry import Context, dashboard
from ...render import components as C
from ...render import page
from ...render import veil
from ... import progress
from . import analyze, bank, outflow_view, prompts, queries, segments, snapshot, visual
from .compact import compact_report
from .no_exports import without_exports
from .card_templates import share_cards
from .freshness import orgs_snapshot

SEG_ORDER = segments.ORDER   # короткие названия сегментов (КСБ, РГС, …)
# Ключ варианта «без фильтра» в разделе «Отток». Звёздочка, а не пустая
# строка: пустое значение data-атрибута теряется при копировании разметки.
ALL_SEG = "*"

# Оформление отчёта собрано пользователем и лежит рядом, в assets/:
#   ux.css / ux.js.txt — его стиль и скрипт, скопированы из его файла БАЙТ В БАЙТ.
#     Скрипт перестраивает готовую страницу (боковая колонка, поля выбора ТБ/ГОСБ,
#     сворачивание разделов) и ищет разделы по заголовкам — поэтому заголовки ниже
#     совпадают с его SECTION_DESCRIPTIONS посимвольно. Руками эти файлы не
#     причёсываем: новая версия дизайна заменяется простой перезаписью.
#   ux-fix.css — наши правки поверх его стиля (например, чтобы «Разделы страницы»
#     влезали без ползунка); держим отдельно, чтобы ux.css оставался копией макета.
#   help.* — памятка «Как пользоваться дэшбордом», всплывающее окно при открытии.
#
# ПОЧЕМУ СКРИПТЫ ЛЕЖАТ ПОД РАСШИРЕНИЕМ .js.txt, а не .js
# Проект уезжает в закрытый контур почтой, а почтовый фильтр вырезает вложения с
# расширением .js — письмо доходило без двух файлов, и отчёт собирался без скрипта.
# Содержимое при этом остаётся байт в байт тем же: меняется только имя файла, и
# свойство «копия макета» сохраняется. Новую версию дизайна класть сюда так же —
# перезаписью, переименовав в .js.txt. На готовый HTML это никак не влияет: скрипт
# всё равно встраивается в документ текстом, отдельных .js-файлов отчёт не имеет.
_ASSETS = Path(__file__).with_name("assets")
TITLE = "Анализ портфеля получателей заработной платы"
# Подзаголовок — часть названия отчёта, а не подпись конкретной сборки: месяц
# прогноза и дата обновления стоят отдельной строкой ниже (см. `meta` в page).
SUBTITLE = "Прогноз выполнения планов"

# Легенда под шапкой — из дизайна пользователя; цвета подписаны границами, потому
# что раскраска везде идёт по одному правилу (C.status_of) и по одному числу —
# выполнению прогноза. Про невыполненные сегменты говорит бейдж на карточке, а не
# цвет: единица с выполнением 107% и одним слабым сегментом — зелёная.
_LEGEND = (
    '<div class="legend">\n'
    '<span class="lg-item"><span class="lg-dot good"></span><b>план выполняется</b> — '
    'от 100%</span>\n'
    '<span class="lg-item"><span class="lg-dot warn"></span><b>план близок к выполнению</b> — '
    '95–100%</span>\n'
    '<span class="lg-item"><span class="lg-dot bad"></span><b>план не выполняется</b> — '
    'ниже 95%</span>\n'
    '</div>\n'
)


# Тонкая строка под вкладками вместо модального окна при открытии.
#
# Памятка открывалась сама, на девять шагов, и первым, что видел читатель,
# был список изменений выпуска. Теперь памятка открывается по кнопке: одна
# ссылка ведёт в начало инструкции, вторая — сразу в «Что нового».
def _help_bar() -> str:
    return (
        '<div class="help-bar">'
        '<span class="hb-t">Первый раз в отчёте?</span>'
        '<button type="button" class="hb-l" onclick="hlpOpenStep(0)">'
        'Как пользоваться отчётом</button>'
        '<button type="button" class="hb-l" onclick="hlpOpenStep(-1)">'
        'Что нового в выпуске</button>'
        '</div>'
    )


# Маска на время перестройки раскладки.
#
# ux.js стоит в самом конце документа и перекладывает готовую страницу: собирает
# боковую колонку, сворачивает разделы, выносит «Управление портфелем» в окно.
# Документ весит мегабайты, браузер успевает нарисовать исходную вёрстку раньше,
# чем дойдёт до скрипта, — и читатель на секунду видит «старый дизайн», который на
# самом деле есть просто неперестроенная разметка.
#
# Класс ставит САМ СКРИПТ, а не разметка. Если JS выключен или вырезан почтовым
# фильтром, класс не появится и страница останется видимой — пустой экран вместо
# отчёта был бы куда хуже мерцания. По той же причине стоит таймаут: ошибка внутри
# ux.js не должна оставить документ под маской навсегда.
#
# Не даём исходному help.js открыть первый шаг раньше настройки навигации.
# После завершения раскладки _WHATS_NEW_JS открывает сразу «Что нового» при
# каждом открытии HTML, независимо от прежней отметки в localStorage.
_BOOT_JS = (
    '<script>document.documentElement.classList.add("js-boot");'
    'setTimeout(function(){document.documentElement.classList.remove("js-boot");},'
    '4000);'
    'try{localStorage.setItem("tb_health.help.hidden","1");}catch(e){}'
    '</script>'
)
# Доводка раскладки ПОСЛЕ скрипта дизайна и снятие маски.
#
# Скрипт дизайна раскладывает блоки карточки ГОСБ в своём порядке: «Разбор по
# сегментам», затем отток, затем всё остальное — и динамика за 12 месяцев уезжает
# в самый низ. Читать её там поздно: это то, с чего разбор начинается. Переставляем
# сами, потому что порядок задаётся файлом дизайнера, а он остаётся копией макета.
_REVEAL_JS = """
<script>
(function(){
  function h4text(b){ var h = b.querySelector(':scope > h4'); return h ? h.textContent.trim() : ''; }
  document.querySelectorAll('dialog.gd .gd-sheet').forEach(function(sheet){
    var blocks = Array.prototype.slice.call(sheet.querySelectorAll(':scope > .gd-block'));
    var trend = null, seg = null;
    blocks.forEach(function(b){
      var t = h4text(b);
      if(t.indexOf('Динамика за 12 месяцев') === 0) trend = b;
      else if(t.indexOf('Разбор по сегментам') === 0) seg = b;
    });
    if(trend && seg && trend.compareDocumentPosition(seg) & Node.DOCUMENT_POSITION_PRECEDING){
      sheet.insertBefore(trend, seg);
    }
  });
  document.documentElement.classList.remove('js-boot');
})();
</script>
"""


def _asset(name: str) -> str:
    """Файл оформления как есть. newline="" — чтобы копия не отличалась от оригинала."""
    # open(), а не Path.read_text(newline=...): аргумент newline у read_text появился
    # только в Python 3.13, а на DataLab стоит версия старше
    with open(_ASSETS / name, encoding="utf-8", newline="") as f:
        return f.read()


@dashboard("tb_health")
def build(ctx: Context) -> str:
    """Отчёт СБ → ТБ → ГОСБ одним файлом.

    Отчёт всегда строится по ВСЕМУ банку: вкладка СБ (единица разбора — ТБ) и по
    вкладке на каждый ТБ (единица — ГОСБ). Разбор одного ТБ и разбор банка нужны
    рядом, а не в разных файлах, поэтому уровни живут вкладками одного документа.

    Порядок шагов задан ценой запросов, а не удобством чтения: сначала ОДИН проход в
    БД по всему банку (`bank.load`), затем все уровни считаются без БД (`prepare`),
    затем ОДИН запрос текстов активностей сразу по всем аудиторским пулам, и только
    потом идёт LLM. Раньше каждый из 13 уровней ходил в БД сам, и одни и те же
    таблицы читались по 12 раз.
    """
    prompts.reset_gateway()
    # словарь подсказок собирается по ходу разметки; в одном процессе отчёт
    # могут собрать дважды, и остатки прошлой сборки в нём не нужны
    _HELP_TEXTS.clear()
    _HID.clear()
    captured_at = datetime.now(snapshot.MOSCOW)
    b = bank.load(ctx)

    # Порядок вкладок — алфавитный, и сортируется он здесь, а не полагается на
    # ORDER BY: сортировка строк в СУБД зависит от collation базы, и в закрытом
    # контуре «СибБ» могло встать перед «СЗБ» просто из-за регистра.
    levels_tb = sorted(((int(r.tb_id), str(r.tb_short_name), str(r.tb_full_name))
                        for r in b.tbs.itertuples()),
                       key=lambda x: analyze._ru_key(x[1]))
    preps = []
    for i, (tb_id, short, full) in enumerate(levels_tb, start=1):
        progress.step(f"═══ ТБ {short} ({i} из {len(levels_tb)}) ═══")
        preps.append(analyze.prepare(b, tb_id, short, full))

    # Тексты активностей нужны ТОЛЬКО аудиту. При выключенном аудите этот запрос —
    # десятки секунд и миллионы строк впустую, поэтому его просто не делаем.
    if analyze.audit_enabled(ctx):
        text_df = bank.audit_texts(ctx.engine, b, analyze.audit_inns(preps))
    else:
        text_df = pd.DataFrame()
        progress.done("Аудит отработки отключён (llm_max_calls=0): тексты активностей "
                      "не читаем, причины берутся из правил")

    for a in preps:
        progress.step(f"═══ ТБ {a.tb_short}: разбор отработки ═══")
        analyze.finish(ctx, b, a, text_df)
        _log_llm_stats(a)

    sb = analyze.build_sb(b, preps)
    # карточка ТБ на уровне банка знает номер вкладки своего разбора — по ней и
    # устроен переход СБ → ТБ
    lvl_of = {a.tb_id: i + 1 for i, a in enumerate(preps)}
    for c in sb.gosb_cards:
        c["lvl"] = lvl_of.get(c["gosb_id"])

    ref_cur = str(b.dates.get("ref_cur", sb.ref_date))
    base = snapshot.load_base(ctx.output_dir, ref_cur, captured_at.date())
    for a in [sb] + preps:
        a.wow = snapshot.compare(base, a)
    if sb.wow.get("rcp"):
        progress.done(
            f"Изменение прогноза на {ref_cur} за неделю: "
            f"{sb.wow['was']['rcp']:,.0f} на {sb.wow['full']} → "
            f"{sb.verdict['rcp']['fact']:,.0f} сейчас "
            f"({sb.wow['rcp']['fc']:+,.0f} ФЛ)".replace(",", " "))
    else:
        progress.done(f"Нет сопоставимого снимка прогноза на {ref_cur} "
                      "за 7–8 дней назад")
    snapshot.save(ctx.output_dir, ref_cur, [sb] + preps, captured_at)

    # Сводку в шаблоне «Портфель ФЛ_Summary ТБ» сборка БОЛЬШЕ НЕ ПИШЕТ: файл
    # рядом с отчётом никто не забирал, а на проме он стоил лишнего времени.
    # Сам сборщик остался в summary_xlsx — если понадобится, его зовут отдельно.

    # Выводы по разделам — по вызову LLM на уровень, и это основное время отчёта.
    # ПОСЛЕДОВАТЕЛЬНО: параллельный вариант пробовали, корпоративный шлюз отвечает на
    # него 429 и после ретраев роняет запрос — из 12 уровней доходил один, остальные
    # получали фолбэк вместо выводов модели.
    levels = []
    for a in [sb] + preps:
        progress.step(f"LLM: выводы по разделам — {a.tb_short}")
        levels.append((a, prompts.section_narratives(ctx, a)))

    progress.step("Сборка HTML")
    bodies = "".join(
        f'<div class="lvl" id="lvl-{i}"{"" if i == 0 else " hidden"}>'
        f'{_level_body(a, story, i)}</div>'
        for i, (a, story) in enumerate(levels))
    d = sb.dates or {}
    # Дата обновления — время СБОРКИ отчёта, а не дата витрины: читатель открывает
    # файл из почты и первым делом спрашивает, насколько он свежий. Месяц прогноза
    # и закрытый месяц стоят рядом, в той же строке, — это и есть срез данных.
    # Отставание данных называется прямо. Отчёт собирают в октябре по закрытому
    # июню, и без этой подписи читатель считает прогноз свежим: месяц прогноза в
    # строке стоит, но сколько месяцев между ним и датой сборки — считать в
    # голове. Два месяца и больше — уже разговор о свежести витрины.
    lag = _data_lag(d.get("ref_closed", ""))
    lag_txt = (f' · данные отстают на {lag} '
               f'{_plural(lag, "месяц", "месяца", "месяцев")} от даты сборки'
               if lag >= 2 else "")
    meta = (f'Прогноз на {C.esc(d.get("label", sb.ref_date))} · '
            f'база — закрытый {C.esc(d.get("closed_label", ""))} · '
            f'организации — {C.esc(orgs_snapshot(d)["label"])} · '
            f'отчёт обновлён {datetime.now():%d.%m.%Y, %H:%M}{lag_txt}')

    html = page(
        title=TITLE,
        subtitle=SUBTITLE,
        meta=meta,
        body=(_BOOT_JS + _tabs([a for a, _ in levels]) + _help_bar() + bodies
              + _cell_dialog() + _tb_portfolio_dialog(sb, preps, b)
              + _HID.script(reusable=True) + _help_data() + _HELP_JS
              + _IND_JS + _SEGM_JS + _GD_JS + _LVL_JS + _OF_JS + _CELL_JS + _OFD_JS
              + _MX_JS + _TBDYN_JS + _FLOW_JS),
        # ux-fix.css — наши правки поверх дизайна (сам ux.css остаётся копией макета)
        # neon.css — палитра «Зарплатные проекты — Еженедельник»,
        # она перекрашивает всё, что выше. Убрать её — вернётся светлая pine-тема.
        css=(_asset("ux.css") + _asset("ux-fix.css") + _asset("help.css")
             + _asset("pine.css") + _asset("readability.css") + _asset("outflows.css")
             + _asset("neon.css")
             # главный экран в одно окно и все вкладки в панели — поверх темы
             + _asset("onescreen.css")),
        # скрипт дизайна — ПОСЛЕ .wrap: он переносит её содержимое в новую раскладку и
        # оборачивает gdOpen, поэтому идёт после всех остальных скриптов
        tail=(f'<script>{_asset("ux.js.txt")}</script>\n'
              # экран выбора раздела — сразу после скрипта дизайна и ДО снятия
              # маски: разделы прячутся под ней, а не на глазах у читателя
              f'{_HUB_JS}\n'
              # доводка поверх скрипта дизайна: порядок карточек и подписи полей
              f'{_UXFIX_JS}\n'
              # раскладка готова — снимаем маску, поставленную _BOOT_JS
              f'{_REVEAL_JS}\n'
              # кнопки выгрузки — ПОСЛЕ скрипта дизайна: он переставляет блоки,
              # и кнопка должна встать рядом с таблицей уже на новом месте
              f'{_XLS_JS}\n'
              f'{_asset("help.html")}<script>\n{_asset("help.js.txt")}</script>\n'
              # шаги памятки — наш скрипт ПОСЛЕ help.js: он оборачивает hlpOpen,
              # чтобы каждое открытие начиналось с первого шага
              f'{_HELP_STEPS_JS}\n'
              # прямой потомок <body> — на него ссылается печатный CSS в
              # ux-fix.css (скрывает всё, кроме этого блока, во время печати)
              f'<div id="print-root" aria-hidden="true"></div>'
              f'<script>{_asset("pine.js.txt")}</script>'
              # разделы в одно окно: вкладки внутри длинных разделов, свёрнутый
              # вывод — ПОСЛЕ pine.js: раскладка и кнопки выгрузки уже на месте
              f'<script>{_asset("onescreen.js.txt")}</script>'
              # подсказки-тур по главному экрану и странице ГОСБ — последним:
              # подсвечивает блоки уже в итоговой раскладке
              f'<script>{_asset("tour.js.txt")}</script>'
              f'{_WHATS_NEW_JS}'),
    )
    if ctx.params.get("include_no_exports"):
        ctx.variants["no_exports"] = compact_report(
            share_cards(without_exports(html)), f"{TITLE} · без выгрузок")
    return compact_report(share_cards(html), TITLE)


def _data_lag(ref_closed: str) -> int:
    """Сколько полных месяцев между закрытым месяцем витрины и сегодня."""
    try:
        y, m = int(str(ref_closed)[:4]), int(str(ref_closed)[5:7])
    except (TypeError, ValueError):
        return 0
    now = datetime.now()
    return max(0, (now.year - y) * 12 + (now.month - m))


def _tabs(levels: list) -> str:
    """Панель уровней. Липкая: при длинном разборе переход наверх не нужен."""
    btns = "".join(
        f'<button class="lvl-tab{" on" if i == 0 else ""}" data-lvl="{i}" '
        f'onclick="lvlGo({i})">{C.esc(a.tb_short)}</button>'
        for i, a in enumerate(levels))
    return f'<nav class="lvls">{btns}</nav>'


def _level_body(a: analyze.Analysis, story: dict, idx: int) -> str:
    """Содержимое одного уровня. Одинаково для СБ и для ТБ — меняется единица разбора.

    `idx` уходит в id элементов: в одном документе живут 13 отчётов, и повторяющийся
    id сломал бы и оверлеи, и списки организаций (по id их находит скрипт).

    Разделы собираются СПИСКОМ, а не склейкой строк: по этому же списку строится
    экран выбора раздела (плашки под плашкой прогноза), и состав у них обязан
    совпадать. Раздела, которого на уровне нет (у банка — списка организаций, у
    единицы без истории — динамики), не должно быть и среди плашек.
    """
    # ПОРЯДОК РАЗДЕЛОВ — ПОСЛЕДОВАТЕЛЬНОСТЬ ВОПРОСОВ, А НЕ ИСТОРИЯ РАЗРАБОТКИ.
    #
    # Порядок читается по РЯДАМ плашек (раскладку задаёт .hub[data-n] — четыре
    # плашки в первом ряду, три во втором), поэтому ряд должен отвечать на свой
    # вопрос целиком:
    #
    #   РЯД 1 — решение по текущему плану. Где не выполняется (матрица) → кто
    #   именно (детализация по подразделениям) → чем закрывать (потенциал
    #   организаций) → что уже потеряли и что с возвратами (отток).
    #   РЯД 2 — объяснение и контекст. Ушли или просто перешли (переток) → из
    #   чего портфель состоит (структура) → как к этому пришли (динамика).
    #
    # Потенциал поднят в первый ряд к матрице и детализации: это единственный
    # раздел с поимённым списком, который можно взять в работу сегодня, и на
    # него же ссылаются «Необходимые действия» в сводке. Структура ушла во
    # второй ряд: она отвечает на вопрос «какой у нас портфель», а не «что
    # делать с планом». Динамика стоит последней — это контекст, а не повод для
    # решения, и открывать отчёт ретроспективой значит тратить первый экран на
    # прошлое.
    #
    # Поимённый список живёт только на уровне ТБ: на уровне банка работают с ТБ,
    # а имена — один переход вниз (и это сотни тысяч строк, которые никто не
    # листает). Но ОБЪЁМ потенциала нужен и сети: там он сводом по банкам.
    secs = [
        ("matrix", _matrix(a, story.get("matrix"), idx)),
        ("decline", _annual_decline(a, idx)),
        ("gosb", _problem_gosb(a, story.get("gosb"), idx)),
        ("orgs", _orgs(a, story.get("orgs"), idx) if a.level != "sb"
         else _potential_sb(a, story.get("orgs"))),
        ("outflow", _outflow_section(a, story.get("outflow"), idx)),
        ("flow", _flow_section(a, idx)),
        ("struct", _structure_section(a, idx)),
        ("trend", _trend_section(a, idx)),
    ]
    secs = [(key, html) for key, html in secs if html]
    titles = {k: _sec_title(h) for k, h in secs}
    health = _health_block(a, idx, titles) + _chain_block(a, idx, titles)
    return (
        visual.overview(a, idx, titles, _units_roll(a), _concentration(a),
                        _asks(a, _concentration(a), idx, titles), health=health)
        + _lvl_head(a, idx)
        + _hero(a, idx, titles)
        # Легенда цвета стоит там, где цвет впервые работает, — сразу под
        # плашкой прогноза и сводкой. Внизу страницы её читали уже после того,
        # как красное и зелёное пришлось расшифровывать самому.
        + _LEGEND
        # Управленческий слой: чем обеспечено выполнение плана и куда ведёт
        # отклонение. Стоит сразу за плашкой прогноза — это и есть первый
        # экран, ради которого отчёт открывают.
        + health
        + _kpis(a)
        + _portfolio_block(a, story.get("forecast"))
        + _hub(a, idx, secs)
        + "".join(_with_id(html, f"sec-{idx}-{key}") for key, html in secs)
        + _contacts()
    )


# К кому идти с вопросами по отчёту. Стоит НА КАЖДОМ уровне, а не один раз внизу
# документа: уровни переключаются вкладками, и до «общего низа» читатель просто не
# доходит. По той же причине блок лежит внутри уровня — тогда он попадает и в
# выгрузку уровня в PDF, где контакт нужнее всего: распечатанный отчёт уходит
# дальше по почте, и найти автора по файлу иначе нельзя.
def _contacts() -> str:
    return (
        '<div class="rep-foot">'
        '<div class="rep-foot-main">По вопросам работы с отчётом обращайтесь '
        'к <b>Прохоровой Арине</b></div>'
        '<div class="rep-foot-sub">Замечания и предложения по доработке '
        'принимаются там же. Как устроен отчёт — в памятке по кнопке «?» '
        'в правом нижнем углу.</div>'
        '</div>'
    )


def _with_id(html: str, sid: str) -> str:
    """Проставить разделу id, по которому его открывает плашка экрана выбора.

    Заменяется первый тег `<section>` строки — именно его отдаёт `C.section`, и
    разделы приходят сюда по одному. Параметр в самом компоненте не заводим:
    id нужен только этому отчёту и только для навигации по плашкам.
    """
    return html.replace("<section>", f'<section id="{sid}">', 1)


def _sec_title(html: str) -> str:
    """Заголовок раздела — из его же разметки.

    Берём h2 самого раздела, а не пишем название плашки отдельной строкой: на
    плашке и в разделе читатель должен видеть одно и то же имя, а заголовки
    зависят от единицы разбора («Детализация по ТБ» и «по ГОСБ»).
    """
    m = re.search(r"<h2>(.*?)</h2>", html, flags=re.S)
    return m.group(1) if m else ""


# Что написано на плашке раздела: строка «что внутри» и два-три числа из самого
# раздела. Числа считаются здесь из тех же полей разбора, по которым строится
# раздел, — плашка не должна обещать одно, а раздел показывать другое.
def _fail_split(m: pd.DataFrame) -> tuple[int, int]:
    """Сколько подразделений ниже 95% и сколько в зоне 95–100%.

    Легенда цвета в отчёте одна: ниже 95% — план не выполняется, 95–100% —
    близко к выполнению. Плашка обязана считать теми же порогами, что заливка
    матрицы, иначе читатель видит красное число над жёлтыми ячейками.

    Подразделение попадает в красные по ХУДШЕМУ своему сегменту с отклонением:
    вопрос плашки — «где план не выполняется хотя бы в одном сегменте».
    """
    if m.empty:
        return 0, 0
    fail = m[m["is_failing"]] if "is_failing" in m else m[m["nedobor"] > 0]
    if fail.empty:
        return 0, 0
    worst = fail.groupby("unit_id")["execution_percent"].min()
    n_red = int((worst < 0.95).sum())
    n_warn = int(((worst >= 0.95) & (worst < 1.0)).sum())
    return n_red, n_warn


def _hub_facts(a: analyze.Analysis) -> dict:
    unit = a.unit_label
    out: dict = {}

    if a.trend:
        # С планом сравниваются только месяцы текущей методики: там, где план
        # приравнивался к факту, «план выполнен» означало бы лишь то, что
        # вычитание дало ноль.
        cmp_rows = [r for r in a.trend if not r.get("no_plan")]
        n_miss = sum(1 for r in cmp_rows if r["fact"] < r["plan"])
        grew = a.trend[-1]["fact"] - a.trend[0]["fact"]
        nums = [(f'{"+" if grew >= 0 else "−"}{C.fmt_num(abs(grew))}',
                 "ФЛ к началу периода", "good" if grew >= 0 else "bad")]
        if cmp_rows:
            nums.append((f'{n_miss} из {len(cmp_rows)}',
                         "месяцев без выполнения плана", "bad" if n_miss else ""))
        else:
            nums.append((f'{len(a.trend)}', "месяцев истории портфеля", ""))
        out["trend"] = (
            "Портфель месяц за месяцем: куда он движется и в каких месяцах "
            "план не выполнялся.", nums)

    st = a.structure or {}
    if st.get("segs") or st.get("inds"):
        nums = []
        inds = [x for x in (st.get("inds") or [])
                if x["name"] != analyze.IND_UNKNOWN]
        if inds:
            nums.append((f'{inds[0]["share"] * 100:.0f}%',
                         f'портфеля — {inds[0]["name"].lower()}', ""))
        if st.get("not_ours"):
            nums.append((C.fmt_num(st["not_ours"]),
                         "ФЛ у наших клиентов получают зарплату не у нас", ""))
        out["struct"] = (
            "Из чего состоит портфель: чем занимаются клиенты, насколько глубоко "
            "мы в них и сколько людей у них ещё не наши.", nums)

    if not a.matrix.empty:
        n_units = a.matrix["unit_id"].nunique()
        n_segs = a.matrix["seg_name"].nunique()
        # Считаем ПОДРАЗДЕЛЕНИЯ, а не ячейки: «12 ячеек» — счёт пар
        # «подразделение × сегмент», и читателю он ничего не говорит, а
        # «в 5 ТБ план не выполняется хотя бы в одном сегменте» — говорит.
        #
        # И делим их ПО ЛЕГЕНДЕ, одной на весь отчёт: ниже 95% — план не
        # выполняется (красный), 95–100% — близко к выполнению (жёлтый). Раньше
        # число было одно и считало всё подряд: «4 ТБ с невыполнением плана»
        # красным, где трое из четырёх шли на 99%.
        n_red, n_warn = _fail_split(a.matrix)
        out["matrix"] = (
            f"Где именно не выполняется план: {unit} в разрезе сегментов.",
            [(C.fmt_num(n_red), f'{unit} ниже 95% хотя бы в одном сегменте',
              "bad" if n_red else ""),
             (C.fmt_num(n_warn), f'{unit} в зоне 95–100%',
              "warn" if n_warn else ""),
             (f'{n_units} × {n_segs}', f'{unit} и сегментов', "")],
        )

    cards = a.gosb_cards or []
    if cards:
        # та же легенда, что и в матрице: иначе две плашки одного уровня давали
        # разные ответы на один вопрос «сколько подразделений не выполняет план»
        n_red = sum(1 for c in cards
                    if c.get("exec") is not None and c["exec"] < 0.95)
        n_warn = sum(1 for c in cards
                     if c.get("exec") is not None and 0.95 <= c["exec"] < 1)
        out["gosb"] = (
            f"Карточка на каждый {unit}: прогноз, сегменты, кого брать в работу.",
            [(C.fmt_num(n_red), "с прогнозом ниже 95% плана", "bad" if n_red else ""),
             (C.fmt_num(n_warn), "в зоне 95–100%", "warn" if n_warn else ""),
             (C.fmt_num(len(cards)), f'{unit} в разборе', "")],
        )

    if a.sim:
        bad_segs = {s["seg"] for c in cards for s in c["segs_bad"]}
        k = int(a.sim.get("k", 0))
        nums = [(C.fmt_num(k),
                 _plural(k, "организация закрывает", "организации закрывают",
                         "организаций закрывают") + " план", ""),
                (f'+{C.fmt_num(a.sim.get("closable", 0))}', "ФЛ эффекта", "good")]
        if a.level == "sb":
            nw = sum(int(c.get("not_worked") or 0) for c in cards)
            if nw:
                nums.append((C.fmt_num(nw),
                             "отобранных организаций без активностей за 3 мес",
                             "bad"))
        else:
            nums.append((C.fmt_num(len(bad_segs)),
                         "сегментов с невыполнением плана",
                         "bad" if bad_segs else ""))
        out["orgs"] = (
            "Организации, за счёт которых закрывается отклонение от плана.", nums)

    o = a.outflow or {}
    analytics = o.get("analytics") or {}
    if analytics.get("available"):
        execution = analytics.get("execution")
        out["outflow"] = (
            "Масштаб оттока, концентрация и работа по возврату B2B.",
            [(C.fmt_num(analytics["total"]), "ФЛ общего оттока B2B+B2C", "bad"),
             (C.fmt_num(analytics["b2c"]), "ФЛ оттока B2C · 1–2 получателя", ""),
             (f'{execution:.1f}%' if execution is not None else "—",
              "выполнение цели возврата 50% B2B", "good" if (execution or 0) >= 100 else "warn")])
    elif o.get("rows"):
        # Числа — ИТОГ раздела, а не длина показанного топа: раньше здесь стояло
        # «15», потому что в таблице пятнадцать строк, и плашка обещала пятнадцать
        # организаций там, где их триста сорок одна.
        n_pr = int(o.get("n_promised") or 0)
        out["outflow"] = (
            "Кого потеряли за три месяца, кого вернули и с каким результатом.",
            [(C.fmt_num(o.get("tot_kept", 0)), "ФЛ невозвращённого оттока", "bad"),
             (C.fmt_num(o.get("ret_returned") or 0), "ФЛ вернули", "good"),
             # подпись без глагола: число стоит отдельной крупной строкой, и
             # согласовать с ним сказуемое в подписи не получается ни в одном
             # падеже — «341 организация обещала… и не вернули»
             (f'{C.fmt_num(n_pr)} орг',
              f'с невыполненным обещанием вернуть получателей — '
              f'{C.fmt_num(o.get("kept_promised") or 0)} ФЛ',
              "bad" if n_pr else "")],
        )
    f = a.flow or {}
    if f.get("base"):
        out["flow"] = (
            "Ушли ли люди на самом деле или просто перешли.",
            [(C.fmt_num(f.get("gone", 0)),
              "ФЛ потеряли совсем — по ведомостям за два закрытых месяца",
              "bad"),
             (C.fmt_num(f.get("left", 0)), "перестали получать зарплату", "")],
        )
    return out


def _hub(a: analyze.Analysis, idx: int, secs: list) -> str:
    """Экран выбора раздела: плашки вместо длинной прокрутки.

    Разделы отчёта развёрнуты в полный разбор и стоят друг под другом — страницу
    приходилось листать вслепую, чтобы понять, что в ней вообще есть. Плашки
    показывают состав отчёта целиком, на одном экране, и называют главное число
    каждого раздела: выбор, что открывать, делается до прокрутки, а не в процессе.

    Открытый раздел показывается ОДИН, остальные прячутся (см. _HUB_JS) — поэтому
    у плашек и разделов общий список и общие заголовки. Без скрипта страница
    остаётся прежней: плашки — обычные кнопки, все разделы на месте.
    """
    facts = _hub_facts(a)
    tiles = []
    for n, (key, html) in enumerate(secs, start=1):
        lead, nums = facts.get(key, ("", []))
        title = _sec_title(html)
        if not title:
            continue
        # Тревожное число — первым. Плашку читают на бегу, и порядок чисел в ней
        # это и есть расстановка приоритета: «4 ниже 95%» важнее размерности
        # матрицы, даже если считались они в обратном порядке.
        nums = sorted(nums, key=lambda x: 0 if x[2] == "bad" else 1)
        rows = "".join(
            f'<span class="hub-n">'
            f'<b{f" class=\"{st}\"" if st else ""}>{val}</b>'
            f'<i>{C.esc(lbl)}</i></span>'
            for val, lbl, st in nums)
        # Красная верхняя полоса там, где внутри есть красное число: ряд плашек
        # одного цвета не говорит, с какой начинать.
        alert = " alert" if any(st == "bad" and val not in ("0", "—")
                                for val, _l, st in nums) else ""
        tiles.append(
            f'<button type="button" class="hub-tile{alert}" '
            f'data-sec="sec-{idx}-{key}">'
            f'<span class="hub-h"><b class="hub-i">{n}</b>{title}<i>→</i></span>'
            f'<span class="hub-d">{C.esc(lead)}</span>'
            f'<span class="hub-nums">{rows}</span>'
            f'</button>')
    if not tiles:
        return ""
    r = a.verdict["rcp"]
    d = a.dates or {}
    # Строка возврата заодно держит на экране главное число уровня: плашка
    # прогноза при открытом разделе убрана, а выполнение плана нужно видеть и
    # там — без него раздел читается в отрыве от того, ради чего его открыли.
    back = (
        '<div class="hub-back">'
        '<button type="button" class="hub-home">← Все разделы</button>'
        '<span class="hub-back-t"></span>'
        f'<span class="hub-back-fc">прогноз на {C.esc(d.get("label", ""))}: '
        f'<b style="color:{_col(r["exec"])}">{_pct(r["exec"])}</b> плана</span>'
        '</div>'
    )
    # Счётчик просмотренных разделов стоит НАД плашками, а не в боковой колонке:
    # колонку дизайна прячет наша раскладка, и индикатор, который дизайн туда
    # складывает, читатель не видел никогда.
    prog = (f'<div class="hub-prog" data-total="{len(tiles)}">'
            f'<span class="hp-t">Просмотрено разделов: 0 из {len(tiles)}</span>'
            f'<span class="hp-bar"><i style="width:0%"></i></span></div>')
    return (f'<div class="hub-wrap">'
            f'<div class="hub-lead">Разделы отчёта — откройте нужный, '
            f'страница покажет только его</div>'
            f'{prog}'
            f'<div class="hub" data-n="{len(tiles)}">{"".join(tiles)}'
            f'</div></div>{back}')


def _lvl_head(a: analyze.Analysis, idx: int) -> str:
    """Шапка уровня: чьё это отчёт и кнопка выгрузки.

    Имя области стоит крупно и на каждом уровне, включая банк: в одном файле лежат
    тринадцать отчётов, вкладки переключаются мышью, и без имени на самой странице
    (а не только в подсвеченной вкладке) легко читать чужие числа как свои.
    """
    back = ('<button type="button" class="lvl-up" onclick="lvlGo(0)">← Все банки'
            '</button>' if idx else "")
    return (
        '<div class="lvl-head">'
        f'<div class="lvl-id">{back}<h2 class="lvl-name">{C.esc(a.tb_full)}</h2></div>'
        f'<button type="button" class="lvl-pdf" onclick="exportLevelPdf({idx})" '
        f'title="Собрать отчёт этого уровня в PDF: все разделы раскрыты">'
        f'Скачать PDF</button>'
        '</div>'
    )


def _concentration(a: analyze.Analysis) -> dict | None:
    """Подразделение, на которое приходится основная часть отклонения уровня.

    Итог области маскирует сосредоточенную проблему: сеть идёт на 101%, и это
    правда, но внутри один банк недобирает двадцать восемь тысяч ФЛ, а
    остальные перевыполняют. Увидеть это можно было только в матрице и в
    последней по алфавиту карточке. Поэтому доля считается здесь, а
    подразделение называется в первой же строке отчёта.

    Порог — половина суммарного отклонения: ниже него «сосредоточено» уже
    неправда, там отклонение размазано по сети.
    """
    g = a.gosb_gap
    if g is None or g.empty or "nedobor" not in g:
        return None
    bad = g[g["nedobor"] > 0]
    if bad.empty:
        return None
    tot = float(bad["nedobor"].sum())
    top = bad.sort_values("nedobor", ascending=False).iloc[0]
    share = float(top["nedobor"]) / tot if tot else 0.0
    if share < 0.5:
        return None
    # выполнение уровня без этого подразделения: показывает, сколько стоит
    # именно эта точка, а не «вообще всё плохо»
    plan = float(a.verdict["rcp"]["plan"]) - float(top["plan_amt"])
    fact = float(a.verdict["rcp"]["fact"]) - float(top["fact_amt"])
    return {"name": str(top["unit_name"]), "gap": float(top["nedobor"]),
            "share": share, "exec": float(top["execution_percent"] or 0),
            "rest_exec": (fact / plan) if plan > 0 else None}


def _go(idx: int, key: str, titles: dict) -> str:
    """Ссылка из пункта «Необходимые действия» в раздел, где видны организации.

    Пункт называет проблему числом — «358 организаций обещали вернуть» — но сам
    список стоит в разделе, и до него читатель добирался через экран выбора,
    вспоминая по дороге, в каком именно разделе смотреть. Ссылка снимает этот
    шаг.

    ОБЫЧНАЯ ССЫЛКА `href="#sec-N-key"`, а не кнопка: в режиме одного раздела её
    перехватывает скрипт и открывает раздел (см. _HUB_JS), а без скрипта — когда
    все разделы на странице сразу, в печати и в PDF — она остаётся рабочим
    якорем. Разделы фильтруются по наличию содержимого, поэтому ссылка не
    рисуется вовсе, если такого раздела на уровне нет.
    """
    t = re.sub(r"<[^>]+>", "", titles.get(key) or "").strip()
    if not t:
        return ""
    # ССЫЛКА ОТДЕЛЬНОЙ СТРОКОЙ ПОД ПУНКТОМ, а не внутри предложения: пункт
    # заканчивается точкой, и продолжение за ней читалось как новая фраза
    # («…28 127 ФЛ. см. раздел «Детализация по ТБ»»). Отдельной строкой она
    # ещё и находится глазами — пунктов в списке до трёх.
    # Неразрывный пробел перед стрелкой — чтобы она не переносилась одна.
    return (f'<a class="es-go" href="#sec-{idx}-{key}">'
            f'Смотреть организации: раздел «{C.esc(t)}»<i>&nbsp;→</i></a>')


def _asks(a: analyze.Analysis, conc: dict | None, idx: int,
          titles: dict) -> list:
    """Что нужно от руководства — правилами по числам отчёта, а не словами.

    Решение руководителя — это закрепить ответственного, задать срок или
    поменять правило работы. Поэтому каждый пункт собирается из того места
    отчёта, где уже видно управляемую проблему: сосредоточенное отклонение,
    невыполненные договорённости о возврате, незафиксированная причина ухода,
    организации из рекомендаций без активностей. Шаблонных просьб здесь нет: нет
    числа — нет и пункта.
    """
    out = []
    if conc and conc["exec"] < 1:
        part = ('всё отклонение от плана' if conc["share"] >= 0.995
                else f'{conc["share"]*100:.0f}% отклонения от плана')
        out.append(f'Закрепить сроки и ответственного по {C.esc(conc["name"])}: '
                   f'на него приходится {part}, {C.fmt_num(conc["gap"])} ФЛ.'
                   + _go(idx, "gosb", titles))
    o = a.outflow or {}
    if o.get("n_promised"):
        n = int(o["n_promised"])
        out.append(f'Проверить обещанный возврат · {C.fmt_num(n)} орг., '
                   f'пока не вернулись {C.fmt_num(o.get("kept_promised") or 0)} ФЛ'
                   + _go(idx, "outflow", titles))
    tot_kept = float(o.get("tot_kept") or 0)
    if tot_kept:
        no_reason = max(0.0, tot_kept - float(o.get("reason_known_kept") or 0))
        if no_reason / tot_kept >= 0.3:
            out.append(f'Уточнить причины ухода {C.fmt_num(no_reason)} ФЛ '
                       f'({no_reason / tot_kept * 100:.0f}% невозвращённого оттока)'
                       + _go(idx, "outflow", titles))
    nw = sum(int(c.get("not_worked") or 0) for c in (a.gosb_cards or []))
    fl_nw = sum(float(c.get("fl_not_worked") or 0) for c in (a.gosb_cards or []))
    if nw:
        out.append(f'Назначить работу с организациями без активностей · {nw} орг., потенциал +{C.fmt_num(fl_nw)} ФЛ'
                   + _go(idx, "orgs", titles))
    return out[:3]


# ── УПРАВЛЕНЧЕСКИЙ СЛОЙ: ЗДОРОВЬЕ ПОРТФЕЛЯ И ЦЕПОЧКА РЕШЕНИЯ ──────────────────
#
# Отчёт отвечал на вопрос «выполняем ли план». Руководителю этого мало: план
# можно выполнять, теряя портфель, и не выполнять, уверенно его наращивая.
# Поэтому на первом экране стоит ещё один слой — пять сторон состояния портфеля
# и цепочка «GAP → где → чем закрывать → что остаётся».
#
# НОВЫХ ДАННЫХ ЗДЕСЬ НЕТ. Каждое число уже посчитано для своего раздела: план —
# из вердикта, динамика — из год к году и помесячного ряда, удержание — из
# «Оттока», риски — из матрицы, резерв — из отбора организаций. Слой только
# сводит их вместе и называет порогами, одинаковыми на всех уровнях. Считать то
# же самое вторым способом нельзя: расхождение первого экрана с разделом хуже,
# чем его отсутствие.
#
# ПОРОГИ — УПРАВЛЕНЧЕСКОЕ СОГЛАШЕНИЕ, А НЕ МОДЕЛЬ. Они названы прямо в блоке
# («как читаем») и повторены в памятке: читатель должен видеть правило, по
# которому показателю присвоен цвет, иначе цвет превращается в оценку без
# основания.

# Пороги каждой стороны: (хорошо, внимание). Ниже второго — риск.
HEALTH_LIMITS = {
    # выполнение прогноза к плану — та же легенда, что у всего отчёта
    "plan": (1.0, 0.95),
    # год к году: рост — хорошо, снижение до 1% — внимание, глубже — риск
    "dyn": (0.0, -0.01),
    # невозвращённый отток за три закрытых месяца к портфелю закрытого месяца
    "keep": (0.01, 0.03),
    # доля подразделений уровня, где прогноз ниже 95% плана
    "risk": (0.0, 0.25),
    # отобранный потенциал к отклонению в сегментах с невыполнением плана
    "res": (1.0, 0.6),
}


def _hstat(val: float | None, key: str, higher_better: bool = True) -> str:
    """Цвет стороны по её порогам. Нет числа — нет и оценки."""
    if val is None:
        return ""
    good, warn = HEALTH_LIMITS[key]
    if higher_better:
        return "good" if val >= good else ("warn" if val >= warn else "bad")
    return "good" if val <= good else ("warn" if val <= warn else "bad")


def _health(a: analyze.Analysis) -> dict:
    """Пять сторон состояния портфеля уровня — из чисел, уже посчитанных разделами."""
    items = []
    r = a.verdict["rcp"]

    # 1. ПЛАН. Главное число отчёта стоит в этом слое первым: здоровье портфеля
    #    не отменяет плана, а показывает, чем выполнение обеспечено.
    ex = r.get("exec")
    gap = max(0.0, float(r["plan"]) - float(r["fact"]))
    items.append({
        "key": "plan", "sec": "matrix", "label": "Выполнение плана",
        "val": _pct(ex), "st": _hstat(ex, "plan"),
        "sub": (f'не хватает {C.fmt_num(gap)} ФЛ до плана' if gap >= 1
                else f'прогноз выше плана на {C.fmt_num(abs(float(r["fact"]) - float(r["plan"])))} ФЛ'),
    })

    # 2. ДИНАМИКА. Год к году, а не к прошлому месяцу: сезонность зарплатных
    #    портфелей сильнее месячных колебаний работы.
    y = (a.yoy or {}).get("rcp") or {}
    pct = y.get("pct")
    rows = a.trend or []
    grew = sum(1 for i, x in enumerate(rows[1:], 1) if x["fact"] >= rows[i - 1]["fact"])
    sub = (f'{grew} из {len(rows) - 1} месяцев портфель рос' if len(rows) > 1 else "")
    items.append({
        "key": "dyn", "sec": "trend", "label": "Динамика год к году",
        "val": (f'{"+" if (pct or 0) >= 0 else "−"}{abs(pct) * 100:.1f}%'
                if pct is not None else "—"),
        "st": _hstat(pct, "dyn"), "sub": sub,
    })

    # 3. УДЕРЖАНИЕ. Невозвращённый отток за три закрытых месяца к портфелю:
    #    абсолютное число потерь несравнимо между сетью и небольшим банком.
    o = a.outflow or {}
    base = float(((a.closed or {}).get("rcp") or {}).get("fact") or 0) or float(r["fact"] or 0)
    kept = float(o.get("tot_kept") or 0)
    share = (kept / base) if base else None
    ret = float(o.get("ret_returned") or 0)
    items.append({
        "key": "keep", "sec": "outflow", "label": "Удержание портфеля",
        "val": (f'{share * 100:.1f}%' if share is not None else "—"),
        "st": _hstat(share, "keep", higher_better=False),
        "sub": (f'{C.fmt_num(kept)} ФЛ потеряли за 3 месяца, вернули '
                f'{C.fmt_num(ret)}' if kept else "невозвращённого оттока нет"),
    })

    # 4. РИСКИ. Доля подразделений ниже 95% плана — та же легенда, что в матрице
    #    и на плашках разделов. Концентрация называется подписью: она меняет не
    #    масштаб проблемы, а адрес работы.
    n_red, n_warn = _fail_split(a.matrix)
    n_units = int(a.matrix["unit_id"].nunique()) if not a.matrix.empty else 0
    rshare = (n_red / n_units) if n_units else None
    conc = _concentration(a)
    unit = a.unit_label
    items.append({
        "key": "risk", "sec": "gosb", "label": f'{unit} ниже 95% плана',
        "val": (f'{n_red} из {n_units}' if n_units else "—"),
        "st": _hstat(rshare, "risk", higher_better=False),
        # Подпись обязана соглашаться со своим числом: при тринадцати из
        # тринадцати «подразделений с невыполнением плана нет» читалось как
        # ошибка расчёта, а не как подпись к другому вопросу.
        "sub": (f'отклонение сосредоточено в {conc["name"]}' if conc
                else (f'отклонение распределено по подразделениям' if n_red
                      else (f'ещё {n_warn} в зоне 95–100%' if n_warn
                            else "подразделений ниже 95% плана нет"))),
    })

    # 5. РЕЗЕРВ. Хватает ли отобранного под план потенциала на отклонение тех
    #    сегментов, где план не выполняется (знаменатель тот же, что в разделе).
    #    Покрытие считается ПО КАРТОЧКАМ подразделений — тем же отношением,
    #    что стоит в сценарии каждого из них: отобранный потенциал к GAP
    #    сегментов с невыполнением плана. Тогда плитка, цепочка и сводная
    #    таблица сценариев складываются друг в друга, и читатель может их
    #    сверить. Итог отбора в `sim` считается на уровне СБ по другому
    #    основанию, и два разных процента на одном экране были бы хуже любого
    #    из них.
    u = _units_roll(a)
    cov = u["cover"]
    items.append({
        "key": "res", "sec": "orgs", "label": "Потенциал в организациях без активностей",
        "val": f'+{C.fmt_num(u["fl_nw"])} ФЛ',
        "st": ("good" if cov is None else _hstat(cov, "res")),
        "sub": f'{C.fmt_num(u["nw"])} орг. · ' + (
            f'Все рекомендации покрывают {cov:.0%} GAP' if cov is not None else 'GAP отсутствует'),
    })

    bad = [x for x in items if x["st"] == "bad"]
    warn = [x for x in items if x["st"] == "warn"]
    if bad:
        verdict, vst = "Портфель под риском", "bad"
    elif warn:
        verdict, vst = "Портфель требует внимания", "warn"
    else:
        verdict, vst = "Портфель устойчив", "good"
    return {"items": items, "verdict": verdict, "vst": vst,
            "bad": [x["label"] for x in bad], "warn": [x["label"] for x in warn]}


def _hgo(idx: int, key: str, titles: dict, text: str, cls: str = "hx-go") -> str:
    """Короткая ссылка в раздел — тем же способом, что «Необходимые действия»."""
    if not (titles.get(key) or "").strip():
        return ""
    return (f'<a class="es-go {cls}" href="#sec-{idx}-{key}">'
            f'{C.esc(text)}<i>&nbsp;→</i></a>')


def _health_block(a: analyze.Analysis, idx: int, titles: dict) -> str:
    """Здоровье портфеля: пять сторон состояния на первом экране."""
    h = _health(a)
    tiles = []
    for x in h["items"]:
        tiles.append(
            f'<div class="hx-i {x["st"]}">'
            f'<span class="hx-l">{C.esc(x["label"])}</span>'
            f'<span class="hx-v">{x["val"]}</span>'
            f'<span class="hx-s">{C.esc(x["sub"])}</span>'
            + _hgo(idx, x["sec"], titles, "смотреть раздел")
            + '</div>')
    names = ""
    if h["bad"]:
        names = "Под риском: " + ", ".join(x.lower() for x in h["bad"]) + "."
    elif h["warn"]:
        names = "Требуют внимания: " + ", ".join(x.lower() for x in h["warn"]) + "."
    note = (
        '<details class="hx-how"><summary>Как читаем эти пять строк</summary>'

        '<p><b>Выполнение плана</b> — прогноз к плану текущего месяца: от 100% '
        'зелёный, 95–100% жёлтый, ниже красный. Та же легенда, что у матрицы и '
        'карточек.<br>'
        '<b>Динамика год к году</b> — портфель закрытого месяца против того же '
        'месяца прошлого года: рост зелёный, снижение до 1% жёлтый, глубже '
        'красный. Год к году, а не к прошлому месяцу: сезонность сильнее '
        'месячных колебаний работы.<br>'
        '<b>Удержание портфеля</b> — невозвращённый отток за три закрытых '
        'месяца к портфелю закрытого месяца: до 1% зелёный, 1–3% жёлтый, выше '
        'красный. В людях потери сети и небольшого банка несравнимы, в доле — '
        'сравнимы.<br>'
        f'<b>{C.esc(a.unit_label)} ниже 95% плана</b> — доля подразделений '
        'уровня с прогнозом ниже 95%: ни одного зелёный, до четверти жёлтый, '
        'больше четверти красный.<br>'
        '<b>Потенциал в организациях без активностей</b> — возможный прирост ФЛ по ИНН без активностей за три месяца. Цвет показывает покрытие GAP всеми рекомендациями в тех '
        'сегментах, где план не выполняется: от 100% зелёный, 60–100% жёлтый, '
        'ниже красный.</p>'

        '</details>')
    return (
        f'<div class="hx-wrap">'
        f'<div class="hx-top"><span class="hx-eyebrow">Здоровье портфеля</span>'
        f'<span class="hx-verdict {h["vst"]}">{C.esc(h["verdict"])}</span>'
        + (f'<span class="hx-names">{C.esc(names)}</span>' if names else "")
        + f'</div><div class="hx">{"".join(tiles)}</div>{note}</div>')


def _units_roll(a: analyze.Analysis) -> dict:
    """Свод по карточкам подразделений — основа и плитки резерва, и цепочки.

    Складываются ровно те числа, что стоят в сценарии каждого подразделения и в
    сводной таблице сценариев. Это и есть гарантия, что первый экран и разделы
    не разойдутся: они не считают одно и то же разными способами, а показывают
    одно и то же на разном уровне свёртки.
    """
    cards = a.gosb_cards or []
    gap_seg = sum(float(c.get("gap_seg") or 0) for c in cards)
    fl_need = sum(float(c.get("fl_need") or 0) for c in cards)
    # ОСТАТОК СУММИРУЕТСЯ ПО ПОДРАЗДЕЛЕНИЯМ, А НЕ ВЫЧИТАЕТСЯ НА УРОВНЕ.
    # Избыток отобранного в одном подразделении не закрывает GAP в другом:
    # это разные ГОСБ, разные сегменты и разные организации. Разность на уровне
    # давала по сети 5 570 ФЛ там, где по подразделениям не закрывается 9 352,
    # и расходилась со сводной таблицей сценариев — то есть обещала больше, чем
    # отбор может дать. Поэтому и покрытие считается от закрытой части, а не от
    # суммы эффекта: закрыть больше собственного GAP подразделение не может.
    rest = sum(max(0.0, float(c.get("gap_seg") or 0) - float(c.get("fl_need") or 0))
               for c in cards)
    covered = gap_seg - rest
    return {
        "gap_seg": gap_seg, "fl_need": fl_need, "covered": covered,
        "cover": (covered / gap_seg) if gap_seg > 0 else None,
        "rest": rest,
        "k": sum(int(c.get("n_need") or 0) for c in cards),
        "attract": sum(float(c.get("fl_attract") or 0) for c in cards),
        "retention": sum(float(c.get("fl_return") or 0) for c in cards),
        "nw": sum(int(c.get("not_worked") or 0) for c in cards),
        "fl_nw": sum(float(c.get("fl_not_worked") or 0) for c in cards),
        "n_short": sum(1 for c in cards
                       if float(c.get("gap_seg") or 0) - float(c.get("fl_need") or 0) >= 1),
    }


def _chain(a: analyze.Analysis) -> dict:
    """Числа цепочки «GAP → где → чем закрывать → что остаётся»."""
    r = a.verdict["rcp"]
    u = _units_roll(a)
    segs_bad = {s["seg"] for c in (a.gosb_cards or []) for s in (c.get("segs_bad") or [])}
    n_red, _n_warn = _fail_split(a.matrix)
    out = dict(u)
    out.update({"gap": max(0.0, float(r["plan"]) - float(r["fact"])),
                "n_red": n_red, "n_segs": len(segs_bad), "conc": _concentration(a)})
    return out


def _chain_block(a: analyze.Analysis, idx: int, titles: dict) -> str:
    """Цепочка принятия решения: от отклонения до остатка, который им не закрывается.

    Все три числа и раньше были в отчёте, но в разных разделах и с разными
    знаменателями, и связать их читатель должен был сам. Цепочка ставит их в
    один ряд и честно показывает последнее звено — сколько GAP отобранными
    организациями НЕ закрывается.
    """
    ch = _chain(a)
    if not ch["gap_seg"] and not ch["gap"]:
        return ""
    unit = a.unit_label
    steps = []

    # 1. GAP. Общий GAP уровня и сегментный — разные числа: план области
    #    может выполняться, пока отдельные сегменты недобирают.
    if ch["gap"] >= 1:
        v, sub = f'−{C.fmt_num(ch["gap"])} ФЛ', "столько не хватает до плана уровня"
        st = "bad"
    else:
        v, sub, st = "план выполняется", "по уровню в целом", "good"
    if ch["gap_seg"] > 0:
        sub += (f'; в сегментах с невыполнением плана GAP '
                f'{C.fmt_num(ch["gap_seg"])} ФЛ')
    steps.append(("Отклонение", v, sub, st, "matrix", "матрица выполнения"))

    # 2. Где именно.
    if ch["conc"]:
        v = ch["conc"]["name"]
        # та же формулировка, что в сводке: «100% отклонения» читается как
        # случайно совпавший процент, «всё отклонение» — как факт
        part = ('всё отклонение уровня' if ch["conc"]["share"] >= 0.995
                else f'{ch["conc"]["share"] * 100:.0f}% всего отклонения уровня')
        sub = f'{part}, {_pct(ch["conc"]["exec"])} плана'
    else:
        v = f'{ch["n_red"]} {unit}'
        sub = (f'ниже 95% плана; сегментов с невыполнением — {ch["n_segs"]}'
               if ch["n_segs"] else "ниже 95% плана")
    steps.append(("Где", v, sub, "bad" if (ch["n_red"] or ch["conc"]) else "good",
                  "gosb", f'детализация по {unit}'))

    # 3. Чем закрывать.
    if ch["k"]:
        v = f'+{C.fmt_num(ch["fl_need"])} ФЛ'
        sub = (f'{C.fmt_num(ch["k"])} '
               + _plural(ch["k"], "отобранная организация", "организации из рекомендаций",
                         "отобранных организаций")
               + f': привлечь {C.fmt_num(ch["attract"])} ФЛ, '
                 f'вернуть {C.fmt_num(ch["retention"])}')
        st = "good"
    else:
        v, sub, st = "отбора нет", "под план организации не отбирались", ""
    steps.append(("Чем закрывать", v, sub, st, "orgs", "потенциал организаций"))

    # 4. Что остаётся. Самое важное звено: без него цепочка обещает, что план
    #    закрывается отобранными, даже когда их заведомо не хватает.
    if ch["cover"] is None:
        v, sub, st = "—", "отклонения в сегментах нет", "good"
    elif ch["rest"] >= 1:
        v = f'{C.fmt_num(ch["rest"])} ФЛ'
        sub = (f'не закрывается отобранными — покрытие '
               f'{ch["cover"] * 100:.0f}%, нужны новые кандидаты'
               + (f'. Остаток сложен по {C.fmt_num(ch["n_short"])} '
                  + _plural(ch["n_short"], "подразделению", "подразделениям",
                            "подразделениям")
                  + ': избыток отобранного в одном не закрывает GAP в другом'
                  if ch["n_short"] else ""))
        st = "bad"
    else:
        v = "закрывается полностью"
        sub = f'покрытие {ch["cover"] * 100:.0f}% отклонения в сегментах'
        st = "good"
    if ch["nw"]:
        sub += ('. Первым эффект дают ' + C.fmt_num(ch["nw"]) + ' '
                + _plural(ch["nw"], "отобранная организация",
                          "организации из рекомендаций", "отобранных организаций")
                + f' без активностей: +{C.fmt_num(ch["fl_nw"])} ФЛ')
    steps.append(("Что остаётся", v, sub, st, "orgs", "потенциал организаций"))

    html = []
    for n, (t, v, sub, st, sec, link) in enumerate(steps, start=1):
        html.append(
            f'<div class="chn-i">'
            f'<span class="chn-t"><b>{n}</b>{C.esc(t)}</span>'
            f'<span class="chn-v {st}">{v}</span>'
            f'<span class="chn-s">{sub}</span>'
            + _hgo(idx, sec, titles, link, "chn-go") + '</div>')
    return (f'<div class="chn-wrap">'
            f'<div class="hx-top"><span class="hx-eyebrow">Цепочка решения</span>'
            f'<span class="chn-lead">От отклонения — к организациям, которыми оно '
            f'закрывается, и к остатку, который ими не закрывается</span></div>'
            f'<div class="chn">{"".join(html)}</div></div>')


def _exec_summary(a: analyze.Analysis, idx: int, titles: dict) -> str:
    """Сводка для руководителя — четырьмя строками, на первом экране.

    Отчёт отвечал на вопрос «что происходит» только после двух переходов: итог
    области стоял крупно, а концентрация отклонения, динамика год к году и
    состояние исполнения лежали внутри разделов. Руководитель читает первый
    экран и должен уйти с него либо спокойным, либо с решением.

    Числа здесь не считаются заново: все они уже посчитаны для разделов, и
    расхождение сводки с разделом было бы хуже её отсутствия.
    """
    r = a.verdict["rcp"]
    conc = _concentration(a)
    lines = []
    dv = float(r["fact"]) - float(r["plan"])
    head = (f'{C.esc(a.tb_short)} — <b>{_pct(r["exec"])}</b> плана '
            f'({_delta_html(dv, "ФЛ")})')
    if conc:
        rest = (f', без него — около {_pct(conc["rest_exec"])}'
                if conc["rest_exec"] else "")
        part = ('это всё отклонение уровня' if conc["share"] >= 0.995
                else f'это {conc["share"]*100:.0f}% всего отклонения уровня')
        head += (f'. Отклонение сосредоточено в <b>{C.esc(conc["name"])}</b>: '
                 f'{_pct(conc["exec"])} плана, −{C.fmt_num(conc["gap"])} ФЛ — '
                 f'{part}{rest}')
    lines.append(("Итог", head + "."))
    y = (a.yoy or {}).get("rcp")
    if y:
        col = "var(--good)" if y["delta"] >= 0 else "var(--bad)"
        sign = "+" if y["delta"] >= 0 else "−"
        lines.append(("Год к году",
                      f'портфель <b style="color:{col}">{sign}'
                      f'{C.fmt_num(abs(y["delta"]))} ФЛ ({sign}'
                      f'{abs(y["pct"]) * 100:.1f}%)</b> к тому же месяцу '
                      f'прошлого года.'))
    nw = sum(int(c.get("not_worked") or 0) for c in (a.gosb_cards or []))
    fl_nw = sum(float(c.get("fl_not_worked") or 0) for c in (a.gosb_cards or []))
    need = sum(int(c.get("n_need") or 0) for c in (a.gosb_cards or []))
    fl_need = sum(float(c.get("fl_need") or 0) for c in (a.gosb_cards or []))
    if need:
        # Разговор идёт о ПОТЕНЦИАЛЕ, который предстоит привлечь, а не о том,
        # что по организации чего-то не делали: отчёт читает территориальный
        # банк, и строка должна называть резерв, а не упрёк.
        lines.append(("Зона внимания",
                      f'потенциал <b>+{C.fmt_num(fl_nw)} ФЛ</b> по '
                      f'{C.fmt_num(nw)} из {C.fmt_num(need)} организаций, '
                      f'отобранных под план, пока не привлечён — это '
                      f'приоритетные для отработки организации.' if nw else
                      f'весь отобранный под план потенциал — '
                      f'<b>+{C.fmt_num(fl_need)} ФЛ</b> по {C.fmt_num(need)} '
                      + _plural(need, "организации", "организациям",
                                "организациям")
                      + ' — уже в работе.'))
    asks = _asks(a, conc, idx, titles)
    rows = "".join(f'<div class="es-row"><i>{C.esc(k)}</i><span>{v}</span></div>'
                   for k, v in lines)
    if asks:
        items = "".join(f'<li>{x}</li>' for x in asks)
        rows += (f'<div class="es-row es-ask"><i>Необходимые действия</i>'
                 f'<ol>{items}</ol></div>')
    return f'<div class="es">{rows}</div>'


# --------------------------------------------------------------------------- #
def _hero(a: analyze.Analysis, idx: int, titles: dict) -> str:
    """Вердикт по ПРОГНОЗУ текущего месяца. Закрытый месяц — строкой ниже:
    это единственная твёрдая цифра, и по ней же считается ранг ТБ."""
    r = a.verdict["rcp"]
    d = a.dates or {}
    st = C.status_of(r["exec"])
    word = {"good": "План выполняется", "warn": "План близок к выполнению",
            "bad": "План не выполняется"}[st]
    # сами цифры закрытого месяца живут в KPI-карточках ниже (по каждой метрике),
    # здесь остаётся только ранг: он один на ТБ и к отдельной метрике не привязан.
    # У банка ранга нет — сравнивать не с кем, и строка про него не пишется вовсе.
    closed_txt = (f'закрытый месяц {C.esc(d.get("closed_label", ""))}' if not r["rank"]
                  else f'ранг ТБ {r["rank"]}/{r["n_tb"]} за закрытый месяц '
                       f'{C.esc(d.get("closed_label", ""))}')
    # процент отвечает «насколько», абсолют — «сколько людей». Без второго числа
    # 91% у банка и 91% у небольшого ГОСБ читаются как одна и та же новость
    fot = a.verdict["fot"]
    inner = (
        f'<div class="eyebrow">Прогноз выполнения на {C.esc(d.get("label", ""))}</div>'
        # Вердикт — только словом: процент выполнения относится к получателям, и в
        # заголовке плашки читался как общий по ней. Он стоит в своей строке
        # показателя, рядом с числами, из которых посчитан.
        f'<div class="verdict">{C.esc(word)}</div>'
        # Обе главные строки плашки — получатели и ФОТ — устроены одинаково:
        # прогноз → план → выполнение → отклонение, и несут класс row2-fot (крупное
        # начертание строки показателя). Класс проставлен в разметке, а не оставлен
        # на ux.js: скрипт вешает его на ПЕРВУЮ строку .row2 плашки, считая её
        # строкой ФОТ (в макете она стояла первой). У нас первая — получатели, и
        # ФОТ, равный ей по смыслу, оставался мелкой подписью.
        f'<div class="row2 row2-fot">Получатели: прогноз '
        f'<b>{C.fmt_num(r["fact"])}</b> '
        f'при плане {C.fmt_num(r["plan"])} · '
        f'<b style="color:{_col(r["exec"])}">{_pct(r["exec"])}</b> · '
        f'{_delta_html(r["fact"] - r["plan"], "ФЛ")}'
        f'{_wow_chip(a, "rcp", "ФЛ")}</div>'
        # Бейджа про GAP до плана здесь нет: gap_rcp — это ровно план минус
        # прогноз, то же число и с тем же знаком уже стоит в строке выше.
        + C.meter(r["exec"])
        + f'<div class="row2 row2-fot">ФОТ: прогноз '
          f'<b>{C.fmt_num(fot["fact"] / 1e6)} млн ₽</b> '
          f'при плане {C.fmt_num(fot["plan"] / 1e6)} млн ₽ · '
        # процент набран как остальные числа строки и окрашен по статусу — так же, как
        # выполнение показано в карточках показателей ниже
          f'<b style="color:{_col(fot["exec"])}">{_pct(fot["exec"])}</b> · '
          f'{_delta_html((fot["fact"] - fot["plan"]) / 1e6, "млн ₽")}'
          f'{_wow_chip(a, "fot", "млн ₽", scale=1e6, digits=1, eps=0.05)}</div>'
        + f'<div class="row2">{closed_txt}</div>'
        + _wow_row(a)
        # сводка стоит ВНУТРИ плашки прогноза: это первый экран уровня, и
        # ответ на «что происходит с портфелем» должен быть виден без прокрутки
        + _exec_summary(a, idx, titles)
    )
    return C.card(inner, cls="hero")


# ДИНАМИКА НЕДЕЛЯ К НЕДЕЛЕ ПОКАЗЫВАЕТСЯ, ТОЛЬКО ЕСЛИ ЕСТЬ ЧТО ПОКАЗАТЬ.
#
# Раньше при нулевой дельте строка писала «без изменений», а при отсутствии базы —
# что сравнивать не с чем. Читателю от обеих формулировок пользы нет: строка
# занимает место в самой заметной плашке отчёта и выглядит как неработающий
# показатель. Правило теперь простое: нет цифры — нет и строки. Поэтому
# `_wow_num`/`_wow_pp` возвращают пустую строку на нулевой дельте, а строка
# целиком не рисуется, если ни одно из её чисел не заполнилось.
def _wow_num(delta: float, unit: str = "", digits: int = 0,
             eps: float = 0.5) -> str:
    """Изменение величины за неделю: знак, цвет, единица.

    Ноль в пределах округления — пусто: «+0 ФЛ» читалось бы как настоящее
    изменение на ноль, а «без изменений» — как сломанный расчёт.
    """
    if abs(delta) < eps:
        return ""
    col = "var(--good)" if delta > 0 else "var(--bad)"
    sign = "+" if delta > 0 else "−"
    tail = f" {C.esc(unit)}" if unit else ""
    return f'<b style="color:{col}">{sign}{C.fmt_num(abs(delta), digits=digits)}{tail}</b>'


def _wow_pp(delta: float | None) -> str:
    """Изменение выполнения плана — в процентных пунктах.

    Именно в пунктах, а не в процентах: 95% → 97% это «+2 п.п.», а не «+2%».
    Проценты от процентов в отчёте про выполнение плана читаются неверно.
    """
    if delta is None or abs(delta) < 0.0005:
        return ""
    col = "var(--good)" if delta > 0 else "var(--bad)"
    sign = "+" if delta > 0 else "−"
    # запятая, а не точка: дробь в русском отчёте пишется через запятую
    return (f'<b style="color:{col}">{sign}'
            f'{abs(delta) * 100:.1f}'.replace(".", ",") + ' п.п.</b>')


def _wow_chip(a: analyze.Analysis, key: str, unit: str, scale: float = 1.0,
              digits: int = 0, eps: float = 0.5) -> str:
    """Изменение прогноза за неделю в строке показателя."""
    w = a.wow or {}
    d = w.get(key) or {}
    if not d:
        return ""
    txt = _wow_num(float(d.get("fc") or 0) / scale, unit, digits, eps)
    if not txt:
        return ""
    was = float((w.get("was") or {}).get(key) or 0) / scale
    now = float((a.verdict.get(key) or {}).get("fact") or 0) / scale
    tip = (f' title="прогноз на {C.esc((a.dates or {}).get("label", ""))}: '
           f'{C.fmt_num(was, digits=digits)} {C.esc(unit)} на '
           f'{C.esc(w.get("full", ""))} → {C.fmt_num(now, digits=digits)} '
           f'{C.esc(unit)} сейчас"')
    return f'<span class="wow-i"{tip}> · за неделю {txt}</span>'


def _wow_row(a: analyze.Analysis) -> str:
    """Дата сравнения и изменение плана и выполнения за неделю."""
    w = a.wow or {}
    if not w.get("rcp"):
        return ""
    rcp = w["rcp"]
    parts = []
    plan = _wow_num(rcp.get("plan", 0), "ФЛ")
    if plan:
        parts.append(f"план {plan}")
    ex = _wow_pp(rcp.get("exec"))
    if ex:
        parts.append(f"выполнение {ex}")
    body = (": " + " · ".join(parts) if parts
            else " — план и выполнение не изменились")
    return f'<div class="row2 wow">За неделю (к {C.esc(w["full"])}){body}</div>'


def _wow_unit(a: analyze.Analysis, unit_id: int, cls: str = "g-wow") -> str:
    """То же сравнение по одной единице — для карточки и шапки её разбора."""
    w = a.wow or {}
    u = (w.get("units") or {}).get(unit_id)
    if not u:
        return ""
    parts = []
    fc = _wow_num(u["fc"], "ФЛ")
    if fc:
        parts.append(f"прогноз {fc}")
    ex = _wow_pp(u.get("exec"))
    if ex:
        parts.append(f"выполнение {ex}")
    if not parts:
        return ""
    tip = (f' title="прогноз на {C.esc(w.get("full", ""))}: '
           f'{C.fmt_num(u["was"])} ФЛ"' if u.get("was") else "")
    return (f'<div class="{cls}"{tip}>За неделю (к {C.esc(w.get("label", ""))}) · '
            + " · ".join(parts) + '</div>')


def _delta_html(delta: float, unit: str = "") -> str:
    """Отклонение от плана в абсолюте: знак, цвет, единица.

    Показывается рядом с процентом везде, где стоит выполнение плана. Ноль в пределах
    округления пишем как «вровень с планом», иначе рядом с «100%» стояло бы «+0».
    """
    if abs(delta) < 0.5:
        return '<b style="color:var(--text-2)">без отклонения</b>'
    col = "var(--good)" if delta > 0 else "var(--bad)"
    sign = "+" if delta > 0 else "−"
    tail = f" {C.esc(unit)}" if unit else ""
    return f'<b style="color:{col}">{sign}{C.fmt_num(abs(delta))}{tail} к плану</b>'


def _kpis(a: analyze.Analysis) -> str:
    """Две карточки по метрикам: сверху ПРОГНОЗ против плана, снизу — твёрдые факты
    ЗАКРЫТОГО месяца и прирост год к году. Разделены линией, потому что это разные по
    природе числа: прогноз может не сбыться, факт закрытого месяца — уже нет."""
    d = a.dates or {}
    closed = a.closed or {}
    yoy = a.yoy or {}

    def foot(key, scale, unit):
        cl = closed.get(key, {})
        if not cl.get("fact"):
            return ""
        # выполнение закрытого месяца окрашено тем же правилом, что и выполнение
        # прогноза строкой выше: это одна и та же величина за разные месяцы, и
        # чёрный процент рядом с цветным читался как другая по смыслу цифра
        head = (f'{C.esc(d.get("closed_label", ""))} закрыт: '
                f'{C.fmt_num(cl["fact"] / scale, unit)} '
                f'(<b style="color:{_col(cl.get("exec"))}">'
                f'{_pct(cl.get("exec"))}</b> плана, '
                + _delta_html((cl["fact"] - cl.get("plan", 0)) / scale, unit) + ')')
        y = yoy.get(key)
        if not y:
            # год к году не рассчитан — честное «—», а не молчаливый ноль
            tail = 'год к году —'
        else:
            col = "var(--good)" if y["delta"] >= 0 else "var(--bad)"
            sign = "+" if y["delta"] >= 0 else "−"
            tail = (f'год к году <b style="color:{col}">{sign}'
                    f'{C.fmt_num(abs(y["delta"]) / scale, unit)} '
                    f'({sign}{abs(y["pct"]) * 100:.1f}%)</b>')
        return f'<div class="foot">{head}<br>{tail}</div>'

    def kpi(title, v, key, scale=1.0, unit=""):
        return C.card(
            f'<div class="label">{C.esc(title)}</div>'
            f'<div class="value">{C.fmt_num(v["fact"] / scale, unit)}</div>'
            f'<div class="delta">план {C.fmt_num(v["plan"] / scale, unit)} · '
            f'<b style="color:{_col(v["exec"])}">{_pct(v["exec"])}</b> · '
            + _delta_html((v["fact"] - v["plan"]) / scale, unit) + '</div>'
            + C.meter(v["exec"]) + foot(key, scale, unit),
            cls="kpi",
        )
    # ФОТ в БД — рубли, выводим в млн ₽ (÷ 1e6)
    cards = (kpi("Получатели (прогноз), ФЛ", a.verdict["rcp"], "rcp")
             + kpi("Общий ФОТ (прогноз), млн ₽", a.verdict["fot"], "fot", scale=1e6))
    return f'<div class="grid cols-2">{cards}</div>'


def _wf_lines(pf: dict, d: dict, conv: float, conv_diag: dict | None = None,
              conv_is_tb: bool = False) -> str:
    """Строки блока портфеля. Общие для уровня и для оверлея по единице — числа
    и порядок одни и те же, меняется только срез данных.

    Пайплайна здесь больше нет — ни строкой, ни подписью: по решению заказчика
    ожидаемый приход по сделкам из отчёта убран на всех уровнях. Расчёт он не
    покинул (в отборе организаций приход по сделкам вычитается из потенциала,
    чтобы не посчитать одних и тех же людей дважды), но читателю не показывается.
    `conv`, `conv_diag` и `conv_is_tb` остаются в сигнатуре — это диагностика
    коэффициента реализуемости, она нужна вызывающим местам и логу сборки.
    """
    out_lbl = C.esc(d.get("out_label", ""))
    rows = [
        (f'Портфель — {C.esc(d.get("closed_label", ""))} закрыт', pf["base"], 0, ""),
        (f'Фактический отток за 3 месяца, который не вернулся',
         pf.get("out_kept", 0), -1,
         # имени витрины в подписи нет: читателю отчёта оно ничего не объясняет,
         # а условие отбора объясняет
         f'{out_lbl} · организации от {bank.OUT_MIN_QTY} ФЛ '
         f'за вычетом вернувшихся' if out_lbl else ""),
    ]
    # подсказка идёт классом g-hint, а НЕ .sub: .sub — это стиль подзаголовка
    # страницы (19px), внутри строки блока он выглядит крупнее самой строки
    return "".join(
        f'<div class="g-seg"><b>{lbl}</b> '
        f'<span style="color:{"var(--bad)" if sign < 0 else "var(--good)"}">'
        f'{"−" if sign < 0 else "+" if sign > 0 else ""}{C.fmt_num(val)}</span>'
        + (f' <span class="g-hint">· {hint}</span>' if hint else "") + '</div>'
        for lbl, val, sign, hint in rows)


def _portfolio_block(a: analyze.Analysis, ai: str | None = None) -> str:
    """Управление портфелем: что есть и что потеряли.

    Это НЕ разложение прогноза на слагаемые. Прогноз берётся готовым из витрины
    метрик и с этими числами арифметически не связан — складывать их и сверять с
    прогнозом бессмысленно. Здесь два независимых факта, каждый со своим
    действием: портфель — что защищаем, невозвращённый отток — что уже потеряли.
    """
    pf = a.pf or {}
    if not pf:
        return ""
    d = a.dates or {}
    fc = a.fc_stats or {}
    body = _wf_lines(pf, d, fc.get("conv_tb", 1.0), fc.get("conv"), conv_is_tb=False)
    st = C.status_of(pf.get("exec"))
    total = (
        f'<div class="g-do">Прогноз на {C.esc(d.get("label", ""))}: '
        f'<b>{C.fmt_num(pf["forecast"])}</b> при плане {C.fmt_num(pf["plan"])} → '
        + C.badge(f"{_pct(pf.get('exec'))} плана", st) + '</div>'
    )
    # Пояснение нужно: без него строки ниже принимают за слагаемые прогноза и
    # начинают сверять их сумму с ним. Но объяснять методику двумя фразами с тире
    # и тройкой однородных — значит писать не читателю, а в протокол.
    note = ('<p class="sub" style="font-size:14px;margin:-4px 0 12px">'
            'Показатели ниже в прогноз не суммируются. Прогноз приходит '
            'готовым, а это независимые факты управления портфелем: '
            'текущая база и невозвращённый отток.</p>')
    return C.section("Управление портфелем",
                     _ai(ai)
                     + C.card('<h3>Портфель и потери</h3>' + note + body + total),
                     eyebrow="Справочно")


def _trend_block(rows: list, title: str) -> str:
    """Два графика и числа под ними: портфель по месяцам и выполнение плана.

    Графики разные не для разнообразия: на линиях видно, куда идёт портфель, но
    разница с планом в проценты там незаметна — её показывают столбцы отклонения от
    нуля. Один график вместо двух отвечал бы только на половину вопроса.
    """
    if not rows:
        return ('<div class="gd-note">истории по этой единице нет — '
                'графики не построены</div>')
    cap = ('Портфель получателей помесячно, ФЛ: факт и изменение к '
           'прошлому месяцу' if C.no_plan_all(rows) else
           'Портфель получателей помесячно, ФЛ: факт, план и отклонение '
           'от плана')
    return (
        f'<h4>{C.esc(title)}</h4>'
        f'<div class="ch-cap">{cap}</div>'
        + C.trend_plan_fact(rows)
        + C.trend_table(rows)
    )


def _trend_verdict(a: analyze.Analysis) -> str:
    """Вывод «Динамики»: что происходит с портфелем и что делать, чтобы он вырос.

    Раздел читают, чтобы отличить разовое отклонение от тенденции, а по графику
    это видно не сразу: двенадцать точек, и глаз цепляется за последнюю. Вывод
    отвечает на тот же вопрос числами — куда идёт портфель, сколько месяцев
    подряд план не выполняется и куда идти за причиной.

    С планом сравниваются ТОЛЬКО месяцы текущей методики. В месяцах, где
    выполнение считалось по балансу, план приравнен к факту: фраза «план
    выполнен во всех 12 месяцах» говорила бы о вычитании, а не о результате
    работы, и прямо противоречила бы выполнению закрытого месяца в плашке.

    Считается арифметикой по тем же строкам, что и график: модель здесь ничего
    не добавит, а расхождение вывода с графиком было бы дороже любых слов.
    """
    rows = a.trend or []
    if len(rows) < 2:
        return ""
    first, last = rows[0], rows[-1]
    grew = last["fact"] - first["fact"]
    cmp_rows = [r for r in rows if not r.get("no_plan")]
    n_miss = sum(1 for r in cmp_rows if r["fact"] < r["plan"])
    streak = 0
    for r in reversed(cmp_rows):
        if r["fact"] < r["plan"]:
            streak += 1
        else:
            break
    lines = [
        f'<b>Что происходит с портфелем.</b> За {C.esc(first["label"])} — '
        f'{C.esc(last["label"])} портфель '
        f'<b style="color:{"var(--good)" if grew >= 0 else "var(--bad)"}">'
        f'{"+" if grew >= 0 else "−"}{C.fmt_num(abs(grew))}</b> ФЛ '
        f'({"рост" if grew >= 0 else "снижение"} на '
        f'{abs(grew) / first["fact"] * 100:.1f}% к началу периода).'
        if first["fact"] else
        f'<b>Что происходит с портфелем.</b> За {C.esc(first["label"])} — '
        f'{C.esc(last["label"])} портфель изменился на '
        f'{"+" if grew >= 0 else "−"}{C.fmt_num(abs(grew))} ФЛ.'
    ]
    if len(rows) >= 4:
        near = last["fact"] - rows[-4]["fact"]
        down = [r["label"] for i, r in enumerate(rows[1:], 1)
                if r["fact"] < rows[i - 1]["fact"]]
        tail = (f' Месяцев со снижением за период: {len(down)}.' if down
                else ' Снижения ни в одном месяце периода не было.')
        lines.append(f'За последние три месяца портфель '
                     f'{"вырос" if near >= 0 else "снизился"} на '
                     f'<b>{C.fmt_num(abs(near))}</b> ФЛ.' + tail)
    if cmp_rows and streak:
        gap = max(0.0, cmp_rows[-1]["plan"] - cmp_rows[-1]["fact"])
        lines.append(f'План не выполняется <b>{streak}</b> '
                     + _plural(streak, "месяц", "месяца", "месяцев")
                     + f' подряд, в {C.esc(cmp_rows[-1]["label"])} не хватает '
                       f'<b>{C.fmt_num(gap)}</b> ФЛ.')
    elif cmp_rows and n_miss:
        lines.append(f'План не выполнялся в {n_miss} из {len(cmp_rows)} '
                     + _plural(len(cmp_rows), "месяца", "месяцев", "месяцев")
                     + f' с планом по текущей методике, в '
                       f'{C.esc(cmp_rows[-1]["label"])} выполнен.')
    elif cmp_rows:
        lines.append(f'План выполнен во всех {len(cmp_rows)} '
                     + _plural(len(cmp_rows), "месяце", "месяцах", "месяцах")
                     + ' с планом по текущей методике.')
    else:
        # Весь показанный период — прежняя методика. Молчать об этом нельзя:
        # график без линии плана иначе читается как «план просто не показали».
        y, m, _ = queries.METRIC_SWITCH_DT.split("-")
        lines.append(f'С планом эти месяцы не сравниваются: план по текущей '
                     f'методике — баланс и закрепление — считается с '
                     f'{C.month_ru(f"{m}.{y}", "gen")}, а за более ранние '
                     f'месяцы он приравнивался к факту. Выполнение плана '
                     f'смотрите по закрытому месяцу в плашке прогноза и в '
                     f'матрице выполнения.')
    # Второй главный вопрос. Ответ на него у динамики всегда один по форме —
    # где смотреть источник роста, — но адрес зависит от того, что показал
    # период: устойчивое отклонение, разовое или рост без плана.
    where = (f'матрица выполнения {C.esc(a.unit_label)}/сегмент — там видно, '
             f'в каких сегментах теряем')
    if streak >= 2:
        lines.append(f'<b>Что делать, чтобы портфель увеличился.</b> Отклонение '
                     f'устойчивое, разовой отработкой оно не закрывается: '
                     f'{where}; кого именно вернуть — в разделе «Отток», кого '
                     f'привлечь — в потенциале организаций.')
    elif n_miss:
        lines.append(f'<b>Что делать, чтобы портфель увеличился.</b> Сверить '
                     f'месяцы с невыполнением плана с матрицей выполнения: '
                     f'отклонение обычно держится в одних и тех же сегментах. '
                     f'Источники роста — возврат ушедших и потенциал '
                     f'организаций.')
    else:
        lines.append(f'<b>Что делать, чтобы портфель увеличился.</b> Темп роста '
                     f'держится, задача — не потерять набранное: {where}, '
                     f'возврат ушедших — в разделе «Отток», новые получатели — '
                     f'в потенциале организаций.')
    body = "".join(f'<p style="margin:0 0 8px">{t}</p>' for t in lines)
    return C.card('<div class="ai-head">Вывод</div>' + body, cls="ai")


def _method_note() -> str:
    """Почему ранние месяцы выполнены ровно на 100%.

    Методика сменилась в середине года, и без этой строки читатель видит у всех
    банков одинаковые 100% и считает это ошибкой расчёта. Строка короткая и
    стоит там же, где числа: сноска внизу раздела до читателя не доходит.
    """
    y, m, _ = queries.METRIC_SWITCH_DT.split("-")      # 2026-07-01 → «июля 2026»
    cut = C.month_ru(f"{m}.{y}", "gen")
    return (f'<p class="gd-note" style="margin:0 0 10px">Помесячный план '
            f'показан только там, где он есть по текущей методике — по балансу '
            f'и закреплению, с {cut}. За более ранние месяцы выполнение '
            f'считалось только по балансу и план приравнивался к факту: '
            f'сравнивать его с фактом нечем, поэтому вместо выполнения стоит '
            f'прочерк, а не 100%. Выполнение закрытого месяца в плашке '
            f'прогноза и в таблицах по сети посчитано по текущей методике — с '
            f'этими месяцами оно не сравнивается. На накопительное выполнение '
            f'за год влияют обе части.</p>')


def _seg_month_matrix(m: dict | None, sid: str = "sm0",
                      full: bool = True) -> str:
    """Матрица «сегмент × месяц»: изменение год к году, с выбором месяца.

    График динамики показывает портфель уровня целиком — по нему не видно, какой
    сегмент тянет вниз, а какой вверх. Матрица отвечает на это сразу по всем
    месяцам окна.

    ЦВЕТ СРАВНИВАЕТ КЛЕТКИ МЕЖДУ СОБОЙ, а не с абсолютной шкалой: насыщенность
    берётся от наибольшего отклонения в этой же матрице. Абсолютная шкала
    покрасила бы небольшой банк в бледное при любых его результатах.

    ВЫБОР МЕСЯЦА НЕ ПРЯЧЕТ СТОЛБЦЫ, а приглушает остальные: матрицу читают,
    сравнивая месяц с соседними, и спрятать их значило бы отнять контекст. Без
    скрипта видны все месяцы — это и есть вид по умолчанию.

    `full=False` — вариант для карточки подразделения: без выбора месяца и без
    подсказок в клетках. Матриц в документе больше сотни, и подсказка с выбором
    весят вчетверо больше самих чисел; в карточке нужна картина целиком, а
    перебор месяцев остаётся в разделе уровня.
    """
    m = m or {}
    rows, months = m.get("rows") or [], m.get("months") or []
    if not rows or not months:
        return ""
    mx = float(m.get("max") or 0) or 1.0

    def cell(c, i):
        # НАСЫЩЕННОСТЬ — КЛАССОМ, а не инлайн-стилем. На клетку это экономит под
        # сотню символов, а матриц в документе больше сотни: инлайн-стили давали
        # полтора мегабайта на одно только оформление.
        mi = f' data-label="{C.esc(months[i]["short"])}"' + (f' data-m="{i}"' if full else "")
        if not c:
            return f'<td class="sm-c"{mi}>—</td>'
        v = float(c["yoy"])
        k = min(1.0, abs(v) / mx)
        step = 0 if k <= 0.04 else min(4, int(k * 4) + 1)
        cls = f' sm-{"p" if v >= 0 else "n"}{step}' if step else ""
        tip = ""
        if full:
            pct = (f' ({c["pct"]:+.1f}%)'.replace("-", "−").replace(".", ",")
                   if c.get("pct") is not None else "")
            tip = (f' title="факт {C.fmt_num(c["fact"])} · год назад '
                   f'{C.fmt_num(c["prev"])}{C.esc(pct)}"')
        rate = f'{c["pct"]:+.1f}%'.replace(".", ",") if c.get("pct") is not None else "—"
        return (f'<td class="sm-c{cls}"{mi}{tip}>'
                f'{"+" if v >= 0 else "−"}{C.fmt_num(abs(v))}'
                f'<small class="sm-rate"> {rate}</small></td>')

    head = "".join(f'<th class="num sm-c"'
                   + (f' data-m="{i}"' if full else "")
                   + f'>{C.esc(x["short"])}</th>'
                   for i, x in enumerate(months))
    body = []
    for r in rows:
        tot = float(r["avg"])
        body.append(
            f'<tr><td class="sm-seg">{C.esc(r["seg"])}</td>'
            + "".join(cell(c, i) for i, c in enumerate(r["cells"]))
            + f'<td class="num sm-tot sm-{"p" if tot >= 0 else "n"}0">'
              f'{"+" if tot >= 0 else "−"}{C.fmt_num(abs(tot))}</td></tr>')
    sel = ""
    opts = '<option value="all">все месяцы</option>' + "".join(
        f'<option value="{i}">{C.esc(x["label"])}</option>'
        for i, x in enumerate(months))
    if full:
        sel = (f'<div class="ind-flt"><label for="{sid}-s">Месяц</label>'
               f'<select id="{sid}-s" onchange="segMonth(\'{sid}\')">{opts}</select>'
               f'<span class="ind-note" id="{sid}-n">показаны все месяцы</span></div>')
    return (
        '<h4>Изменение по сегментам год к году</h4>'
        + ('<div class="gd-note">В клетке — насколько портфель сегмента '
           'отличается от того же месяца прошлого года. Год к году, а не к '
           'прошлому месяцу: сезонность в зарплатных портфелях сильная, и '
           'разница с соседним месяцем говорит больше о календаре, чем о '
           'работе.</div>' if full else "")
        + sel
        + f'<div class="tbl-scroll"><table class="sm-tbl" id="{sid}-t">'
          f'<thead><tr><th>сегмент</th>{head}'
          f'<th class="num" title="Среднее изменение год к году за показанные '
          f'месяцы. Не сумма: получатели — остаток на конец месяца, и двенадцать '
          f'разниц год к году складывать нельзя">в среднем</th></tr></thead>'
          f'<tbody>{"".join(body)}</tbody></table></div>')


_SEGM_JS = """
<script>
/* Выбор месяца в матрице «сегмент × месяц»: остальные столбцы приглушаются, а
   не прячутся — месяц читают в сравнении с соседними. */
function segMonth(sid){
  var sel = document.getElementById(sid + '-s');
  var tbl = document.getElementById(sid + '-t');
  var note = document.getElementById(sid + '-n');
  if(!sel || !tbl) return;
  var v = sel.value;
  Array.prototype.forEach.call(tbl.querySelectorAll('.sm-c'), function(c){
    c.classList.toggle('sm-off', v !== 'all' && c.getAttribute('data-m') !== v);
  });
  if(note){
    note.textContent = (v === 'all') ? 'показаны все месяцы'
      : 'выделен ' + sel.options[sel.selectedIndex].textContent;
  }
}
</script>
"""


def _trend_compare_line(rows: list) -> str:
    """Строка сравнений над графиком: год к году и с начала года.

    График отвечает на «как менялось», но не отвечает на «много это или мало».
    Оба ответа дают сравнения: тот же месяц годом раньше снимает сезонность, а
    изменение с 31 декабря — это то, с чем идут к году.

    Числа берутся из последнего месяца окна (см. analyze._trend_compare) и
    ничего заново не считают. Нет пары в витрине — строки нет вовсе: пустые
    прочерки на видном месте читаются как поломка.
    """
    if not rows:
        return ""
    last = rows[-1]
    parts = []
    if last.get("yoy") is not None:
        pc = (f" ({last['yoy_pct']:+.1f}%)".replace("-", "−").replace(".", ",")
              if last.get("yoy_pct") is not None else "")
        # плитка: подпись · число · пояснение (как KPI-плитки макета)
        parts.append(f'<div class="tr-cmp-i"><span>Год к году</span>'
                     f'<strong>{_wow_num(last["yoy"], "ФЛ") or "0 ФЛ"}'
                     f'<small>{pc}</small></strong>'
                     f'<i>к тому же месяцу прошлого года</i></div>')
    if last.get("ytd") is not None:
        parts.append(f'<div class="tr-cmp-i"><span>С начала года</span>'
                     f'<strong>{_wow_num(last["ytd"], "ФЛ") or "0 ФЛ"}</strong>'
                     f'<i>к {C.fmt_num(last["ytd_base"])} ФЛ на 31 декабря</i>'
                     f'</div>')  # остаток, а не сумма месяцев — см. _trend_compare
    if not parts:
        return ""
    return f'<div class="tr-cmp">{"".join(parts)}</div>'


def _share_bar(share: float, kind: str = "") -> str:
    """Доля числом и полоской в одной ячейке.

    В таблице из пяти колонок проценты сравниваются глазами плохо: 10,7% и 3,7%
    отличаются втрое, а читаются одинаково. Полоска даёт длину, число остаётся
    точным — одно не заменяет другое.
    """
    v = max(0.0, min(1.0, float(share or 0)))
    txt = f"{v * 100:.1f}%".replace(".", ",") if v < 0.1 else f"{v * 100:.0f}%"
    cls = f" {kind}" if kind else ""
    return (f'<span class="sbar{cls}"><i style="width:{v * 100:.1f}%"></i>'
            f'<b>{txt}</b></span>')


_IND_COLS = ["отрасль", "организаций", "получателей, ФЛ", "доля портфеля",
             "в среднем на организацию", "всего сотрудников, ФЛ"]


def _tbl_id(cols: list, rows: list, tid: str) -> str:
    """Таблица со своим id у tbody — чтобы фильтр подменял только строки.

    `C.table` идентификаторов не даёт, а строить всю таблицу в скрипте значило бы
    держать её шапку в двух местах сразу. Здесь шапка остаётся в разметке и
    печатается как обычно, а скрипт трогает только содержимое.
    """
    head = "".join(f'<th{" class=\"num\"" if i else ""}>{C.esc(c)}</th>'
                   for i, c in enumerate(cols))
    body = "".join("<tr>" + "".join(
        f'<td{" class=\"num\"" if i else ""}>{v}</td>'
        for i, v in enumerate(r)) + "</tr>" for r in rows)
    return (f'<div class="tbl-scroll"><table id="{tid}-t">'
            f'<thead><tr>{head}</tr></thead>'
            f'<tbody id="{tid}-b">{body}</tbody></table></div>')


def _ind_tbody(rows: list) -> str:
    """Строки таблицы отраслей. Отдельно от разметки — их подменяет фильтр."""
    out = []
    for r in rows:
        dim = ' class="ind-none"' if r["name"] == analyze.IND_UNKNOWN else ""
        out.append(
            f'<tr{dim}><td>{C.esc(r["name"])}</td>'
            f'<td class="num">{C.fmt_num(r["n"])}</td>'
            f'<td class="num">{C.fmt_num(r["fl"])}</td>'
            f'<td class="num">{_share_bar(r["share"])}</td>'
            f'<td class="num">{C.fmt_num(r["avg"])}</td>'
            f'<td class="num">{C.fmt_num(r["emp"]) if r.get("emp") else "—"}</td>'
            f'</tr>')
    return "".join(out)


def _ind_block(st: dict, idx: int) -> str:
    """Портфель по отраслям с переключателем сегмента.

    ПОЧЕМУ ПЕРЕКЛЮЧАТЕЛЬ, А НЕ ВТОРОЕ ИЗМЕРЕНИЕ В ТАБЛИЦЕ. Отраслей два десятка,
    сегментов шесть: таблица «отрасль × сегмент» — это сто двадцать клеток, их
    не читают. Переключатель отвечает на тот же вопрос по одному срезу за раз, и
    это тот же приём, что уже стоит в «Оттоке» и в перетоке.

    Срезы по каждому сегменту посчитаны ПРИ СБОРКЕ, а не отфильтрованы на
    экране: доля отрасли внутри сегмента — это доля от портфеля сегмента, и
    пересчитать её из общей таблицы нельзя.

    Строки «все сегменты» лежат прямо в разметке: это вид по умолчанию, и он
    должен быть виден, даже если переключатель не сработает.
    """
    rows_all = st.get("inds") or []
    if not rows_all:
        return ""
    by_seg = st.get("inds_seg") or {}
    segs = [x for x in SEG_ORDER if x in by_seg]
    segs += [x for x in sorted(by_seg) if x not in segs]
    tid = f"ind{idx}"
    sel = ""
    if segs:
        opts = '<option value="all">все сегменты</option>' + "".join(
            f'<option value="{C.esc(x)}">{C.esc(x)}</option>' for x in segs)
        sel = (f'<label for="{tid}-s">Сегмент</label>'
               f'<select id="{tid}-s" onchange="indSeg({idx})">{opts}</select>')
    cube = st.get("cube") or {}
    gsel = ""
    if cube.get("g"):
        gopts = '<option value="all">все подразделения</option>' + "".join(
            f'<option value="{i}">{C.esc(x)}</option>'
            for i, x in enumerate(cube["g"]))
        gsel = (f'<label for="{tid}-g">Подразделение</label>'
                f'<select id="{tid}-g" onchange="indSeg({idx})">{gopts}</select>')
    if sel or gsel:
        sel = (f'<div class="ind-flt">{gsel}{sel}'
               f'<span class="ind-note" id="{tid}-n">показаны все '
               f'подразделения и сегменты</span></div>')
    known = float(st.get("ind_known") or 0)
    cover = (f'<div class="gd-note">Отрасль известна у {known * 100:.0f}% '
             f'организаций портфеля. Остальные стоят отдельной строкой — по '
             f'отраслям они не раскидываются.</div>')
    head = "".join(f'<th{" class=\"num\"" if i else ""}>{C.esc(c)}</th>'
                   for i, c in enumerate(_IND_COLS))
    tbl = (f'<div class="tbl-scroll"><table id="{tid}-t">'
           f'<thead><tr>{head}</tr></thead>'
           f'<tbody id="{tid}-b">{_ind_tbody(rows_all)}</tbody></table></div>')
    # СВОД ПО УРОВНЮ — готовой разметкой, разрезы по подразделениям — числами.
    # В своде организация, обслуживаемая в нескольких подразделениях, посчитана
    # один раз (см. analyze._structure); внутри подразделения такой свёртки быть
    # не может, поэтому его разрез собирается скриптом из куба чисел.
    data = {"all": _ind_tbody(rows_all)}
    for sg in segs:
        data[sg] = _ind_tbody(by_seg[sg])
    if cube:
        data["cube"] = cube
    holder, expr = veil.hide(data, f"d-ind-{idx}")
    script = (f'{holder}<script>window.__IND=window.__IND||{{}};'
              f'window.__IND["{idx}"]={expr};</script>')
    return _st_panel('Портфель по отраслям', f'{cover}{sel}{tbl}{script}')


_IND_JS = """
<script>
/* Фильтры разреза «Структура портфеля»: подразделение и сегмент.
 *
 * СВОД ПО УРОВНЮ берётся готовой разметкой: в нём организация, обслуживаемая в
 * нескольких подразделениях, посчитана ОДИН РАЗ, и пересчитать это на экране
 * нельзя — в числах подразделений такой свёртки нет по построению.
 *
 * РАЗРЕЗ ПО ПОДРАЗДЕЛЕНИЮ собирается здесь, из куба чисел на грейне
 * (подразделение, сегмент, отрасль). Готовая разметка на каждую пару дала бы
 * семь десятков вариантов на уровень и под три мегабайта на документ.
 */
(function(){
  function fmt(v){
    return Math.round(v).toLocaleString('ru-RU').replace(/[\u00a0\u2009]/g, '\u202f');
  }
  function pct(v){
    var x = Math.max(0, Math.min(1, v || 0)) * 100;
    return (x < 10 ? x.toFixed(1).replace('.', ',') : Math.round(x)) + '%';
  }
  function bar(v, kind){
    var w = Math.max(0, Math.min(1, v || 0)) * 100;
    return '<span class="sbar' + (kind ? ' ' + kind : '') + '">'
         + '<i style="width:' + w.toFixed(1) + '%"></i><b>' + pct(v) + '</b></span>';
  }
  function esc(s){
    return String(s == null ? '' : s).replace(/[&<>"]/g, function(c){
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
    });
  }
  function row(cells){
    return '<tr>' + cells.map(function(v, i){
      return '<td' + (i ? ' class="num"' : '') + '>' + v + '</td>';
    }).join('') + '</tr>';
  }
  /* сложение по ключу: [организаций, получателей, штат, не наши, в базе] */
  function add(map, key, r, from){
    var a = map[key] || (map[key] = [0, 0, 0, 0, 0]);
    for(var i = 0; i < 5; i++){ a[i] += (r[from + i] || 0); }
  }

  window.indSeg = function(idx){
    var P = (window.__IND || {})[String(idx)];
    if(!P) return;
    var t = 'ind' + idx;
    var gs = document.getElementById(t + '-g');
    var ss = document.getElementById(t + '-s');
    var ib = document.getElementById(t + '-b');
    var db = document.getElementById('st' + idx + '-d-b');
    var sb = document.getElementById('st' + idx + '-s-b');
    var note = document.getElementById(t + '-n');
    if(!ib) return;
    /* строки свода запоминаем при первом переключении: вернуться к ним можно
       без второго экземпляра разметки в файле */
    if(!P._orig){
      P._orig = {d: db ? db.innerHTML : '', s: sb ? sb.innerHTML : ''};
    }
    var g = gs ? gs.value : 'all';
    var seg = ss ? ss.value : 'all';
    var cube = P.cube;

    if(g === 'all' || !cube){
      var html = P[seg];
      ib.innerHTML = (html == null)
        ? '<tr><td colspan="6">В этом сегменте организаций нет</td></tr>'
        : html;
      if(db) db.innerHTML = P._orig.d;
      if(sb) sb.innerHTML = P._orig.s;
      if(note){
        note.textContent = (seg === 'all')
          ? 'показаны все подразделения и сегменты'
          : 'все подразделения, сегмент ' + seg;
      }
      return;
    }

    var gi = +g, last = cube.i.length - 1;
    /* --- отрасли --- */
    var am = {}, tot = 0;
    cube.r.forEach(function(r){
      if(r[0] !== gi) return;
      if(seg !== 'all' && cube.s[r[1]] !== seg) return;
      add(am, r[2], r, 3);
      tot += r[4];
    });
    var keys = Object.keys(am).map(Number).sort(function(x, y){
      if((x === last) !== (y === last)) return x === last ? 1 : -1;
      return am[y][1] - am[x][1];
    });
    ib.innerHTML = keys.length ? keys.map(function(k){
      var a = am[k];
      return '<tr' + (k === last ? ' class="ind-none"' : '') + '>'
        + '<td>' + esc(cube.i[k]) + '</td>'
        + '<td class="num">' + fmt(a[0]) + '</td>'
        + '<td class="num">' + fmt(a[1]) + '</td>'
        + '<td class="num">' + bar(tot ? a[1] / tot : 0) + '</td>'
        + '<td class="num">' + fmt(a[0] ? a[1] / a[0] : 0) + '</td>'
        + '<td class="num">' + (a[2] ? fmt(a[2]) : '—') + '</td></tr>';
    }).join('') : '<tr><td colspan="6">организаций нет</td></tr>';

    /* --- глубина проникновения --- */
    if(db){
      var dm = {};
      (cube.d || []).forEach(function(r){
        if(r[0] !== gi) return;
        if(seg !== 'all' && cube.s[r[1]] !== seg) return;
        add(dm, r[2], r, 3);
      });
      var dk = Object.keys(dm).map(Number).sort(function(x, y){ return x - y; });
      db.innerHTML = dk.length ? dk.map(function(k){
        var a = dm[k];
        return row([esc(cube.b[k]), fmt(a[0]), fmt(a[1]), fmt(a[2]),
                    fmt(a[3]) + ' ' + bar(a[2] ? a[3] / a[2] : 0, 'warn')]);
      }).join('') : '<tr><td colspan="5">организаций нет</td></tr>';
    }

    /* --- состав по сегментам: фильтр сегмента к нему не применяется, он и есть
           разрез по сегментам --- */
    if(sb){
      var sm = {}, stot = 0;
      cube.r.forEach(function(r){
        if(r[0] !== gi) return;
        add(sm, r[1], r, 3);
        stot += r[4];
      });
      var sk = Object.keys(sm).map(Number).sort(function(x, y){
        return sm[y][1] - sm[x][1];
      });
      sb.innerHTML = sk.length ? sk.map(function(k){
        var a = sm[k];
        return row([esc(cube.s[k]), fmt(a[0]), fmt(a[1]),
                    bar(stot ? a[1] / stot : 0),
                    fmt(a[0] ? a[1] / a[0] : 0),
                    bar(a[0] ? a[4] / a[0] : 0, 'dim')]);
      }).join('') : '<tr><td colspan="6">организаций нет</td></tr>';
    }

    if(note){
      note.textContent = cube.g[gi]
        + (seg === 'all' ? ', все сегменты' : ', сегмент ' + seg);
    }
  };
})();
</script>
"""


def _st_pct(share: float) -> str:
    """Доля для плитки: до 10% — с десятой (3,7%), дальше целыми (41%)."""
    v = max(0.0, min(1.0, float(share or 0))) * 100
    return f"{v:.1f}%".replace(".", ",") if v < 10 else f"{v:.0f}%"


def _st_tile(label: str, value: str, sub: str = "", foot: str = "",
             tone: str = "", focus: bool = False) -> str:
    """KPI-плитка раздела «Структура»: подпись · крупное число · пояснения.

    Тот же язык, что у плиток макета «Зарплатные проекты»: число крупно, под ним
    мелкие подписи. `focus` подсвечивает плитку (самая крупная доля ряда), `tone`
    красит число (positive / negative / warn).
    """
    cls = "st-tile" + (" st-focus" if focus else "")
    tcls = f' class="{tone}"' if tone else ""
    return (f'<div class="{cls}"><span class="st-l">{label}</span>'
            f'<strong{tcls}>{value}</strong>'
            + (f'<i>{sub}</i>' if sub else "")
            + (f'<i class="st-foot">{foot}</i>' if foot else "")
            + '</div>')


def _st_dist(items: list, label, value, sub, foot=None) -> str:
    """Ряд плиток распределения; самая крупная доля подсвечена."""
    if not items:
        return ""
    top = max(range(len(items)), key=lambda i: float(items[i].get("share") or 0))
    return ('<div class="st-tiles">'
            + "".join(_st_tile(label(x), value(x), sub(x),
                               foot(x) if foot else "", focus=(i == top))
                      for i, x in enumerate(items))
            + '</div>')


def _st_panel(title: str, inner: str, tag: str = "h4") -> str:
    """Панель-плашка с заголовком капслоком, как колонки макета."""
    return f'<div class="st-panel"><{tag}>{title}</{tag}>{inner}</div>'


def _people_block(st: dict) -> str:
    """Портфель со стороны людей: размер зачисления, совместители, виды выплат.

    Остальной раздел описывает портфель со стороны ОРГАНИЗАЦИЙ. Эти три среза
    описывают его со стороны ЛЮДЕЙ, и вопросы у них свои: отчёт знает ФОТ
    целиком, но не знает, как он распределён по получателям; знает число
    получателей, но не знает, сколько за ними людей; знает порог зарплатного
    зачисления, но нигде не показывает, что остаётся за этим порогом.

    ВСЁ ЗА ОДИН МЕСЯЦ — последний закрытый. Ведомости дают состав потока
    помесячно, и смешивать месяцы в одно распределение значило бы посчитать
    одного человека несколько раз.
    """
    pe = (st or {}).get("people") or {}
    if not pe:
        return ""
    mon = C.month_ru(pe.get("month", "")) if pe.get("month") else ""
    when = f' за {C.esc(mon)}' if mon else ""
    out = [f'<h4 class="st-group">Портфель со стороны людей{when}</h4>']

    size = pe.get("size") or []
    if size:
        tot = float(pe.get("size_tot") or 0)
        tiles = _st_dist(
            size, lambda x: C.esc(x["name"]), lambda x: _st_pct(x["share"]),
            lambda x: f'{C.fmt_num(x["fl"])} ФЛ · {C.fmt_num(x["amt"] / 1e6, digits=1)} млн ₽',
            lambda x: f'в среднем {C.fmt_num(x["avg"] / 1000, digits=1)} тыс ₽')
        out.append(_st_panel(
            'Сколько получают',
            tiles
            + f'<div class="gd-note">Крупно — доля получателей портфеля. Считается по зарплатным зачислениям за '
              f'месяц, порог получателя тот же, что во всём отчёте — '
              f'{C.fmt_num(queries.SALARY_AMT_MIN)} ₽. Всего в распределении '
              f'{C.fmt_num(tot)} получателей.</div>', "h5"))

    mu = pe.get("multi") or {}
    if mu.get("tot"):
        # процент форматируется ОТДЕЛЬНО: замена точки на запятую во всей фразе
        # съедала точку в конце предложения, а не разделитель дроби
        pc = f'{mu["share"] * 100:.1f}'.replace(".", ",")
        multi = mu["two"] + mu["many"]
        tiles = ('<div class="st-tiles">'
                 + _st_tile("Получают зарплату, ФЛ", C.fmt_num(mu["tot"]),
                            "за парами «ФЛ и организация»")
                 + _st_tile("В нескольких организациях", C.fmt_num(multi),
                            f"{pc}% людей", focus=True)
                 + _st_tile("В двух организациях", C.fmt_num(mu["two"]))
                 + _st_tile("В трёх и более", C.fmt_num(mu["many"]))
                 + '</div>')
        out.append(_st_panel(
            'Сколько за получателями людей',
            tiles
            + '<div class="gd-note">Получатель в отчёте — это пара «ФЛ и '
              'организация», поэтому совместитель считается в портфеле столько раз, '
              'в скольких организациях он числится. Здесь показано, сколько за '
              'этими парами стоит людей. В разрезе по банкам совместитель отнесён '
              'к одному из своих — иначе один ФЛ попал бы в итог дважды.</div>',
            "h5"))

    ten = pe.get("tenure") or []
    if ten:
        tot = float(pe.get("tenure_tot") or 0)
        unknown = float(pe.get("tenure_unknown") or 0)
        note = ('<b>Это давность счёта, а не стаж у работодателя.</b> Счёт мог '
                'быть открыт раньше, чем ФЛ пришёл в эту организацию, '
                'поэтому строка отвечает на вопрос «как давно ФЛ получает '
                'зарплату у нас вообще», а не «сколько он работает здесь».')
        if unknown:
            note += (f' У {C.fmt_num(unknown)} получателей даты открытия счёта '
                     f'в витрине нет — они в распределение не входят.')
        tiles = _st_dist(
            ten, lambda x: C.esc(x["name"]), lambda x: _st_pct(x["share"]),
            lambda x: f'{C.fmt_num(x["fl"])} ФЛ',
            lambda x: f'в среднем {C.fmt_num(x["avg"] / 1000, digits=1)} тыс ₽')
        out.append(_st_panel(
            'Как долго получают зарплату у нас',
            tiles
            + f'<div class="gd-note">Крупно — доля получателей портфеля. {note} '
              f'Всего в распределении {C.fmt_num(tot)} получателей.</div>', "h5"))

    kinds = pe.get("kinds") or []
    if kinds:
        tot = pe.get("kinds_tot") or {}
        tiles = _st_dist(
            kinds, lambda x: C.esc(x["name"]), lambda x: _st_pct(x["share"]),
            lambda x: f'{C.fmt_num(x["amt"] / 1e6, digits=1)} млн ₽',
            lambda x: f'{C.fmt_num(x["n"])} зачислений')
        out.append(_st_panel(
            'Из чего состоит поток зачислений',
            tiles
            + '<div class="gd-note">Крупно — доля в сумме зачислений. Все зачисления на счета клиентов за месяц, '
              'а не только зарплатные: получателем ФЛ становится по '
              'закрытому списку видов и сумме выше порога, и здесь видно, что '
              'остаётся за этой границей — пенсии, пособия, прочие выплаты. '
              'Считаются зачисления и суммы, а не люди: одно и то же лицо '
              'встречается в нескольких видах.</div>', "h5"))
    # Одна метка месяца без распределений ещё не даёт содержимого раздела.
    return "".join(out) if len(out) > 1 else ""


def _structure_section(a: analyze.Analysis, idx: int = 0) -> str:
    """Раздел «Структура портфеля»: из чего портфель состоит сегодня.

    ЧЕМ ОН ОТЛИЧАЕТСЯ ОТ ОСТАЛЬНЫХ. Матрица отвечает «выполняем ли план», отток
    и переток — «что потеряли и куда делись», потенциал — «кого брать в работу»,
    динамика — «как к этому пришли». Ни один из них не отвечает на вопрос «а что
    у нас вообще есть»: чем клиенты занимаются, насколько глубоко мы в них сидим
    и как портфель разложен по сегментам. Это и есть структура.

    ИМЁН ЗДЕСЬ НЕТ НИ ОДНОГО — намеренно. Поимённо работают в «Потенциале
    организаций» и в «Оттоке»; раздел структуры отвечает распределениями, и
    список организаций в нём был бы повтором соседнего раздела.
    """
    st = a.structure or {}
    people = _people_block(st)
    if not st.get("segs") and not st.get("inds") and not people:
        return ""
    unit = "организаций"
    not_ours = float(st.get("not_ours") or 0)
    emp = float(st.get("emp") or 0)
    known = float(st.get("ind_known") or 0)
    # Разрезы по физлицам приходят из ведомостей независимо от витрины
    # организаций. При наличии только people ключей n_org/fl здесь нет.
    # Сохраняем доступные разрезы, не подменяя отсутствующие итоги нулями.
    if st.get("n_org") is not None and st.get("fl") is not None:
        tiles = [
            _st_tile("Организаций", C.fmt_num(st["n_org"]), "в портфеле"),
            _st_tile("Получателей", C.fmt_num(st["fl"]), "наших, ФЛ"),
        ]
        if emp and not_ours:
            tiles += [
                _st_tile("Сотрудников у клиентов", C.fmt_num(emp), "всего, ФЛ"),
                _st_tile("Получают зарплату не у нас", C.fmt_num(not_ours),
                         f"{_st_pct(not_ours / emp)} штата клиентов", tone="warn",
                         focus=True),
            ]
        lead = ('<div class="st-kpis st-org">' + "".join(tiles) + '</div>'
                + ('<div class="gd-note">Сотрудники «не у нас» — не план продаж: '
                   'сколько из них витрина считает достижимыми, сказано в разделе '
                   '«Потенциал организаций».</div>' if emp and not_ours else ""))
    else:
        lead = ('<p class="gd-note">Состав портфеля по организациям за выбранный '
                'месяц не рассчитан. Ниже показаны доступные разрезы по физлицам '
                'из ведомостей.</p>')
    inds = _ind_block(st, idx)

    depth_rows = [[C.esc(x["name"]), C.fmt_num(x["n"]), C.fmt_num(x["fl"]),
                   C.fmt_num(x["emp"]),
                   C.fmt_num(x["rest"]) + " "
                   + _share_bar((x["rest"] / x["emp"]) if x["emp"] else 0, "warn")]
                  for x in st.get("depth") or []]
    depth = (_st_panel(
                 'Насколько глубоко мы в клиентах',
                 _tbl_id(["обслуживаем штата", unit, "наших получателей, ФЛ",
                          "всего сотрудников, ФЛ", "из них не наши, ФЛ"],
                         depth_rows, f"st{idx}-d")
             + '<div class="gd-note">Доля штата клиента, которую обслуживаем мы. '
               'Нижние группы — это не слабая работа, а место, где люди у клиента '
               'ещё есть; верхние — где брать уже почти нечего и речь про '
               'удержание.</div>')
             if depth_rows else "")

    seg_rows = [[C.esc(x["seg"]), C.fmt_num(x["n"]), C.fmt_num(x["fl"]),
                 _share_bar(x["share"]), C.fmt_num(x["avg"]),
                 (_share_bar(x["ref"], "dim") if x.get("ref") is not None else "—")]
                for x in st.get("segs") or []]
    segs = (_st_panel('Состав по сегментам',
                      _tbl_id(["сегмент", unit, "получателей, ФЛ", "доля портфеля",
                               "в среднем на организацию",
                               "закреплено в эталонной базе"],
                              seg_rows, f"st{idx}-s"))
            if seg_rows else "")

    help_html = _gd_help(
        '<b>Что это за раздел.</b> Состав портфеля на сегодня: сколько '
        'организаций, какого они размера, на ком держится основная масса '
        'получателей и какую часть штата клиентов мы обслуживаем. Про выполнение '
        'плана — матрица, про потери — «Отток», про то, кого брать в работу, — '
        '«Потенциал организаций».',
        '<b>Считается по организациям, а не по строкам витрины.</b> Клиент, '
        'который обслуживается в нескольких подразделениях, — одна организация, '
        'а не несколько: иначе он попал бы в состав по разу на каждое '
        'подразделение и доли по отраслям поехали бы.',
        '<b>Откуда берётся отрасль.</b> Из витрины атрибутов ЕПК: это '
        'записанный признак, а не вывод по наименованию. Заполнен он не у всех '
        'организаций, и те, у кого его нет, не раскидываются по отраслям, а '
        'остаются отдельной строкой «Отрасль не указана» — её доля подписана над '
        'таблицей. Приписать их к крупнейшей отрасли значило бы завысить её на '
        'неизвестную величину.',
        '<b>Организации без получателей в состав не входят.</b> У них есть штат '
        'и потенциал, но в портфеле их нет, а раздел — про портфель.',
        '<b>Доля штата.</b> Наши получатели, делённые на общее число сотрудников '
        'организации из витрины. Там, где в витрине сотрудников оказалось меньше, '
        'чем получателей, доля считается как 100%.',
        title="Как читать раздел")

    return C.section(
        "Структура портфеля",
        C.card(f'<div class="no-xls">'
               f'{lead + inds + depth + segs + people + help_html}'
               f'</div>'),
        eyebrow="Из чего состоит портфель",
        desc="Чем занимаются наши клиенты, насколько глубоко мы в них сидим и "
             "сколько людей у наших же клиентов ещё не наши.")


def _trend_section(a: analyze.Analysis, idx: int = 0) -> str:
    """Раздел «Динамика за 12 месяцев» — по области уровня целиком.

    Стоит сразу после управления портфелем: там сказано, что с портфелем сейчас,
    здесь — как он к этому пришёл. Только ЗАКРЫТЫЕ месяцы: факт текущего набегает
    в течение месяца и на графике выглядел бы обвалом.
    """
    if not a.trend:
        return ""
    # Отдельной вводной строки здесь нет: те же три числа — период, изменение
    # портфеля и месяцы без выполнения плана — стоят в выводе выше, и читать их
    # дважды подряд незачем.
    # Сноска о методике нужна там, где в таблице есть и сравнимые месяцы, и
    # несравнимые. Если план по текущей методике не захватил ни одного месяца
    # периода, то же самое уже сказано в выводе — второй раз подряд это читается
    # как ошибка вёрстки.
    note = "" if C.no_plan_all(a.trend) else _method_note()
    desc = ("Как портфель получателей менялся месяц к месяцу — чтобы отличить "
            "разовое отклонение от устойчивой тенденции."
            if C.no_plan_all(a.trend) else
            "Как портфель получателей менялся месяц к месяцу и в каких месяцах "
            "план не выполнялся — чтобы отличить разовое отклонение от "
            "устойчивой тенденции.")
    return C.section(
        "Динамика за 12 месяцев",
        _trend_verdict(a) + note
        + C.card(_trend_compare_line(a.trend) + _trend_block(a.trend, "")
                 + _seg_month_matrix(a.trend_seg, f"sm{idx}")),
        eyebrow="Ретроспектива портфеля", desc=desc)


def _matrix(a: analyze.Analysis, ai: str | None = None, idx: int = 0) -> str:
    m = a.matrix
    if m.empty:
        return ""
    # Порядок строк — алфавитный, как и карточки единиц: матрицу читают, отыскивая
    # в ней конкретный ГОСБ. Ранжированный взгляд на те же данные даёт таблица
    # «ТОП по невыполнению» справа.
    gg = a.gosb_gap.assign(_ord=[analyze._ru_key(x) for x in a.gosb_gap["unit_name"]]) \
                   .sort_values("_ord", kind="stable")
    present = set(m.unit_id)
    rows_id_label = [(int(r.unit_id), (r.unit_name or "")[:26])
                     for r in gg.itertuples() if int(r.unit_id) in present]
    segs = [s for s in SEG_ORDER if s in set(m.seg_name)]
    # Красная ячейка = западающий сегмент из карточек единицы: тот же порог в одного
    # получателя (GAP меньше человека — округление, показываем как выполнено).
    cells = {(int(row.unit_id), row.seg_name):
             (row.execution_percent if analyze._failing_seg(row.nedobor) else
              max(float(row.execution_percent or 0), 1.0), row.nedobor)
             for row in m.itertuples()}
    # Ранг есть только у ТБ — это величина витрины, считанная по закрытому месяцу.
    # На уровне ТБ единицы строк — ГОСБ, и колонки ранга там нет.
    ranks = a.ranks if a.level == "sb" else None
    hint = ('<p class="sub" style="font-size:14px;margin:-4px 0 12px">'
            'Клик по ячейке открывает организации этого '
            f'{C.esc(a.unit_label)} и сегмента, у которых за год стало меньше '
            'получателей.'
            + (' Ранг — место ТБ в сети по выполнению плана за закрытый месяц '
               f'{C.esc((a.dates or {}).get("closed_label", ""))}.' if ranks else "")
            + '</p>')
    cell_meta = _cell_meta(a)
    if not cell_meta["available"]:
        hint += f'<p class="gd-note">{C.esc(cell_meta["reason"])}</p>'
    heat = C.card(
        '<h3>Прогноз выполнения плана по получателям, %</h3>' + hint
        + C.heat_matrix(rows_id_label, segs, cells, unit_head=a.unit_label,
                        ranks=ranks, cell_click="cellOpen",
                        head_hints=segments.HINT))
    top = [(f'{r.unit_name} · {r.seg_name}',
            C.badge(_pct(r.execution_percent), C.status_of(r.execution_percent)),
            C.fmt_num(r.nedobor), f'{r.share*100:.0f}%') for r in a.top_cells.itertuples()]
    # «ГОСБхСегмент» — и на уровне банка тоже: так в дизайне пользователя
    # Единица в шапке — та же, что в самой таблице: на уровне банка строки это
    # «ТБ × сегмент», и подпись «ГОСБ × сегмент» над ними читалась как ошибка.
    n_fail = int((m["nedobor"] > 0).sum())
    rest = (f' Показаны {len(top)} крупнейших из {n_fail} пар с отклонением — '
            f'на них приходится {sum(r.share for r in a.top_cells.itertuples())*100:.0f}% '
            f'суммарного отклонения.' if n_fail > len(top) else "")
    top_tbl = C.card(
        f'<h3>ТОП {a.unit_label} по невыполнению</h3>'
        '<p class="sub" style="font-size:14px;margin:-4px 0 12px">'
        'Доля — часть суммарного отклонения всех пар «подразделение × сегмент» '
        'этого уровня: видно, сколько из общего отклонения приходится на строку.'
        f'{rest}</p>'
        + C.table([f"{C.esc(a.unit_label)} × сегмент", "Выполн.",
                   "Отклонение, ФЛ", "Доля отклонения"],
                  top, num_cols=[2, 3]))
    # Выгрузка раздела — книгой из трёх листов. На экране матрица отвечает на
    # вопрос «где», а построчный разбор до организации — работа в Excel: в
    # разметку он не едет, берётся из того же словаря, что и раскрытие ячейки.
    gaps = m[m.nedobor >= 1].sort_values(["nedobor", "execution_percent"], ascending=[False, True])
    summary = "GAP отсутствует."
    if not gaps.empty:
        largest = gaps.iloc[0]
        lowest = gaps.sort_values("execution_percent", kind="stable").iloc[0]

        def describe(row):
            return (f"{row.unit_name} · {row.seg_name}, выполнение {_pct(row.execution_percent)}, "
                    f"GAP {C.fmt_num(row.nedobor)} ФЛ.")

        if lowest.name == largest.name:
            summary = "Минимальное выполнение и максимальный GAP — " + describe(largest)
        else:
            summary = "Минимальное выполнение — " + describe(lowest) + " Максимальный GAP — " + describe(largest)
    return C.section(f"Матрица выполнения {a.unit_label}/сегмент",
                     _ai(summary)
                     + f'<div class="grid cols-2">{heat}{top_tbl}</div>'
                     + _cell_data(a, idx, cells),
                     eyebrow="Диагностика по прогнозу")


def _orgs_source_note(a: analyze.Analysis, level: str = "gosb", yoy: bool = False) -> str:
    info = orgs_snapshot(getattr(a, "dates", None) or {}, level)
    message = info["note"] + (" " + info["yoy"] if yoy else "")
    stale = ' is-stale' if info["stale"] or not info["available"] else ''
    return f'<p class="source-note{stale}" role="note">{C.esc(message)}</p>'


def _cell_meta(a: analyze.Analysis) -> dict:
    """Нет детализации организаций и нет снижений — разные состояния данных."""
    detail = a.detail
    available = (detail is not None and not detail.empty and "fl_yoy" in detail)
    info = orgs_snapshot(a.dates or {}, "tb" if getattr(a, "level", "tb") == "sb" else "gosb")
    period = (info["label"] if info["available"] else
              str((a.dates or {}).get("closed_label") or "выбранный месяц"))
    reason = (f'Детализация организаций за {period} недоступна. '
              'Определить клиентов со снижением по этим данным нельзя. '
              'Выполнение прогноза рассчитано отдельно по витрине метрик.')
    return {"available": available, "reason": "" if available else reason,
            "source_note": info["note"] + " " + info["yoy"]}


def _cell_data(a: analyze.Analysis, idx: int, cells: dict) -> str:
    """Состав ячеек матрицы — данными для скрипта, а не разметкой.

    Ячеек на уровне до шестисот, и разложить каждую отдельным скрытым блоком
    значило бы утроить вес файла ради содержимого, которое открывают у двух-трёх
    ячеек. Поэтому в документ уезжает компактный словарь, а разметку строит
    `cellOpen` в момент клика.

    Ключ — «единица|сегмент» в пределах уровня; сам уровень скрипт узнаёт по
    id блока, внутри которого лежит матрица: в одном файле тринадцать отчётов.
    """
    # Статус передаётся даже при пустом словаре снижений: пустая витрина не
    # доказывает, что клиентов со снижением нет.
    meta_holder, meta_expr = veil.hide(_cell_meta(a), f"d-cell-meta-{idx}")
    meta = (f'{meta_holder}<script>window.__CELL_META=window.__CELL_META||{{}};'
            f'window.__CELL_META["lvl-{idx}"]={meta_expr};</script>')
    top = a.cell_top or {}
    payload = {}
    for key in cells:
        cell = top.get(key)
        if not cell:
            continue
        uid, seg = key
        payload[f"{uid}|{seg}"] = {
            "n": cell["n"], "fl": round(cell["fl"]),
            "top": round(cell.get("top_fl", 0)),
            # номер организации идёт ПОСЛЕДНИМ: оверлей читает строку по
            # индексам, и вставка в середину сдвинула бы ему все колонки
            "rows": [[r["name"], round(r["yoy"]), round(r["cur"]), round(r["was"]),
                      r["emp"], str(r["inn"]),
                      round((r.get("move") or {}).get("fl", 0)),
                      _move_text(r.get("move"))] for r in cell["rows"]],
        }
    if not payload:
        return meta
    holder, expr = veil.hide(payload, f"d-cells-{idx}")
    return (f'{meta}{holder}<script>window.__CELLS=window.__CELLS||{{}};'
            f'window.__CELLS["lvl-{idx}"]={expr};</script>')


def _annual_decline(a: analyze.Analysis, idx: int) -> str:
    title = "Снижение портфеля организаций за год"
    meta = _cell_meta(a)
    export = ('<div class="xls-bar"><button class="xls-btn" type="button" onclick="mxXls(this)">'
              'Скачать Excel · матрица и все организации</button></div>')
    if not meta["available"]:
        return C.section(title, C.card(export + C.esc(meta["reason"])))
    # Переток рассчитан по организации на уровне выбранного банка. Складываем
    # портфель её подразделений до отбора, чтобы один переход учесть один раз.
    data = a.detail.dropna(subset=["inn", "fl_yoy", "current_fl_qty"])
    totals = data.groupby("inn").agg(
        cur=("current_fl_qty", "sum"), yoy=("fl_yoy", "sum"),
        name=("company_name", "first"))
    declines = totals[totals.yoy <= -1].sort_values("yoy", kind="stable")
    note = C.esc(meta["source_note"])
    rows = []
    for r in declines.itertuples():
        loss = round(-r.yoy)
        mv = a.moves.get(int(r.Index)) or {}
        moved = round(mv.get("fl", 0))
        rows.append([str(int(r.Index)), str(r.name or ""), round(r.cur - r.yoy),
                     round(r.cur), loss, moved, _move_text(mv)])
    flow = a.flow or {}
    period = " → ".join(str(flow[k]) for k in ("m_prev", "m_cur") if flow.get(k))
    note += (" Переходы между работодателями по ведомостям за " + C.esc(period) + "."
             if period else " Данные о периоде перетока недоступны.")
    holder, expr = veil.hide(rows, f"d-decline-{idx}")
    moved_rows = sorted((r for r in rows if r[5]), key=lambda r: -r[5])
    partial = sorted((r for r in moved_rows if r[5] < r[4]), key=lambda r: r[5]-r[4])
    groups = [
        ("Снизился портфель", rows, sum(r[4] for r in rows), "ФЛ снижения",
         "Крупнейшие снижения за год"),
        ("Из них с перетоком", moved_rows, sum(r[5] for r in moved_rows), "ФЛ перешли",
         "Где больше всего получателей сменили работодателя"),
        ("Из них с частичным перетоком", partial, sum(r[4]-r[5] for r in partial), "ФЛ разницы",
         "Где проверить причины оставшегося снижения"),
    ]
    controls, panels = [], []
    for i, (label, clients, volume, unit, heading) in enumerate(groups):
        active = i == (2 if partial else 0)
        known = i == 0 or bool(period or moved_rows)
        counts = (f'<strong class="annual-number">{C.fmt_num(volume)} <small>{unit}</small></strong>'
                  f'<span class="annual-volume">{C.fmt_num(len(clients))} орг.</span>'
                  if known else '<strong>Нет данных по переходам</strong>')
        if known:
            explanation = ["Снижение за год", "Переходы за месяц",
                           f"{C.fmt_num(sum(r[4] for r in partial))} ФЛ за год − "
                           f"{C.fmt_num(sum(r[5] for r in partial))} ФЛ за месяц по этим организациям"][i]
            counts += f'<small>{explanation}</small>'
        controls.append(f'<button class="pd-metric" type="button" data-group="{i}" aria-pressed="{str(active).lower()}">'
                        f'<span class="annual-label">{label}</span>{counts}</button>')
        top = []
        for org, name, was, cur, loss, moved, dest in clients[:5]:
            top.append([_HID.text(name or org), C.fmt_num(loss),
                        C.fmt_num(moved) if moved else "—",
                        C.fmt_num(max(0, loss-moved)) if moved else "—",
                        _HID.text(dest) if dest else "—"])
        table = (C.table(["Организация", "Снижение за год", "Перешли", "Разница", "Куда перешли"],
                         top, num_cols=[1, 2, 3]) if top else
                 '<p>По доступным данным таких организаций нет.</p>')
        panels.append(f'<div data-list="{i}"{"" if active else " hidden"}><h3>{heading} · топ-5</h3>{table}</div>')
    body = ('<div class="annual-brief no-xls">' + export + '<div class="annual-groups">' + "".join(controls)
            + '</div>' + "".join(panels)
            + f'<footer><span>{note} Разница сопоставляет годовое снижение с переходами за месяц.</span></footer></div>')
    script = """<script>(function(root){
      root.querySelector('.annual-groups').onclick=function(e){
        var b=e.target.closest('button'); if(!b)return;
        root.querySelectorAll('[data-group]').forEach(function(x){x.setAttribute('aria-pressed',x===b);});
        root.querySelectorAll('[data-list]').forEach(function(x){x.hidden=x.dataset.list!==b.dataset.group;});
      };
    })(document.getElementById('decline-ID'));</script>"""
    return C.section(title, C.card(f'<div id="decline-{idx}">{body}</div>') + holder
                     + f'<script>window.annualDeclines=window.annualDeclines||{{}};'
                       f'window.annualDeclines["lvl-{idx}"]=function(){{return {expr};}};</script>'
                     + script.replace("decline-ID", f"decline-{idx}"))


def _gap_cell(v: float) -> str:
    """Ячейка GAP. План выполнен (GAP ≤ 0) — ставим «—», а не «−0»."""
    return "—" if v <= 0.5 else "−" + C.fmt_num(v)


def _seg_badge(s: dict) -> str:
    """Бейдж сегмента: имя + выполнение, цвет по статусу — состояние не кодируется
    одним лишь цветом. При 99.5–99.9% показываем десятую долю, иначе рядом с
    GAP стояло бы «100%»."""
    return C.badge(f'{s["seg"]} {_pct(s["exec"])}', C.status_of(s["exec"]))


def _gosb_table(c: dict) -> str:
    """Таблица карточки: строка «Всего» по ГОСБ + строки ВСЕХ сегментов.

    Одни и те же колонки на обоих уровнях — итог и сегменты сравниваются по вертикали.
    Выполняющие сегменты идут ниже западающих и приглушены: видно, за счёт чего ГОСБ
    вытягивает план, но взгляд по-прежнему цепляется за проблемные.
    У строки «Всего» бейджа нет — процент уже стоит крупно в шапке карточки.

    Колонки пайплайна в таблице больше нет — ожидаемый приход по сделкам убран
    из отчёта. Оттока по сегментам здесь нет: фактический отток лежит на грейне (ГОСБ, ИНН)
    и в разрез витрины по сегментам не раскладывается — разносить его
    пропорционально было бы выдумкой.
    """
    def row(label, d, cls=""):
        return (f'<div class="g-row {cls}"><span>{label}</span>'
                f'<span>{C.fmt_num(d["forecast"])}</span>'
                f'<span>{C.fmt_num(d["plan"])}</span>'
                f'<span>{_gap_cell(d["nedobor"])}</span>'
                f'<span>{d.get("n_need") or "—"}</span></div>')

    head = ('<div class="g-row head"><span>сегмент</span><span>прогноз</span>'
            '<span>план</span><span>отклонение</span><span>орг</span></div>')
    tot = {"forecast": c["forecast"], "plan": c["plan"], "nedobor": c["gap"],
           "n_need": c["n_need"]}
    rows = [row(_seg_badge(s), s, "" if s["failing"] else "ok") for s in c["segs"]]
    if not rows:
        rows.append('<div class="g-row"><span>нет данных по сегментам</span></div>')
    rest = row("прочие", c["rest"], "rest") if c.get("rest") else ""
    return (f'<div class="g-tbl">{head}{row("Всего", tot, "total")}'
            f'{"".join(rows)}{rest}</div>')


def _org_rows(rows: list, key: str, tail_n: int, tail_fl: float,
              tail_txt: str, sign: int = -1, why=None,
              cover: float = 0.0, n_all: int = 0, with_emp: bool = False) -> str:
    """Строки именной детализации: организация · вклад · причина и что сделать.

    Названия компаний приходят из БД — обязательно через C.esc. Оттуда же ФИО
    закреплённого сотрудника (`emp`).

    `with_emp` — показывать ли ФИО. Флагом, а не «есть ли поле в строке»: строками
    одного и того же кадра живут два блока (отток и годовой тренд), поле несут
    оба, а подпись нужна только оттоку. Кто её показывает, видно по вызовам.

    Хвост не прячем, и покрытие тоже: подпись всегда говорит, сколько организаций из
    общего числа показано и какую долю блока они объясняют. На проме в блоке бывает
    несколько тысяч организаций, и 8 названных могут объяснять лишь пятую часть —
    читатель обязан это видеть, иначе примет часть за целое.
    """
    if not rows:
        return '<div class="gd-note">нет организаций с заметным вкладом</div>'
    # пояснение зависит от блока: причина оттока к годовому тренду отношения не
    # имеет, поэтому текст задаётся вызывающим
    why_fn = why or (lambda r: " · ".join(x for x in (r.get("note"), r.get("action")) if x))
    out = []
    if cover and n_all > len(rows):
        out.append(f'<div class="gd-note">{len(rows)} из {C.fmt_num(n_all)} орг. — '
                   f'это {cover * 100:.0f}% блока</div>')
    for r in rows:
        mark = "−" if sign < 0 else "+"
        # ФИО закреплённого сотрудника — второй строкой под названием, как «Орг. N»
        # в списке к работе. Отдельной колонкой его не сделать: строка организации и
        # шапка группы размечены ОДНОЙ сеткой в три колонки, четвёртая разъехалась бы
        # в обеих. Пусто на уровне СБ: там единица разбора ТБ, а закрепление живёт
        # на грейне (ГОСБ, организация) — см. analyze._unit_detail.
        emp = str(r.get("emp") or "").strip() if with_emp else ""
        # span, а не div: ячейка сетки — сам <span>, а блочный элемент внутри
        # фразового делает разметку невалидной. Перевод строки даёт CSS
        sub = f'<span class="gd-emp">{_HID.text(emp)}</span>' if emp else ""
        out.append(
            f'<div class="gd-row"><span>{_HID.text(r["name"])}{sub}</span>'
            f'<span>{mark}{C.fmt_num(abs(r[key]))}</span>'
            f'<span class="gd-why">{C.esc(why_fn(r)) or "—"}</span></div>')
    if tail_n:
        out.append(f'<div class="gd-note">ещё {C.fmt_num(tail_n)} орг. на '
                   f'{C.fmt_num(tail_fl)} ФЛ {C.esc(tail_txt)}</div>')
    return "".join(out)


def _why_out(r: dict) -> str:
    """Пояснение к строке оттока: сколько вернулось, вывод по отработке, что делать.

    Пометка о зоне нужна именно здесь: в списке крупнейших неизбежно окажутся
    организации, с которыми работать нельзя (нет в эталонной базе) или нечем — отток
    уже отработан, а люди не вернулись. Без пометки читатель начнёт распределять то,
    что не его.

    `reason` — вывод аудита, если он был, иначе причина классификации: для возвратных
    организаций она названа по МЕСЯЦАМ УХОДА («задач не заводили», «ни одной по
    оттоку», «отработан»), и именно она объясняет, почему строка здесь.
    """
    back = float(r.get("ret", 0) or 0)
    parts = []
    if back:
        parts.append(f'вернулись {C.fmt_num(back)} из {C.fmt_num(r.get("gone", 0))}')
    parts += [x for x in (r.get("reason"), r.get("action")) if x]
    zone = r.get("zone")
    if zone and zone != "можно работать":
        parts.insert(0, zone)
    return " · ".join(parts) if parts else "причина не зафиксирована"


def _why_size(r: dict) -> str:
    """Пояснение к строке годового тренда: когда оттекали, работали ли тогда, причина.

    Про отработку говорим ровно то, что знаем: «задач не заводили» — это факт из
    выборки, «отработка неизвестна» — месяц оттока в окно воронки не попал. Подменять
    второе первым нельзя, это разные утверждения.
    """
    parts = [f'сейчас {C.fmt_num(r["cur"])} ФЛ']
    months = r.get("out_months") or []
    if months:
        shown = ", ".join(months[:3])
        more = f" и ещё {len(months) - 3}" if len(months) > 3 else ""
        parts.append(f"отток: {shown}{more}")
        if r.get("yoy_key") == "unknown":
            parts.append("отработка за те месяцы неизвестна")
        elif r.get("yoy_tasks"):
            # задачи считаются и в самом месяце оттока, и в следующем: витрина
            # закрывает отток позже, чем он случился, и задачу заводят обоими
            parts.append(f'задач в те месяцы и следующие за ними: {r["yoy_tasks"]}')
        else:
            parts.append("задач ни в те месяцы, ни в следующие не заводили")
    else:
        parts.append("заметных оттоков за окно не было")
    parts.append(f'причина: {r["reason"]}' if r.get("reason") else "причина не зафиксирована")
    return " · ".join(parts)


def _out_group(g: dict) -> str:
    """Группа оттока: шапка с причиной и итогом, внутри — список организаций.

    Нативный `<details>`: клик и клавиатура работают без JS, а печать раскрывает
    содержимое сама. Шапка размечена теми же тремя колонками, что и строка
    организации, — числа групп и числа организаций стоят в одной вертикали.

    Покрытие внутри списка не подписываем: сколько организаций в группе и сколько
    в них ФЛ, уже сказано в шапке — повторять это строкой ниже незачем.
    """
    work = (f'можно работать: {g["work_n"]} орг (−{C.fmt_num(g["work_fl"])})'
            if g["work_n"] else "работать не с кем — вне зоны влияния")
    return _group_html(g, work, "out", _why_out, with_emp=True)


def _yoy_group(g: dict) -> str:
    """Группа годового тренда. Тот же рендер, что у оттока, — меняется только то,
    что стоит в третьей строке шапки: у оттока это зона влияния, здесь — сколько
    организаций группы имеют зафиксированную причину."""
    work = (f'причина зафиксирована у {g["work_n"]} орг (−{C.fmt_num(g["work_fl"])})'
            if g["work_n"] else "причина не зафиксирована ни у одной")
    return _group_html(g, work, "yoy", _why_size, with_emp=True)


def _group_html(g: dict, work: str, key: str, why,
                with_emp: bool = False) -> str:
    """Группа: шапка с причиной и итогом, внутри — список организаций.

    Нативный `<details>`: клик и клавиатура работают без JS, а печать раскрывает
    содержимое сама. Шапка размечена теми же тремя колонками, что и строка
    организации, — числа групп и числа организаций стоят в одной вертикали.

    ВСЕ группы свёрнуты. Раньше первая (крупнейшая) открывалась сама, и читатель
    видел её список раньше, чем сами группы: остальные причины оказывались под
    длинной таблицей, и до них не доходили. Свёрнутый вид показывает сразу все
    причины с их весом — выбор, что разворачивать, остаётся за читателем. На
    печати и в выгрузке PDF группы раскрываются целиком, там прятать нечего.

    Покрытие внутри списка не подписываем: сколько организаций в группе и сколько
    в них ФЛ, уже сказано в шапке — повторять это строкой ниже незачем.
    """
    sub = f'{g["sub"]} · {g["share"] * 100:.0f}% блока · {work}'
    return (
        f'<details class="gd-grp" '
        f'style="--share:{g["share"] * 100:.0f}%">'
        f'<summary><span class="gd-gt">{C.esc(g["title"])}'
        f'<i>{g["n"]} орг</i></span>'
        f'<span>−{C.fmt_num(g["fl"])}</span>'
        f'<span class="gd-sub">{C.esc(sub)}</span></summary>'
        f'<div class="gd-rows">'
        + _org_rows(g["rows"], key, g["tail_n"], g["tail_fl"], "— хвост", why=why,
                    with_emp=with_emp)
        + '</div></details>'
    )


# Тексты подсказок «как считаем» — ОДИН раз на документ.
#
# Подсказки одинаковы во всех карточках уровня и повторяются в каждой из сотни
# с лишним: в собранном отчёте на них уходило 430 КБ — семь процентов файла за
# один и тот же текст. Поэтому текст кладётся в словарь документа, а в разметке
# остаётся заголовок и ключ; содержимое подставляется при первом раскрытии
# (см. `_HELP_JS`) и перед выгрузкой в PDF.
_HELP_TEXTS: dict[str, str] = {}

# Подписи организаций не лежат в разметке открытым текстом: после замены имён
# людей на номер там оказывался номер клиента в каждой строке. См. veil.Hidden.
_HID = veil.Hidden("d-text")


def _gd_help(*lines: str, title: str = "Как считаем этот блок") -> str:
    """Подсказка «как считаем» под заголовком блока карточки.

    Нативный `<details>`: закрыта по умолчанию, открывается кликом и с клавиатуры.
    Читателю карточки объяснение нужно один раз, поэтому строкой, а не постоянным
    текстом на пол-экрана.

    Язык подсказки — про смысл числа, а не про источник: названия таблиц и полей
    управляющему ничего не говорят и только удлиняют текст.
    """
    body = "".join(f"<p>{x}</p>" for x in lines if x)
    if not body:
        return ""
    key = f"h{len(_HELP_TEXTS)}"
    for k, v in _HELP_TEXTS.items():          # одинаковый текст — один ключ
        if v == body:
            key = k
            break
    else:
        _HELP_TEXTS[key] = body
    return (f'<details class="gd-help" data-h="{key}">'
            f'<summary>{C.esc(title)}</summary>'
            f'<div class="gd-help-b"></div></details>')


def _help_data() -> str:
    """Словарь подсказок в документ — один раз, после всей разметки."""
    if not _HELP_TEXTS:
        return ""
    holder, expr = veil.hide(_HELP_TEXTS, "d-help")
    return f'{holder}<script>window.__HELP={expr};</script>'


# Подстановка текста подсказки в момент раскрытия.
#
# Без скрипта подсказка окажется пустой, поэтому заголовок остаётся в разметке
# всегда: читатель видит, что объяснение есть. Перед выгрузкой в PDF заполняются
# все сразу — на бумаге раскрывать нечего.
_HELP_JS = """
<script>
(function(){
  function fill(d){
    if(!d || d.dataset.filled === '1') return;
    var box = d.querySelector('.gd-help-b');
    var txt = (window.__HELP || {})[d.dataset.h];
    if(!box || !txt) return;
    box.innerHTML = txt;
    d.dataset.filled = '1';
  }
  document.addEventListener('toggle', function(e){
    var d = e.target;
    if(d && d.classList && d.classList.contains('gd-help') && d.open) fill(d);
  }, true);
  /* клик ловим и на перехвате: toggle всплывает не во всех браузерах */
  document.addEventListener('click', function(e){
    var d = e.target.closest ? e.target.closest('details.gd-help') : null;
    if(d) setTimeout(function(){ fill(d); }, 0);
  }, true);
  window.helpFillAll = function(root){
    (root || document).querySelectorAll('details.gd-help').forEach(fill);
  };
})();
</script>
"""


def _gd_verdict(c: dict, det: dict, d: dict, flow: dict | None,
                unit_id: int, unit_label: str) -> str:
    """Вывод в начале карточки: что с планом, чем это вызвано и что делать.

    Карточку открывают, чтобы принять решение, а не прочитать её целиком: до
    сегментов и оттока доходили не все, а ответ «план закрывается своими
    организациями» или «своих не хватает» нужен сразу. Числа берутся из тех же
    полей, что и блоки ниже, — отдельного расчёта здесь нет, и разойтись им не
    с чем.
    """
    pf = (det or {}).get("pf") or {}
    if not pf:
        return ""
    ex = pf.get("exec")
    plan, fc = pf.get("plan") or 0, pf.get("forecast") or 0
    gap = max(0.0, plan - fc)
    lines = []
    if not plan:
        lines.append(f'Плана по получателям на этот месяц у {C.esc(unit_label)} нет — '
                     f'прогноз {C.fmt_num(fc)} ФЛ.')
    elif gap >= 1:
        lines.append(f'План не выполняется: прогноз <b>{C.fmt_num(fc)}</b> при плане '
                     f'{C.fmt_num(plan)} — <b style="color:{_col(ex)}">{_pct(ex)}</b>, '
                     f'не хватает <b>{C.fmt_num(gap)}</b> ФЛ.')
    else:
        lines.append(f'План выполняется: прогноз <b>{C.fmt_num(fc)}</b> при плане '
                     f'{C.fmt_num(plan)} — <b style="color:{_col(ex)}">{_pct(ex)}</b>, '
                     f'{_delta_html(fc - plan, "ФЛ")}.')

    bad = c.get("segs_bad") or []
    if bad:
        names = ", ".join(f'{C.esc(s["seg"])} (−{C.fmt_num(abs(s["nedobor"]))} ФЛ)'
                          for s in bad[:3])
        tail = (f' и ещё {len(bad) - 3} '
                + _plural(len(bad) - 3, "сегмент", "сегмента", "сегментов")
                if len(bad) > 3 else "")
        where = _plural(len(bad), "сегменте", "сегментах", "сегментах")
        lines.append((f'Общий план вытянут другими сегментами, но не выполняется '
                      f'в {where} {names}{tail}.' if c.get("seg_only")
                     else f'Невыполнение сосредоточено в {where} {names}{tail}.'))
    elif plan:
        lines.append('План выполняется во всех сегментах.')

    if c.get("n_need"):
        filler = (f'; из них в других сегментах подразделения — '
                  f'{c["filler_n"]} орг (+{C.fmt_num(c["filler_fl"])} ФЛ)'
                  if c.get("filler_n") else "")
        lines.append(f'Под план отобрано <b>{c["n_need"]}</b> '
                     + _plural(c["n_need"], "организация", "организации", "организаций")
                     + f' на +{C.fmt_num(c["fl_need"])} ФЛ: привлечь '
                     f'{c["n_attract"]}, вернуть {c["n_return"]}{filler}.')

    out_tot, out_n = det.get("out_tot") or 0, det.get("out_n_all") or 0
    if out_tot:
        yoy = det.get("yoy_total") or 0
        yoy_txt = (f' Год к году портфель {"+" if yoy > 0 else "−"}'
                   f'{C.fmt_num(abs(yoy))} ФЛ.' if yoy else "")
        lines.append(f'Потери за три закрытых месяца '
                     f'({C.esc((d or {}).get("out_label", ""))}) — '
                     f'<b>{C.fmt_num(out_tot)}</b> ФЛ в {C.fmt_num(out_n)} '
                     + _plural(out_n, "организации", "организациях", "организациях")
                     + '.' + yoy_txt)

    u = next((x for x in ((flow or {}).get("units") or [])
              if int(x["id"]) == int(unit_id)), None)
    if u and u.get("base"):
        net = u["net"]
        lines.append(f'Переток за {C.month_ru((flow or {}).get("m_cur", ""))}: '
                     f'перестали получать {C.fmt_num(u["left"])} ФЛ, из них '
                     f'<b>{C.fmt_num(u["gone"])}</b> не получают зарплату нигде; '
                     f'начали {C.fmt_num(u["came"])} — '
                     + ('портфель без изменений.' if abs(net) < 0.5 else
                        f'чистое изменение '
                        f'{"+" if net > 0 else "−"}{C.fmt_num(abs(net))} ФЛ.'))

    if gap >= 1 and c.get("n_need"):
        # «Взять в работу организации из рекомендаций» без чисел — это не поручение,
        # а напоминание. Поручение — это сколько организаций, что они дают и
        # сколько из них пока не в работе.
        nw = int(c.get("not_worked") or 0)
        fl_nw = float(c.get("fl_not_worked") or 0)
        tail = (f'; в приоритете организации без активностей с потенциалом '
                f'+{C.fmt_num(fl_nw)} ФЛ по {nw} из них' if nw else '')
        act = (f'Что делать: взять в работу {c["n_need"]} '
               + _plural(c["n_need"], "отобранную организацию",
                         "организации из рекомендаций", "отобранных организаций")
               + f' (+{C.fmt_num(c["fl_need"])} ФЛ), приоритет — сегменты с '
                 f'невыполнением плана{tail}.')
    elif gap >= 1:
        act = ('Что делать: организации из рекомендаций закрывают отклонение не '
               'полностью — отрабатывать список целиком и пополнять воронку '
               'новыми кандидатами.')
    elif bad:
        act = ('Что делать: план в целом выполняется, держать под контролем '
               'сегменты с невыполнением.')
    else:
        act = 'Отработка не требуется: план выполняется во всех сегментах.'
    lines.append(act)

    body = "".join(f'<p style="margin:6px 0 0">{t}</p>' for t in lines)
    return C.card('<div class="ai-head">Вывод</div>' + body, cls="ai gd-sum")


def _gd_structure(det: dict) -> str:
    """Структура портфеля подразделения — компактно, в его карточке.

    Тот же расчёт, что у раздела уровня, но показаны только два среза: отрасли
    (крупнейшие плюс строка «не указана») и глубина проникновения. Состав по
    сегментам в карточке уже есть отдельным блоком, а разрезы по людям сюда не
    идут вовсе — ведомости считаются на уровень, и резать их ещё и по
    подразделениям значило бы гонять 29 млн строк ради одной карточки.

    Отраслей показано пять: карточка — не раздел, и полный перечень из двух
    десятков строк в ней читать никто не станет. Полный разрез — в «Структуре
    портфеля» своего уровня.
    """
    st = (det or {}).get("structure") or {}
    inds = st.get("inds") or []
    depth = st.get("depth") or []
    if not inds and not depth:
        return ""
    out = []
    if st.get("n_org") is not None and st.get("fl") is not None:
        emp, not_ours = float(st.get("emp") or 0), float(st.get("not_ours") or 0)
        tiles = [_st_tile("Организаций", C.fmt_num(st["n_org"]), "в портфеле"),
                 _st_tile("Получателей", C.fmt_num(st["fl"]), "наших, ФЛ")]
        if emp and not_ours:
            tiles += [_st_tile("Сотрудников у клиентов", C.fmt_num(emp), "всего, ФЛ"),
                      _st_tile("Получают зарплату не у нас", C.fmt_num(not_ours),
                               f"{_st_pct(not_ours / emp)} штата клиентов",
                               tone="warn", focus=True)]
        out.append('<div class="gd-block"><h4>Портфель</h4>'
                   '<div class="st-kpis">' + "".join(tiles) + '</div></div>')
    out.append('<div class="gd-block"><h4>Портфель по отраслям</h4>')
    if inds:
        named = [x for x in inds if x["name"] != analyze.IND_UNKNOWN][:5]
        unknown = [x for x in inds if x["name"] == analyze.IND_UNKNOWN]
        rows = [[C.esc(x["name"]), C.fmt_num(x["n"]), C.fmt_num(x["fl"]),
                 _share_bar(x["share"])] for x in named + unknown]
        out.append(C.table(["отрасль", "организаций", "получателей, ФЛ",
                            "доля портфеля"], rows, num_cols=[1, 2, 3]))
        if len(inds) > len(named) + len(unknown):
            out.append(f'<div class="gd-note">Показаны пять крупнейших отраслей '
                       f'из {C.fmt_num(len(inds))}; полный разрез — в разделе '
                       f'«Структура портфеля» этого уровня.</div>')
    if depth:
        rows = [[C.esc(x["name"]), C.fmt_num(x["n"]), C.fmt_num(x["fl"]),
                 C.fmt_num(x["rest"])] for x in depth]
        out.append('</div><div class="gd-block"><h4>Насколько глубоко мы в клиентах</h4>'
                   + C.table(["обслуживаем штата", "организаций",
                              "наших получателей, ФЛ", "из них не наши, ФЛ"],
                             rows, num_cols=[1, 2, 3]))
    out.append('</div>')
    return "".join(out)


def _pace(det: dict | None) -> tuple[float | None, int]:
    """Темп подразделения: средний прирост портфеля за последние месяцы ряда.

    Берём три последних месяца, а не весь год: сценарий отвечает на вопрос «при
    том, как идут дела СЕЙЧАС», и темп двенадцатимесячной давности на него не
    влияет. Если истории меньше четырёх точек, темпа нет — и строки о нём тоже.
    """
    rows = (det or {}).get("trend") or []
    if len(rows) < 4:
        return None, 0
    n = 3
    return (float(rows[-1]["fact"]) - float(rows[-1 - n]["fact"])) / n, n


def _scenario(c: dict, det: dict | None) -> dict:
    """Сценарий достижения плана по одной единице — из чисел её же карточки.

    Это не прогноз и не модель: отчёт складывает то, что уже отобрано, с тем,
    что уже потеряно, и честно называет остаток, который ничем из отобранного
    не закрывается. Сценарий для подразделения, выполняющего план, — не пустой:
    там вопрос не «чем закрыть», а «хватит ли запаса, если потери повторятся».
    """
    gap = max(0.0, float(c.get("plan") or 0) - float(c.get("forecast") or 0))
    gap_seg = float(c.get("gap_seg") or 0)
    fl_need = float(c.get("fl_need") or 0)
    cover = (fl_need / gap_seg) if gap_seg > 0 else None
    pace, pace_n = _pace(det)
    out_tot = float((det or {}).get("out_tot") or 0)
    buf = float(c.get("forecast") or 0) - float(c.get("plan") or 0)
    # сегменты, где отобранных кандидатов не хватает на их же отклонение
    lack = []
    for sg in (c.get("segs_bad") or []):
        if not sg.get("n_avail"):
            lack.append((sg["seg"], None))
        elif sg.get("coverage") is not None and sg["coverage"] < 0.999:
            lack.append((sg["seg"], sg["coverage"]))
    return {
        "gap": gap, "gap_seg": gap_seg, "fl_need": fl_need, "cover": cover,
        "rest": max(0.0, gap_seg - fl_need), "lack": lack,
        "pace": pace, "pace_n": pace_n, "out_tot": out_tot, "buf": buf,
        "months": (gap / pace) if (pace and pace > 0 and gap > 0) else None,
    }


def _gd_scenario(c: dict, det: dict | None, idx: int, unit_label: str) -> str:
    """Блок «Сценарий достижения плана» в карточке подразделения.

    Карточка показывала отдельно отклонение, отдельно организации из рекомендаций и
    отдельно потери — связать их в один ответ «что сделать, чтобы выйти на
    план» читатель должен был сам. Сценарий ставит те же числа шагами: GAP →
    чем закрываем → с чего начать → что не закрывается → успеваем ли по темпу.

    ПОИМЁННЫЙ СПИСОК НЕ ДУБЛИРУЕТСЯ. Организации живут в разделе уровня, и у его
    таблицы есть фильтр по подразделению: ссылка открывает раздел с уже
    выставленным фильтром. Копия списка в каждую из восьмидесяти карточек не
    добавила бы ни одной новой строки.
    """
    sc = _scenario(c, det)
    steps = []

    # 1. GAP — то же число, что в заголовке карточки.
    if sc["gap"] >= 1:
        txt = (f'Не хватает <b>{C.fmt_num(sc["gap"])}</b> ФЛ до плана '
               f'({C.fmt_num(c["forecast"])} из {C.fmt_num(c["plan"])}).')
        if sc["gap_seg"] > sc["gap"] + 1:
            txt += (f' В сегментах с невыполнением плана GAP больше — '
                    f'{C.fmt_num(sc["gap_seg"])} ФЛ: часть сегментов перевыполняет.')
    elif sc["gap_seg"] > 0:
        txt = (f'План подразделения выполняется (+{C.fmt_num(sc["buf"])} ФЛ к плану), '
               f'но в отдельных сегментах GAP {C.fmt_num(sc["gap_seg"])} ФЛ.')
    else:
        txt = (f'План выполняется во всех сегментах, запас к плану '
               f'<b>+{C.fmt_num(sc["buf"])}</b> ФЛ.')
    steps.append(("GAP", txt))

    # 2. Чем закрываем.
    if c.get("n_need"):
        txt = (f'Отобрано <b>{C.fmt_num(c["n_need"])}</b> '
               + _plural(int(c["n_need"]), "организация", "организации", "организаций")
               + f' на <b>+{C.fmt_num(sc["fl_need"])}</b> ФЛ: привлечь '
                 f'{C.fmt_num(c["n_attract"])} орг (+{C.fmt_num(c["fl_attract"])} ФЛ), '
                 f'вернуть {C.fmt_num(c["n_return"])} орг (+{C.fmt_num(c["fl_return"])} ФЛ). '
                 f'ФОТ отобранных — около {C.fmt_num(c["fot_need"])} млн ₽.')
        if sc["cover"] is not None:
            txt += (f' Это <b>{sc["cover"] * 100:.0f}%</b> отклонения в сегментах '
                    f'с невыполнением плана.')
        steps.append(("Чем закрываем", txt))

    # 3. С чего начать — первое действие, которое даёт эффект без новой воронки.
    nw = int(c.get("not_worked") or 0)
    act = c.get("act") or {}
    if nw:
        steps.append(("С чего начать",
                      f'Первыми эффект дают <b>{C.fmt_num(nw)}</b> из отобранных '
                      f'организаций, по которым активностей за три закрытых месяца '
                      f'не было: <b>+{C.fmt_num(c.get("fl_not_worked") or 0)}</b> ФЛ. '
                      f'Это уже отобранный потенциал, новых кандидатов он не требует.'))
    elif act.get("act_n"):
        steps.append(("С чего начать",
                      f'По отобранным организациям работа идёт: {C.fmt_num(act["act_n"])} '
                      f'активностей по {C.fmt_num(act["worked_orgs"])} организациям, '
                      f'результативных — {act["success"] * 100:.0f}%.'))

    # 4. Что не закрывается — звено, без которого сценарий обещает невозможное.
    if sc["rest"] >= 1:
        names = ", ".join(
            (f'{sg} (хватает на {cov * 100:.0f}%)' if cov is not None
             else f'{sg} (отобранных организаций нет)') for sg, cov in sc["lack"][:3])
        steps.append(("Что не закрывается",
                      f'<b>{C.fmt_num(sc["rest"])}</b> ФЛ отобранными организациями '
                      f'не закрываются'
                      + (f': {C.esc(names)}' if names else "")
                      + '. Под эту часть нужны новые кандидаты в воронку.'))
    elif sc["cover"] is not None:
        steps.append(("Что не закрывается",
                      'Отобранного потенциала хватает на всё отклонение в сегментах '
                      'с невыполнением плана.'))

    # 5. Темп и удержание — успеваем ли при том, как идут дела сейчас.
    if sc["pace"] is not None:
        sign = "+" if sc["pace"] >= 0 else "−"
        pace_txt = (f'Среднее изменение портфеля за последние {sc["pace_n"]} мес. — '
                    f'<b>{sign}{C.fmt_num(abs(sc["pace"]))}</b> ФЛ в месяц. ')

        steps.append(("Темп", pace_txt))
    if sc["gap"] < 1 and sc["out_tot"]:
        warn = (' — это больше запаса к плану, и при повторении потерь план уходит '
                'в невыполнение' if sc["out_tot"] > max(0.0, sc["buf"]) else
                ' — запас к плану это перекрывает')
        steps.append(("Удержание",
                      f'Потери за три закрытых месяца — <b>{C.fmt_num(sc["out_tot"])}</b> '
                      f'ФЛ{warn}.'))

    if not steps:
        return ""
    go = ""
    if unit_label == "ГОСБ" and c.get("n_need"):
        go = (f'<a class="es-go gd-go" href="#sec-{idx}-orgs" '
              f'data-sec="sec-{idx}-orgs" data-filter="work{idx}-g" '
              f'data-value="{C.esc(str(c["gosb_name"])[:28])}">'
              f'Смотреть организации этого подразделения<i>&nbsp;→</i></a>')
    body = "".join(f'<li><span class="sc-t">{C.esc(t)}</span>'
                   f'<span class="sc-b">{txt}</span></li>' for t, txt in steps)
    return ('<div class="gd-block"><h4>Сценарий достижения плана</h4>'
            f'<ol class="scen">{body}</ol>{go}</div>')


def _gosb_dialog(c: dict, det: dict, d: dict, uid: str, unit_label: str = "ГОСБ",
                 wow: str = "", flow: dict | None = None, unit_id: int = 0,
                 idx: int = 0, of: dict | None = None) -> str:
    """Оверлей «почему прогноз такой» по одному ГОСБ.

    Порядок блоков: портфель → отток по группам → тренд портфеля →
    разбор по сегментам. Отток разложен на группы (см. `_out_group`) и покрыт целиком;
    в остальных блоках имена показываются только материальные, поэтому у них стоит
    подпись о покрытии.

    Группы в блоках «Отток по причинам» и «Портфель год к году» свёрнуты все до
    одной: карточка открывается перечнем причин с их весом, а список организаций
    читатель разворачивает сам — по той причине, которая его интересует.
    """
    if not det:
        return ""
    pf = det["pf"]
    # у единицы свой коэффициент реализуемости и своя доля пройденного месяца
    wf_html = _wf_lines(pf, d, det["conv"], det.get("conv_diag"),
                        det.get("conv_is_tb", False))
    yoy = det["yoy_total"]
    # Отток разложен по причине, все группы свёрнуты: сначала читатель видит
    # перечень причин с их весом и сам решает, какую раскрывать. С раскрытой
    # первой группой остальные причины уезжали под её список имён.
    groups = det.get("out_groups") or []
    out_html = ("".join(_out_group(g) for g in groups) if groups
                else '<div class="gd-note">нет организаций с заметным вкладом</div>')
    n_out = det.get("out_n_all", 0)
    # в блоке только просевшие: он отвечает на «почему потеряли», и выросшие
    # организации ответа на этот вопрос не содержат
    yoy_groups = det.get("yoy_groups") or []
    yoy_html = ("".join(_yoy_group(g) for g in yoy_groups)
                if yoy_groups else
                '<div class="gd-note">просевших за год организаций нет</div>')
    yoy_head = (f'<h4>Портфель год к году: '
                f'<span style="color:{"var(--bad)" if yoy < 0 else "var(--good)"}">'
                f'{"−" if yoy < 0 else "+"}{C.fmt_num(abs(yoy))} ФЛ</span>'
                f' · снижение у {C.fmt_num(det.get("yoy_n_all", 0))} орг на '
                f'−{C.fmt_num(abs(det.get("yoy_down_tot", 0)))}</h4>'
                + _orgs_source_note(SimpleNamespace(dates=d),
                                    "tb" if unit_label == "ТБ" else "gosb", yoy=True))
    # ТБ — прежняя карточка: лента блоков, как в сборке 12.11 10:01
    if unit_label == "ТБ":
        return (
            f'<dialog class="gd" id="gd-{uid}"><div class="gd-sheet">'
            f'<div class="gd-head"><div><h3 style="margin:0">{C.esc(c["gosb_name"])}</h3>'
            # не .gd-note: это главная строка шапки, а цвет подписи делал её нечитаемой
            f'<div class="gd-fc">Прогноз <b>{C.fmt_num(pf["forecast"])}</b> из плана '
            f'{C.fmt_num(pf["plan"])} · <b style="color:{_col(pf.get("exec"))}">'
            f'{_pct(pf.get("exec"))}</b> · {_delta_html(pf["forecast"] - pf["plan"], "ФЛ")}'
            f'</div>{wow}</div>'
            f'<div class="gd-head-actions">'
            f'<button type="button" class="gd-export" onclick="event.stopPropagation();'
            f'exportCardPdf(\'{uid}\')" title="Экспорт карточки в PDF, все разделы развёрнуты">'
            f'Экспорт PDF</button>'
            f'<button type="button" class="gd-close" onclick="gdClose(\'{uid}\')" '
            f'aria-label="Закрыть">×</button></div></div>'

            + _gd_verdict(c, det, d, flow, unit_id, unit_label)

            + f'<div class="gd-block"><h4>Портфель, потери и приход</h4>{wf_html}</div>'

            # Матрица выполнения этого подразделения. У уровня она «единица ×
            # сегмент»; в карточке единица одна, поэтому от матрицы остаются
            # сегменты — это те же план, прогноз и выполнение в тех же порогах.
            + f'<div class="gd-block"><h4>Матрица выполнения по сегментам</h4>'
              f'{_gosb_table(c)}</div>'

            # Сценарий стоит сразу за матрицей — тем же порядком, что разделы
            # уровня: сначала «где план не выполняется», сразу за ним «что с этим
            # делать». Отток, год к году и переток идут ниже: они объясняют,
            # откуда GAP взялся, а не чем его закрывать.
            + _gd_scenario(c, det, idx, unit_label)

            + f'<div class="gd-block"><h4>Отток по причинам — всего '
            f'{C.fmt_num(det["out_tot"])} ФЛ, {C.fmt_num(n_out)} орг</h4>'
            + _gd_help(
                f'<b>Что за число.</b> Сотрудники организаций, которые за три закрытых '
                f'месяца ({C.esc((d or {}).get("out_label", ""))}) перестали получать '
                f'зарплату в банке и до конца периода не вернулись. Если часть людей '
                f'вернулась, в потери идёт только разница.',
                '<b>Кто попадает в блок.</b> Организации, потерявшие от трёх ФЛ: '
                'уход одного-двух — это текучка, и разбирать её поимённо смысла нет.',
                '<b>Группы.</b> «Ушли и не вернулись» и «Вернулись частично» вместе '
                'покрывают блок целиком. «Ушли в последнем закрытом месяце» — срез той '
                'же потери по свежести, поэтому организация может быть и там, и там; '
                'в итог блока она при этом входит один раз.',
                '<b>Имена внутри группы.</b> Названы крупнейшие организации — столько, '
                'сколько объясняет основную часть потерь группы. Остальные собраны '
                'в строку «хвост» с их числом и суммой, чтобы итог сходился.')
            + out_html
            + '</div>'

            # блока пайплайна здесь больше нет: ожидаемый приход по сделкам убран из
            # отчёта на всех уровнях — см. _wf_lines

            f'<div class="gd-block">{yoy_head}'
            + _gd_help(
                '<b>Что за число.</b> Численность получателей в каждой организации '
                'сравнивается с тем же месяцем год назад. Разница и есть годовое '
                'изменение по организации.',
                '<b>Почему итог блока меньше.</b> В списках только организации, где '
                'людей стало меньше: блок отвечает на вопрос «где потеряли за год», и '
                'выросшие организации ответа на него не содержат. Число в заголовке — '
                'изменение портфеля целиком, с учётом роста.',
                '<b>Группы.</b> Раскладка идёт по тому, чем объясняется снижение: был '
                'заметный уход людей и по нему велась работа; уход был, но работа по '
                'нему в системе не отражена; месяцы ухода старше периода, за который '
                'мы видим работу по клиентам; численность снижалась постепенно, без '
                'заметных уходов.',
                '<b>Имена внутри группы.</b> Названы крупнейшие организации — столько, '
                'сколько объясняет основную часть снижения группы; остальные собраны '
                'в строку «хвост».')
            + yoy_html + '</div>'

            + _gd_flow_tb(flow, unit_id, unit_label)

            + _gd_structure_tb(det)

            + f'<div class="gd-block">'
            + _trend_block(det.get("trend") or [], "Динамика за 12 месяцев")
            # та же матрица «сегмент × месяц», что в разделе динамики уровня, только
            # по одному подразделению; идентификаторы свои, иначе выбор месяца в
            # карточке управлял бы матрицей уровня
            + _seg_month_matrix(det.get("seg_matrix"), f"smc-{uid}", full=False)
            + '</div>'

            + f'</div></dialog>'
        )
    head = (
        f'<div class="gd-head"><div><div class="gp-eyebrow">Разбор {C.esc(unit_label)}</div>'
        f'<h3 style="margin:0">{C.esc(c["gosb_name"])}</h3>'
        # не .gd-note: это главная строка шапки, а цвет подписи делал её нечитаемой
        f'<div class="gd-fc">Прогноз <b>{C.fmt_num(pf["forecast"])}</b> из плана '
        f'{C.fmt_num(pf["plan"])} · <b style="color:{_col(pf.get("exec"))}">'
        f'{_pct(pf.get("exec"))}</b> · {_delta_html(pf["forecast"] - pf["plan"], "ФЛ")}'
        f'</div>{wow}</div>'
        f'<div class="gd-head-actions">'
        f'<button type="button" class="gd-export" onclick="event.stopPropagation();'
        f'exportCardPdf(\'{uid}\')" title="Экспорт карточки в PDF, все разделы развёрнуты">'
        f'Экспорт PDF</button>'
        f'<button type="button" class="gd-close" onclick="gdClose(\'{uid}\')" '
        f'aria-label="Закрыть">×</button></div></div>')

    # --- KPI-плитки: то же, что плашка прогноза на странице уровня ---
    st = C.status_of(pf.get("exec"))
    ex_tone = {"good": "positive", "warn": "warn", "bad": "negative"}.get(st, "")
    gap = pf["forecast"] - pf["plan"]
    sgn = lambda v: ("+" if v > 0 else "−" if v < 0 else "")
    tone = lambda v: "positive" if v > 0 else ("negative" if v < 0 else "")
    kpis = ('<div class="st-kpis gp-kpis">'
            + _st_tile("Прогноз", C.fmt_num(pf["forecast"]),
                       f'план {C.fmt_num(pf["plan"])} ФЛ')
            + _st_tile("Выполнение плана", _pct(pf.get("exec")), "прогноз ÷ план",
                       tone=ex_tone, focus=True)
            + _st_tile("Отклонение к плану", f'{sgn(gap)}{C.fmt_num(abs(gap))}',
                       "ФЛ", tone=tone(gap))
            + _st_tile("Год к году", f'{sgn(yoy)}{C.fmt_num(abs(yoy))}',
                       "ФЛ к тому же месяцу", tone=tone(yoy))
            + _st_tile("Потери за 3 месяца", C.fmt_num(det["out_tot"]),
                       f'ФЛ · {C.fmt_num(n_out)} орг, не вернулись',
                       tone="negative" if det["out_tot"] else "")
            + '</div>')

    out_block = (
        f'<div class="gd-block"><h4>Отток по причинам — всего '
        f'{C.fmt_num(det["out_tot"])} ФЛ, {C.fmt_num(n_out)} орг</h4>'
        + _gd_help(
            f'<b>Что за число.</b> Сотрудники организаций, которые за три закрытых '
            f'месяца ({C.esc((d or {}).get("out_label", ""))}) перестали получать '
            f'зарплату в банке и до конца периода не вернулись. Если часть людей '
            f'вернулась, в потери идёт только разница.',
            '<b>Кто попадает в блок.</b> Организации, потерявшие от трёх ФЛ: '
            'уход одного-двух — это текучка, и разбирать её поимённо смысла нет.',
            '<b>Группы.</b> «Ушли и не вернулись» и «Вернулись частично» вместе '
            'покрывают блок целиком. «Ушли в последнем закрытом месяце» — срез той '
            'же потери по свежести, поэтому организация может быть и там, и там; '
            'в итог блока она при этом входит один раз.',
            '<b>Имена внутри группы.</b> Названы крупнейшие организации — столько, '
            'сколько объясняет основную часть потерь группы. Остальные собраны '
            'в строку «хвост» с их числом и суммой, чтобы итог сходился.')
        + _gp_group_tiles(groups, "out")
        + (f'<h5 class="gp-sub">Организации по причинам</h5>{out_html}')
        + '</div>')
    yoy_block = (
        f'<div class="gd-block">{yoy_head}'
        + _gd_help(
            '<b>Что за число.</b> Численность получателей в каждой организации '
            'сравнивается с тем же месяцем год назад. Разница и есть годовое '
            'изменение по организации.',
            '<b>Почему итог блока меньше.</b> В списках только организации, где '
            'людей стало меньше: блок отвечает на вопрос «где потеряли за год», и '
            'выросшие организации ответа на него не содержат. Число в заголовке — '
            'изменение портфеля целиком, с учётом роста.',
            '<b>Группы.</b> Раскладка идёт по тому, чем объясняется снижение: был '
            'заметный уход людей и по нему велась работа; уход был, но работа по '
            'нему в системе не отражена; месяцы ухода старше периода, за который '
            'мы видим работу по клиентам; численность снижалась постепенно, без '
            'заметных уходов.',
            '<b>Имена внутри группы.</b> Названы крупнейшие организации — столько, '
            'сколько объясняет основную часть снижения группы; остальные собраны '
            'в строку «хвост».')
        + _gp_group_tiles(yoy_groups, "yoy")
        + (f'<h5 class="gp-sub">Организации по причинам</h5>' if yoy_groups else "")
        + yoy_html + '</div>')

    # Вкладки — те же разделы, что у страницы уровня, и в том же порядке.
    # Пустой раздел вкладки не получает: «Переток» без данных ведомостей
    # выглядел бы поломкой.
    panes = [
        ("home", "Обзор",
         _gd_verdict(c, det, d, flow, unit_id, unit_label)
         + _gp_seg_tiles(c)
         + f'<div class="gd-block"><h4>Портфель, потери и приход</h4>{wf_html}</div>'),
        # Матрица выполнения этого подразделения. У уровня она «единица ×
        # сегмент»; в карточке единица одна, поэтому от матрицы остаются
        # сегменты — это те же план, прогноз и выполнение в тех же порогах.
        # Сценарий — сразу за ней: «где не выполняется» → «чем закрывать».
        ("matrix", "Выполнение плана",
         f'<div class="gd-block"><h4>Матрица выполнения по сегментам</h4>'
         f'{_gosb_table(c)}</div>'
         + _gd_scenario(c, det, idx, unit_label)),
        # Отток — тот же блок, что на главном экране (плашки, фокусы, сегменты,
        # концентрация, задачи, списки клиентов), по строкам этого ГОСБ. Без
        # этих данных остаётся прежний разбор по причинам.
        ("outflow", "Отток", (_gd_outflow(of, d, uid, idx) or out_block) + yoy_block),
        ("flow", "Переток", _gd_flow(flow, unit_id, unit_label)),
        ("struct", "Структура", _gd_structure(det)),
        ("trend", "Динамика",
         '<div class="gd-block">'
         + _trend_block(det.get("trend") or [], "Динамика за 12 месяцев")
         # та же матрица «сегмент × месяц», что в разделе динамики уровня, только
         # по одному подразделению; идентификаторы свои, иначе выбор месяца в
         # карточке управлял бы матрицей уровня
         + _seg_month_matrix(det.get("seg_matrix"), f"smc-{uid}", full=False)
         + '</div>'),
    ]
    panes = [x for x in panes if x[2]]
    tabs = "".join(
        f'<button type="button" class="gp-tab{" on" if i == 0 else ""}" role="tab" '
        f'data-pane="{k}" aria-selected="{"true" if i == 0 else "false"}" '
        f'onclick="gpTab(this)">{t}</button>'
        for i, (k, t, _h) in enumerate(panes))
    # Все панели в разметке открыты: прячет лишние скрипт (gpShow). Без JS и на
    # печати страница остаётся целиком, а не теряет пять разделов из шести.
    # у вкладки оттока своя область фильтра по сегменту и своя выгрузка
    scope = lambda k: (f' of-scope" data-ofd="g-{uid}' if k == "outflow" else "")
    body = "".join(f'<section class="gp-pane{scope(k)}" data-pane="{k}" role="tabpanel">'
                   f'<h3 class="gp-pane-t">{t}</h3>{h}</section>'
                   for k, t, h in panes)
    return (
        f'<dialog class="gd gp" id="gd-{uid}"><div class="gd-sheet">'
        + head + kpis
        + f'<nav class="gp-tabs" role="tablist" aria-label="Разделы">{tabs}</nav>'
        + body
        + '</div></dialog>'
    )


# Карточка ТБ оставлена в прежнем наполнении (сборка 12.11 10:01): одна
# лента блоков без вкладок и плиток. Новую страницу со вкладками получает
# только ГОСБ, поэтому у переток/структуры для ТБ — свои прежние версии.
def _gd_structure_tb(det: dict) -> str:
    """Структура портфеля подразделения — компактно, в его карточке.

    Тот же расчёт, что у раздела уровня, но показаны только два среза: отрасли
    (крупнейшие плюс строка «не указана») и глубина проникновения. Состав по
    сегментам в карточке уже есть отдельным блоком, а разрезы по людям сюда не
    идут вовсе — ведомости считаются на уровень, и резать их ещё и по
    подразделениям значило бы гонять 29 млн строк ради одной карточки.

    Отраслей показано пять: карточка — не раздел, и полный перечень из двух
    десятков строк в ней читать никто не станет. Полный разрез — в «Структуре
    портфеля» своего уровня.
    """
    st = (det or {}).get("structure") or {}
    inds = st.get("inds") or []
    depth = st.get("depth") or []
    if not inds and not depth:
        return ""
    out = ['<div class="gd-block"><h4>Структура портфеля</h4>']
    if inds:
        named = [x for x in inds if x["name"] != analyze.IND_UNKNOWN][:5]
        unknown = [x for x in inds if x["name"] == analyze.IND_UNKNOWN]
        rows = [[C.esc(x["name"]), C.fmt_num(x["n"]), C.fmt_num(x["fl"]),
                 _share_bar(x["share"])] for x in named + unknown]
        out.append(C.table(["отрасль", "организаций", "получателей, ФЛ",
                            "доля портфеля"], rows, num_cols=[1, 2, 3]))
        if len(inds) > len(named) + len(unknown):
            out.append(f'<div class="gd-note">Показаны пять крупнейших отраслей '
                       f'из {C.fmt_num(len(inds))}; полный разрез — в разделе '
                       f'«Структура портфеля» этого уровня.</div>')
    if depth:
        rows = [[C.esc(x["name"]), C.fmt_num(x["n"]), C.fmt_num(x["fl"]),
                 C.fmt_num(x["rest"])] for x in depth]
        out.append('<h5>Насколько глубоко мы в клиентах</h5>'
                   + C.table(["обслуживаем штата", "организаций",
                              "наших получателей, ФЛ", "из них не наши, ФЛ"],
                             rows, num_cols=[1, 2, 3]))
    out.append('</div>')
    return "".join(out)


def _gd_flow_tb(flow: dict | None, unit_id: int, unit_label: str) -> str:
    """Переток ФЛ одного подразделения — в его карточке, в разрезе сегментов.

    В разделе переток показан по всем подразделениям уровня, и это отвечает на
    вопрос «у кого хуже». Но работают с подразделением по отдельности, и там
    нужен свой разбор: из каких сегментов ушли люди, где это настоящая потеря,
    а где переход в другую организацию. Детализация та же, что в разделе, —
    иначе два места в отчёте пришлось бы сверять вручную.
    """
    f = flow or {}
    units = {int(u["id"]): u for u in (f.get("units") or [])}
    u = units.get(int(unit_id))
    if not u or not u.get("base"):
        return ""
    # по сегментам: в каждом срезе ищем строку этого подразделения
    srows = []
    for sg in f.get("segs") or []:
        row = next((x for x in (f.get("seg_units") or {}).get(sg) or []
                    if int(x["id"]) == int(unit_id)), None)
        if not row or not row.get("base"):
            continue
        net = row["net"]
        srows.append([
            C.esc(sg),
            C.fmt_num(row["base"]),
            f'<b style="color:var(--bad)">{C.fmt_num(row["left"])}</b>',
            C.fmt_num(row["gone"]),
            C.fmt_num(row["moved"]),
            C.fmt_num(row["below"]),
            C.fmt_num(row["other"]),
            f'<b style="color:var(--good)">{C.fmt_num(row["came"])}</b>',
            (f'<b style="color:{"var(--good)" if net > 0 else "var(--bad)"}">'
             f'{"+" if net > 0 else "−"}{C.fmt_num(abs(net))}</b>' if net else "0")])
    seg_tbl = (C.table(["Сегмент", "было, ФЛ", "перестали", "из них совсем",
                        "в другой организации", "ниже порога", "незарплатные",
                        "начали", "чистое изменение"], srows,
                       num_cols=[1, 2, 3, 4, 5, 6, 7, 8]) if srows else "")
    net = u["net"]
    col = "var(--good)" if net > 0 else ("var(--bad)" if net < 0 else "var(--text)")
    sign = "+" if net > 0 else ("−" if net < 0 else "")
    lead = (f'<p class="g-act" style="margin:0 0 10px">В '
            f'{C.month_ru(f.get("m_prev", ""), "pre")} зарплату здесь получали '
            f'<b>{C.fmt_num(u["base"])}</b> ФЛ. За '
            f'{C.month_ru(f.get("m_cur", ""))} перестали '
            f'<b style="color:var(--bad)">{C.fmt_num(u["left"])}</b>, из них '
            f'<b>{C.fmt_num(u["gone"])}</b> не получают зарплату нигде; начали '
            f'<b style="color:var(--good)">{C.fmt_num(u["came"])}</b> — чистое '
            f'изменение <b style="color:{col}">{sign}{C.fmt_num(abs(net))}</b>.</p>')
    kinds = [("перестали получать совсем", u["gone"]),
             ("получают зарплату в другой организации", u["moved"]),
             ("получили меньше порога", u["below"]),
             ("приходят только незарплатные выплаты", u["other"])]
    krows = [[C.esc(t), C.fmt_num(v),
              f'{v / u["left"] * 100:.0f}%' if u["left"] else "—"]
             for t, v in kinds if v]
    k_tbl = C.table(["Куда делись ушедшие", "ФЛ", "доля ушедших"], krows,
                    num_cols=[1, 2]) if krows else ""
    return (f'<div class="gd-block"><h4>Переток ФЛ — {C.esc(unit_label)} в разрезе '
            f'сегментов</h4>{lead}{k_tbl}'
            + (f'<h4 style="margin:18px 0 6px">По сегментам</h4>{seg_tbl}'
               if seg_tbl else "") + '</div>')


def _gd_outflow(of: dict | None, d: dict, uid: str, idx: int) -> str:
    """Раздел «Отток» главного экрана — по одному ГОСБ, для его карточки."""
    if not of or not (of.get("rows") or of.get("analytics")):
        return ""
    unit = SimpleNamespace(outflow=of, unit_label="ГОСБ", dates=d,
                           flow=of.get("_flow") or {}, moves=of.get("_moves") or {})
    return _outflow_section(unit, None, idx, embed=f"g-{uid}")


def _gp_seg_tiles(c: dict) -> str:
    """Выполнение по сегментам плитками — как бейджи КСБ/ММБ/РГС на макете.

    Плитка на сегмент: крупно выполнение (цвет по тем же порогам, что везде в
    отчёте), ниже прогноз из плана и GAP. Западающие сегменты стоят первыми
    — в том же порядке, что в матрице вкладки «Выполнение плана».
    """
    segs = c.get("segs") or []
    if not segs:
        return ""
    tone = {"good": "positive", "warn": "warn", "bad": "negative"}
    tiles = []
    for sg in segs:
        st = C.status_of(sg["exec"])
        gap = float(sg.get("nedobor") or 0)
        tiles.append(_st_tile(
            C.esc(sg["seg"]), _pct(sg["exec"]),
            f'{C.fmt_num(sg["forecast"])} из {C.fmt_num(sg["plan"])}',
            (f'GAP {C.fmt_num(gap)} ФЛ' if gap >= 1 else "план выполняется"),
            tone=tone.get(st, ""), focus=bool(sg.get("failing"))))
    return ('<div class="gd-block"><h4>Выполнение по сегментам</h4>'
            '<div class="st-tiles gp-segs">' + "".join(tiles) + '</div></div>')


def _gp_group_tiles(groups: list, kind: str) -> str:
    """Причины оттока / годового снижения плитками — итог группы виден сразу.

    Раньше группа была только раскрывающейся строкой: вес причины читался по
    узкой полоске за текстом. Плитки показывают все причины рядом, крупным
    числом; списки организаций остаются ниже — их раскрывают по одной.
    """
    if not groups:
        return ""
    top = max(range(len(groups)), key=lambda i: float(groups[i].get("fl") or 0))
    tiles = []
    for i, g in enumerate(groups):
        if kind == "out":
            work = (f'можно работать: {g["work_n"]} орг (−{C.fmt_num(g["work_fl"])})'
                    if g["work_n"] else "вне зоны влияния")
        else:
            work = (f'причина зафиксирована у {g["work_n"]} орг'
                    if g["work_n"] else "причина не зафиксирована")
        tiles.append(_st_tile(
            C.esc(g["title"]), f'−{C.fmt_num(g["fl"])}',
            f'{g["n"]} орг · {g["share"] * 100:.0f}% блока', C.esc(work),
            tone="negative", focus=(i == top)))
    return '<div class="st-tiles">' + "".join(tiles) + '</div>'


def _problem_gosb(a: analyze.Analysis, ai: str | None = None, idx: int = 0) -> str:
    """Карточки единиц уровня: ГОСБ внутри ТБ, ТБ внутри банка.

    `idx` — номер уровня в документе; из него собираются id оверлеев. В одном файле
    лежат все 13 отчётов, и без префикса id оверлея ГОСБ мог бы совпасть с id
    оверлея ТБ, а клик открывал бы чужую карточку.
    """
    if not a.gosb_cards:
        return ""
    cards, dialogs = [], []
    d = a.dates or {}
    unit = a.unit_label
    for c in a.gosb_cards:
        # Цвет карточки — СТРОГО по выполнению прогноза, тем же правилом, что и
        # везде в отчёте (C.status_of: ≥100% зелёный, 95–100% жёлтый, ниже красный).
        # Раньше здесь было своё правило: единица с выполнением 107% и одним
        # невыполненным сегментом красилась жёлтым, а число «107%» рядом с зелёным
        # 107% в матрице и в плашке читалось как ошибка расчёта. Заодно уходил порог
        # 0.9, из-за которого 92% на карточке были жёлтыми, а в матрице — красными.
        # Про сегменты говорит бейдж ниже: он и остаётся жёлтым, когда план вытянут
        # другими сегментами.
        st = C.status_of(c["exec"])
        seg_html = _gosb_table(c)
        # пояснения по западающим сегментам в строку таблицы не влезают — отдельно
        notes = []
        for s in c["segs_bad"]:
            cov = s["coverage"]
            if not s["n_avail"]:
                notes.append(f'в {s["seg"]} отобранных организаций нет — '
                             f'нужны новые кандидаты в воронку')
            elif cov is not None and cov < 0.999:
                notes.append(f'в {s["seg"]} хватает на {cov*100:.0f}% ({s["n_avail"]} орг)')
        note_html = (f'<div class="g-act">{C.esc(" · ".join(notes[:3]))}</div>'
                     if notes else "")
        act = c["act"]
        if c["healthy"]:
            head_badge = C.badge("план выполняется по всем сегментам", "good")
        elif c["seg_only"]:
            head_badge = C.badge(f'план выполняется, не выполнен в сегментах: '
                                 f'{", ".join(s["seg"] for s in c["segs_bad"][:3])}', "warn")
        else:
            head_badge = C.badge("−" + C.fmt_num(c["gap"]) + " ФЛ до плана", st)
        filler = (f' · из них в других сегментах подразделения: '
                  f'<b>{c["filler_n"]}</b> орг (+{C.fmt_num(c["filler_fl"])})'
                  if c["filler_n"] else "")
        # Знаменатель — отклонение ТОЛЬКО тех сегментов, где план не выполняется:
        # отбор идёт внутри них, и доля от общего отклонения подразделения
        # отвечала бы на другой вопрос. Это сказано в самой строке, иначе
        # процент не сходится с числами выше.
        cover = (c["fl_need"] / c["gap_seg"]) if c["gap_seg"] > 0 else None
        short = (f' · покрывает <b>{cover*100:.0f}%</b> отклонения в сегментах '
                 f'с невыполнением плана ({C.fmt_num(c["gap_seg"])} ФЛ), '
                 f'остальное — за счёт новых кандидатов'
                 if cover is not None and cover < 0.999 else "")
        do = (
            f'<div class="g-do">Итого под план: <b>{c["n_need"]}</b> '
            f'{_plural(c["n_need"], "организация", "организации", "организаций")} '
            f'(+{C.fmt_num(c["fl_need"])} ФЛ, привлечь {c["n_attract"]} / '
            f'вернуть {c["n_return"]}) · ФОТ <b>~{C.fmt_num(c["fot_need"])}</b> млн ₽'
            f'{filler}{short}</div>'
            f'{note_html}'
            f'<div class="g-act">Активности 3 мес: {act["act_n"]} по {act["worked_orgs"]} орг, '
            f'успех {act["success"]*100:.0f}%'
            + (f' · по <b>{c["not_worked"]}</b> из {c["n_need"]} отобранных '
               f'организаций активностей за 3 мес не было'
               if c["n_need"] else "") + '</div>'
        )
        gid = c["gosb_id"]
        uid = f"{idx}-{gid}"           # уникален в пределах документа со всеми уровнями
        det = (a.gosb_detail or {}).get(gid)
        # Подписи «Почему такой прогноз →» на карточке нет: о том, что карточка
        # кликабельна, говорит стрелка в её углу, и она же стоит на карточках без
        # разбора — лишняя строка только удлиняла карточку.
        more = ""
        # на уровне банка карточка ТБ ведёт ещё и в его собственный разбор — это и есть
        # переход СБ → ТБ; onclick останавливаем, чтобы не открылся заодно оверлей
        drill = (f'<div class="g-more g-drill" onclick="event.stopPropagation();'
                 f'lvlGo({c["lvl"]})">Открыть разбор {C.esc(c["gosb_name"])} →</div>'
                 if c.get("lvl") else "")
        # Выполнение прогноза — главное число карточки, поэтому оно стоит крупно,
        # подписано словом и окрашено по статусу. Одного цвета мало: рядом со
        # знаком «%» идёт подпись, а статус продублирован бейджем ниже.
        inner = (
            f'<div class="g-head"><h3 style="margin:0">{C.esc(c["gosb_name"])}</h3>'
            f'<span class="g-ex {st}"><i>прогноз</i>{_pct(c["exec"])}</span></div>'
            + C.meter(c["exec"])
            + f'<div class="g-fc">{C.fmt_num(c["forecast"])} из '
              f'{C.fmt_num(c["plan"])} · {_delta_html(c["forecast"] - c["plan"], "ФЛ")}'
              f'</div>'
            + _wow_unit(a, gid)
            + f'<div style="margin:2px 0 6px">{head_badge}</div>'
            + f'{seg_html}{do}{more}{drill}'
        )
        # карточка кликабельна целиком; role/tabindex — чтобы работала и с клавиатуры
        attrs = (f' role="button" tabindex="0" onclick="gdOpen(\'{uid}\')" '
                 f'onkeydown="if(event.key===\'Enter\'||event.key===\' \')'
                 f'{{event.preventDefault();gdOpen(\'{uid}\');}}"' if det else "")
        # Ключи сортировки — в самой карточке: порядок по отклонению ставится
        # разметкой, переключатель «по алфавиту» возвращает алфавитный, и ни то
        # ни другое не требует пересборки отчёта.
        # Ключ порядка — ВЫПОЛНЕНИЕ В ПРОЦЕНТАХ, а не отклонение в людях:
        # крупное подразделение с отклонением в тысячу ФЛ может идти на
        # 99%, а небольшое с отклонением в сотню — на 90%, и хуже дела именно
        # у второго. Число людей осталось вторым ключом — для равных процентов.
        ex = float(c["exec"] or 0)
        cards.append((ex, -float(c["plan"] - c["forecast"]),
                      analyze._ru_key(c["gosb_name"]),
                      f'<div class="card gcard {st}" data-exec="{ex:.6f}" '
                      f'data-gap="{c["plan"] - c["forecast"]:.0f}"{attrs}>'
                      f'{inner}</div>'))
        if det:
            dialogs.append(_gosb_dialog(c, det, d, uid, unit,
                                        _wow_unit(a, gid, "gd-wow"),
                                        a.flow, gid, idx,
                                        ((a.outflow or {}).get("by_unit") or {}).get(gid)))
    # По умолчанию — ХУДШИЕ СВЕРХУ. Алфавит ставил подразделение с наибольшим
    # отклонением в конец списка (ЮЗБ — последний в сети), и управляющий видел
    # его, только долистав до низа. Алфавитный порядок остался переключателем:
    # когда ищут конкретное подразделение, в голове алфавит, а не рейтинг.
    by_gap = sorted(cards, key=lambda x: (x[0], x[1], x[2]))
    html = "".join(x[3] for x in by_gap)
    # Сценарии рядом: карточка отвечает по одному подразделению, а руководителю
    # уровня нужно сравнить их между собой — где GAP больше, где отобранного
    # не хватает, где отобранное лежит без работы. Те же числа, что в карточках,
    # поэтому таблица свёрнута: она для сравнения, а не для чтения подряд.
    srows, n_short, n_idle = [], 0, 0
    for c in a.gosb_cards:
        sc = _scenario(c, (a.gosb_detail or {}).get(c["gosb_id"]))
        if sc["rest"] >= 1:
            n_short += 1
        if int(c.get("not_worked") or 0):
            n_idle += 1
        srows.append([
            C.esc(c["gosb_name"]),
            f'<b style="color:{_col(c["exec"])}">{_pct(c["exec"])}</b>',
            C.fmt_num(sc["gap"]) if sc["gap"] >= 1 else "—",
            C.fmt_num(sc["gap_seg"]) if sc["gap_seg"] > 0 else "—",
            C.fmt_num(c.get("n_need") or 0) if c.get("n_need") else "—",
            f'+{C.fmt_num(sc["fl_need"])}' if c.get("n_need") else "—",
            (f'{sc["cover"] * 100:.0f}%' if sc["cover"] is not None else "—"),
            (f'<b class="bad">{C.fmt_num(sc["rest"])}</b>' if sc["rest"] >= 1 else "—"),
            C.fmt_num(c.get("not_worked") or 0) if c.get("not_worked") else "—",
        ])
    scen_tbl = (
        f'<details class="scn-wrap"><summary>Сценарии по всем {C.esc(unit)}: '
        f'GAP, чем закрывается и что остаётся</summary>'
        f'<p class="scn-lead">Те же числа, что в карточках, одной таблицей — '
        f'чтобы сравнить подразделения между собой. Колонка «не закрывается» '
        f'в сумме и есть остаток из цепочки решения на первом экране: избыток '
        f'отобранного в одном подразделении не закрывает GAP в другом. '
        f'{"Отобранного потенциала не хватает на весь GAP в " + C.fmt_num(n_short) + " " + _plural(n_short, "подразделении", "подразделениях", "подразделениях") + ". " if n_short else ""}'
        f'{"Организации из рекомендаций без активностей за три месяца есть в " + C.fmt_num(n_idle) + " " + _plural(n_idle, "подразделении", "подразделениях", "подразделениях") + "." if n_idle else ""}</p>'
        + C.table([C.esc(unit), "выполнение", "GAP, ФЛ",
                   "GAP в сегментах, ФЛ", "отобрано, орг", "эффект, ФЛ",
                   "покрытие", "не закрывается, ФЛ", "без активностей, орг"],
                  srows, num_cols=[1, 2, 3, 4, 5, 6, 7, 8])
        + '</details>')
    sort_ui = (
        f'<div class="gc-sort" data-grid="gcards-{idx}">'
        f'<span>Порядок карточек:</span>'
        f'<button type="button" class="gc-sort-b on" data-mode="gap" '
        f'title="худшее выполнение плана сверху">'
        f'по выполнению плана</button>'
        f'<button type="button" class="gc-sort-b" data-mode="abc">'
        f'по алфавиту</button></div>')
    grid = (f'{scen_tbl}{sort_ui}<div class="gcards" id="gcards-{idx}">{html}</div>'
            f'{"".join(dialogs)}')
    roll = _units_roll(a)
    below = sum(c["plan"] > c["forecast"] for c in a.gosb_cards)
    summary = f"{unit} с прогнозом ниже плана — {below} из {len(a.gosb_cards)}."
    if roll["cover"] is not None:
        summary += f' Рекомендации покрывают {roll["cover"]:.1%} GAP по сегментам.'
    return C.section(f"Детализация по {unit}", _ai(summary) + grid,
                     eyebrow=f"Детализация по {unit} · клик открывает разбор до организаций")


def _gd_flow(flow: dict | None, unit_id: int, unit_label: str) -> str:
    """Переток ФЛ одного подразделения — в его карточке, в разрезе сегментов.

    В разделе переток показан по всем подразделениям уровня, и это отвечает на
    вопрос «у кого хуже». Но работают с подразделением по отдельности, и там
    нужен свой разбор: из каких сегментов ушли люди, где это настоящая потеря,
    а где переход в другую организацию. Детализация та же, что в разделе, —
    иначе два места в отчёте пришлось бы сверять вручную.
    """
    f = flow or {}
    units = {int(u["id"]): u for u in (f.get("units") or [])}
    u = units.get(int(unit_id))
    if not u or not u.get("base"):
        return ""
    # по сегментам: в каждом срезе ищем строку этого подразделения
    srows = []
    for sg in f.get("segs") or []:
        row = next((x for x in (f.get("seg_units") or {}).get(sg) or []
                    if int(x["id"]) == int(unit_id)), None)
        if not row or not row.get("base"):
            continue
        net = row["net"]
        srows.append([
            C.esc(sg),
            C.fmt_num(row["base"]),
            f'<b style="color:var(--bad)">{C.fmt_num(row["left"])}</b>',
            C.fmt_num(row["gone"]),
            C.fmt_num(row["moved"]),
            C.fmt_num(row["below"]),
            C.fmt_num(row["other"]),
            f'<b style="color:var(--good)">{C.fmt_num(row["came"])}</b>',
            (f'<b style="color:{"var(--good)" if net > 0 else "var(--bad)"}">'
             f'{"+" if net > 0 else "−"}{C.fmt_num(abs(net))}</b>' if net else "0")])
    seg_tbl = (C.table(["Сегмент", "было, ФЛ", "перестали", "из них совсем",
                        "в другой организации", "ниже порога", "незарплатные",
                        "начали", "чистое изменение"], srows,
                       num_cols=[1, 2, 3, 4, 5, 6, 7, 8]) if srows else "")
    net = u["net"]
    base, left, came = u["base"], u["left"], u["came"]
    sign = "+" if net > 0 else ("−" if net < 0 else "")
    kpis = ('<div class="st-kpis">'
            + _st_tile(f'Было в {C.month_ru(f.get("m_prev", ""), "pre")}',
                       C.fmt_num(base), "получали зарплату, ФЛ")
            + _st_tile("Перестали получать", C.fmt_num(left),
                       f'{_st_pct(left / base)} базы · совсем {C.fmt_num(u["gone"])}',
                       tone="negative")
            + _st_tile("Начали получать", C.fmt_num(came),
                       f'{_st_pct(came / base)} базы', tone="positive")
            + _st_tile("Чистое изменение", f'{sign}{C.fmt_num(abs(net))}',
                       f'{_pct_signed(net / base * 100)} к базе',
                       tone="positive" if net > 0 else ("negative" if net < 0 else ""),
                       focus=True)
            + '</div>')
    kinds = [("Перестали получать совсем", u["gone"],
              "зарплаты нет ни от этой организации, ни от другой"),
             ("Получают зарплату в другой организации", u["moved"],
              "остались клиентом — платит другой работодатель"),
             ("Получили меньше порога", u["below"],
              "отпуск, больничный, неполный месяц"),
             ("Только незарплатные выплаты", u["other"],
              "пенсия, пособие, стипендия")]
    kinds = [k for k in kinds if k[1]]
    k_top = max(range(len(kinds)), key=lambda i: kinds[i][1]) if kinds else -1
    k_tiles = ('<div class="st-tiles">' + "".join(
        _st_tile(t, C.fmt_num(v), n,
                 f'{v / left * 100:.0f}% ушедших' if left else "—", focus=(i == k_top))
        for i, (t, v, n) in enumerate(kinds)) + '</div>') if kinds else ""
    return (f'<div class="gd-block"><h4>Движение получателей за '
            f'{C.month_ru(f.get("m_cur", ""))}</h4>{kpis}</div>'
            + (f'<div class="gd-block"><h4>Куда делись ушедшие · '
               f'{C.fmt_num(left)} ФЛ</h4>{k_tiles}</div>' if k_tiles else "")
            + (f'<div class="gd-block"><h4>По сегментам</h4>{seg_tbl}</div>'
               if seg_tbl else ""))


def _rank_by_exec(units: list) -> dict:
    """Места ТБ по прогнозному выполнению плана: tb_id -> (место, всего).

    Равные проценты получают одно место (1, 2, 2, 4) — иначе два банка с одним и
    тем же выполнением стояли бы на разных строчках рейтинга по случайности
    сортировки. Банки без выполнения в рейтинг не попадают: место «последний»
    означало бы худший результат, а не отсутствующий.
    """
    vals = [(a.tb_id, a.verdict.get("rcp", {}).get("exec")) for a in units]
    vals = [(tb, float(ex)) for tb, ex in vals if ex is not None]
    total = len(vals)
    out, place = {}, 0
    prev = None
    for i, (tb, ex) in enumerate(sorted(vals, key=lambda x: -x[1]), start=1):
        if prev is None or abs(ex - prev) > 1e-9:
            place = i
            prev = ex
        out[tb] = (place, total)
    return out


def _rank_cell(rk: tuple | None) -> str:
    """Ячейка ранга: место и через дробь — из скольких. Формат тот же, что в матрице."""
    if not rk:
        return '<span style="color:var(--text-2)">—</span>'
    return f'<span class="rk">{rk[0]}<i>/{rk[1]}</i></span>'


def _delta_cell(delta: float) -> str:
    """Отклонение от плана в КОЛОНКЕ таблицы: только знак, число и цвет.

    Единица («ФЛ») и смысл («к плану») вынесены в шапку колонки: в таблице на
    дюжину строк подпись повторялась бы у каждого числа и мешала сравнивать
    столбец по вертикали. В тексте, где число стоит одно, работает `_delta_html`
    — там подпись нужна.
    """
    if abs(delta) < 0.5:
        return '<b style="color:var(--text-2)">0</b>'
    col = "var(--good)" if delta > 0 else "var(--bad)"
    sign = "+" if delta > 0 else "−"
    return f'<b style="color:{col}">{sign}{C.fmt_num(abs(delta))}</b>'


def _tb_portfolio_dialog(sb: analyze.Analysis, preps: list, b: bank.Bank) -> str:
    """Плашка «Портфель по всем ТБ»: прогноз, закрытый месяц и помесячная динамика.

    Отдельное окно рядом с «Управлением портфелем», потому что отвечает на вопрос
    другого масштаба: не «что с портфелем этой области», а «как выглядит сеть
    целиком». Одно на весь документ — содержимое от уровня не зависит, и держать
    по копии на каждой из тринадцати вкладок незачем.

    Три таблицы отвечают на три разных вопроса: что будет по прогнозу, что уже
    случилось в закрытом месяце и как выполнение шло месяц за месяцем. Числа —
    те же, что в плашках уровней: прогноз берётся из витрины (prediction_amt),
    факт закрытого месяца — из факта витрины, свой расчёт здесь не появляется.
    """
    if not preps:
        return ""
    d = sb.dates or {}
    units = sorted(preps, key=lambda a: analyze._ru_key(a.tb_full))

    # Ранг в таблице прогноза — НАШ порядок по прогнозному выполнению: витрина
    # ранжирует банки только по закрытому месяцу (окно rank() в METRICS_VERDICT),
    # прогнозного ранга в ней нет. Числа, по которым строится порядок, остаются
    # витринными — сортируется их же колонка «выполнение», и место в ней читатель
    # может пересчитать глазами прямо по таблице.
    fc_rank = _rank_by_exec(units)
    # Ранг закрытого месяца берётся у витрины и совпадает с рангом в плашке
    # прогноза («ранг ТБ N из M за закрытый месяц») — свой здесь не считаем.
    cl_rank = {tb: rk for tb, rk in (sb.ranks or {}).items()}

    def money_rows(src: str) -> list:
        """Строки таблицы: ранг, план, значение, отклонение и выполнение по ТБ."""
        ranks = fc_rank if src == "forecast" else cl_rank
        out = []
        for a in units + [sb]:
            v = (a.verdict if src == "forecast" else a.closed).get("rcp", {})
            plan, val = float(v.get("plan") or 0), float(v.get("fact") or 0)
            ex = v.get("exec")
            name = C.esc(a.tb_full if a is not sb else "Сбербанк — итог")
            out.append([
                (f'<b>{name}</b>' if a is sb else name),
                # у банка ранга нет — сравнивать его не с кем
                _rank_cell(None if a is sb else ranks.get(a.tb_id)),
                C.fmt_num(plan), C.fmt_num(val),
                _delta_cell(val - plan),
                C.badge(_pct(ex), C.status_of(ex)),
            ])
        return out

    fc_tbl = C.table(["Территориальный банк", "ранг", "план, ФЛ", "прогноз, ФЛ",
                      "отклонение от плана, ФЛ", "выполнение"],
                     money_rows("forecast"), num_cols=[1, 2, 3, 4])
    cl_tbl = C.table(["Территориальный банк", "ранг", "план, ФЛ", "факт, ФЛ",
                      "отклонение от плана, ФЛ", "выполнение"],
                     money_rows("closed"), num_cols=[1, 2, 3, 4])

    # Помесячная динамика: выполнение плана по каждому ТБ за закрытые месяцы.
    # Берём ту же историю, по которой строится раздел «Динамика за 12 месяцев»,
    # поэтому числа сходятся с графиком уровня.
    rows_id_label, cells, month_dt = [], {}, {}
    for a in units:
        tr = analyze._trend_rows(b.trend, "tb", a.tb_id)
        if not tr:
            continue
        rows_id_label.append((int(a.tb_id), a.tb_short))
        for r in tr:
            lbl = r["short"]
            # порядок столбцов — по дате, а не по порядку обхода: у части банков
            # история в витрине короче, и месяц, который встретился только у
            # последнего из них, иначе встал бы в конец таблицы
            month_dt[lbl] = r["dt"]
            # Выполнение берём у витрины — тем же числом живут плашки уровней.
            # Если витрина отдала его в процентах (на проме встречается) или не
            # отдала вовсе, считаем от плана: лучше свой расчёт, чем 9990%.
            ex = r.get("exec")
            if ex is None or not 0 < ex <= 3:
                ex = (r["fact"] / r["plan"]) if r["plan"] else None
            # Месяц прежней методики: план приравнен к факту, и выполнение в нём
            # ровно 100% у всех банков по построению. Такой столбец выглядел как
            # «сеть закрыла план везде» и прямо противоречил выполнению того же
            # месяца в таблице факта — поэтому ставим прочерк.
            if r.get("no_plan"):
                ex = None
            cells[(a.tb_id, lbl)] = (ex, r["plan"] - r["fact"])
    months = sorted(month_dt, key=lambda x: month_dt[x])
    # Месяцы, где план есть по текущей методике. Если таких нет ни одного,
    # матрицы не будет вовсе: таблица из одних прочерков на сто тридцать ячеек
    # ничего не сообщает, а объяснение, почему их нет, сообщает.
    live = [lbl for lbl in months
            if any(cells.get((u, lbl), (None, 0))[0] is not None
                   for u, _n in rows_id_label)]
    dyn = ""
    if rows_id_label and live:
        dyn = ('<div class="gd-block"><h4>Динамика выполнения плана по месяцам</h4>'
               '<p class="g-act" style="margin:0 0 10px">Выполнение плана по '
               'получателям за закрытые месяцы: строка — территориальный банк, '
               'столбец — месяц. Цвет тот же, что везде в отчёте. Ранг — место '
               'в сети по выполнению плана за закрытый месяц '
               f'{C.esc(d.get("closed_label", ""))}.</p>'
               + _method_note()
               + C.heat_matrix(rows_id_label, live, cells, unit_head="ТБ",
                               ranks=sb.ranks or None)
               + '</div>')
    elif rows_id_label and months:
        y, m, _ = queries.METRIC_SWITCH_DT.split("-")
        dyn = ('<div class="gd-block"><h4>Динамика выполнения плана по месяцам'
               '</h4><p class="g-act" style="margin:0">Помесячное выполнение '
               f'плана показывается с {C.month_ru(f"{m}.{y}", "gen")} — с '
               f'перехода на расчёт по балансу и закреплению. За более ранние '
               f'месяцы план приравнивался к факту: выполнение в них равно 100% '
               f'по построению у всех банков, и сравнивать их между собой или с '
               f'закрытым месяцем нельзя. Как менялся сам портфель, видно в '
               f'разделе «Динамика за 12 месяцев».</p></div>')

    return (
        '<dialog class="gd" id="tb-dyn"><div class="gd-sheet">'
        '<div class="gd-head"><div>'
        '<h3 style="margin:0">Портфель по территориальным банкам</h3>'
        f'<div class="gd-note">план, факт и выполнение по всей сети · '
        f'прогноз на {C.month_ru(d.get("label", ""))}, база — факт '
        f'{C.month_ru(d.get("closed_label", ""), "gen")}</div></div>'
        '<div class="gd-head-actions">'
        '<button type="button" class="gd-close" onclick="tbDynClose()" '
        'aria-label="Закрыть">×</button></div></div>'
        f'<div class="gd-block"><h4>Прогноз на {C.month_ru(d.get("label", ""))}</h4>'
        '<p class="g-act" style="margin:0 0 10px">Прогноз приходит готовым — '
        'это то же число, что стоит в плашке каждого банка. Ранг — место по '
        'прогнозному выполнению плана: готового ранга по прогнозу нет, он '
        'считается только по закрытому месяцу, поэтому здесь банки упорядочены '
        'по колонке «выполнение» этой же таблицы.</p>'
        f'{fc_tbl}</div>'
        f'<div class="gd-block"><h4>Факт '
        f'{C.month_ru(d.get("closed_label", ""), "gen")}</h4>'
        '<p class="g-act" style="margin:0 0 10px">Ранг — то же место, что стоит '
        'в плашке прогноза строкой «ранг ТБ».</p>'
        f'{cl_tbl}</div>'
        f'{dyn}'
        '</div></dialog>'
    )


# Пошаговая инструкция: один шаг на экране, список шагов сверху, «Назад»/«Далее»
# внизу. Разметка шагов лежит в help.html (наш файл), навигацию делает этот скрипт.
#
# Скрипт ОБОРАЧИВАЕТ hlpOpen из help.js.txt (файл дизайнера, его не трогаем) — так
# каждое открытие инструкции начинается с первого шага, а не с того, на котором её
# закрыли в прошлый раз. Автопоказ «Что нового» выполняется отдельно, после
# настройки шагов и оформления.
_HELP_STEPS_JS = """
<script>
(function(){
  var dlg = document.getElementById('hlp');
  var steps = dlg ? Array.prototype.slice.call(dlg.querySelectorAll('.hlp-step')) : [];
  if(!dlg || steps.length < 2) return;
  var rail = document.getElementById('hlp-rail');
  var prev = document.getElementById('hlp-prev');
  var next = document.getElementById('hlp-next');
  var count = document.getElementById('hlp-count');
  var body = dlg.querySelector('.hlp-body');
  var cur = 0;
  var stepSelect = document.createElement('select');
  stepSelect.className = 'hlp-step-select';
  stepSelect.setAttribute('aria-label', 'Шаг инструкции');
  stepSelect.addEventListener('change', function(){ show(stepSelect.selectedIndex); });

  steps.forEach(function(s, i){
    var title = s.dataset.title || ('Шаг ' + (i + 1));
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'hlp-chip';
    b.setAttribute('role', 'tab');
    b.innerHTML = '<i>' + (i + 1) + '</i>';
    b.appendChild(document.createTextNode(title));
    b.addEventListener('click', function(){ show(i); });
    if(rail) rail.appendChild(b);
    stepSelect.add(new Option((i + 1) + ' · ' + title, String(i)));
  });
  if(rail) rail.after(stepSelect);

  function show(i){
    cur = Math.max(0, Math.min(i, steps.length - 1));
    steps.forEach(function(s, k){ s.hidden = (k !== cur); });
    if(rail){
      Array.prototype.forEach.call(rail.children, function(b, k){
        b.classList.toggle('on', k === cur);
        b.setAttribute('aria-selected', k === cur ? 'true' : 'false');
      });
      var on = rail.querySelector('.hlp-chip.on');
      if(on && on.scrollIntoView) on.scrollIntoView({block: 'nearest', inline: 'nearest'});
    }
    if(count) count.textContent = 'Шаг ' + (cur + 1) + ' из ' + steps.length;
    stepSelect.selectedIndex = cur;
    if(prev) prev.disabled = (cur === 0);
    if(next) next.textContent = (cur === steps.length - 1) ? 'Понятно' : 'Далее →';
    if(body) body.scrollTop = 0;
  }

  /* На последнем шаге «Далее» превращается в «Понятно» и закрывает окно */
  window.hlpStep = function(delta){
    if(delta > 0 && cur === steps.length - 1){ window.hlpClose(); return; }
    show(cur + delta);
  };

  var origOpen = window.hlpOpen;
  window.hlpOpen = function(){
    show(0);
    if(typeof origOpen === 'function') origOpen();
  };
  /* открыть памятку на нужном шаге: -1 — последний («Что нового») */
  window.hlpOpenStep = function(i){
    show(i < 0 ? steps.length - 1 : i);
    if(typeof origOpen === 'function') origOpen();
  };

  dlg.addEventListener('keydown', function(e){
    if(e.target === stepSelect) return;
    if(e.key === 'ArrowRight'){ e.preventDefault(); show(cur + 1); }
    else if(e.key === 'ArrowLeft'){ e.preventDefault(); show(cur - 1); }
  });

  show(0);
})();
</script>
"""

# Автопоказ только после подготовки шагов и оформления. Ручная кнопка «?»
# по-прежнему открывает первый шаг инструкции; при загрузке нужен последний.
_WHATS_NEW_JS = """
<script id="tb-whats-new-startup">
(function(){
  if(typeof window.hlpOpenStep === 'function') window.hlpOpenStep(-1);
})();
</script>
"""


# Экран выбора раздела: плашки вместо прокрутки.
#
# Прячет разделы НЕ атрибутом hidden, а состоянием уровня (data-hub-view) и
# правилами в ux-fix.css: раздел — обычный блок, но плашка прогноза и сами
# разделы приходят из чужого скрипта со своими display, и атрибут они бы
# перебили. Состояние ставит только скрипт: без него страница остаётся прежней —
# все разделы на месте, плашки просто ни на что не переключают.
#
# Запускается после ux.js и по тем же событиям: раскладку уровня тот строит
# лениво, при первом показе, и до него разделов в нужном виде ещё нет.
_HUB_JS = """
<script>
(function(){
  function activeLvl(){
    var all = document.querySelectorAll('.lvl');
    for(var i = 0; i < all.length; i++){ if(!all[i].hidden) return all[i]; }
    return null;
  }
  function sections(lvl){ return lvl.querySelectorAll(':scope > section'); }

  /* Оверлеи карточек ТБ/ГОСБ разложены по своим разделам, а на экране выбора
     раздел скрыт. Модальное окно, открытое внутри скрытого блока, браузер не
     рисует вовсе: showModal() срабатывает, окно приходит нулевого размера, а
     страница при этом становится недоступной для кликов — именно так ломался
     переход к ГОСБ из поиска в шапке (и вместе с ним все кнопки страницы,
     включая «Скачать PDF»). Поэтому переносим оверлеи в body: находят их по id,
     от места в разметке они не зависят, а body не скрывается никогда. */
  function freeDialogs(){
    document.querySelectorAll('.lvl section dialog.gd').forEach(function(d){
      document.body.appendChild(d);
    });
  }
  freeDialogs();

  /* экран выбора: плашки видны, разделы скрыты */
  function hubHome(lvl, scroll){
    if(!lvl) return;
    sections(lvl).forEach(function(s){ s.classList.remove('hub-on'); });
    lvl.dataset.hubView = 'home';
    if(scroll !== false) window.scrollTo({top: 0, behavior: 'instant'});
  }

  /* открыт ровно один раздел; остальные и плашка прогноза убраны с экрана */
  function hubOpen(lvl, sec){
    if(!lvl || !sec) return;
    sections(lvl).forEach(function(s){ s.classList.toggle('hub-on', s === sec); });
    var det = sec.querySelector('.section-details');
    if(det) det.open = true;                 /* раздел открывают, чтобы читать */
    var title = sec.querySelector('h2');
    var all = Array.prototype.slice.call(sections(lvl));
    var pos = all.indexOf(sec);
    var back = lvl.querySelector(':scope > .hub-back .hub-back-t');
    if(back){
      back.textContent = (title ? title.textContent : '')
        + (pos >= 0 ? ' · раздел ' + (pos + 1) + ' из ' + all.length : '');
    }
    seenAdd(lvl, sec.id);
    paintSeen(lvl);
    lvl.dataset.hubView = 'sec';
    window.scrollTo({top: 0, behavior: 'instant'});
  }
  window.hubHome = function(){ hubHome(activeLvl()); };

  /* Какие разделы уровня уже открывали. Живёт в sessionStorage: отметки нужны
     в пределах одного чтения отчёта, а не навсегда — через неделю «просмотрено
     6 из 6» ничего читателю не сообщает. Любое обращение к хранилищу в
     try/catch: в приватном окне оно бросает исключение. */
  function seenKey(lvl){ return 'tbh.seen.' + lvl.id; }
  function seenGet(lvl){
    try { return JSON.parse(sessionStorage.getItem(seenKey(lvl)) || '[]'); }
    catch(e){ return []; }
  }
  function seenAdd(lvl, id){
    var all = seenGet(lvl);
    if(all.indexOf(id) === -1) all.push(id);
    try { sessionStorage.setItem(seenKey(lvl), JSON.stringify(all)); } catch(e){}
  }
  function paintSeen(lvl){
    var all = seenGet(lvl);
    var tiles = lvl.querySelectorAll(':scope > .hub-wrap .hub-tile');
    var n = 0;
    tiles.forEach(function(t){
      var on = all.indexOf(t.dataset.sec) !== -1;
      t.classList.toggle('seen', on);
      if(on) n++;
    });
    var prog = lvl.querySelector(':scope > .hub-wrap .hub-prog');
    if(prog){
      var total = tiles.length;
      prog.querySelector('.hp-t').textContent =
        'Просмотрено разделов: ' + n + ' из ' + total;
      prog.querySelector('.hp-bar > i').style.width =
        (total ? n / total * 100 : 0) + '%';
      prog.classList.toggle('done', total > 0 && n === total);
    }
  }

  /* Переход к следующему разделу в конце каждого: в режиме одного раздела
     читателю иначе приходится возвращаться на экран выбора и выбирать снова,
     и до последних разделов доходили единицы. */
  function addNext(lvl){
    var secs = Array.prototype.slice.call(sections(lvl));
    secs.forEach(function(sec, i){
      if(sec.dataset.nextWired === '1') return;
      var host = sec.querySelector('.section-details .section-body')
              || sec.querySelector('.section-details') || sec;
      var nav = document.createElement('div');
      nav.className = 'sec-next';
      var nxt = secs[i + 1];
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sn-b';
      if(nxt){
        var tile = lvl.querySelector('.hub-tile[data-sec="' + nxt.id + '"]');
        var h2 = nxt.querySelector('h2');
        /* число берём вместе с его подписью: «Дальше: Детализация по ТБ — 1»
           не говорит ничего, «— 1 с прогнозом ниже 95% плана» говорит всё */
        var n = tile ? tile.querySelector('.hub-n') : null;
        var num = n ? n.querySelector('b') : null;
        var lbl = n ? n.querySelector('i') : null;
        var tail = '';
        if(num){
          tail = ' — ' + num.textContent.trim();
          if(lbl){
            var t = lbl.textContent.trim();
            if(t.length > 46) t = t.slice(0, 44).replace(/\\s+\\S*$/, '') + '…';
            tail += ' ' + t;
          }
        }
        btn.textContent = 'Дальше: ' + (h2 ? h2.textContent.trim() : 'раздел') + tail;
        btn.addEventListener('click', function(){ hubOpen(lvl, nxt); });
      } else {
        btn.textContent = '← Вернуться к сводке';
        btn.addEventListener('click', function(){ hubHome(lvl); });
      }
      var pos = document.createElement('span');
      pos.className = 'sn-pos';
      pos.textContent = 'Раздел ' + (i + 1) + ' из ' + secs.length;
      nav.appendChild(pos);
      nav.appendChild(btn);
      host.appendChild(nav);
      sec.dataset.nextWired = '1';
    });
  }

  function wire(lvl){
    if(lvl.dataset.hubWired === '1') return;
    lvl.querySelectorAll(':scope > .hub-wrap .hub-tile').forEach(function(t){
      t.addEventListener('click', function(){
        hubOpen(lvl, document.getElementById(t.dataset.sec));
      });
    });
    /* Ссылки из «Необходимых действий» в раздел с организациями. Обычный якорь
       в режиме одного раздела не сработал бы: раздел скрыт, прокручивать не к
       чему. Поэтому переход перехватываем и открываем раздел, а href оставляем
       как есть — он нужен там, где скрипта нет (печать, PDF). */
    lvl.querySelectorAll('.es-go').forEach(function(b){
      b.addEventListener('click', function(e){
        var sec = document.getElementById((b.getAttribute('href') || '').slice(1));
        if(!sec) return;
        e.preventDefault();
        hubOpen(lvl, sec);
      });
    });
    var home = lvl.querySelector(':scope > .hub-back .hub-home');
    if(home) home.addEventListener('click', function(){ hubHome(lvl); });
    lvl.dataset.hubWired = '1';
  }

  /* Разделы в боковой колонке — чужой список (его строит ux.js), и ведёт он
     прокруткой к разделу. В режиме плашек прокручивать не к чему: раздел скрыт,
     поэтому сначала открываем его, а прокрутка чужого обработчика уже попадает
     в видимый блок. Слушаем на перехвате — до обработчика самой кнопки. */
  /* Ссылка из карточки подразделения в раздел уровня с уже выставленным
     фильтром. Слушаем на документе, а не на уровне: скрипт дизайна переносит
     оверлеи карточек в body, и внутри уровня их уже нет.

     Зачем так, а не копией списка в карточку: поимённый список живёт в разделе,
     и у его таблицы фильтр по подразделению уже есть. Копия в каждую из
     восьмидесяти карточек умножила бы файл, не добавив ни одной новой строки. */
  document.addEventListener('click', function(e){
    var go = e.target.closest ? e.target.closest('.gd-go') : null;
    if(!go) return;
    e.preventDefault();
    var sec = document.getElementById(go.getAttribute('data-sec') || '');
    var lvl = sec && sec.closest ? sec.closest('[id^="lvl-"]') : null;
    if(!sec || !lvl) return;
    var dlg = go.closest ? go.closest('dialog') : null;
    if(dlg && dlg.close) dlg.close();
    hubOpen(lvl, sec);
    var fid = go.getAttribute('data-filter');
    if(fid){
      var f = document.getElementById(fid);
      if(f){
        f.value = go.getAttribute('data-value') || '';
        /* таблица слушает 'input' у всех своих фильтров — см. orgs_explorer */
        f.dispatchEvent(new Event('input', {bubbles: true}));
      }
    }
  });

  document.addEventListener('click', function(e){
    var pill = e.target.closest ? e.target.closest('.qn-pill') : null;
    if(!pill) return;
    var lvl = activeLvl();
    if(!lvl) return;
    if(pill.hasAttribute('data-forecast')){ hubHome(lvl); return; }
    var i = parseInt(pill.getAttribute('data-sec-idx'), 10);
    var det = lvl.querySelectorAll(':scope > section > .section-details')[i];
    if(det) hubOpen(lvl, det.closest('section'));
  }, true);

  /* Карточки показателей на экране выбора свёрнуты: главное число уровня стоит
     в плашке прогноза строкой выше, а закрытый месяц и год к году нужны не
     каждый раз — из-за них плашки разделов уезжали под сгиб экрана. Сворачиваем
     кнопкой самого дизайна, а не своим display: у неё своя подпись и своё
     состояние. Один раз на уровень — дальше решает читатель. */
  function foldKpis(lvl){
    if(lvl.dataset.hubFolded === '1') return;
    var panel = lvl.querySelector(':scope > .forecast-panel');
    var grid = panel ? panel.querySelector(':scope > .grid.cols-2') : null;
    var toggle = panel ? panel.querySelector('.forecast-toggle') : null;
    if(!grid || !toggle) return;              /* ux.js ещё не перестроил уровень */
    if(grid.style.display !== 'none') toggle.click();
    lvl.dataset.hubFolded = '1';
  }

  var lastId = null;
  function apply(){
    var lvl = activeLvl();
    if(!lvl || !lvl.querySelector(':scope > .hub-wrap')) return;
    wire(lvl);
    addNext(lvl);
    paintSeen(lvl);
    foldKpis(lvl);
    /* смена уровня возвращает на экран выбора: другой банк — другой отчёт,
       и начинать его с раздела, открытого в предыдущем, незачем */
    if(!lvl.dataset.hubView || lvl.id !== lastId) hubHome(lvl, lvl.id !== lastId);
    lastId = lvl.id;
  }
  apply();
  document.addEventListener('click', function(){ setTimeout(apply, 0); });
  window.addEventListener('hashchange', function(){ setTimeout(apply, 0); });
})();
</script>
"""


# Кнопка «Портфель по всем ТБ» рядом с «Управлением портфелем».
#
# Ставится СКРИПТОМ, а не разметкой: саму кнопку управления портфелем создаёт
# ux.js, перекладывая уровень, и появляется она только у того уровня, который
# читатель открыл. Поэтому кнопку добавляем после него и повторяем проверку на
# тех же событиях, что и он, — иначе на второй вкладке её бы не было.
_TBDYN_JS = """
<script>
function tbDynOpen(){
  var d = document.getElementById('tb-dyn');
  if(d && !d.open) d.showModal();
}
function tbDynClose(){
  var d = document.getElementById('tb-dyn');
  if(d && d.open) d.close();
}
(function(){
  var dlg = document.getElementById('tb-dyn');
  if(dlg) dlg.addEventListener('click', function(e){ if(e.target === dlg) dlg.close(); });
  /* Подпись окна «Управление портфелем» ставит скрипт дизайна, и в ней перечислен
     пайплайн, которого в отчёте больше нет. Файл дизайна не правим — поправляем
     готовую разметку здесь же, где добавляем соседнюю кнопку. */
  function fixMgmtNote(){
    document.querySelectorAll('dialog.gd[id^="mgmt-lvl-"] .gd-note').forEach(function(n){
      if(n.textContent.indexOf('пайплайн') !== -1){
        n.textContent = 'справочно · факт по портфелю и оттоку';
      }
    });
  }
  function addButtons(){
    fixMgmtNote();
    document.querySelectorAll('.forecast-panel').forEach(function(panel){
      if(panel.dataset.tbDyn === '1') return;
      var trigger = panel.querySelector(':scope > .mgmt-trigger');
      if(!trigger) return;               /* ux.js ещё не перестроил этот уровень */
      panel.dataset.tbDyn = '1';
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'mgmt-trigger tbdyn-trigger';
      btn.title = 'План, факт и выполнение по всем территориальным банкам';
      btn.innerHTML = '<span>Портфель по всем ТБ: план, факт, динамика</span>'
        + '<span class="mti">\\u2192</span>';
      btn.addEventListener('click', tbDynOpen);
      trigger.insertAdjacentElement('afterend', btn);
    });
  }
  addButtons();
  /* этот скрипт стоит в теле страницы, а плашку прогноза перестраивает скрипт
     дизайна из хвоста — на момент первого вызова её ещё нет. Поэтому повтор по
     загрузке документа: без него кнопка появлялась только после первого клика
     где-нибудь на странице. */
  window.addEventListener('load', addButtons);
  document.addEventListener('click', function(){ setTimeout(addButtons, 0); });
  window.addEventListener('hashchange', function(){ setTimeout(addButtons, 0); });
})();
</script>
"""


# Мелкая доводка поверх скрипта дизайна.
#
# Два правила, которые нельзя записать ни в разметку, ни в CSS: порядок карточек
# переключается читателем, а подписи полей поиска приходят из файла дизайна и
# обрезаются в его же вёрстке. Файл дизайна остаётся копией макета, поэтому
# правим готовую страницу здесь.
_UXFIX_JS = """
<script>
(function(){
  /* Порядок карточек подразделений: по отклонению от плана (по умолчанию) или
     по алфавиту. Сортируем узлы на месте — числа в карточках уже посчитаны. */
  document.addEventListener('click', function(e){
    var b = e.target.closest ? e.target.closest('.gc-sort-b') : null;
    if(!b) return;
    var box = b.closest('.gc-sort');
    var grid = box ? document.getElementById(box.dataset.grid) : null;
    if(!grid) return;
    var abc = b.dataset.mode === 'abc';
    var cards = Array.prototype.slice.call(grid.children);
    cards.sort(function(x, y){
      if(abc){
        var nx = x.querySelector('h3'), ny = y.querySelector('h3');
        return (nx ? nx.textContent : '').localeCompare(
               (ny ? ny.textContent : ''), 'ru');
      }
      var dx = parseFloat(x.dataset.exec || 0) - parseFloat(y.dataset.exec || 0);
      if(dx) return dx;
      return parseFloat(y.dataset.gap || 0) - parseFloat(x.dataset.gap || 0);
    });
    cards.forEach(function(c){ grid.appendChild(c); });
    box.querySelectorAll('.gc-sort-b').forEach(function(x){
      x.classList.toggle('on', x === b);
    });
  });

  /* Кнопка плашки показателей. Скрипт дизайна называет её «Показать
     показатели» / «Свернуть показатели» и переписывает подпись при каждом
     нажатии, поэтому правим не один раз, а после каждого клика: слушатель на
     документе срабатывает позже обработчика самой кнопки. Файл дизайна не
     трогаем — он остаётся копией макета. */
  function fixToggle(){
    document.querySelectorAll('.forecast-toggle').forEach(function(b){
      var l = b.querySelector('.st-label');
      if(!l) return;
      var open = b.classList.contains('open');
      var want = open ? 'Свернуть ФОТ и ФЛ' : 'Раскрыть ФОТ и ФЛ';
      if(l.textContent !== want) l.textContent = want;
      b.title = open
        ? 'Нажмите, чтобы свернуть показатели по ФОТ и получателям'
        : 'Нажмите, чтобы раскрыть показатели по ФОТ и получателям';
    });
  }
  fixToggle();
  window.addEventListener('load', fixToggle);
  document.addEventListener('click', function(){ setTimeout(fixToggle, 0); });

  /* Подписи полей поиска в шапке: «Начните вводить название банк…» не влезало
     в поле и обрывалось на полуслове. */
  function fixPlaceholders(){
    document.querySelectorAll('input.ts-select').forEach(function(i){
      var p = i.placeholder || '';
      if(p.indexOf('название банка') !== -1) i.placeholder = 'Найти ТБ';
      else if(p.indexOf('название ГОСБ') !== -1) i.placeholder = 'Найти ГОСБ';
    });
  }
  fixPlaceholders();

  /* Строка памятки стоит в разметке сразу после вкладок, но скрипт дизайна
     перекладывает содержимое страницы в свою раскладку, и строка оказывается
     в самом низу — там её не видит никто. Возвращаем её под шапку. */
  function placeHelpBar(){
    var bar = document.querySelector('.help-bar');
    if(!bar || bar.dataset.placed === '1') return;
    var host = document.querySelector('.top-switchers')
            || document.querySelector('.wrap > header');
    if(!host) return;
    host.insertAdjacentElement('afterend', bar);
    bar.dataset.placed = '1';
  }
  placeHelpBar();
  window.addEventListener('load', placeHelpBar);
  document.addEventListener('click', function(){ setTimeout(placeHelpBar, 0); });

  window.addEventListener('load', fixPlaceholders);
  document.addEventListener('click', function(){ setTimeout(fixPlaceholders, 0); });
})();
</script>
"""


# Фильтр раздела «Отток» по сегменту и подложка с детализацией до
# организации (в видимом тексте — «номер организации»: слово «ИНН»
# из готового документа вычищается, см. render/html.sanitize).
#
# Фильтр ничего не считает: варианты свода и строки итога уже свёрстаны, скрипт
# только показывает нужный и прячет строки таблиц по атрибуту сегмента. Подложка
# строит таблицу на месте — из словаря уровня, по тому же приёму, что и
# раскрытие ячейки матрицы: триста строк на тринадцать уровней в разметке весили
# бы больше самого отчёта.
_OFD_JS = """
<script>
(function(){
  var ALL = '*';

  function lvlOf(el){ return el ? el.closest('.lvl') : null; }
  /* область фильтра: вкладка «Отток» карточки ГОСБ или уровень целиком */
  function scopeOf(el){ return el ? (el.closest('.of-scope') || lvlOf(el)) : null; }
  function segOf(lvl){ return (lvl && lvl.dataset.ofSeg) || ALL; }

  /* показать вариант выбранного сегмента и спрятать чужие строки таблиц */
  function applySeg(lvl, seg){
    if(!lvl) return;
    lvl.dataset.ofSeg = seg;
    var sec = lvl.classList.contains('of-scope') ? lvl
           : (lvl.querySelector(':scope > section#' + CSS.escape(lvl.id.replace('lvl-', 'sec-') + '-outflow'))
              || lvl.querySelector('[id$="-outflow"]'));
    if(!sec) return;
    sec.querySelectorAll('.of-seg').forEach(function(v){
      v.hidden = (v.dataset.seg !== seg);
    });
    sec.querySelectorAll('.of-chips .of-seg-b').forEach(function(b){
      b.classList.toggle('on', b.dataset.seg === seg);
    });
    sec.querySelectorAll('table tbody tr[data-seg]').forEach(function(tr){
      tr.hidden = !(seg === ALL || tr.dataset.seg === seg);
    });
    /* таблица, где после фильтра не осталось ни строки, молчать не должна */
    sec.querySelectorAll('table').forEach(function(t){
      var body = t.tBodies[0];
      if(!body) return;
      var all = body.querySelectorAll('tr[data-seg]');
      if(!all.length) return;
      var shown = body.querySelectorAll('tr[data-seg]:not([hidden])').length;
      var note = t.parentNode.querySelector(':scope > .of-empty');
      if(!shown){
        if(!note){
          note = document.createElement('p');
          note.className = 'of-empty g-act';
          note.textContent = 'В этом сегменте таких клиентов нет.';
          t.parentNode.insertBefore(note, t.nextSibling);
        }
        note.hidden = false;
        t.hidden = true;
      } else {
        if(note) note.hidden = true;
        t.hidden = false;
      }
    });
  }

  document.addEventListener('click', function(e){
    var b = e.target.closest ? e.target.closest('.of-seg-b') : null;
    if(!b) return;
    applySeg(scopeOf(b), b.dataset.seg || ALL);
  });

  /* --- выгрузка раздела: свод и детализация по организациям ----------
     На экране детализации нет намеренно: читателю раздела нужны списки и свод,
     а построчный разбор до организации — это работа в Excel. Поэтому данные
     лежат в документе молча и попадают только в книгу, отдельным листом. */
  var COLS = ['Организация', 'номер организации', 'Подразделение', 'Сегмент',
              'отток', 'возврат', 'потери', 'период оттока', 'причина ухода',
              'что обещали', 'ответственный',
              'переток, ФЛ', 'куда ушли ФЛ (номер организации)'];

  function detailRows(lvl, seg){
    var d = (window.__OFD || {})[lvl ? (lvl.dataset.ofd || lvl.id) : ''] || {};
    var rows = (d.rows || []).filter(function(r){
      return seg === ALL || r[3] === seg;
    });
    return [COLS].concat(rows.map(function(r){
      /* потери уходят со знаком минус: в книге это убыль, а не величина */
      return [r[0], r[1], r[2], r[3], r[4], r[5], -r[6], r[7], r[8], r[9],
              r[10], r[11] || '', r[12] || ''];
    }));
  }

  /* Свод причин берём из той же разметки, что видит читатель, — из варианта
     выбранного сегмента. Пересчитывать его в скрипте нельзя: доли и покрытие
     считаны при сборке, и второй расчёт однажды разошёлся бы с первым. */
  function reasonRows(sec, seg){
    var host = sec.querySelector('.of-reasons');
    if(!host) return [];
    var box = host.querySelector('.of-seg[data-seg="' + CSS.escape(seg) + '"]');
    /* сегментов меньше двух — вариантов нет, свод в разделе один */
    var t = (box || host).querySelector('table');
    if(!t) return [];
    var out = [];
    Array.prototype.forEach.call(t.rows, function(tr){
      out.push(Array.prototype.map.call(tr.cells, function(td){
        return (td.textContent || '').replace(/\\s+/g, ' ').trim();
      }));
    });
    return out;
  }

  window.ofXls = function(btn){
    if(typeof window.xlsxBook !== 'function') return;
    var lvl = scopeOf(btn);
    var sec = btn.closest('section');
    var seg = segOf(lvl);
    var dlg = btn.closest('dialog');
    var name = dlg ? dlg.querySelector('.gd-head h3')
                   : (lvl ? lvl.querySelector('.lvl-name') : null);
    var who = (name ? name.textContent.trim() + ' — ' : '') + 'Отток'
            + (seg === ALL ? '' : ', ' + seg);
    window.xlsxBook(who, [
      {name: 'Свод по причинам', rows: reasonRows(sec, seg)},
      {name: 'Детализация по организациям', rows: detailRows(lvl, seg)}
    ]);
  };

})();
</script>
"""


def _cell_dialog() -> str:
    """Оверлей раскрытой ячейки матрицы — ОДИН на весь документ.

    Ячеек в отчёте шестьсот с лишним, и отдельный оверлей на каждую раздул бы
    файл ради содержимого, которое смотрят точечно. Разметку наполняет скрипт из
    словаря уровня (см. `_cell_data`), а заголовок собирает из самой таблицы —
    названия единиц в данных не повторяются.
    """
    return (
        '<dialog class="gd cd" id="cell-dlg"><div class="gd-sheet">'
        '<div class="gd-head"><div>'
        '<h3 style="margin:0" id="cd-title"></h3>'
        '<div class="gd-fc" id="cd-sub"></div></div>'
        '<div class="gd-head-actions">'
        '<button type="button" class="gd-export" id="cd-export" onclick="cellXls()" '
        'title="Выгрузить список в Excel">Экспорт в Excel</button>'
        '<button type="button" class="gd-close" onclick="cellClose()" '
        'aria-label="Закрыть">×</button></div></div>'
        '<div class="gd-block"><h4 id="cd-h4">Клиенты со снижением по получателям '
        'за год</h4>'
        + _gd_help(
            '<b>Что за список.</b> Организации этой ячейки — то есть этого '
            'подразделения и этого сегмента, — у которых получателей зарплаты '
            'стало меньше, чем в том же месяце год назад. Снижение считается по '
            'каждой организации отдельно: численность на конец закрытого месяца '
            'минус численность на тот же месяц годом ранее.',
            '<b>Кто в список не попадает.</b> Организации, где за год стало '
            'больше или столько же: ячейку раскрывают, чтобы понять, где потеряли '
            'людей, и выросшие клиенты на этот вопрос не отвечают. Отсекается '
            'также снижение меньше одного человека — это округление.',
            '<b>Сколько показано.</b> Десять крупнейших снижений. Сколько '
            'организаций в ячейке просело всего и на сколько ФЛ — в строке '
            'под заголовком, чтобы часть не принимали за целое.',
            '<b>Как это связано с процентом в ячейке.</b> Никак не выводится одно '
            'из другого: процент — выполнение ПРОГНОЗА на текущий месяц, а список — '
            'ФАКТ за год. Список объясняет, откуда взялось падение базы, на которой '
            'строится прогноз.',
            '<b>Сегмент.</b> Берётся из справочника клиентов и закреплён за самой '
            'организацией, поэтому в строке подразделения она стоит ровно в одной '
            'ячейке.',
            '<b>Метка «переток».</b> У организации, из которой люди перешли в '
            'другую организацию, рядом с названием стоит метка: снижение там '
            'объясняется переходом, а не потерей клиента. Куда именно ушли и '
            'сколько ФЛ — в подсказке к метке и в выгрузке.')
        + '<div id="cd-rows"></div></div>'
        '</div></dialog>'
    )


# Выгрузка раздела «Матрица выполнения» — книгой из трёх листов.
#
# На экране матрица отвечает на вопрос «где не выполняется план», а построчный
# разбор до организации в разметку не едет: он нужен в работе, а не в чтении, и
# берётся из того же словаря, что и раскрытие ячейки (см. `_cell_data`).
_MX_JS = """
<script id="portfolio-matrix-export">
(function(){
  /* таблицу из разметки читаем как есть: на экране и в книге одни и те же числа */
  function domRows(t){
    var out = [];
    if(!t) return out;
    Array.prototype.forEach.call(t.rows, function(tr){
      out.push(Array.prototype.map.call(tr.cells, function(td){
        return (td.textContent || '').replace(/\\s+/g, ' ').trim();
      }));
    });
    return out;
  }

  window.mxXls = function(btn){
    if(typeof window.xlsxBook !== 'function') return;
    var lvl = btn.closest('.lvl');
    var sec = lvl.querySelector('section[id$="-matrix"]');
    var heat = sec && sec.querySelector('table.matrix');
    var top = null;
    Array.prototype.forEach.call(sec ? sec.querySelectorAll('table') : [], function(t){
      if(t !== heat && !top) top = t;
    });

    /* Детализация: все ячейки уровня подряд. Ключ словаря — «единица|сегмент»,
       имя единицы берём из первой колонки той же строки матрицы, чтобы в книге
       стояло то же название, что на экране. */
    var names = {};
    if(heat && heat.tBodies[0]){
      Array.prototype.forEach.call(heat.tBodies[0].rows, function(tr){
        var hit = tr.querySelector('td[data-cell]');
        if(hit) names[hit.getAttribute('data-cell').split('|')[0]] =
          (tr.cells[0].textContent || '').trim();
      });
    }
    var cells = (window.__CELLS || {})[lvl.id] || {};
    var det = [['Подразделение', 'Сегмент', 'Организация', 'номер организации',
                'Изменение за год, ФЛ', 'Сейчас, ФЛ', 'Год назад, ФЛ',
                'Ответственный', 'переток, ФЛ',
                'куда ушли ФЛ (номер организации)']];
    Object.keys(cells).forEach(function(key){
      var parts = key.split('|'), unit = names[parts[0]] || parts[0];
      (cells[key].rows || []).forEach(function(r){
        det.push([unit, parts[1], r[0], r[5] || '', r[1], r[2], r[3],
                  r[4] || '', r[6] || '', r[7] || '']);
      });
    });

    var read = (window.annualDeclines || {})[lvl.id];
    var header = ['Номер организации','Организация','Год назад','Сейчас','Снижение за год','Перешли за месяц','Куда перешли','Разница при частичном перетоке'];
    var all = (read ? read() : []).map(function(r){
      return r.concat(r[5]>0 && r[5]<r[4] ? r[4]-r[5] : '');
    });
    var name = lvl.querySelector('.lvl-name');
    window.xlsxBook((name ? name.textContent.trim() + ' — ' : '')
      + 'Снижение за год', [
      {name: 'Все снижения', rows: [header].concat(all)},
      {name: 'Частичный переток', rows: [header].concat(all.filter(function(r){return r[7]!=='';}))},
      {name: 'Матрица', rows: domRows(heat)},
      {name: 'ТОП по невыполнению', rows: domRows(top)},
      {name: 'Детализация по организациям', rows: det}
    ]);
  };
})();
</script>
"""


# Раскрытие ячейки матрицы: состав берётся из словаря уровня, разметка строится
# на месте. Оверлей один на документ — см. `_cell_dialog`.
_CELL_JS = """
<script>
window.__cdRows = null;
function cellEsc(s){
  return String(s == null ? '' : s).replace(/[&<>"]/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
  });
}
function cellNum(n){ return Number(n).toLocaleString('ru-RU'); }
function cellClose(){
  var d = document.getElementById('cell-dlg');
  if(d && d.open) d.close();
}
function cellOpen(td){
  var dlg = document.getElementById('cell-dlg');
  if(!dlg || !td) return;
  var lvl = td.closest('.lvl');
  var key = td.getAttribute('data-cell') || '';
  var cell = ((window.__CELLS || {})[lvl ? lvl.id : ''] || {})[key];
  var meta = (window.__CELL_META || {})[lvl ? lvl.id : ''];
  var unavailable = meta && !meta.available;
  var seg = key.split('|')[1] || '';
  var tr = td.closest('tr');
  var unit = (tr && tr.cells.length) ? tr.cells[0].textContent.trim() : '';
  var pct = td.textContent.trim();

  document.getElementById('cd-title').textContent = unit + ' · ' + seg;
  var sub = 'Выполнение прогноза ' + pct;
  if(meta && meta.available && meta.source_note) sub += ' · ' + meta.source_note;
  if(cell){
    sub += ' · за год просели ' + cellNum(cell.n) + ' орг на \\u2212'
        + cellNum(cell.fl) + ' ФЛ';
  }
  document.getElementById('cd-sub').textContent = sub;

  var rows = (cell && cell.rows) || [];
  /* формулировки без согласования с числом: «1 крупнейших» в отчёте правления
     выглядело бы опечаткой, а склонять числительные в скрипте незачем */
  var head = document.getElementById('cd-h4');
  head.textContent = unavailable ? 'Детализация организаций недоступна' : rows.length
    ? ('Клиенты со снижением по получателям за год: ' + rows.length
       + (cell.n > rows.length ? ' из ' + cellNum(cell.n) : ''))
    : 'Клиенты со снижением по получателям за год';

  var host = document.getElementById('cd-rows');
  var exportBtn = document.getElementById('cd-export');
  if(exportBtn) exportBtn.disabled = !!unavailable || !rows.length;
  if(unavailable || !rows.length){
    host.innerHTML = '<div class="gd-note">' + (unavailable ? cellEsc(meta.reason) :
      'В загруженном срезе этой ячейки не найдено организаций со снижением '
      + 'по получателям за год.') + '</div>';
    window.__cdRows = null;
  } else {
    host.innerHTML = rows.map(function(r){
      var emp = r[4] ? '<span class="gd-emp">' + cellEsc(r[4]) + '</span>' : '';
      /* людей не потеряли, а они перешли в другую организацию — это другой
         разговор с клиентом, и видно это должно быть прямо в строке */
      var mv = r[6] ? '<span class="mv-chip" title="Стали получать зарплату '
        + 'в других организациях: ' + cellEsc(r[7]) + '. Полный список — в '
        + 'выгрузке.">переток ' + cellNum(r[6]) + ' ФЛ \u2192</span>' : '';
      return '<div class="gd-row"><span>' + cellEsc(r[0]) + mv + emp + '</span>'
        + '<span>\\u2212' + cellNum(Math.abs(r[1])) + '</span>'
        + '<span class="gd-why">сейчас ' + cellNum(r[2]) + ' ФЛ, год назад '
        + cellNum(r[3]) + ' ФЛ</span></div>';
    }).join('');
    if(cell.n > rows.length){
      host.innerHTML += '<div class="gd-note">Эти строки объясняют \\u2212'
        + cellNum(cell.top) + ' ФЛ из \\u2212' + cellNum(cell.fl)
        + ' ФЛ снижения ячейки.</div>';
    }
    window.__cdRows = [['Организация', 'номер организации', 'Ответственный',
      'Изменение за год, ФЛ', 'Сейчас, ФЛ', 'Год назад, ФЛ',
      'переток, ФЛ', 'куда ушли ФЛ (номер организации)']].concat(
      rows.map(function(r){
        return [r[0], r[5] || '', r[4] || '', r[1], r[2], r[3],
                r[6] || '', r[7] || ''];
      }));
    window.__cdName = unit + ' ' + seg + ' — снижение за год';
  }
  dlg.showModal();
}
(function(){
  var d = document.getElementById('cell-dlg');
  if(d) d.addEventListener('click', function(e){ if(e.target === d) d.close(); });
})();
function cellXls(){
  if(!window.__cdRows || typeof window.xlsxDownload !== 'function') return;
  window.xlsxDownload(window.__cdName || 'Ячейка матрицы', window.__cdRows);
}
</script>
"""


# Открытие/закрытие оверлея. Нативный <dialog>: Esc работает сам, фокус
# возвращается браузером. Клик по подложке закрываем вручную — по умолчанию не закрывает.
_GD_JS = """
<script>
/* Вывод держим первым блоком карточки. Скрипт дизайна переставляет блоки
   карточки при первом показе уровня и вставляет кнопку «Управление портфелем»
   сразу за шапкой — вывод после этого оказывался под кнопкой. Поднимаем его
   обратно при каждом открытии: чужой файл при этом не трогаем. */
function gdLift(d){
  var sheet = d.querySelector('.gd-sheet'), sum = d.querySelector('.gd-sum');
  if(!sheet || !sum) return;
  /* на странице ГОСБ вывод — первый блок вкладки «Обзор», поднимать некуда */
  if(sum.closest && sum.closest('.gp-pane')) return;
  /* строка возврата остаётся при шапке — это навигация, а не содержимое */
  var after = sheet.querySelector(':scope > .gd-backnav')
           || sheet.querySelector(':scope > .gd-head');
  if(after && sum.previousElementSibling !== after){
    after.insertAdjacentElement('afterend', sum);
  }
}
/* Страница ГОСБ: вкладки разделов. В разметке открыты все панели (без JS и на
   печати видно всё), скрипт оставляет одну — выбранную. */
function gpShow(d, key){
  Array.prototype.forEach.call(d.querySelectorAll('.gp-tab'), function(t){
    var on = t.getAttribute('data-pane') === key;
    t.classList.toggle('on', on);
    t.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  Array.prototype.forEach.call(d.querySelectorAll('.gp-pane'), function(p){
    p.hidden = p.getAttribute('data-pane') !== key;
  });
  var sh = d.querySelector('.gd-sheet');
  if(sh) sh.scrollTop = 0;
}
function gpTab(btn){
  var d = btn.closest('dialog');
  if(d) gpShow(d, btn.getAttribute('data-pane'));
}
let gosbTemplates;
function prepareGosb(dialog){
  if(!dialog.classList.contains('gp') || dialog.querySelector('.gp-pane')) return;
  const source = document.getElementById('gosb-templates');
  if(!source) return;
  if(!gosbTemplates){
    gosbTemplates = JSON.parse(source.textContent);
    source.textContent = '';
  }
  const [templates, cards] = gosbTemplates;
  const card = cards[dialog.id];
  if(!card) return;
  const [layout, values] = card;
  const parts = [];
  let index = 0;
  for(const key of layout){
    const template = templates[key];
    parts.push(template[0]);
    for(let i=1; i<template.length; i++) parts.push(values[index++], template[i]);
  }
  dialog.querySelector('.gd-sheet').insertAdjacentHTML('beforeend', parts.join(''));
  if(window.fillPortfolioLabels) window.fillPortfolioLabels(dialog);
  initOutflowTabs(dialog);
  window.addPortfolioExports?.(dialog);
  delete cards[dialog.id];
}
function gdOpen(id){
  var d=document.getElementById('gd-'+id);
  if(!d) return;
  prepareGosb(d);
  gdLift(d);
  var first = d.querySelector('.gp-tab');
  if(first) gpShow(d, first.getAttribute('data-pane'));
  d.showModal();
}
function gdClose(id){var d=document.getElementById('gd-'+id); if(d) d.close();}
document.querySelectorAll('dialog.gd').forEach(function(d){
  d.addEventListener('click', function(e){ if(e.target===d) d.close(); });
});

/* Экспорт карточки ТБ/ГОСБ в PDF, развёрнутый вид: содержимое оверлея (и,
   если ux.js уже вынес блок «Портфель, потери и приход» в отдельное
   всплывающее окно gd-{uid}-mgmt — содержимое обоих окон) клонируется в
   #print-root, все <details> внутри клона раскрываются, и печатается только
   этот блок — печать через window.print() выбрана, потому что страница
   самодостаточна и без сети (закрытый контур), внешнюю библиотеку под PDF
   подключить нельзя. */
/* ПОДГОНКА ПОД ЛИСТ.
   Блок, который не влезает на страницу, браузер разрывает — и таблица уезжает
   на два листа, а шапка остаётся на первом. Запретами на GAP это не
   лечится: запрет говорит «не рви», но не говорит «помести».

   Поэтому перед печатью мы меряем каждый блок В РАЗМЕРАХ ЛИСТА и, если он не
   помещается, уменьшаем ЕГО МАСШТАБ ровно настолько, чтобы влез. Меряем и
   высоту, и ширину: широкая таблица на A4 иначе просто обрезается справа.

   Предел уменьшения — 70%: мельче в отчёте правления читать тяжело, и длинную
   таблицу честнее перенести по строкам, чем сделать нечитаемой. */
/* СКЛЕЙКА НЕДЕЛИМОГО.
   «Не разрывать после заголовка» Chrome понимает плохо: подпись графика
   оставалась внизу страницы, а сам график уезжал на следующую — лист
   заканчивался пустотой. Надёжнее собрать подпись, график, легенду и сноску в
   ОДИН блок и запретить рвать уже его: такое правило Chrome выполняет всегда.

   Короткие таблицы точно так же склеиваются со своим заголовком. Длинные — нет:
   их всё равно придётся переносить по строкам, а неделимый заголовок только
   прогнал бы таблицу на следующий лист, оставив полстраницы пустой. */
function pdfKeep(root){
  var KEEP_ROWS = 14;
  Array.prototype.forEach.call(root.querySelectorAll('.chart'), function(ch){
    var first = ch, prev = ch.previousElementSibling;
    if(prev && prev.classList.contains('ch-cap')) first = prev;
    var box = document.createElement('div');
    box.className = 'print-keep';
    first.parentNode.insertBefore(box, first);
    var node = first, next, done = false;
    while(node && !done){
      next = node.nextElementSibling;
      done = (node === ch);
      box.appendChild(node);
      node = next;
    }
    while(node && (node.classList.contains('ch-legend')
                   || node.classList.contains('ch-note'))){
      next = node.nextElementSibling;
      box.appendChild(node);
      node = next;
    }
  });
  /* Заголовок таблицы переезжает ВНУТРЬ неё, в <caption>. Так он физически
     не может оторваться от первых строк: заголовок на одном листе, а таблица
     на следующем — самый частый и самый раздражающий GAP. Склейкой это не
     лечится, потому что между заголовком и таблицей обычно стоит пояснение. */
  Array.prototype.forEach.call(root.querySelectorAll('table'), function(tb){
    if(tb.querySelector('caption')) return;
    var bits = [], node = tb.previousElementSibling, hasHead = false;
    while(node && bits.length < 3){
      var tag = node.tagName.toLowerCase();
      var isHead = (tag === 'h3' || tag === 'h4');
      var isLead = (tag === 'p' || node.classList.contains('g-act'));
      if(!isHead && !isLead) break;
      hasHead = hasHead || isHead;
      bits.unshift(node);
      if(isHead) break;                  /* выше заголовка не поднимаемся */
      node = node.previousElementSibling;
    }
    if(hasHead){
      var cap = document.createElement('caption');
      bits.forEach(function(b){ cap.appendChild(b); });
      tb.insertBefore(cap, tb.firstChild);
    }
    /* короткая таблица целиком на один лист */
    if(tb.querySelectorAll('tbody tr').length <= KEEP_ROWS){
      tb.classList.add('print-keep');
    }
  });
}

/* ПОДГОНКА ПОД ЛИСТ: ПРАВИЛА ВМЕСТО РАСЧЁТА РАСКЛАДКИ.
   ---------------------------------------------------------------------------
   Раньше здесь жила модель разбивки на листы: скрипт мерил положение каждого
   блока, считал, на какой лист он попадёт, и ужимал масштаб, чтобы блок влез в
   остаток листа. Модель приходилось держать в точности совпадающей с тем, как
   страницу разложит принтер, — и она расходилась. Замер идёт на экране, печать
   на листе 186 мм: другая ширина, другие переносы, другие брейкпоинты, плюс
   forced break перед каждым разделом. Замер давал двадцать листов, Chrome
   печатал тридцать, и аккуратно подогнанные блоки разъезжались.

   Теперь скрипт не предсказывает раскладку вовсе. Он делает две вещи, для
   которых положение блока на листе не нужно:

     1) то, что шире полосы набора, ужимает по ШИРИНЕ (ширина от разбивки на
        листы не зависит);
     2) блоку выше половины листа РАЗРЕШАЕТ GAP: двум таким на одном листе
        всё равно не встать, а запрет GAP только гонит блок на новый лист и
        оставляет предыдущий полупустым.

   Всё остальное делает сам браузер по правилам печати в ux-fix.css: блок
   меньше половины листа помечен неделимым и не рвётся НИКОГДА, у таблиц
   повторяется шапка и не рвутся строки, раздел начинается с нового листа.
   Это не так плотно, как идеально подогнанная раскладка, зато верно всегда. */
var PDF_ATOM = '.card, .gd-block, .print-keep, table, details, .kpi';

/* «Один блок — один лист»: снимаем GAP там, где он даёт пустой лист.
   Правило в CSS ставит GAP перед каждым блоком; здесь убираются два случая,
   которые в разметке не выразить. Первый блок раздела — иначе на листе
   остаётся один заголовок, а блок уезжает на следующий. Вложенный блок — иначе
   карточка разрывается на собственной начинке. */
function pdfOnePerPage(root){
  var SEL = '.card, .kpi, .gd-block';
  Array.prototype.forEach.call(root.querySelectorAll(SEL), function(el){
    var host = el.parentElement ? el.parentElement.closest(SEL) : null;
    if(host && root.contains(host)){
      el.style.breakBefore = 'avoid';
      el.style.pageBreakBefore = 'avoid';
    }
  });
  var hosts = Array.prototype.slice.call(root.querySelectorAll('section, .gd-sheet'));
  hosts.unshift(root);
  hosts.forEach(function(host){
    var first = host.querySelector(SEL);
    if(first){
      first.style.breakBefore = 'avoid';
      first.style.pageBreakBefore = 'avoid';
    }
  });
}

function pdfFit(root){
  var PAGE_MM_H = 273, PAGE_MM_W = 186;   /* A4 за вычетом полей 12 мм */
  document.body.classList.add('pdf-measure');
  var probe = document.createElement('div');
  probe.style.cssText = 'height:100mm;width:100mm;position:absolute;visibility:hidden';
  root.appendChild(probe);
  var px = probe.getBoundingClientRect().height / 100;
  probe.remove();
  var maxH = PAGE_MM_H * px, maxW = PAGE_MM_W * px, half = maxH * 0.5;

  Array.prototype.forEach.call(root.querySelectorAll(PDF_ATOM), function(el){
    var r = el.getBoundingClientRect();
    var w = Math.max(el.scrollWidth, r.width);
    if(w > maxW){
      /* мельче 60% не ужимаем: нечитаемая таблица хуже обрезанной */
      var k = maxW / w;
      if(k >= 0.6){
        var cur = parseFloat(el.style.zoom) || 1;
        el.style.zoom = Math.round(cur * k * 980) / 1000;
        r = el.getBoundingClientRect();
      }
    }
    /* Решение принимается по ВЫЧИСЛЕННОМУ стилю: печатные правила живут не в
       @media print, а рядом с раскладкой, поэтому здесь видно ровно то, что
       увидит принтер. Блоку выше половины листа запрет GAP только вредит:
       пары ему всё равно не найдётся, а предыдущий лист останется пустым. */
    if(r.height > half &&
       getComputedStyle(el).breakInside !== 'auto'){
      el.style.breakInside = 'auto';
      el.style.pageBreakInside = 'auto';
    }
  });
  document.body.classList.remove('pdf-measure');
}

function exportCardPdf(uid){
  if(document.body.hasAttribute("data-no-exports")) return;
  var main = document.getElementById('gd-' + uid);
  var root = document.getElementById('print-root');
  if(!main || !root) return;
  prepareGosb(main);
  var mainSheet = main.querySelector('.gd-sheet');
  if(!mainSheet) return;
  root.innerHTML = '';

  var mainClone = mainSheet.cloneNode(true);
  mainClone.querySelectorAll('.gd-close, .gd-export, .mgmt-trigger, .xls-bar, .gd-backnav, .gp-tabs').forEach(function(el){ el.remove(); });
  /* страница ГОСБ: в PDF идут все разделы, а не открытая вкладка */
  mainClone.querySelectorAll('.gp-pane').forEach(function(p){ p.hidden = false; });
  var mainHead = mainClone.querySelector(':scope > .gd-head');
  if(mainHead) root.appendChild(mainHead);

  var mgmt = document.getElementById('gd-' + uid + '-mgmt');
  if(mgmt){
    var mgmtSheet = mgmt.querySelector('.gd-sheet');
    if(mgmtSheet){
      var mgmtClone = mgmtSheet.cloneNode(true);
      mgmtClone.querySelectorAll('.gd-close, .gd-export, .xls-bar, .gd-backnav').forEach(function(el){ el.remove(); });
      while(mgmtClone.firstChild) root.appendChild(mgmtClone.firstChild);
    }
  }
  Array.prototype.slice.call(mainClone.children).forEach(function(el){ root.appendChild(el); });

  root.querySelectorAll('details').forEach(function(d){ d.open = true; });
  pdfKeep(root);
  pdfFit(root);
  pdfOnePerPage(root);
  document.body.classList.add('printing-card');
  window.print();
}
/* Экспорт ЦЕЛОГО УРОВНЯ (банк или ТБ) в PDF, развёрнутый вид.
   Уровень после ux.js выглядит не так, как в исходном HTML: разделы завёрнуты в
   свёрнутые <details>, плашка показателей сворачивается через style.display, а
   «Управление портфелем» вообще вынесено из уровня в отдельное окно mgmt-lvl-N.
   Поэтому клон собирается из ОБОИХ мест и приводится к раскрытому виду. */
function exportLevelPdf(idx){
  if(document.body.hasAttribute("data-no-exports")) return;
  var lvl = document.getElementById('lvl-' + idx);
  var root = document.getElementById('print-root');
  if(!lvl || !root) return;
  /* на бумаге подсказки раскрыты, а текст в них подставляется скриптом —
     заполняем все до клонирования, иначе в PDF уедут пустые блоки */
  if(typeof window.helpFillAll === 'function') window.helpFillAll(document);
  root.innerHTML = '';
  var clone = lvl.cloneNode(true);
  clone.removeAttribute('hidden');
  clone.querySelectorAll('.fit-nav,.fit-ranking').forEach(el=>el.remove());
  clone.querySelectorAll('.fit-away').forEach(el=>el.classList.remove('fit-away'));
  clone.querySelectorAll('.analysis-away').forEach(el=>el.classList.remove('analysis-away'));
  clone.querySelectorAll('.compact-analysis').forEach(el=>el.style.zoom = '');
  const overview = clone.querySelector('.pd-overview');
  if(overview) overview.style.zoom = '';

  var mgmt = document.getElementById('mgmt-lvl-' + idx);
  if(mgmt){
    var sheet = mgmt.querySelector('.gd-sheet');
    if(sheet){
      var sec = document.createElement('section');
      var mc = sheet.cloneNode(true);
      mc.querySelectorAll('.gd-close').forEach(function(el){ el.remove(); });
      while(mc.firstChild) sec.appendChild(mc.firstChild);
      clone.appendChild(sec);
    }
  }
  /* оверлеи карточек в отчёт уровня не кладём: у каждой карточки своя кнопка,
     а вместе они дают сотни страниц вместо отчёта */
  clone.querySelectorAll('dialog').forEach(function(el){ el.remove(); });
  /* интерактивная обвязка на бумаге бессмысленна */
  clone.querySelectorAll('.lvl-pdf, .lvl-up, .forecast-toggle, .mgmt-trigger, '
    + '.gd-export, .gd-close, .gd-backnav, .gosb-finder, .ts-dropdown, .xls-bar')
    .forEach(function(el){
    el.remove();
  });
  clone.querySelectorAll('details').forEach(function(d){ d.open = true; });
  /* на бумаге разделы идут подряд: экран выбора и строка возврата — способ
     навигации по странице, в отчёте им места нет, а спрятанные им разделы
     должны вернуться */
  clone.removeAttribute('data-hub-view');
  clone.querySelectorAll('.hub-wrap, .hub-back').forEach(function(el){ el.remove(); });
  /* плашка показателей могла быть свёрнута кнопкой — возвращаем */
  clone.querySelectorAll('[style]').forEach(function(el){
    if(el.style && el.style.display === 'none') el.style.display = '';
  });
  /* Подпись в начале КАЖДОГО раздела. Раздел на бумаге начинается с новой
     страницы, поэтому лист, взятый из середины отчёта, всё равно говорит, чей
     он и за какой месяц. Через position:fixed это не делается: Chrome ставит
     такую шапку по-разному от версии к версии и роняет её в подвал. */
  var name = (lvl.querySelector('.lvl-name') || {}).textContent || '';
  var meta = (document.querySelector('.meta') || {}).textContent || '';
  var ctx = ('Анализ портфеля получателей заработной платы · ' + name.trim()
             + (meta ? ' · ' + meta.trim() : ''));
  clone.querySelectorAll('section').forEach(function(sec){
    var h = document.createElement('div');
    h.className = 'print-sec-head';
    h.textContent = ctx;
    sec.insertBefore(h, sec.firstChild);
  });
  root.appendChild(clone);
  pdfKeep(root);
  pdfFit(root);
  pdfOnePerPage(root);
  document.body.classList.add('printing-card');
  window.print();
}
window.addEventListener('afterprint', function(){
  document.body.classList.remove('printing-card');
  var root = document.getElementById('print-root');
  if(root) root.innerHTML = '';
});
</script>
"""

# Выгрузка таблиц в Excel.
#
# Файл .xlsx собирается ПРЯМО В БРАУЗЕРЕ: отчёт уезжает в закрытый контур одним
# документом без сети, подключить SheetJS или любую другую библиотеку нельзя.
# Внутри .xlsx — обычный zip из пяти маленьких XML, и пишется он без сжатия
# (метод store): Excel такой архив открывает штатно, а deflate потребовал бы
# реализовать сжатие руками ради файла в пару десятков килобайт.
#
# CSV сознательно не выбран: русские заголовки и разделитель зависят от локали
# Windows, и «экспорт в Excel» у половины читателей открывался бы одной колонкой
# с кракозябрами.
_XLS_JS = """
<script id="portfolio-xlsx">
(function(){
  var CRC = (function(){
    var t = new Uint32Array(256), c, n, k;
    for(n = 0; n < 256; n++){
      c = n;
      for(k = 0; k < 8; k++){ c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1); }
      t[n] = c >>> 0;
    }
    return t;
  })();
  function crc32(buf){
    var c = 0xFFFFFFFF;
    for(var i = 0; i < buf.length; i++){ c = CRC[(c ^ buf[i]) & 0xFF] ^ (c >>> 8); }
    return (c ^ 0xFFFFFFFF) >>> 0;
  }
  var enc = new TextEncoder();

  /* zip без сжатия: локальные заголовки, центральный каталог, хвост */
  function zip(files){
    var parts = [], central = [], offset = 0, cdSize = 0;
    files.forEach(function(f){
      var name = enc.encode(f.name), data = f.data;
      var crc = crc32(data), size = data.length;
      var lh = new Uint8Array(30 + name.length), dv = new DataView(lh.buffer);
      dv.setUint32(0, 0x04034b50, true);
      dv.setUint16(4, 20, true);
      dv.setUint16(6, 0x0800, true);   /* имена в UTF-8 */
      dv.setUint32(14, crc, true);
      dv.setUint32(18, size, true);
      dv.setUint32(22, size, true);
      dv.setUint16(26, name.length, true);
      lh.set(name, 30);
      parts.push(lh, data);

      var ch = new Uint8Array(46 + name.length), cv = new DataView(ch.buffer);
      cv.setUint32(0, 0x02014b50, true);
      cv.setUint16(4, 20, true);
      cv.setUint16(6, 20, true);
      cv.setUint16(8, 0x0800, true);
      cv.setUint32(16, crc, true);
      cv.setUint32(20, size, true);
      cv.setUint32(24, size, true);
      cv.setUint16(28, name.length, true);
      cv.setUint32(42, offset, true);
      ch.set(name, 46);
      central.push(ch);
      cdSize += ch.length;
      offset += lh.length + size;
    });
    var end = new Uint8Array(22), ev = new DataView(end.buffer);
    ev.setUint32(0, 0x06054b50, true);
    ev.setUint16(8, files.length, true);
    ev.setUint16(10, files.length, true);
    ev.setUint32(12, cdSize, true);
    ev.setUint32(16, offset, true);
    return new Blob(parts.concat(central, [end]),
                    {type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'});
  }

  function xesc(s){
    return String(s == null ? '' : s)
      .replace(/[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f]/g, '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
  function colName(i){
    var s = '';
    do { s = String.fromCharCode(65 + (i % 26)) + s; i = Math.floor(i / 26) - 1; }
    while(i >= 0);
    return s;
  }
  /* «12 345» и «−1 234» в выгрузке должны быть ЧИСЛАМИ, иначе в Excel по ним
     не построить ни сумму, ни сортировку. Проценты остаются текстом: «107%» —
     это подпись, а не доля, и превращать её в 1.07 значило бы менять смысл. */
  function cellVal(v){
    if(typeof v === 'number') return isFinite(v) ? v : '';
    var t = String(v == null ? '' : v)
      .replace(/\\u2212/g, '-').replace(/[\\s\\u00a0\\u2009\\u202f]/g, '');
    if(/^-?\\d+(?:[.,]\\d+)?$/.test(t)) return Number(t.replace(',', '.'));
    return String(v == null ? '' : v);
  }
  function sheetXml(rows){
    var out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      + '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
      + '<sheetData>'];
    rows.forEach(function(row, ri){
      out.push('<row r="' + (ri + 1) + '">');
      row.forEach(function(v, ci){
        var ref = colName(ci) + (ri + 1), val = cellVal(v);
        if(typeof val === 'number'){
          out.push('<c r="' + ref + '"><v>' + val + '</v></c>');
        } else if(val !== ''){
          out.push('<c r="' + ref + '" t="inlineStr"><is><t xml:space="preserve">'
            + xesc(val) + '</t></is></c>');
        }
      });
      out.push('</row>');
    });
    out.push('</sheetData></worksheet>');
    return out.join('');
  }
  function sheetName(title){
    var s = String(title || 'Лист1').replace(/[\\[\\]:*?\\/\\\\]/g, ' ').trim();
    return s.slice(0, 28) || 'Лист1';
  }
  function fileName(title){
    var s = String(title || 'Выгрузка').replace(/[\\\\/:*?"<>|]/g, '-')
      .replace(/\\s+/g, ' ').trim();
    return s.slice(0, 90) + '.xlsx';
  }

  /* Публичная точка: массив массивов -> .xlsx в загрузки браузера */
  /* Книга из нескольких листов: sheets = [{name, rows}, …].
     Нужна выгрузке раздела «Отток» — там в одном файле уезжают и свод, и
     детализация по организациям, которую на экране не показываем. */
  window.xlsxBook = function(title, sheets){
    sheets = (sheets || []).filter(function(x){ return x && x.rows && x.rows.length; });
    if(!sheets.length) return;
    var types = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
      + '<Default Extension="xml" ContentType="application/xml"/>'
      + '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'];
    var book = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
      + 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'];
    var rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
      + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'];
    var sheetFiles = [];
    sheets.forEach(function(sh, i){
      var n = i + 1;
      types.push('<Override PartName="/xl/worksheets/sheet' + n + '.xml" '
        + 'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>');
      book.push('<sheet name="' + xesc(sheetName(sh.name || ('Лист' + n)))
        + '" sheetId="' + n + '" r:id="rId' + n + '"/>');
      rels.push('<Relationship Id="rId' + n + '" Type="http://schemas.openxmlformats.org'
        + '/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet'
        + n + '.xml"/>');
      sheetFiles.push({name: 'xl/worksheets/sheet' + n + '.xml',
                       data: enc.encode(sheetXml(sh.rows))});
    });
    types.push('</Types>');
    book.push('</sheets></workbook>');
    rels.push('</Relationships>');
    var files = [
      {name: '[Content_Types].xml', data: enc.encode(types.join(''))},
      {name: '_rels/.rels', data: enc.encode(
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        + '</Relationships>')},
      {name: 'xl/workbook.xml', data: enc.encode(book.join(''))},
      {name: 'xl/_rels/workbook.xml.rels', data: enc.encode(rels.join(''))}
    ].concat(sheetFiles);
    var url = URL.createObjectURL(zip(files));
    var a = document.createElement('a');
    a.href = url;
    a.download = fileName(title);
    document.body.appendChild(a);
    a.click();
    setTimeout(function(){ document.body.removeChild(a); URL.revokeObjectURL(url); }, 0);
  };

  /* Один лист — частный случай книги: правила именования и упаковки одни. */
  window.xlsxDownload = function(title, rows){
    window.xlsxBook(title, [{name: sheetName(title), rows: rows}]);
  };

  /* Текст ячейки таблицы: подписи второй строкой (ответственный, «Орг. N»)
     склеиваем через « · », иначе в выгрузке они слипались бы с названием. */
  function cellText(td){
    var c = td.cloneNode(true);
    /* фильтры в шапке таблицы — это управление, а не заголовок: в выгрузке от
       них остался бы список всех вариантов вместо названия колонки */
    Array.prototype.forEach.call(c.querySelectorAll('select,input,button'),
      function(el){ el.remove(); });
    Array.prototype.forEach.call(c.querySelectorAll('div,p,br'), function(el){
      el.parentNode.insertBefore(document.createTextNode(' \\u00b7 '), el);
    });
    return (c.textContent || '').replace(/\\s+/g, ' ')
      .replace(/(\\s*\\u00b7\\s*)+/g, ' \\u00b7 ')
      .replace(/^\\s*\\u00b7\\s*|\\s*\\u00b7\\s*$/g, '').trim();
  }
  function tableRows(t){
    var out = [];
    Array.prototype.forEach.call(t.rows, function(tr){
      if(!tr.cells.length) return;
      out.push(Array.prototype.map.call(tr.cells, cellText));
    });
    return out;
  }
  function tableTitle(t){
    var box = t.closest('.card, .gd-sheet, .section-body, section');
    var h = box ? box.querySelector('h2, h3, h4') : null;
    var name = h ? h.textContent.trim() : 'Таблица';
    var lvl = t.closest('.lvl');
    var who = lvl ? lvl.querySelector('.lvl-name') : null;
    return (who ? who.textContent.trim() + ' — ' : '') + name;
  }
  function exportTable(t){
    /* у интерактивного списка организаций своя выгрузка: в файл уходят ВСЕ
       отобранные фильтром строки, а не видимая страница из пятнадцати */
    var hook = (window.__xlsRows || {})[t.id];
    var rows = hook ? hook() : tableRows(t);
    window.xlsxDownload(tableTitle(t), rows);
  }
  function addButtons(root){
    Array.prototype.forEach.call((root || document).querySelectorAll('table'), function(t){
      if(t.dataset.xlsReady === '1') return;
      /* раздел, помеченный .no-xls, кнопок не получает: там распределения, а
         не списки — выгружать из них в Excel нечего */
      if(t.closest && t.closest('.no-xls')){ t.dataset.xlsReady = '1'; return; }
      t.dataset.xlsReady = '1';
      /* кнопку ставим вплотную к таблице: если таблица завёрнута в контейнер
         прокрутки (и он больше ничего не держит) — перед контейнером, иначе
         перед самой таблицей. Иначе кнопка уезжала бы выше заголовка карточки */
      var host = t, p = t.parentElement;
      if(p && p.children.length === 1
         && (p.classList.contains('tbl-scroll')
             || (p.style && p.style.overflowX === 'auto'))){
        host = p;
      }
      if(!host.parentNode) return;
      var bar = document.createElement('div');
      bar.className = 'xls-bar';
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'xls-btn';
      btn.textContent = 'Экспорт в Excel';
      btn.title = 'Выгрузить таблицу в файл .xlsx';
      btn.addEventListener('click', function(e){
        e.preventDefault();
        e.stopPropagation();
        exportTable(t);
      });
      bar.appendChild(btn);
      /* таблица может назвать своё место для кнопки: у списка организаций это
         строка с целью и поиском — иначе выгрузка занимала бы отдельный ряд */
      var into = t.getAttribute('data-xls-into');
      var slot = into ? document.getElementById(into) : null;
      if(slot){ slot.appendChild(bar); }
      else { host.parentNode.insertBefore(bar, host); }
    });
  }
  window.addPortfolioExports = addButtons;
  addButtons();
  /* уровни переключаются, карточки открываются — таблицы в них те же, но
     разметку двигает скрипт дизайна, поэтому проверяем ещё раз после кликов */
  document.addEventListener('click', function(){ setTimeout(addButtons, 0); });
  window.addEventListener('hashchange', function(){ setTimeout(addButtons, 0); });
})();
</script>
"""


# Переключение уровней. Адрес страницы пишем в hash: тогда работает кнопка «назад»
# браузера и на конкретный уровень можно дать ссылку. Открытый оверлей перед
# переходом закрываем — иначе модалка одного уровня останется поверх другого.
_LVL_JS = """
<script>
function lvlGo(i){
  document.querySelectorAll('dialog.gd[open]').forEach(function(d){ d.close(); });
  document.querySelectorAll('.lvl').forEach(function(el, k){ el.hidden = (k !== i); });
  document.querySelectorAll('.lvl-tab').forEach(function(b){
    b.classList.toggle('on', Number(b.dataset.lvl) === i); });
  if (location.hash !== '#lvl-' + i) location.hash = '#lvl-' + i;
  window.scrollTo({top: 0, behavior: 'instant'});
}
function lvlFromHash(){
  var m = /^#lvl-(\\d+)$/.exec(location.hash || '');
  var i = m ? Number(m[1]) : 0;
  if (!document.getElementById('lvl-' + i)) i = 0;
  document.querySelectorAll('.lvl').forEach(function(el, k){ el.hidden = (k !== i); });
  document.querySelectorAll('.lvl-tab').forEach(function(b){
    b.classList.toggle('on', Number(b.dataset.lvl) === i); });
}
window.addEventListener('hashchange', lvlFromHash);
lvlFromHash();
</script>
"""


# Переключатель списков в разделе «Отток». Панели прячет скрипт, а не разметка:
# в HTML открыты обе, поэтому при вырезанном JS раздел остаётся полным.
_OF_JS = """
<script>
function ofTab(btn, i){
  var w = btn.closest('.of-wrap');
  if(!w) return;
  w.querySelectorAll(':scope > .of-tabs > .of-tab').forEach(function(b, k){
    b.classList.toggle('on', k === i);
    b.setAttribute('aria-selected', k === i ? 'true' : 'false');
  });
  w.querySelectorAll(':scope > .of-pane').forEach(function(p, k){ p.hidden = (k !== i); });
}
function initOutflowTabs(root){
  root.querySelectorAll('.of-wrap').forEach(function(w){
    if(w.querySelectorAll(':scope > .of-tabs > .of-tab').length < 2) return;
    w.classList.add('tabbed');
    w.querySelectorAll(':scope > .of-pane').forEach(function(p, k){ p.hidden = (k !== 0); });
  });
}
initOutflowTabs(document);
</script>
"""


def _goals_line(a: analyze.Analysis) -> str:
    """Сколько организаций и какой эффект нужен под каждую цель отбора.

    Переключатель «Выполнить / +20% / +50%» живёт в шапке таблицы, и до правки
    о существовании двух последних целей читатель узнавал, только открыв
    фильтр. Числа по всем трём целям стоят в шапке раздела: выбор цели — это
    управленческий вопрос, а не настройка таблицы.
    """
    tw = a.to_work
    if tw is None or tw.empty or "need_k" not in tw:
        return ""
    parts = []
    for k, label in ((1.0, "выполнить план"), (1.2, "+20% к плану"),
                     (1.5, "+50% к плану")):
        sel = tw[(tw.need_k > 0) & (tw.need_k <= k)]
        if sel.empty:
            continue
        parts.append(f'<b>{label}</b> — {C.fmt_num(len(sel))} '
                     f'{_plural(len(sel), "организация", "организации", "организаций")}, '
                     f'+{C.fmt_num(sel["impact_fl"].sum())} ФЛ')
    if not parts:
        return ""
    return ('<p class="g-act" style="margin:0 0 10px">Цель отбора выбирается в '
            'шапке таблицы: ' + " · ".join(parts) + '.</p>')


def _no_orgs_note(a: analyze.Analysis, n_all: int = 0,
                  min_fl: float = 0.0) -> str:
    """Почему в разделе нет организаций — вместо пустого места.

    Пустой раздел читается как поломка отчёта, а причин у него три, и две из них
    — нормальная работа. Отличить их по готовому файлу нельзя, поэтому раздел не
    исчезает, а называет причину.

    Первая причина — данных нет: витрина организаций заполняется не каждый
    месяц, и за отсутствующий месяц она отдаёт ноль строк молча (см.
    `bank._check_orgs_month`). Вторая — отбирать нечего: ни один сегмент не
    отстаёт от плана. Третья — кандидаты есть, но эффект каждого меньше
    человека.
    """
    # Порог показа — ЧЕТВЁРТАЯ причина, и раньше её не было: когда кандидаты
    # есть, но все мельче порога, раздел объяснял это «в витрине не нашлось ни
    # одной организации с эффектом от человека», то есть называл причину, к
    # которой отношения не имел. Проверяется первой: это единственный случай,
    # когда числа в карточках и заголовке есть, а таблица пуста.
    if n_all and min_fl > 0:
        return (f'<div class="gd-note" style="margin:8px 0">'
                f'В таблице нет строк, хотя кандидатов {C.fmt_num(n_all)}: все '
                f'они мельче порога показа — {C.fmt_num(min_fl)} ФЛ эффекта. '
                f'Отбор, числа в карточках и покрытие считаются по полному '
                f'набору и порогом не затронуты; чтобы увидеть строки, '
                f'пересоберите отчёт с меньшим значением explorer_min_fl.</div>')
    rs = getattr(a, "ref_stats", None) or {}
    if not bank.ORGS_EMPTY and rs.get("n_detail") and not rs.get("n_ref"):
        # Витрина за месяц есть, но ни одна пара не нашлась в эталонной базе, а
        # кандидаты берутся только из неё. Без этой ветки раздел говорил «не
        # нашлось организаций с эффектом от человека» — то есть обвинял данные,
        # которые как раз на месте.
        why = (f"в витрине организаций {C.fmt_num(rs['n_detail'])} пар «ГОСБ — "
               f"организация», но ни одна из них не нашлась в эталонной базе "
               f"(uzp_dim_mzp_reference_base), а кандидаты к работе берутся только "
               f"из неё. Данные за месяц есть — расходится сопоставление с базой")
        return (f'<div class="gd-note" style="margin:8px 0">'
                f'Организаций в разделе нет. Причина: {why}.</div>')
    if bank.ORGS_EMPTY:
        # строчная первая буква: сообщение встаёт в середину фразы «Причина: …»
        msg = bank.ORGS_EMPTY[0]
        why = C.esc(msg[:1].lower() + msg[1:])
    elif not getattr(a, "seg_gaps", None):
        why = ("ни один сегмент подразделений не отстаёт от плана — закрывать "
               "нечего, и отбор пуст по существу, а не из-за данных")
    else:
        why = ("среди организаций витрины не нашлось ни одной с эффектом от "
               "одного человека: потенциал привлечения пуст, а фактический "
               "отток за три закрытых месяца либо вернулся, либо уже отработан")
    return (f'<div class="gd-note" style="margin:8px 0">'
            f'Организаций в разделе нет. Причина: {why}.</div>')


def _potential_sb(a: analyze.Analysis, ai: str | None = None) -> str:
    """Потенциал по всей сети — сводом по ТБ, без имён организаций.

    На уровне банка раздела не было вовсе: список организаций живёт уровнем
    ниже, и потенциал сети не было видно нигде. Имена здесь по-прежнему не
    нужны — на уровне сети решают, какому банку сколько и чем закрывать, — но
    сами объёмы нужны: сколько организаций отобрано, что они дают, сколько
    закрывают от отклонения и по скольким из них никто не работал.

    Числа — те же, что в карточках ТБ и в отчётах самих ТБ: сводка не
    пересчитывает отбор, а складывает уже принятые решения.
    """
    cards = [c for c in (a.gosb_cards or []) if c.get("n_need")]
    if not cards:
        # раздел остаётся на месте и называет причину — см. _no_orgs_note
        return C.section("Потенциал организаций", _no_orgs_note(a),
                         eyebrow="Чем закрывать отклонение")
    # тот же порядок, что у карточек: худшее выполнение плана сверху
    cards = sorted(cards, key=lambda c: (float(c["exec"] or 0),
                                         -(c["plan"] - c["forecast"])))
    rows, tot = [], {"gap": 0.0, "gap_seg": 0.0, "n": 0, "fl": 0.0,
                     "fot": 0.0, "nw": 0}
    for c in cards:
        gap = c["plan"] - c["forecast"]
        cover = (c["fl_need"] / c["gap_seg"]) if c["gap_seg"] > 0 else None
        tot["gap"] += max(gap, 0.0)
        tot["gap_seg"] += max(float(c["gap_seg"]), 0.0)
        tot["n"] += int(c["n_need"])
        tot["fl"] += float(c["fl_need"])
        tot["fot"] += float(c["fot_need"])
        tot["nw"] += int(c.get("not_worked") or 0)
        rows.append([
            (f'<button type="button" class="pd-link" data-pd-section="sec-{c["lvl"]}-orgs" '
             f'onclick="lvlGo({c["lvl"]})">{C.esc(c["gosb_name"])}</button>'
             if c.get("lvl") is not None else C.esc(c["gosb_name"])),
            C.badge(_pct(c["exec"]), C.status_of(c["exec"])),
            _gap_cell(gap),
            C.fmt_num(c["n_need"]),
            f'+{C.fmt_num(c["fl_need"])}',
            f'{cover * 100:.0f}%' if cover is not None else "—",
            C.fmt_num(c["fot_need"]),
            C.fmt_num(c.get("not_worked") or 0),
        ])
    # знаменатель — отклонение СЕГМЕНТОВ с невыполнением плана, как и в строках:
    # от отклонения области итог давал бы 115% там, где строки дают 80–90%
    cov_tot = (tot["fl"] / tot["gap_seg"] * 100) if tot["gap_seg"] else None
    rows.append([
        "<b>Итого по сети</b>", "", _gap_cell(tot["gap"]),
        f'<b>{C.fmt_num(tot["n"])}</b>', f'<b>+{C.fmt_num(tot["fl"])}</b>',
        f'<b>{cov_tot:.0f}%</b>' if cov_tot is not None else "—",
        f'<b>{C.fmt_num(tot["fot"])}</b>', f'<b>{C.fmt_num(tot["nw"])}</b>',
    ])
    tbl = C.table(["Территориальный банк", "прогноз", "отклонение, ФЛ",
                   "организаций под план", "эффект, ФЛ", "покрытие отклонения",
                   "ФОТ, млн ₽", "без активностей за 3 мес"],
                  rows, num_cols=[2, 3, 4, 5, 6, 7])
    head = (
        f'<h3>Чем закрывается план по сети — {C.fmt_num(tot["n"])} '
        f'{_plural(tot["n"], "организация", "организации", "организаций")} '
        f'на +{C.fmt_num(tot["fl"])} ФЛ</h3>'
        '<p>Чтобы посмотреть потенциал по организациям, нажмите на название ТБ. Откроется раздел «Потенциал организаций».</p>'
    )
    return C.section("Потенциал организаций", C.card(head + tbl), eyebrow="Чем закрывать GAP")


def _orgs(a: analyze.Analysis, ai: str | None = None, idx: int = 0) -> str:
    """Список к отработке: по умолчанию — ровно те, кем закрывается план.

    Отбор считается в Python внутри западающих сегментов каждого ГОСБ, а строке
    проставляется need_k — минимальная цель, при которой организация нужна. Поэтому
    фильтр «Цель» в HTML просто сравнивает need_k с коэффициентом и работает поверх
    остальных фильтров.

    В ФАЙЛ едут не все кандидаты: на проме их около 70 тыс., и хвост организаций по
    одному-два человека давал 20 МБ HTML, не давая ничего для работы. Порог
    `explorer_min_fl` отсекает строки мельче него — ВСЕ, включая нужные под план.

    Порог живёт ТОЛЬКО здесь, в представлении: ни отбор, ни sim, ни карточки ГОСБ от
    него не зависят, и это принципиально. GAP сегмента считается по прогнозу, а не
    по составу кандидатов; убери мелкие организации из отбора — сегменту искусственно
    «не хватит» своих, и включится добор из другого сегмента там, где своих хватало.

    Поэтому заголовок «N организаций закрывают план» считается по полному набору и
    заведомо больше числа показанных строк. Молчать об этом нельзя — расхождение
    подписывается явно.
    """
    min_fl = float(a.explorer_min_fl or 0)
    rows, n_all, n_hidden_plan = [], 0, 0
    for r in a.to_work.itertuples():
        n_all += 1
        if min_fl > 0 and float(r.impact_fl) < min_fl:
            if float(getattr(r, "need_k", 0.0)) > 0:
                n_hidden_plan += 1
            continue
        ins = a.insights.get((int(r.new_gosb_id), int(r.inn)), {})
        reason = ins.get("reason") or r.reason
        if bool(getattr(r, "filler", False)):
            reason = "организация другого сегмента подразделения · " + reason
        rows.append({
            "inn": int(r.inn), "company": (getattr(r, "company_name", "") or "")[:48],
            "lever": r.lever,
            "gosb": (r.gosb_name or "")[:28], "seg": r.seg_name or "—",
            # закреплённый за парой (ГОСБ, организация) сотрудник; прочерк означает,
            # что действующего закрепления в витрине нет — см. bank._merge_manager.
            # isinstance, а не `or ""`: у пары без закрепления в колонке может
            # оказаться NaN, а он проходит проверку на истинность и роняет strip()
            "emp": (r.emp_fio.strip() if isinstance(getattr(r, "emp_fio", None), str)
                    else "") or "—",
            "fl": round(float(r.impact_fl)), "fot": round(float(r.impact_fot_mln), 1),
            "reason": reason, "action": ins.get("action", ""),
            "needk": float(getattr(r, "need_k", 0.0)),
        })
    # фильтр по ГОСБ — в алфавитном порядке, как и карточки со строками матрицы
    gosb_opts = sorted({row["gosb"] for row in rows}, key=analyze._ru_key)
    seg_opts = [s for s in SEG_ORDER if s in {row["seg"] for row in rows}]
    cut = min_fl > 0 and len(rows) < n_all
    if cut:
        progress.done(f"{a.tb_short}: порог списка {min_fl:.0f} ФЛ — в файл не попали "
                      f"{n_all - len(rows)} кандидатов из {n_all}, из них нужных под "
                      f"план {n_hidden_plan}. На отбор, n_need и покрытие порог не "
                      f"влияет — он только про видимость строк")
    all_label = (f"Все с эффектом от {C.fmt_num(min_fl)} ФЛ" if cut
                 else "Все организации")
    # свой id на каждый уровень: в одном документе живут списки всех ТБ, и общий
    # префикс заставил бы скрипт одного уровня править таблицу другого
    explorer = C.orgs_explorer(f"work{idx}", rows, gosb_opts, seg_options=seg_opts,
                               all_label=all_label)
    sim = a.sim
    # именно segs_bad: в segs теперь лежат ВСЕ сегменты ГОСБ, включая выполняющие
    bad_segs = sorted({s["seg"] for c in a.gosb_cards for s in c["segs_bad"]},
                      key=lambda x: SEG_ORDER.index(x) if x in SEG_ORDER else 99)
    n_ret = sum(1 for r in rows if r["lever"] == "Вернуть")
    # Подпись под заголовком — ОДНА фраза: что за список и сколько в нём строк.
    # Раньше здесь висел абзац из пяти оговорок через точку с запятой — правила
    # отбора, порог видимости, скрытые кандидаты, смысл рычага «Вернуть», — и
    # читать его никто не начинал. Всё это никуда не делось, но переехало в
    # свёрнутую подсказку «Как собран список»: объяснение нужно один раз.
    cand = (f'В таблице {C.fmt_num(len(rows))} из {C.fmt_num(n_all)} кандидатов'
            if cut else f'В таблице {C.fmt_num(len(rows))} '
                        f'{_plural(len(rows), "организация", "организации", "организаций")}')
    # хвост не прячем молча: в подсказке сказано, сколько кандидатов есть всего,
    # по какому правилу часть из них не попала в файл и сколько среди скрытых
    # нужных под план — иначе заголовок «N закрывают план» расходился бы с таблицей
    help_html = _gd_help(
        f'<b>Как отобраны.</b> Внутри каждого сегмента с невыполнением плана '
        f'({C.esc(", ".join(bad_segs)) or "—"}) организации берутся по убыванию '
        f'эффекта, пока отклонение сегмента не закрыто. Переключатель «Цель» '
        f'вверху меняет задачу отбора: выполнить план или перевыполнить его.',
        (f'<b>Почему строк меньше, чем кандидатов.</b> Организации с эффектом '
         f'мельче {C.fmt_num(min_fl)} ФЛ в файл не попадают — их тысячи, и отчёт '
         f'стал бы неподъёмным. На сам отбор порог не влияет: заголовок '
         f'«{sim["k"]} '
         + _plural(sim["k"], "организация закрывает", "организации закрывают",
                   "организаций закрывают")
         + f' план» и числа в карточках '
         f'{C.esc(a.unit_label)} считаются по полному набору. Нужных под план '
         f'среди скрытых — {C.fmt_num(n_hidden_plan)}.' if cut else ""),
        (f'<b>Рычаг «Вернуть» — {n_ret} '
         f'{_plural(n_ret, "организация", "организации", "организаций")}.</b> Люди ушли и не '
         f'вернулись, а отток в месяц ухода не отработан. Остальные строки — '
         f'«Привлечь»: организации, которых в портфеле ещё нет.' if n_ret else ""),
        '<b>Фильтры.</b> Рычаг, ГОСБ и сегмент выбираются в шапке таблицы, поиск '
        'идёт по названию, номеру организации, сотруднику и причине.',
        title="Как собран список")
    roll = _units_roll(a)
    head = (f'<h3>Организации из рекомендаций · {sim["k"]}</h3>'
            f'<p class="sub">{cand}.</p>' + _goals_line(a) + help_html)
    ai = (f'Для закрытия отставания от плана нужно отработать рекомендации '
          f'по {roll["k"]} орг. Ожидаемый эффект +{C.fmt_num(roll["fl_need"])} ФЛ. '
          f'Остаток GAP по сегментам — {C.fmt_num(roll["rest"])} ФЛ.'
          if roll["k"] else "")
    # Пустая таблица без объяснения читается как поломка — причину называем
    # той же строкой, что и на уровне банка (см. _no_orgs_note)
    note = _no_orgs_note(a, n_all, min_fl) if not rows else ""
    return C.section("Потенциал организаций",
                     _ai(ai) + C.card(head + note + explorer),
                     eyebrow="Потенциал организаций")


def _flow_cover(a: analyze.Analysis, base: float) -> str:
    """Чем база раздела отличается от портфеля уровня — и насколько.

    Раздел считается по ведомостям (единственная витрина с физлицами), а
    портфель уровня — по витрине метрик. Если ведомости покрывают портфель не
    целиком, проценты раздела нельзя читать как проценты портфеля, а его
    «потеряли совсем» — сравнивать с итогом раздела «Отток». Молчать об этом
    нельзя: в выпуске, собранном на неполных ведомостях, «портфель −0,5%»
    стояло рядом с портфелем в два миллиона.
    """
    pf_base = float((a.pf or {}).get("base") or 0)
    if not base or not pf_base:
        return ""
    cov = base / pf_base
    txt = (f'Охват раздела: <b>{C.fmt_num(base)}</b> пар «ФЛ и '
           f'организация» — это {cov * 100:.0f}% портфеля уровня '
           f'({C.fmt_num(pf_base)} ФЛ за закрытый месяц). Движение считается '
           f'по ведомостям за два последних закрытых месяца, портфель — по '
           f'витрине метрик.')
    if cov < 0.9:
        txt += (' Проценты раздела считаются от его собственной базы, и '
                'сравнивать их с процентами портфеля или с итогом раздела '
                '«Отток» нельзя.')
    cls = "gd-note" if cov >= 0.9 else "g-act"
    return f'<p class="{cls}" style="margin:-6px 0 12px">{txt}</p>'


def _flow_section(a: analyze.Analysis, idx: int = 0) -> str:
    """Куда делись получатели за последний закрытый месяц.

    Отчёт до этого говорил «портфель уменьшился на N» и на этом останавливался.
    Между тем «стало меньше» — это четыре разных события: ФЛ ушёл совсем,
    ушёл в другую организацию, получил меньше порога или остался клиентом, но уже
    не зарплатным. Разговор по каждому свой, и валить их в одно число нельзя.

    Имён и ФИО здесь нет намеренно: раздел отвечает на вопрос «сколько и куда», а
    не «кто именно». Поимённо работают со списком организаций и с оттоком.
    """
    f = a.flow or {}
    if not f.get("base"):
        return ""
    left, came, base = f["left"], f["came"], f["base"]
    net = f["net"]
    sign = "+" if net > 0 else ("−" if net < 0 else "")
    tone = "positive" if net > 0 else ("negative" if net < 0 else "")
    kpis = ('<div class="st-kpis">'
            + _st_tile(f'Было в {C.month_ru(f["m_prev"], "pre")}', C.fmt_num(base),
                       "получали зарплату, ФЛ")
            + _st_tile("Перестали получать", C.fmt_num(left),
                       f'{_st_pct(left / base)} базы', tone="negative")
            + _st_tile("Начали получать", C.fmt_num(came),
                       f'{_st_pct(came / base)} базы', tone="positive")
            + _st_tile("Чистое изменение", f'{sign}{C.fmt_num(abs(net))}',
                       f'{_pct_signed(net / base * 100)} к базе раздела',
                       tone=tone, focus=True)
            + '</div>')
    head = (
        f'<h3>Движение получателей за {C.month_ru(f["m_cur"])}</h3>'
        + kpis
        + _flow_cover(a, base)
        + _gd_help(
            '<b>Получатель — это пара «ФЛ и организация», а не ФЛ.</b> '
            'Совместитель числится в двух организациях сразу, и его переход между '
            'ними виден как уход в одной и приход в другой: иначе портфель '
            'подразделения не сойдётся.',
            '<b>Порог.</b> Получателем считается тот, кому за месяц пришло больше '
            f'{C.fmt_num(queries.SALARY_AMT_MIN)} ₽ зарплатными зачислениями. '
            'Сумма ниже — ФЛ не потерян, но в портфель месяца он не входит.',
            '<b>Зарплатные и незарплатные зачисления.</b> Зарплатой считается '
            'закрытый список видов зачислений. Пенсия, пособие, стипендия, '
            'субсидия зарплатой не считаются: деньги на счёт идут, но получателем '
            'зарплаты ФЛ быть перестал.',
            '<b>«Ушли в другую организацию» и «пришли из другой» не обязаны '
            'совпадать.</b> Первое считается по организации, ОТКУДА ФЛ '
            'ушёл, второе — по той, КУДА пришёл, и это разные события. Расходятся '
            'они по трём причинам: у человека было две работы и он потерял одну '
            '(уход есть, прихода нет); ФЛ добавил вторую работу, не бросив '
            'первую (приход есть, ухода нет); организация по другую сторону '
            'перехода относится к подразделению вне разбора. Разница между этими '
            'числами и есть то, что переток сделал с портфелем уровня — она '
            'названа в выводе под разделом.',
            '<b>Направления перетока есть не у всех.</b> Если ФЛ потерял '
            'одну из двух работ, новой организации у него нет — такой уход в '
            'таблице направлений не появится, хотя в категории «получают '
            'зарплату в другой организации» он есть.',
            '<b>Переток между сегментами.</b> Сегмент берётся по организации — '
            'из того же справочника, что и везде в отчёте. Если ФЛ ушёл в '
            'организацию другого сегмента, по сегменту, откуда он ушёл, это '
            'выглядит снижением, хотя банк клиента не потерял. Одно направление '
            'на человека: когда зарплата пришла от двух новых работодателей, '
            'берётся тот, от кого больше, иначе один переток считался бы дважды.',
            '<b>Месяцы.</b> Сравниваются два последних закрытых месяца целиком. '
            'Текущий месяц не берётся: по нему ведомости ещё не собраны, и любое '
            'сравнение с ним показало бы обвал, которого нет.',
            title="Как считается движение")
    )
    def kinds_panel(title: str, kinds: list, total: float, of_what: str,
                    with_base: bool) -> str:
        items = [(t, n, v) for _c, t, n, v in kinds]
        if not items:
            return ""
        top = max(range(len(items)), key=lambda i: items[i][2])
        tiles = "".join(
            _st_tile(C.esc(t), C.fmt_num(v), C.esc(n),
                     (f'{v / total * 100:.0f}% {of_what}' if total else "—")
                     + (f' · {_pct_signed(v / base * 100)[1:]} портфеля'
                        if with_base and base else ""),
                     focus=(i == top))
            for i, (t, n, v) in enumerate(items))
        return _st_panel(f'{title} · {C.fmt_num(total)} ФЛ',
                         f'<div class="st-tiles">{tiles}</div>')

    left_tbl = kinds_panel("Перестали получать зарплату", f["left_kinds"], left,
                           "ушедших", True)
    came_tbl = kinds_panel("Начали получать зарплату", f["came_kinds"], came,
                           "пришедших", False)
    unit = f.get("unit_label", "ГОСБ")
    urows = _flow_unit_rows(f["units"], f.get("base") or 0)
    unit_tbl = _st_panel(f'Движение по каждому {C.esc(unit)}',
                         _flow_seg_filter(f, idx) + f'<div id="flow-tbl-{idx}">'
                         + _flow_unit_table(urows, unit) + '</div>'
                         + _flow_units_data(f, idx))
    seg_tbl = ""
    segs = f.get("seg_moves") or []
    if segs:
        cross, same = f.get("move_cross", 0), f.get("move_same", 0)
        shown = segs[:8]
        rest = segs[8:]
        moved_all = cross + same
        tiles = [_st_tile(f'{C.esc(x["from"])} → {C.esc(x["to"])}', C.fmt_num(x["fl"]),
                          "внутри своего сегмента" if x["same"] else "в другой сегмент",
                          (f'{x["fl"] / moved_all * 100:.0f}% перетока'
                           if moved_all else "—"),
                          focus=(i == 0))
                 for i, x in enumerate(shown)]
        if rest:
            rest_fl = sum(x["fl"] for x in rest)
            tiles.append(_st_tile(
                f'ещё {len(rest)} '
                + _plural(len(rest), "направление", "направления", "направлений"),
                C.fmt_num(rest_fl), "мелкие направления",
                f'{rest_fl / moved_all * 100:.0f}% перетока' if moved_all else "—"))
        seg_tbl = _st_panel(
            'Переток между сегментами',
            f'<p class="g-act" style="margin:0 0 12px">'
            + (f'Все <b>{C.fmt_num(cross)}</b> ФЛ, перешедших в другую '
               f'организацию, ушли в организацию ДРУГОГО сегмента. ' if not same
               else f'Из {C.fmt_num(cross + same)} ФЛ, перешедших в другую '
                    f'организацию, <b>{C.fmt_num(cross)}</b> ушли в организацию '
                    f'ДРУГОГО сегмента, {C.fmt_num(same)} — внутри своего. ')
            + f'Это и создаёт картину «сегмент просел»: по сегменту, откуда '
              f'ушли, видно снижение, хотя клиент остался в банке — он просто '
              f'считается теперь в другом сегменте.</p>'
            + '<div class="st-tiles">' + "".join(tiles) + '</div>')

    # Раздел собран ПЛАШКАМИ, а не свитком. Столбиком он занимал четыре экрана,
    # и вывод — то, ради чего его читают, — оказывался в самом низу: до него
    # просто не долистывали. Переключатель держит все заголовки с их итогами на
    # виду, так что содержимое раздела видно целиком, ещё до чтения таблиц.
    gone, left, came = f.get("gone", 0), f["left"], f["came"]
    groups = [
        {"title": "Итог месяца",
         # «портфель −0,5%» читалось как изменение портфеля уровня, хотя считано
         # оно по базе раздела — ведомостям за два месяца
         "sub": f'по ведомостям {_pct_signed(net / base * 100) if base else "—"} · '
                f'{"+" if net > 0 else "−"}{C.fmt_num(abs(net))} ФЛ',
         "html": _flow_impact(f)},
        {"title": "Кто перестал и кто начал",
         "sub": f'перестали {C.fmt_num(left)} · из них совсем '
                f'{C.fmt_num(gone)} · начали {C.fmt_num(came)}',
         "html": left_tbl + came_tbl},
    ]
    seg_sum = (f.get("move_cross") or 0) + (f.get("move_same") or 0)
    if seg_tbl or f.get("switched"):
        groups.append({
            "title": "Куда ушли и кто совмещает",
            "sub": (f'перешли в другую организацию {C.fmt_num(seg_sum)} · '
                    f'потеряли одну из двух работ '
                    f'{C.fmt_num(f.get("lost_second", 0))}'),
            "html": seg_tbl + _flow_second_jobs_body(f)})
    hist = f.get("history") or []
    if len(hist) > 1:
        bal = hist[-1]["balance"]
        groups.append({
            "title": "Динамика по месяцам",
            "sub": (f'{len(hist)} '
                    + _plural(len(hist), "месяц", "месяца", "месяцев")
                    + ' · переток за последний '
                    + ('без изменений' if abs(bal) < 0.5 else
                       ("+" if bal > 0 else "−") + C.fmt_num(abs(bal)) + ' ФЛ')),
            "html": _st_panel("Переток по месяцам", _flow_history_block(hist, f))})
    groups.append({
        "title": f"По каждому {unit}",
        "sub": f'{C.fmt_num(len(f["units"]))} '
               f'{_plural(len(f["units"]), "подразделение", "подразделения", "подразделений")}'
               f' в разборе',
        "html": unit_tbl})
    return C.section(
        "Переток ФЛ",
        # Вывод стоит до плашек: он отвечает на вопрос «что это значит для
        # портфеля», а плашки — на «из чего это сложилось». Пока вывод лежал
        # внутри первой плашки, его читали только те, кто её открыл.
        _flow_verdict_body(f) + C.card(head + _outflow_tabs(groups)),
        eyebrow="Движение получателей",
        desc="Портфель уменьшился — но ушли ли люди. Здесь видно, сколько "
             "ФЛ перестали получать зарплату совсем, сколько получают её "
             "уже от другой организации, сколько не дотянули до порога и у "
             "скольких остались только незарплатные выплаты. Отдельно — переток "
             "между сегментами: он выглядит как снижение, хотя клиент остался.")



_FLOW_JS = """
<script>
(function(){
  function esc(x){
    return String(x == null ? '' : x).replace(/[&<>"]/g, function(c){
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
    });
  }
  function num(n){ return Number(n || 0).toLocaleString('ru-RU'); }
  function pc(v, d){ return (v || 0).toFixed(d).replace('.', ','); }
  window.flowSeg = function(idx){
    var sel = document.getElementById('flow-seg-' + idx);
    var box = document.getElementById('flow-tbl-' + idx);
    var data = (window.__FLOWU || {})[String(idx)];
    if(!sel || !box || !data) return;
    var rows = data[sel.value] || [];
    var note = document.getElementById('flow-seg-note-' + idx);
    var total = 0, i;
    for(i = 0; i < rows.length; i++) total += rows[i][1];
    var body = '';
    for(i = 0; i < rows.length; i++){
      var r = rows[i], base = r[1], left = r[2], gone = r[3], came = r[7];
      var net = came - left;
      body += '<tr><td>' + esc(r[0]) + '</td>'
        + '<td class="num">' + num(base) + '<div class="gd-emp">'
        + pc(total ? base / total * 100 : 0, 1) + '% уровня</div></td>'
        + '<td class="num"><b style="color:var(--bad)">' + num(left)
        + '</b><div class="gd-emp">' + pc(base ? left / base * 100 : 0, 1)
        + '% своих</div></td>'
        + '<td class="num">' + num(gone) + '<div class="gd-emp">'
        + pc(left ? gone / left * 100 : 0, 0) + '% ушедших</div></td>'
        + '<td class="num">' + num(r[4]) + '</td>'
        + '<td class="num">' + num(r[5]) + '</td>'
        + '<td class="num">' + num(r[6]) + '</td>'
        + '<td class="num"><b style="color:var(--good)">' + num(came) + '</b></td>'
        + '<td class="num">' + (net ? '<b style="color:'
            + (net > 0 ? 'var(--good)' : 'var(--bad)') + '">'
            + (net > 0 ? '+' : '\u2212') + num(Math.abs(net)) + '</b>' : '0')
        + '</td></tr>';
    }
    var tb = box.querySelector('tbody');
    if(tb) tb.innerHTML = body;
    if(note){
      note.textContent = sel.value === 'all'
        ? 'показаны все сегменты'
        : 'только сегмент ' + sel.value + ': ' + num(total) + ' ФЛ в портфеле';
    }
  };
})();
</script>
"""


def _flow_history_block(hist: list, f: dict) -> str:
    """Динамика перетока по месяцам: таблица, столбики и разбор ряда."""
    rows = []
    for h in hist:
        bal = h["balance"]
        rows.append([
            C.month_ru(h["month"]).capitalize(),
            C.fmt_num(h["base"]),
            f'<b style="color:var(--bad)">{C.fmt_num(h["left"])}</b>',
            C.fmt_num(h["gone"]),
            C.fmt_num(h["moved"]),
            f'<b style="color:var(--good)">{C.fmt_num(h["came"])}</b>',
            (f'<b style="color:{"var(--good)" if bal > 0 else "var(--bad)"}">'
             f'{"+" if bal > 0 else "−"}{C.fmt_num(abs(bal))}</b>' if bal else "0"),
            (f'<b style="color:{"var(--good)" if h["net"] > 0 else "var(--bad)"}">'
             f'{"+" if h["net"] > 0 else "−"}{C.fmt_num(abs(h["net"]))}</b>'
             if h["net"] else "0")])
    tbl = C.table(["Месяц", "было, ФЛ", "перестали", "из них совсем",
                   "в другой организации", "начали", "переток к портфелю",
                   "итого изменение"], rows, num_cols=[1, 2, 3, 4, 5, 6, 7])
    return (_flow_history_read(hist) + _flow_bars(hist) + tbl
            + '<p class="g-act" style="margin:10px 0 0">Переток к портфелю — '
              'пришли из других организаций минус ушли в другие. Это та часть '
              'изменения, где клиент остался в банке и сменил только '
              'работодателя; «из них совсем» — та, где ФЛ перестал '
              'получать зарплату вообще.</p>')


def _flow_bars(hist: list) -> str:
    """Столбики: реальные потери и переток по месяцам, инлайновым SVG."""
    if len(hist) < 2:
        return ""
    w, h, pad = 900, 150, 24
    top = max(max(x["gone"] for x in hist), 1)
    bw = (w - pad * 2) / len(hist)
    bars, labels = [], []
    for i, x in enumerate(hist):
        bh = (x["gone"] / top) * (h - pad * 2)
        bx = pad + i * bw + bw * 0.22
        by = h - pad - bh
        bars.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw * 0.56:.1f}" '
                    f'height="{max(bh, 1):.1f}" rx="3" fill="var(--bad)" '
                    f'opacity="0.8"><title>{C.esc(x["month"])}: потеряли совсем '
                    f'{C.fmt_num(x["gone"])} ФЛ</title></rect>')
        labels.append(f'<text x="{pad + i * bw + bw / 2:.1f}" y="{h - 7}" '
                      f'font-size="10.5" text-anchor="middle" '
                      f'fill="var(--text-2)">{C.esc(x["month"])}</text>')
        labels.append(f'<text x="{pad + i * bw + bw / 2:.1f}" y="{by - 5:.1f}" '
                      f'font-size="10.5" text-anchor="middle" '
                      f'fill="var(--text)">{C.fmt_num(x["gone"])}</text>')
    return (f'<div class="ch-cap">Потеряли совсем, ФЛ в месяц</div>'
            f'<div class="chart"><svg viewBox="0 0 {w} {h}" '
            f'preserveAspectRatio="xMidYMid meet" role="img" '
            f'aria-label="Потери по месяцам">{"".join(bars)}{"".join(labels)}'
            f'</svg></div>')


def _flow_history_read(hist: list) -> str:
    """Что говорит ряд: разбор динамики числами, без общих слов.

    Ряд короткий — три-четыре месяца, — поэтому тренд по нему не считается:
    на таком отрезке любая линия тренда расскажет больше, чем знают данные.
    Зато видно другое и более полезное: где всплеск, куда движется доля
    реальных потерь и в какую сторону работает переток.
    """
    if len(hist) < 2:
        return ""
    last, prev = hist[-1], hist[-2]
    gone = [x["gone"] for x in hist]
    peak = max(hist, key=lambda x: x["gone"])
    rest = [x["gone"] for x in hist if x is not peak]
    avg = sum(rest) / len(rest) if rest else 0
    lines = []
    d = last["gone"] - prev["gone"]
    if d:
        word = "больше" if d > 0 else "меньше"
        lines.append(
            f'В {C.month_ru(last["month"], "pre")} потеряли совсем '
            f'<b>{C.fmt_num(last["gone"])}</b> ФЛ — на '
            f'<b style="color:{"var(--bad)" if d > 0 else "var(--good)"}">'
            f'{C.fmt_num(abs(d))}</b> {word}, чем в '
            f'{C.month_ru(prev["month"], "pre")}.')
    else:
        lines.append(f'Потери совсем держатся на уровне '
                     f'{C.fmt_num(last["gone"])} ФЛ в месяц.')
    if avg and peak["gone"] > avg * 1.5:
        lines.append(
            f'Из ряда выбивается {C.month_ru(peak["month"])}: '
            f'<b>{C.fmt_num(peak["gone"])}</b> против '
            f'{C.fmt_num(avg)} в остальные месяцы — это разовое событие, а не '
            f'уровень. Считать по нему среднее нельзя.')
    bal = [x["balance"] for x in hist]
    neg = [x for x in bal if x < 0]
    if len(neg) == len(bal):
        lines.append(
            f'Переток все {len(bal)} '
            f'{_plural(len(bal), "месяц", "месяца", "месяцев")} работает против '
            f'уровня: люди уходят в другие организации чаще, чем приходят '
            f'оттуда. За последний месяц — <b style="color:var(--bad)">'
            f'{C.fmt_num(abs(bal[-1]))}</b> ФЛ.')
    elif not neg:
        lines.append(f'Переток всё это время работает на уровень: приходят из '
                     f'других организаций чаще, чем уходят.')
    else:
        lines.append(
            f'Переток меняет знак: в {len(neg)} из {len(bal)} '
            f'{_plural(len(bal), "месяца", "месяцев", "месяцев")} он забирал '
            f'людей, в остальные — приносил. Устойчивой утечки в другие '
            f'организации нет.')
    shares = [x["gone_share"] for x in hist if x["gone_share"] is not None]
    if len(shares) > 1 and abs(shares[-1] - shares[0]) >= 0.05:
        up = shares[-1] > shares[0]
        lines.append(
            f'Доля реальных потерь среди ушедших {"выросла" if up else "снизилась"} '
            f'с {shares[0] * 100:.0f}% до {shares[-1] * 100:.0f}%: '
            + ('уходы всё чаще означают потерю клиента, а не перемещение внутри '
               'банка.' if up else 'всё большая часть ушедших остаётся клиентами '
               'банка — это не потеря, а перемещение.'))
    body = "".join(f'<p style="margin:0 0 8px">{x}</p>' for x in lines)
    return ('<div class="card ai" style="margin:0 0 16px">'
            '<div class="ai-head">Что говорит ряд</div>' + body + '</div>')


def _flow_unit_rows(units: list, lvl_base: float) -> list:
    """Строки таблицы подразделений — числами, без разметки.

    Разметку собирает либо Python (первый показ), либо скрипт (после выбора
    сегмента). Числа одни и те же, и считать проценты в двух местах по-разному
    нельзя — поэтому здесь только значения.
    """
    return [[u["name"], u["base"], u["left"], u["gone"], u["moved"],
             u["below"], u["other"], u["came"]] for u in units]


def _flow_unit_table(rows: list, unit: str) -> str:
    """Таблица подразделений с долями: сколько это от уровня и от своих.

    Без долей таблица сравнивает несравнимое: 83 ушедших у крупного ТБ и 83 у
    маленького — это разные события, и видно это только в процентах.
    """
    base_all = sum(r[1] for r in rows) or 1
    out = []
    for name, base, left, gone, moved, below, other, came in rows:
        net = came - left
        out.append([
            C.esc(name),
            f'{C.fmt_num(base)}<div class="gd-emp">'
            f'{base / base_all * 100:.1f}% уровня</div>'.replace(".", ","),
            f'<b style="color:var(--bad)">{C.fmt_num(left)}</b>'
            f'<div class="gd-emp">'
            f'{(left / base * 100 if base else 0):.1f}% своих</div>'.replace(".", ","),
            f'{C.fmt_num(gone)}<div class="gd-emp">'
            f'{(gone / left * 100 if left else 0):.0f}% ушедших</div>',
            C.fmt_num(moved), C.fmt_num(below), C.fmt_num(other),
            f'<b style="color:var(--good)">{C.fmt_num(came)}</b>',
            (f'<b style="color:{"var(--good)" if net > 0 else "var(--bad)"}">'
             f'{"+" if net > 0 else "−"}{C.fmt_num(abs(net))}</b>' if net else "0")])
    return C.table(
        [unit, "было, ФЛ", "перестали", "из них совсем", "в другой организации",
         "ниже порога", "незарплатные", "начали", "чистое изменение"],
        out, num_cols=[1, 2, 3, 4, 5, 6, 7, 8])


def _flow_seg_filter(f: dict, idx: int) -> str:
    """Выбор сегмента над таблицей подразделений.

    Сегмент берётся по организации, от которой ФЛ получал зарплату. Один
    и тот же ГОСБ в разных сегментах ведёт себя по-разному, и общая строка это
    прячет: в РГС могло уйти вдвое больше, чем в ММБ, а в сумме не видно.
    """
    segs = f.get("segs") or []
    if not segs:
        return ""
    opts = '<option value="all">все сегменты</option>' + "".join(
        f'<option value="{C.esc(sg)}">{C.esc(sg)}</option>' for sg in segs)
    return (f'<div class="flow-seg">'
            f'<label for="flow-seg-{idx}">Сегмент</label>'
            f'<select id="flow-seg-{idx}" onchange="flowSeg({idx})">{opts}</select>'
            f'<span class="flow-seg-note" id="flow-seg-note-{idx}">'
            f'показаны все сегменты</span></div>')


def _flow_units_data(f: dict, idx: int) -> str:
    """Числа таблицы по каждому сегменту — данными для переключателя."""
    segs = f.get("segs") or []
    if not segs:
        return ""
    data = {"all": _flow_unit_rows(f.get("units") or [], 0)}
    for sg in segs:
        data[sg] = _flow_unit_rows((f.get("seg_units") or {}).get(sg) or [], 0)
    holder, expr = veil.hide(data, f"d-flow-{idx}")
    return (f'{holder}<script>window.__FLOWU=window.__FLOWU||{{}};'
            f'window.__FLOWU["{idx}"]={expr};</script>')


def _pct_signed(v: float) -> str:
    """Доля со знаком: «−1,4%». Запятая, а не точка — отчёт русский."""
    return f"{v:+.1f}%".replace("-", "−").replace(".", ",")


def _flow_impact(f: dict) -> str:
    """Итог: что каждое событие сделало с портфелем подразделения.

    Слагаемые подобраны так, чтобы их сумма в точности равнялась изменению
    портфеля. Это единственная форма, в которой такой разбор можно читать: если
    строки не сходятся к итогу, спорить будут не о выводах, а о расчёте.

    Переток стоит ОДНОЙ строкой — ушли минус пришли. Разносить его на две
    нельзя: уход в другую организацию и приход из неё по отдельности ничего не
    говорят, а их разница и есть то, что уровень на перетоке потерял или
    выиграл.
    """
    base = f.get("base") or 0
    if not base:
        return ""
    came_kinds = dict((c, v) for c, _t, _n, v in f.get("came_kinds") or [])
    gone = f.get("gone", 0)
    moved, from_other = f.get("moved", 0), came_kinds.get("from_other", 0)
    below, other = f.get("below", 0), f.get("other", 0)
    new = came_kinds.get("new", 0)
    flow = from_other - moved
    rows = [
        ("Зарплаты у нас больше нет", -gone,
         "ни от этой организации, ни от какой-либо другой"),
        ("Переток между организациями", flow,
         f'ушли в другие организации {C.fmt_num(moved)}, пришли из других '
         f'{C.fmt_num(from_other)}'),
        ("Не дотянули до порога", -below,
         "отпуск, больничный, неполный месяц — ФЛ остался"),
        ("Только незарплатные выплаты", -other,
         "клиент остался, но зарплаты среди зачислений больше нет"),
        ("Новые получатели", new, "в прошлом месяце зарплату у нас не получали"),
    ]
    net = f.get("net", 0)
    tiles = []
    for title, val, note in rows:
        if not val:
            continue
        tiles.append(_st_tile(
            C.esc(title), ("+" if val > 0 else "−") + C.fmt_num(abs(val)),
            C.esc(note), f'{_pct_signed(val / base * 100)} к базе раздела',
            tone="positive" if val > 0 else "negative"))
    sign = "+" if net > 0 else ("−" if net < 0 else "")
    tiles.append(_st_tile(
        "Итого изменение по ведомостям", f'{sign}{C.fmt_num(abs(net))}',
        f'было {C.fmt_num(base)} пар «ФЛ и организация», '
        f'стало {C.fmt_num(base + net)}',
        f'{_pct_signed(net / base * 100)} к базе раздела',
        tone="positive" if net > 0 else ("negative" if net < 0 else ""), focus=True))
    return _st_panel(
        'Что сделало с портфелем каждое событие',
        '<p class="g-act" style="margin:0 0 12px">Слагаемые сходятся к итогу: это '
        'одно и то же движение, разложенное по причинам. Переток показан одной '
        'плиткой — ушли минус пришли.</p>'
        + '<div class="st-tiles">' + "".join(tiles) + '</div>')


def _flow_second_jobs_body(f: dict) -> str:
    """Совместители: кто получает зарплату сразу в двух организациях.

    Из-за них «ушли в другую организацию» и «пришли из другой» никогда не
    совпадают, и без этого блока расхождение выглядит ошибкой расчёта. У
    совместителя потеря одной работы — не уход из банка, а появление второй —
    не новый клиент: обе ситуации надо читать иначе, чем обычный переход.
    """
    sw, lost = f.get("switched", 0), f.get("lost_second", 0)
    sw_in, add = f.get("switched_in", 0), f.get("add_second", 0)
    if not (sw or lost or sw_in or add):
        return ""
    tiles = ('<div class="st-tiles">'
             + _st_tile("Сменили работодателя", C.fmt_num(sw),
                        "прежняя работа закончилась, началась новая",
                        f'в «ушли» {C.fmt_num(sw)} · в «пришли» {C.fmt_num(sw_in)}')
             + _st_tile("Потеряли одну из двух работ", C.fmt_num(lost),
                        "вторая осталась, ФЛ и дальше получает у нас зарплату",
                        "только в строке «ушли»")
             + _st_tile("Добавили вторую работу", C.fmt_num(add),
                        "первую не бросили, получают теперь в двух организациях",
                        "только в строке «пришли»")
             + '</div>')

    # арифметика расхождения: читатель вправе проверить её на бумаге
    diff = (sw - sw_in) + (lost - add)
    parts = []
    if lost:
        parts.append(f'{C.fmt_num(lost)} потерянных вторых работ')
    if add:
        parts.append(f'{C.fmt_num(add)} добавленных')
    if sw - sw_in:
        # «где», а не «у которых»: согласуется и с одним переходом, и с десятью
        parts.append(f'{C.fmt_num(abs(sw - sw_in))} '
                     f'{_plural(abs(sw - sw_in), "переход", "перехода", "переходов")}, '
                     f'где вторая сторона — подразделение вне разбора')
    why = (f' Отсюда и расхождение между ними в {C.fmt_num(abs(diff))} '
           f'{_plural(abs(diff), "человека", "человека", "ФЛ")}: '
           + ", ".join(parts) + '.') if diff and parts else ""
    lead = (f'<p class="g-act" style="margin:0 0 12px">Человек может получать '
            f'зарплату сразу в двух организациях. Тогда потеря одной работы — не '
            f'уход из банка, а появление второй — не новый клиент, и в строках '
            f'«ушли» и «пришли» такие случаи стоят рядом с настоящими '
            f'переходами.{why}</p>')
    return _st_panel('Совместители', lead + tiles)


def _flow_verdict_body(f: dict) -> str:
    """Вывод раздела: что переток сделал с портфелем.

    Считается по числам раздела, а не моделью. Вывод здесь арифметический —
    сколько ФЛ уровень отдал и сколько получил, — и отдавать такое LLM
    незачем: она добавит слова, но не точность.

    Главная мысль, ради которой раздел и появился: переток не уменьшает портфель
    БАНКА, но для подразделения и сегмента он настоящий минус, и в отчёте его
    легко принять за потерю клиентов.
    """
    moved = float(f.get("moved") or 0)
    came_other = next((v for c, _t, _n, v in f.get("came_kinds") or []
                       if c == "from_other"), 0.0)
    gone, left, came = f.get("gone", 0), f.get("left", 0), f.get("came", 0)
    bal = came_other - moved
    lines = []
    if moved or came_other:
        lines.append(
            'Переток не уменьшает портфель банка: ФЛ остаётся клиентом, '
            'меняется только организация, которая платит ему зарплату. Но для '
            'подразделения и сегмента это настоящий минус — и именно его легко '
            'принять за потерю клиентов.')
    if not moved and not came_other:
        lines.append(
            f'За месяц организацию никто не сменил: перестали получать зарплату '
            f'<b>{C.fmt_num(left)}</b> '
            f'{_plural(left, "ФЛ", "человека", "ФЛ")}, начали — '
            f'<b>{C.fmt_num(came)}</b>.')
    elif bal > 0:
        lines.append(
            f'За месяц организацию сменили <b>{C.fmt_num(moved)}</b> '
            f'{_plural(moved, "ФЛ", "человека", "ФЛ")}, а пришли из '
            f'других организаций <b>{C.fmt_num(came_other)}</b> — переток '
            f'<b style="color:var(--good)">добавил уровню {C.fmt_num(bal)}</b> '
            f'{_plural(bal, "человека", "человека", "ФЛ")}.')
    elif bal < 0:
        lines.append(
            f'За месяц организацию сменили <b>{C.fmt_num(moved)}</b> '
            f'{_plural(moved, "ФЛ", "человека", "ФЛ")}, а пришли из '
            f'других организаций только <b>{C.fmt_num(came_other)}</b> — переток '
            f'<b style="color:var(--bad)">забрал у уровня {C.fmt_num(abs(bal))}</b> '
            f'{_plural(abs(bal), "человека", "человека", "ФЛ")}. Эти люди '
            f'остались клиентами банка, но зарплату им платит организация за '
            f'пределами уровня.')
    else:
        lines.append(
            f'За месяц организацию сменили <b>{C.fmt_num(moved)}</b> '
            f'{_plural(moved, "ФЛ", "человека", "ФЛ")}, и столько же '
            f'пришло из других организаций — на портфель уровня '
            f'переток не повлиял, но внутри он перераспределил людей между '
            f'подразделениями и сегментами.')
    donor = _flow_donor(f)
    if donor:
        name, out_n, top = donor
        where = (f' (крупнее всего в {C.esc(top[0])} — {C.fmt_num(top[1])})'
                 if top else "")
        lines.append(
            f'Больше всех отдал сегмент <b>{C.esc(name)}</b>: '
            f'<b>{C.fmt_num(out_n)}</b> '
            f'{_plural(out_n, "ФЛ", "человека", "ФЛ")} ушли в '
            f'организации других '
            f'сегментов{where}. По этому сегменту видно снижение на ту же '
            f'величину — хотя банк этих клиентов не терял.')
    if left and gone:
        rest = left - gone
        lines.append(
            f'И главное для разговора о потерях: из <b>{C.fmt_num(left)}</b> '
            f'переставших получать зарплату реальные потери — '
            f'<b style="color:var(--bad)">{C.fmt_num(gone)}</b> '
            f'{_plural(gone, "ФЛ", "человека", "ФЛ")} '
            f'({gone / left * 100:.0f}%). Остальные {C.fmt_num(rest)} остались '
            f'клиентами банка или не дотянули до порога: это другой разговор и '
            f'другая работа.')
    unit = f.get("unit_label", "ГОСБ")
    if gone and left and gone / left >= 0.5:
        lines.append(f'Что делать: больше половины ушедших не получают зарплату '
                     f'нигде — это потери портфеля, разбор по клиентам в разделе '
                     f'«Отток».')
    elif donor:
        lines.append(f'Что делать: снижение в сегменте {C.esc(donor[0])} объясняется '
                     f'переходами, а не потерей клиентов — проверить по вкладке '
                     f'«По каждому {C.esc(unit)}», прежде чем планировать '
                     f'отработку на возврат.')
    else:
        lines.append(f'Что делать: подразделения с наибольшим снижением — во '
                     f'вкладке «По каждому {C.esc(unit)}»; реальные потери '
                     f'разбираются в разделе «Отток».')
    body = "".join(f'<p style="margin:0 0 8px">{x}</p>' for x in lines)
    return ('<div class="card ai">'
            '<div class="ai-head">Вывод</div>' + body + '</div>')


def _flow_donor(f: dict) -> tuple | None:
    """Сегмент, который отдал больше всех, и его главное направление."""
    segs = [x for x in (f.get("seg_moves") or []) if not x["same"]]
    if not segs:
        return None
    out: dict = {}
    for x in segs:
        out[x["from"]] = out.get(x["from"], 0.0) + x["fl"]
    name = max(out, key=lambda k: out[k])
    top = max((x for x in segs if x["from"] == name), key=lambda x: x["fl"], default=None)
    return name, out[name], (top["to"], top["fl"]) if top else None


def _of_seg_var(seg: str, inner: str, first: bool) -> str:
    """Кусок раздела, который зависит от выбранного сегмента.

    Варианты считаются и верстаются заранее, по одному на сегмент, а кнопка
    лишь показывает нужный: вся арифметика свода — доли, покрытие, склонения —
    остаётся в Python. Пересчёт в браузере означал бы вторую копию правил
    отчёта, и однажды эти две копии разошлись бы.
    """
    return (f'<div class="of-seg" data-seg="{C.esc(seg)}"'
            + ('' if first else ' hidden') + f'>{inner}</div>')


def _outflow_filter(o: dict, idx: int) -> str:
    """Фильтр раздела по сегменту и вход в подложку с детализацией до ИНН."""
    segs = o.get("segs") or []
    if len(segs) < 2:
        return ""
    chips = [f'<button type="button" class="of-seg-b on" data-seg="{ALL_SEG}">'
             f'Все сегменты</button>']
    chips += [f'<button type="button" class="of-seg-b" data-seg="{C.esc(x)}">'
              f'{C.esc(x)}</button>' for x in segs]
    # строка-итог по выбранному сегменту: числа посчитаны здесь, не в скрипте
    lines = [_of_seg_var(ALL_SEG, _outflow_sum(o, "по всем сегментам"), True)]
    for x in segs:
        d = (o.get("by_seg") or {}).get(x) or {}
        lines.append(_of_seg_var(x, _outflow_sum(d, f'сегмент {x}'), False))
    return (
        f'<div class="of-flt" data-lvl="{idx}">'
        f'<span class="of-flt-l">Сегмент для свода и списков:</span>'
        f'<span class="of-chips">{"".join(chips)}</span>'
        f'<button type="button" class="of-detail" onclick="ofXls(this)" '
        f'title="Книга из двух листов: свод по причинам и построчная '
        f'детализация по организациям">'
        f'Выгрузить в Excel: свод и детализация</button>'
        f'</div><div class="of-flt-sum">{"".join(lines)}</div>')


def _outflow_sum(d: dict, who: str) -> str:
    """Одна строка итога: сколько организаций и потерь в выбранном срезе."""
    analytics = d.get("analytics") or {}
    if analytics.get("available"):
        return (f'<span>{C.esc(who)}: B2B <b>{C.fmt_num(analytics["b2b"])}</b> ФЛ · '
                f'B2C <b>{C.fmt_num(analytics["b2c"])}</b> ФЛ · год к году '
                + outflow_view.delta(analytics["change"]) + '</span>')
    n = int(d.get("n_all") or 0)
    if not n:
        return f'<span>{C.esc(who)}: организаций с потерями нет.</span>'
    return (
        f'<span>{C.esc(who)}: <b>{C.fmt_num(n)}</b> '
        + _plural(n, "организация", "организации", "организаций")
        + f' · невозвращённый отток <b class="bad">{C.fmt_num(d.get("tot_kept") or 0)}</b> ФЛ'
        + (f' · обещали вернуть и не вернули {C.fmt_num(d.get("n_promised") or 0)}'
           if d.get("n_promised") else "")
        + (f' · отработаны без результата {C.fmt_num(d.get("n_worked") or 0)}'
           if d.get("n_worked") else "")
        + '</span>')


def _outflow_detail_data(a: analyze.Analysis, idx: int, key: str = "") -> str:
    """Состав подложки — данными для скрипта, а не разметкой.

    Организаций с потерями на уровне сотни, и разворачивать каждую строкой
    таблицы незачем: построчный разбор до организации — работа в Excel, а не
    чтение с экрана. Поэтому в документ едет компактный массив, а книгу собирает
    `ofXls` в момент выгрузки — тем же приёмом, что и раскрытие ячейки
    матрицы (см. `_cell_data`), только на экран этот массив не попадает: его
    единственный потребитель — отдельный лист книги Excel.
    """
    o = a.outflow or {}
    rows = o.get("detail") or []
    if not rows:
        return ""
    cur = (a.dates or {}).get("label", "")
    payload = {
        "n_all": int(o.get("n_all") or 0),
        # сколько организаций с потерями в каждом сегменте ВСЕГО: подложка
        # показывает только крупнейшие, и без этого числа часть принимали бы
        # за целое
        "seg_n": {k: int(v.get("n_all") or 0)
                  for k, v in (o.get("by_seg") or {}).items()},
        "unit": a.unit_label,
        "rows": [[r["name"], str(r["inn"]), r["unit"], r.get("seg", ""),
                  round(r["gone"]), round(r["ret"]), round(r["kept"]),
                  ", ".join(r["months"][:4]),
                  r.get("out_reason", "") or "",
                  _promise_text(r, cur),
                  r.get("emp", "") or "",
                  round((r.get("move") or {}).get("fl", 0)),
                  _move_text(r.get("move"))] for r in rows],
    }
    # key — у карточки ГОСБ: её данные лежат рядом с данными уровня, не поверх
    holder, expr = veil.hide(payload, f"d-out-{key}" if key else f"d-out-{idx}")
    return (f'{holder}<script>window.__OFD=window.__OFD||{{}};'
            f'window.__OFD["{key or f"lvl-{idx}"}"]={expr};</script>')


def _move_text(mv: dict | None) -> str:
    """Куда ушли люди — одной строкой для выгрузки: ИНН и сколько ФЛ."""
    if not mv or not mv.get("to"):
        return ""
    out = "; ".join(f'{x["inn"]}' + (f' ({x["name"]})' if x["name"] else "")
                    + f' — {x["fl"]:.0f} ФЛ' for x in mv["to"])
    if mv.get("n_to", 0) > len(mv["to"]):
        out += f'; и ещё {mv["n_to"] - len(mv["to"])}'
    return out


def _promise_text(r: dict, cur_label: str) -> str:
    """Что обещали по клиенту — одной строкой, без разметки: едет в подложку."""
    p = r.get("promise") or {}
    if not p:
        return ""
    qty, month = p.get("qty"), p.get("month")
    parts = []
    if qty:
        parts.append(f"обещали вернуть {qty:.0f} ФЛ")
    else:
        parts.append("обещали вернуть")
    if month:
        parts.append(f"срок {month}")
    return " · ".join(parts)


def _move_chip(mv: dict | None, month: str = "") -> str:
    """Метка «переток» у строки организации.

    Отток говорит, что людей стало меньше. Переток отвечает на следующий
    вопрос — ушли ли они из банка или просто получают зарплату в другой
    организации: разговор с клиентом в этих случаях разный. Поэтому метка
    стоит прямо в строке, а куда именно ушли — в подсказке и в выгрузке.
    """
    if not mv or not mv.get("to"):
        return ""
    where = "; ".join(
        f'{x["name"] or "Орг."} ({x["inn"]}) — {x["fl"]:.0f} ФЛ'
        for x in mv["to"])
    more = (f'; и ещё {mv["n_to"] - len(mv["to"])} '
            if mv.get("n_to", 0) > len(mv["to"]) else "")
    when = f' за {C.month_ru(month)}' if month else ""
    tip = (f'Люди этой организации стали получать зарплату в других '
           f'организациях{when}: {where}{more}. Полный список — в выгрузке.')
    return (f'<span class="mv-chip"{_HID.title(tip)}>переток '
            f'{C.fmt_num(mv["fl"])} ФЛ →</span>')


def _outflow_funnel(o: dict) -> str:
    """Три числа воронки оттока над списками: где именно теряем управляемость.

    Раздел читают, чтобы решить, с чего начать разговор, а итоги групп лежали в
    подписях плашек — их видно только после выбора плашки. Здесь они стоят
    рядом, одной строкой, и каждое названо тем, что оно значит для работы:
    невыполненная договорённость, отработка без результата и потери, по которым
    причина вообще не зафиксирована.
    """
    tot = float(o.get("tot_kept") or 0)
    if not tot:
        return ""
    no_reason = max(0.0, tot - float(o.get("reason_known_kept") or 0))
    items = [
        (f'{C.fmt_num(o.get("n_promised") or 0)} орг',
         f'{C.fmt_num(o.get("kept_promised") or 0)} ФЛ',
         "обещали вернуть получателей — возврата нет", "bad"),
        (f'{C.fmt_num(o.get("n_worked") or 0)} орг',
         f'{C.fmt_num(o.get("kept_worked") or 0)} ФЛ',
         "отработаны, результата нет", "warn"),
        (f'{no_reason / tot * 100:.0f}%',
         f'{C.fmt_num(no_reason)} ФЛ',
         "потерь без зафиксированной причины ухода", "warn"),
    ]
    cells = "".join(
        f'<div class="of-kpi {st}"><b>{v}</b><span>{sub}</span>'
        f'<i>{C.esc(lbl)}</i></div>'
        for v, sub, lbl, st in items)
    return f'<div class="of-kpis">{cells}</div>'


def _outflow_moves(a: analyze.Analysis) -> str:
    """Сколько из потерь — переток внутри банка, а не уход клиента.

    Блок «Отток» говорит, сколько людей потеряли. Но «перестал получать зарплату
    здесь» и «перестал получать зарплату у нас» — разные события, и разговор с
    клиентом по ним разный: в первом случае ФЛ остался клиентом банка,
    просто платит ему другая организация. До сих пор это было видно только в
    отдельном разделе «Переток ФЛ» и редкой меткой в строке; здесь — числом,
    рядом с самими потерями.

    ОКНА РАЗНЫЕ, И ЭТО НАЗВАНО ВСЛУХ. Отток считается за три закрытых месяца, а
    переток — за последнюю пару: ведомости дают пару «откуда → куда» только для
    соседних месяцев. Поэтому число перетока меньше оттока по построению, и
    вычитать одно из другого нельзя. Без этой оговорки строка читалась бы как
    «остальное — невозвращённый отток», что неправда.
    """
    f = a.flow or {}
    left = float(f.get("left") or 0)
    if not left:
        return ""
    moved = float(f.get("moved") or 0)
    gone = float(f.get("gone") or 0)
    if not moved and not gone:
        return ""
    n_org = len(a.moves or {})
    share = (moved / left * 100) if left else 0.0
    org_txt = (f' Организаций, от которых люди ушли в другие организации, — '
               f'{C.fmt_num(n_org)}; полный список с номерами организаций и '
               f'направлением ухода — в выгрузке.' if n_org else "")
    return (
        f'<div class="of-mv">'
        f'<b>Переток внутри банка.</b> За {C.esc(C.month_ru(f.get("m_cur", "")))} '
        f'зарплату здесь перестали получать {C.fmt_num(left)} ФЛ. Из них '
        f'<b style="color:var(--accent)">{C.fmt_num(moved)}</b> '
        f'({share:.0f}%) стали получать её в другой организации — клиентами '
        f'банка они остались, и это не потеря портфеля банка, хотя для '
        f'подразделения и сегмента это настоящий минус. Не получают зарплату '
        f'нигде — <b style="color:var(--bad)">{C.fmt_num(gone)}</b>.{org_txt}'
        f'<i>Переток считается за последнюю пару закрытых месяцев, а отток выше — '
        f'за три: числа из разных окон, и вычитать одно из другого нельзя.</i>'
        f'</div>')


def _outflow_section(a: analyze.Analysis, ai: str | None = None,
                     idx: int = 0, embed: str = "") -> str:
    """Раздел «Отток»: два списка по результату отработки.

    Остальной отчёт смотрит вперёд — кого брать в работу, чтобы закрыть план. Этот
    раздел смотрит назад: люди уже ушли, и вопрос в том, чем закончилась работа по
    ним. Отсюда и деление на два списка:

      «обещали вернуться, но не вернулись» — договорённость зафиксирована в задаче,
      а возврата нет: есть предмет разговора с клиентом и с исполнителем;
      «отработали, но без результата» — работа велась, обещаний не давали, не
      вернулся никто: вопрос не к исполнению, а к самому подходу.

    Порядок колонок повторяет вопрос: кто ушёл → сколько → когда → чем закончилось.
    """
    o = a.outflow or {}
    analytics = o.get("analytics") or {}
    if not o.get("rows") and not analytics:
        return ""
    unit = a.unit_label
    head = (
        f'<h3>Работа с клиентами B2B, которые ещё не вернули получателей</h3>'
        f'<p class="sub" style="font-size:15px;margin:-4px 0 10px">'
        f'Период: {C.esc((a.dates or {}).get("out_label", "три закрытых месяца"))}. '
        f'У {C.fmt_num(o.get("n_all", 0))} клиентов B2B ещё не вернулись '
        f'<b>{C.fmt_num(o.get("tot_kept", 0))}</b> получателей. '
        f'Это остаток на дату сборки, который ещё можно вернуть.</p>'
        + _outflow_funnel(o)
        + _outflow_moves(a)
        + _gd_help(
            '<b>Что за списки.</b> Все — про один и тот же отток за три закрытых '
            'месяца, но отвечают на разные вопросы. «Вернулись» — кого вернули: '
            'люди ушли в окне отчёта и снова получают зарплату у нас; возврат '
            'берётся из витрины возвратов, а не из задач, поэтому в списке есть и '
            'клиенты, по которым работа не видна. «Обещали вернуться» — там, где '
            'договорённость о возврате была зафиксирована, а возврата нет. '
            '«Отработали без результата» — там, где по клиенту велась работа в месяцы '
            'ухода, обещаний не давали и не вернулся никто. Сколько задач было и '
            'сколько из них именно по оттоку, видно в строке таблицы.',
            '<b>Откуда известно про обещание.</b> Из задачи по оттоку: в её '
            'чек-листе есть пункты «Ожидаемый возврат получателей» и «Ожидаемый '
            'месяц возврата», а если чек-лист не заполнен — из прямой формулировки '
            'в комментарии сотрудника («сотрудники вернутся в августе»). Ответы '
            '«нет» и «пункт не актуален» обещанием не считаются.',
            '<b>Когда обещание считается невыполненным.</b> Названо число — '
            'вернулось меньше обещанного. Названо без числа — не вернулся никто. '
            'Возврат берётся из витрины возвратов, а не со слов.',
            '<b>Метка «переток» в строке.</b> Значит, что люди этой '
            'организации стали получать зарплату в ДРУГОЙ организации — то '
            'есть банк их не потерял, и разговор с клиентом здесь другой. '
            'Подсказка при наведении называет, куда именно и сколько ФЛ, '
            'а полный список с номерами организаций уходит в выгрузку. '
            'Считается по ведомостям за последнюю пару закрытых месяцев, а '
            'окно оттока — три месяца: поэтому метка есть не у каждой строки, '
            'и её число меньше оттока.',
            '<b>Почему клиент может не попасть ни в один список.</b> Часть людей '
            'вернулась — результат есть, пусть и неполный; либо месяц ухода старше '
            'окна, за которое мы видим работу по клиентам, и сказать о ней нечего.',
            '<b>Причина ухода.</b> Берётся из пункта «Причина оттока» в чек-листе '
            'задачи — то есть так, как её назвал сотрудник, — а если чек-лист не '
            'заполнен, распознаётся по формулировке в комментарии. Свод по причинам '
            'считается по всем организациям уровня, поэтому под ним стоит покрытие: '
            'у скольких организаций причина вообще зафиксирована.',
            title="Как собраны эти списки")
    ) if o.get("rows") else ""
    # Три плашки одного переключателя: сначала общая картина («из-за чего уходят»),
    # затем два разреза по результату работы. Свод стоит первым и открыт по
    # умолчанию: он отвечает на вопрос раздела целиком, а списки — точечно.
    groups = []
    # Свод причин зависит от выбранного сегмента, поэтому он собирается
    # вариантами: по уровню целиком и по каждому сегменту отдельно.
    segs = o.get("segs") or []
    summary = _outflow_reasons(o)
    if summary:
        if len(segs) >= 2:
            parts = [_of_seg_var(ALL_SEG, summary, True)]
            for sname in segs:
                d = dict((o.get("by_seg") or {}).get(sname) or {})
                parts.append(_of_seg_var(sname, _outflow_reasons(d)
                                         or '<p class="g-act">У этого сегмента '
                                            'причины ухода в задачах не '
                                            'зафиксированы.</p>', False))
            summary = "".join(parts)
        # контейнер нужен выгрузке: по нему она находит таблицу свода именно
        # выбранного сегмента, а не строку итога под фильтром
        summary = f'<div class="of-reasons">{summary}</div>'
        groups.append({"title": "Общий свод по причинам оттока",
                       "sub": _reasons_tab_sub(o), "html": summary})
    # Вторая плашка — обратный срез: не «где не получилось», а кого вернули.
    # Стоит перед списками потерь намеренно: возврат — это результат работы, и
    # разговор о нём начинается с того, что получилось.
    if o.get("top_returned"):
        n_ret = int(o.get("n_returned") or 0)
        groups.append({
            "title": "Вернулись",
            "sub": (f'{C.fmt_num(n_ret)} '
                    f'{_plural(n_ret, "клиент", "клиента", "клиентов")} · возврат '
                    f'{C.fmt_num(o.get("ret_returned") or 0)} ФЛ'),
            "html": _returned_group(o["top_returned"], unit, o)})
    for rows_src, title, lead, kind, n_all, kept_all in (
        (o.get("top_promised") or [], "Обещали вернуться, но не вернулись",
         "Договорённость о возврате зафиксирована в задаче по оттоку, а люди "
         "не вернулись. Предмет разговора — и с клиентом, и с исполнителем.",
         "promise", int(o.get("n_promised") or 0),
         float(o.get("kept_promised") or 0)),
        (o.get("top_worked") or [], "Отработали, но без результата",
         "Работа в месяцы ухода велась, возврат никто не обещал, и не вернулся "
         "никто. Вопрос к подходу, а не к исполнению договорённости.",
         "worked", int(o.get("n_worked") or 0),
         float(o.get("kept_worked") or 0)),
    ):
        if not rows_src:
            continue
        # В подписи плашки — ИТОГ группы, а показанное число строк названо топом.
        # Раньше стояло «15 клиентов · потери 2 225 ФЛ»: это длина таблицы, а
        # не размер проблемы, и раздел выглядел в пятнадцать раз спокойнее.
        n, kept = len(rows_src), sum(r["kept"] for r in rows_src)
        n_all, kept_all = max(n_all, n), max(kept_all, kept)
        sub = (f'{C.fmt_num(n_all)} '
               f'{_plural(n_all, "клиент", "клиента", "клиентов")} · потери '
               f'{C.fmt_num(kept_all)} ФЛ')
        if n_all > n:
            sub += f' · в таблице топ-{n} на {C.fmt_num(kept)} ФЛ'
        groups.append({"title": title, "sub": sub,
                       "html": _outflow_group(rows_src, unit, title, lead, kind,
                                              (a.dates or {}).get("label", ""),
                                              n_all, kept_all,
                                              (a.flow or {}).get("m_cur", ""))})
    body = (
        outflow_view.leader(analytics, unit)
        + outflow_view.overview(analytics) + outflow_view.segments(analytics)
        + outflow_view.concentration(analytics) + outflow_view.tasks(analytics)
        + _ai(ai) + C.card(head + _outflow_filter(o, idx) + _outflow_tabs(groups))
        + _outflow_detail_data(a, idx, embed))
    # карточка ГОСБ: тот же блок без обёртки раздела — заголовок даёт вкладка
    if embed:
        return body
    return C.section(
        "Отток", body,
        eyebrow="Масштаб оттока и работа по возврату",
        desc="Фокусы руководителя (рейтинг Т-2, топ-5 потерь, закономерности), общий "
             "отток и динамика год к году, сегменты B2B и 1–2 получателя, концентрация "
             "по ведомствам, отраслям и подразделениям, покрытие задачами по всем ролям.")


def _outflow_tabs(groups: list) -> str:
    """Плашки раздела «Отток» — переключателем, а не одним свитком.

    Столбиком вторая таблица оказывалась за экраном первой на пятнадцать строк, и
    до неё просто не долистывали. Переключатель держит все заголовки с их итогами
    на виду: видно, из чего состоит раздел, ещё до чтения таблиц.

    Скрывает лишние панели САМ СКРИПТ (см. _OF_JS), в разметке открыты все. Без JS
    страница вернётся к прежнему виду — таблицы подряд, — а не потеряет две трети
    раздела. По той же причине печать показывает все панели: см. ux-fix.css.
    """
    if not groups:
        return ""
    panes = "".join(f'<div class="of-pane" role="tabpanel">{g["html"]}</div>'
                    for g in groups)
    if len(groups) < 2:
        return f'<div class="of-wrap">{panes}</div>'
    tabs = "".join(
        f'<button type="button" class="of-tab{" on" if i == 0 else ""}" role="tab" '
        f'aria-selected="{"true" if i == 0 else "false"}" onclick="ofTab(this,{i})">'
        f'<span class="of-tab-t">{C.esc(g["title"])}</span>'
        f'<span class="of-tab-n">{C.esc(g["sub"])}</span></button>'
        for i, g in enumerate(groups))
    # Число плашек зависит от того, что нашлось в данных уровня, поэтому оно
    # называется словом, а не подставляется цифрой: «Раздел собран из 4 плашек»
    # в отчёте правления читается как недоделанный шаблон.
    n = len(groups)
    words = {3: "трёх", 4: "четырёх", 5: "пяти", 6: "шести"}.get(n)
    lead = ('<p class="sub" style="font-size:14px;margin:0 0 10px">'
            f'Раздел собран из {words} плашек — выберите нужную.</p>' if words else
            '<p class="sub" style="font-size:14px;margin:0 0 10px">'
            'Потери разнесены по двум спискам — выберите нужный.</p>')
    return (f'<div class="of-wrap">{lead}'
            f'<div class="of-tabs" role="tablist">{tabs}</div>{panes}</div>')


def _outflow_reasons(o: dict) -> str:
    """Свод по причинам ухода: из-за чего именно потеряли портфель.

    Первая плашка раздела: отвечает на первый вопрос к нему — «из-за чего уходят»,
    — и считается по ВСЕМ организациям уровня, а не по пятнадцати показанным в
    списках. Рядом с итогом всегда стоит покрытие: причина известна не у всех, и
    без этой оговорки долю «смены банка» примут за долю от всех потерь.

    Колонки групп («обещали вернуться», «отработали без результата») делают свод
    разрезом самих списков: видно не только, из-за чего уходят, но и чем при этой
    причине заканчивается работа.
    """
    if o.get("analytics"):
        summary = outflow_view.reasons(o["analytics"])
        if o.get("reasons"):
            legacy = {k: v for k, v in o.items() if k != "analytics"}
            summary += ('<details class="oa-cases"><summary>Результат работы по причинам '
                        'в списках клиентов</summary>' + _outflow_reasons(legacy) + '</details>')
        return summary
    rows_src = o.get("reasons") or []
    if not rows_src:
        return ""
    known_kept = float(o.get("reason_known_kept") or 0)
    cov = (known_kept / o["tot_kept"] * 100) if o.get("tot_kept") else 0
    rows = []
    for g in rows_src:
        rows.append([
            C.esc(g["reason"]),
            C.fmt_num(g["n"]),
            f'<b style="color:var(--bad)">−{C.fmt_num(g["kept"])}</b>',
            f'{g["share"] * 100:.0f}%',
            (f'{g["n_promise"]} орг · −{C.fmt_num(g["kept_promise"])}'
             if g["n_promise"] else "—"),
            (f'{g["n_worked"]} орг · −{C.fmt_num(g["kept_worked"])}'
             if g["n_worked"] else "—"),
        ])
    note = (f'<p class="g-act" style="margin:0 0 10px">'
            f'Причина ухода зафиксирована в задачах у '
            f'<b>{C.fmt_num(o.get("reason_known_n", 0))}</b> из '
            f'{C.fmt_num(o.get("n_all", 0))} организаций — это <b>{cov:.0f}%</b> '
            f'невозвращённого оттока уровня. Доли в таблице считаются от этой части, '
            f'а не от всех потерь.</p>')
    return ('<h4 style="margin-top:22px">Из-за чего уходят — свод по причинам</h4>'
            + note
            + C.table(["Причина ухода", "организаций", "потери, ФЛ", "доля потерь",
                       "обещали вернуться", "отработали без результата"],
                      rows, num_cols=[1, 2, 3]))


def _reasons_tab_sub(o: dict) -> str:
    """Подпись плашки свода: сколько причин и какую долю потерь они объясняют."""
    if o.get("analytics"):
        data = o["analytics"]
        return f'B2B · {C.fmt_num(data.get("b2b", 0))} ФЛ · сравнение год к году'
    rows = o.get("reasons") or []
    cov = (float(o.get("reason_known_kept") or 0) / o["tot_kept"] * 100
           if o.get("tot_kept") else 0)
    n = len([g for g in rows if not g.get("tail")])
    return (f'{n} {_plural(n, "причина", "причины", "причин")} · объясняют '
            f'{cov:.0f}% потерь')


def _promise_cell(r: dict, cur_label: str) -> str:
    """Что именно обещали по этому клиенту и сдвинулся ли срок.

    Число обещанных получателей стоит первым: с ним разговор предметный. Срок
    помечается как прошедший, если названный месяц уже закрыт, — это и есть повод
    вернуться к клиенту сейчас, а не «когда-нибудь».
    """
    p = r.get("promise") or {}
    parts = []
    qty = p.get("qty")
    if qty:
        parts.append(f'обещали вернуть <b>{C.fmt_num(qty)}</b> ФЛ')
    else:
        parts.append("обещали вернуть получателей")
    month = str(p.get("month") or "")
    if month:
        past = _month_passed(month, cur_label)
        col = "var(--bad)" if past else "var(--text-2)"
        parts.append(f'<span style="color:{col}">срок {C.esc(month)}'
                     f'{" — прошёл" if past else ""}</span>')
    if r.get("ret"):
        parts.append(f'вернулись {C.fmt_num(r["ret"])}')
    src = str(p.get("src") or "")
    if src:
        parts.append(f'<span style="color:var(--text-2)">{C.esc(src)}</span>')
    return " · ".join(parts)


def _month_passed(month: str, cur_label: str) -> bool:
    """Месяц «MM.YYYY» уже закончился относительно прогнозного месяца отчёта."""
    def key(m):
        try:
            mm, yy = str(m).split(".")
            return (int(yy), int(mm))
        except (ValueError, AttributeError):
            return None
    a, b = key(month), key(cur_label)
    return bool(a and b and a < b)


def _outflow_group(rows_src: list, unit: str, title: str, lead: str,
                   kind: str = "worked", cur_label: str = "",
                   n_all: int = 0, kept_all: float = 0.0,
                   move_month: str = "") -> str:
    """Одна группа раздела «Отток»: заголовок, пояснение и таблица клиентов.

    Последняя колонка зависит от группы и отвечает на её собственный вопрос: в
    группе обещаний — что именно обещали и когда, в группе отработки — сколько
    было задач и чем они закончились. Одна общая колонка на оба списка была бы
    наполовину пустой в каждом.

    Вывода по комментариям в таблице нет: он занимал половину ширины строки текстом
    разной длины, из-за чего числа — а таблица про них — расползались по вертикали.
    Разбор комментариев остался там, где его читают целиком: в тексте под разделом
    и в карточке ГОСБ у каждой организации.
    """
    if not rows_src:
        return ""
    has_emp = any(r["emp"] for r in rows_src)
    is_promise = kind == "promise"
    # атрибут сегмента на строке — по нему фильтр прячет лишние
    attrs: list[str] = []
    has_work = is_promise or any(r["tasks"] for r in rows_src)
    tot = sum(r["kept"] for r in rows_src)
    rows = []
    for r in rows_src:
        when = ", ".join(r["months"][:3]) + (f" и ещё {len(r['months']) - 3}"
                                             if len(r["months"]) > 3 else "")
        work = ""
        if is_promise:
            work = _promise_cell(r, cur_label)
        elif has_work:
            if r["worked"]:
                work = (f'<span style="color:var(--good)">задача закрыта</span> · '
                        f'всего {r["tasks"]}, по оттоку {r["out_tasks"]}')
            else:
                work = (f'<span style="color:var(--warn)">в работе, результат '
                        f'не достигнут</span> · всего {r["tasks"]}')
        # причина ухода — второй строкой в той же колонке: рядом с тем, чем
        # закончилась работа, она и читается. Отдельной колонкой таблица из шести
        # столбцов стала бы семистолбцовой и поехала бы по ширине
        if r.get("out_reason"):
            work += (f'<div class="gd-emp">причина: {C.esc(r["out_reason"])}</div>'
                     if work else
                     f'<span class="gd-emp">причина: {C.esc(r["out_reason"])}</span>')
        # закрепление живёт на грейне (ГОСБ, организация): на уровне банка его
        # в строке нет, и писать «закрепления нет» было бы неправдой — там просто
        # другой разрез. Отсутствие закрепления называем только там, где оно видно
        if r["emp"]:
            who = f' · {_HID.text(r["emp"])}'
        elif has_emp:
            who = ' · <span style="color:var(--warn)">закрепления нет</span>'
        else:
            who = ""
        row = [
            f'{_HID.text(r["name"])}{_move_chip(r.get("move"), move_month)}'
            f'<div class="gd-emp">{C.esc(r["unit"])}{who}</div>',
            C.fmt_num(r["gone"]),
            C.fmt_num(r["ret"]) if r["ret"] else "—",
            f'<b style="color:var(--bad)">−{C.fmt_num(r["kept"])}</b>',
            C.esc(when) or "—",
        ]
        if has_work:
            row.append(work)
        rows.append(row)
        attrs.append(f' data-seg="{C.esc(r.get("seg", ""))}"')
    cols = [f"Организация · {unit}" + (" · ответственный" if has_emp else ""),
            "отток", "возврат", "потери", "период оттока"]
    if has_work:
        cols.append("что обещали" if is_promise else "отработка")
    # Заголовок называет ИТОГ группы, а не длину таблицы: список обрезан по
    # крупнейшим, и «15 клиентов» вместо «341» занижало проблему в разы.
    n_all = max(int(n_all or 0), len(rows))
    kept_all = max(float(kept_all or 0), tot)
    cap = (f'{C.esc(title)} — {C.fmt_num(n_all)} '
           f'{_plural(n_all, "клиент", "клиента", "клиентов")} на '
           f'{C.fmt_num(kept_all)} ФЛ')
    if n_all > len(rows):
        cap += (f'<span class="gd-note" style="display:block;font-weight:400">'
                f'в таблице — топ-{len(rows)} по размеру потерь на '
                f'{C.fmt_num(tot)} ФЛ; полный список уходит в выгрузку</span>')
    return (
        f'<h4 style="margin-top:22px">{cap}</h4>'
        f'<p class="g-act" style="margin:0 0 10px">{C.esc(lead)}</p>'
        + C.table(cols, rows, num_cols=[1, 2, 3], row_attrs=attrs)
    )


def _returned_group(rows_src: list, unit: str, o: dict) -> str:
    """Список вернувшихся клиентов — поимённо, с долей возврата.

    Отдельная таблица, а не колонка в списках потерь: там разговор о том, где не
    сработало, и возврат в них виден только как «вернулось меньше обещанного».
    Здесь обратный вопрос — сколько людей вернули и по каким клиентам, — и
    порядок строк задаёт именно возврат, а не потери.

    Возврат берётся из витрины возвратов, а не из задач. Поэтому в списке есть
    клиенты, по которым работа не видна: часть людей возвращается сама, и
    приписывать этот возврат отработке было бы неправдой. О клиентах без задач
    отчёт молчит — пустая ячейка, без утверждений.
    """
    if not rows_src:
        return ""
    has_emp = any(r["emp"] for r in rows_src)
    n_all = int(o.get("n_returned") or len(rows_src))
    n_full = int(o.get("n_ret_full") or 0)
    ret_full = float(o.get("ret_full") or 0)
    n_task = int(o.get("n_ret_task") or 0)
    shown = sum(r["ret"] for r in rows_src)
    rows, attrs = [], []
    for r in rows_src:
        when = ", ".join(r["months"][:3]) + (f" и ещё {len(r['months']) - 3}"
                                             if len(r["months"]) > 3 else "")
        share = (r["ret"] / r["gone"] * 100) if r["gone"] else 0
        if r["kept"] <= 0:
            kept_cell = '<span style="color:var(--good)">вернулись все</span>'
        else:
            kept_cell = f'<b style="color:var(--bad)">−{C.fmt_num(r["kept"])}</b>'
        p = r.get("promise") or {}
        if p.get("qty"):
            work = (f'обещали вернуть {C.fmt_num(p["qty"])} ФЛ · '
                    + ('<span style="color:var(--good)">обещание выполнено</span>'
                       if r["ret"] + 0.5 >= p["qty"] else
                       '<span style="color:var(--warn)">вернулось меньше '
                       'обещанного</span>'))
        elif p:
            work = 'обещали вернуть получателей'
        elif r["out_success"]:
            work = '<span style="color:var(--good)">задача по оттоку закрыта</span>'
        elif r["tasks"]:
            work = f'задачи в месяцы ухода: {r["tasks"]}'
        else:
            work = "—"
        if r.get("out_reason"):
            work += f'<div class="gd-emp">причина ухода: {C.esc(r["out_reason"])}</div>'
        if r["emp"]:
            who = f' · {_HID.text(r["emp"])}'
        elif has_emp:
            who = ' · <span style="color:var(--warn)">закрепления нет</span>'
        else:
            who = ""
        rows.append([
            f'{_HID.text(r["name"])}<div class="gd-emp">{C.esc(r["unit"])}{who}</div>',
            C.fmt_num(r["gone"]),
            f'<b style="color:var(--good)">{C.fmt_num(r["ret"])}</b>',
            f'{share:.0f}%',
            kept_cell,
            C.esc(when) or "—",
            work,
        ])
        attrs.append(f' data-seg="{C.esc(r.get("seg", ""))}"')
    cols = [f"Организация · {unit}" + (" · ответственный" if has_emp else ""),
            "отток", "возврат", "доля возврата", "осталось потерь",
            "период оттока", "чем сопровождался возврат"]
    # «Полностью вернулись 0 клиентов» — предложение ни о чём: когда таких нет,
    # его просто не пишем, а не печатаем ноль
    full = (f'Полностью вернулись {C.fmt_num(n_full)} '
            f'{_plural(n_full, "клиент", "клиента", "клиентов")} '
            f'({C.fmt_num(ret_full)} ФЛ). ' if n_full else "")
    lead = (f'Возврат — это люди, которые ушли в окне отчёта и снова получают '
            f'зарплату у нас; он считается по витрине возвратов, а не по задачам. '
            f'{full}По {C.fmt_num(n_task)} '
            f'{_plural(n_task, "клиенту", "клиентам", "клиентам")} в месяцы ухода '
            f'велись задачи.')
    tail = (f'<p class="sub" style="font-size:13px;margin:10px 0 0">В таблице '
            f'{len(rows)} {_plural(len(rows), "клиент", "клиента", "клиентов")} '
            f'из {C.fmt_num(n_all)} — на них {C.fmt_num(shown)} ФЛ возврата из '
            f'{C.fmt_num(o.get("ret_returned") or 0)}.</p>'
            if n_all > len(rows) else "")
    return (
        f'<h4 style="margin-top:22px">Кого вернули — возврат '
        f'{C.fmt_num(o.get("ret_returned") or 0)} ФЛ по {C.fmt_num(n_all)} '
        f'{_plural(n_all, "клиенту", "клиентам", "клиентам")}</h4>'
        f'<p class="g-act" style="margin:0 0 10px">{lead}</p>'
        + C.table(cols, rows, num_cols=[1, 2, 3, 4], row_attrs=attrs) + tail
    )


def _log_llm_stats(a: analyze.Analysis) -> None:
    s = a.llm_stats or {}
    if not s:
        return
    capped = s.get("capped", 0)
    tail = (f" · не влезло в бюджет ({s.get('max_calls')} выз.) → правила: {capped}"
            if capped else "")
    progress.done(
        f"Аудит отработки: пул {s.get('pool',0)} пар (эффект ≥ {s.get('min_impact',0):g}) · "
        f"чек-лист {s.get('checklist',0)} · ключевые слова {s.get('keyword',0)} · "
        f"без текста {s.get('no_text',0)} · LLM {s.get('llm',0)} "
        f"(батчей {s.get('batches',0)} по {s.get('batch')}) · фолбэк {s.get('fallback',0)}{tail}"
    )
    progress.done(
        f"Из них не требуют действий сейчас: влиять нечем {s.get('no_influence',0)} · "
        f"назван будущий срок {s.get('deadline',0)}"
    )


def _ai(text: str | None) -> str:
    """Вывод LLM карточкой в конце своего раздела.

    Раньше все выводы жили одним блоком «Что делать — резюме» в конце страницы, и
    читателю приходилось возвращаться к цифрам. Теперь вывод стоит там, где стоят
    данные, к которым он относится.
    """
    if not text or not str(text).strip():
        return ""
    return C.card('<div class="ai-head">Вывод</div>'
                  + _hide_org_nums(C.narrative_html(str(text))), cls="ai")


# «Орг. 1001471770» в готовой разметке вывода. Шесть знаков и больше, чтобы под
# правило не попали «Орг. 1» из служебных формулировок и годы.
_ORG_NUM = re.compile(r"Орг\.\s?(\d{6,})")


def _hide_org_nums(html: str) -> str:
    """Убрать номера организаций из текста вывода в закодированный массив.

    Вывод пишет модель, и организации она называет так, как они названы в
    отчёте. Там, где имя человека заменено номером (ИП, КФХ — см.
    `anonymize.org_label`), в прозу попадает номер клиента, и он оказывается в
    разметке открытым текстом — мимо `veil.Hidden`, которым закрыты списки и
    таблицы.

    Подменяется ТОЛЬКО сам номер, остальной текст вывода остаётся в разметке:
    прятать абзац целиком незачем, а без скрипта из фразы пропадёт одно число,
    а не весь вывод.
    """
    return _ORG_NUM.sub(lambda m: _HID.text(f"Орг. {m.group(1)}"), html)


def _plural(n: int, one: str, few: str, many: str) -> str:
    """Склонение существительного при числе: 21 организация, 22 организации,
    25 организаций. Отчёт читает правление — «21 организаций» в нём быть не должно."""
    a, b = abs(int(n)) % 100, abs(int(n)) % 10
    if 10 < a < 20:
        return many
    if b == 1:
        return one
    if 1 < b < 5:
        return few
    return many


def _col(exec_pct):
    return {"good": "var(--good)", "warn": "var(--warn)", "bad": "var(--bad)"}[C.status_of(exec_pct)]


def _pct(exec_pct) -> str:
    """Выполнение плана строкой — вместе с `_col` и `C.status_of`.

    В приграничных долях процента печатаем десятую. Округление до целого
    перебрасывает число через границу цвета: 99.6% превращались в «100%» рядом с
    жёлтым, 94.7% — в «95%» рядом с красным, и цвет выглядел ошибкой расчёта.
    Так же давно устроены ячейки матрицы и бейджи сегментов.
    """
    p = (exec_pct or 0) * 100
    if (99.5 <= p < 100) or (94.5 <= p < 95):
        # округление отбрасываем вниз: 99.96% округлились бы в «100.0%» и снова
        # встали бы рядом с жёлтым, ради чего вся эта ветка и написана
        return f"{math.floor(p * 10) / 10:.1f}%".replace(".", ",")
    return f"{p:.1f}%".replace(".", ",")
