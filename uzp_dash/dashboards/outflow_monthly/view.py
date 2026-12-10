"""Три месяца оттока в одном самостоятельном отчёте."""
from collections import defaultdict
from datetime import date
from html import escape
from pathlib import Path

import pandas as pd

from ...anonymize import STRICT_SEGMENTS, org_label
from ...db import KerberosTicketError, read_sql
from ...registry import dashboard
from ...render import veil
from ...render.components import month_ru
from ... import config, progress
from ..tb_health import outflows as O, reason_quality
from ..tb_health.compact import compact_report

# Положительный возврат по предыдущей когорте ИНН. Строка с пустыми
# ключами сохраняет дату доступного среза, даже если в нём все возвраты нулевые.
PRIOR_RETURNS = """
SELECT report_dt,
       CASE WHEN return_qty > 0 THEN gosb_id END AS gosb,
       CASE WHEN return_qty > 0 THEN inn END AS org
FROM {schema}.uzp_data_outflow_return_detail
WHERE report_dt IN (:p1, :p2, :p3)
GROUP BY 1, 2, 3
"""


def num(x):
    return "—" if x is None else f"{x:,.0f}".replace(",", " ")


def pct(n, d):
    return f"{100*n/d:.1f}%".replace(".", ",") if d and n is not None else "—"


def table(headers, rows):
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in row)
                   + "</tr>" for row in rows)
    if not body:
        body = f'<tr><td colspan="{len(headers)}">Нет организаций в выборке</td></tr>'
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def group(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return groups


def volume(rows, field="gone"):
    return sum(r[field] for r in rows)


def pair(rows, field="gone"):
    return f'{num(len({r["inn"] for r in rows}))} / {num(volume(rows, field))}'


def top(rows, field, inn_labels=None):
    grouped = group(rows, "inn")
    ranked = sorted(grouped.items(), key=lambda item: (-volume(item[1], field), item[0]))
    items = []
    for inn, part in ranked[:5]:
        lead = max(part, key=lambda r: r[field])
        name = org_label(lead["company_name"], inn, lead["seg"] in STRICT_SEGMENTS)
        units = sorted({r["gosb_name"] for r in part})
        unit_text = escape(", ".join(units))
        if len(units) > 1:
            location = (f'<details><summary>ГОСБ · {len(units)}</summary>'
                        f'<div>{unit_text}</div></details>')
        else:
            location = f'<small>{unit_text}</small>'
        identifier = f'<small>ИНН {inn_labels.text(inn)}</small>' if inn_labels is not None else ""
        items.append(f'<tr><td><strong>{escape(name)}</strong>{identifier}{location}</td>'
                     f'<td>{num(volume(part, field))}</td></tr>')
    if not items:
        return '<p>Нет организаций в выборке</p>'
    return ('<table class="client-top"><thead><tr><th>Организация / ГОСБ</th>'
            '<th>ФЛ</th></tr></thead><tbody>' + "".join(items) + "</tbody></table>")


def bar(value, total, color):
    width = min(100, 100 * value / total) if total and value is not None else 0
    return f'<div aria-hidden="true" class="track {color}"><i style="width:{width:.2f}%"></i></div>'


def overview(rows, previous, available):
    metrics, goals = [], []
    for label, kind, target in (("Общий отток", None, None), ("B2B", "B2B", O.RETURN_TARGET),
                                 ("1–2 получателя", "B2C", O.RETURN_TARGET_B2C)):
        part = [r for r in rows if kind is None or r["kind"] == kind]
        old = [r for r in previous if kind is None or r["kind"] == kind]
        gone = volume(part)
        delta = O.change(gone, volume(old) if available else None)["percent"]
        change = "—" if delta is None else f"{delta:+.1f}%".replace(".", ",")
        tone = "" if not delta else ("good" if delta < 0 else "bad")
        metrics.append(f'<div class="metric"><h3>{label} · ФЛ</h3><strong>{num(gone)}</strong>'
                       f'<b class="{tone}" title="К тому же месяцу прошлого года">{change}</b></div>')
        if target:
            returned = volume(part, "returned") if returns_known(part) else None
            color = "green" if returned is not None and returned >= target * gone else "amber"
            goals.append(f'<div class="goal"><b>{label}</b><b>{pct(returned,gone)} / {target:.0%}</b></div>'
                         + bar(returned, target * gone, color))
    return "".join(metrics) + '<div class="goals"><h3>Возврат / план</h3>' + "".join(goals) + '</div>'


def segment_buttons(rows, names):
    by_segment = group([r for r in rows if r["kind"] == "B2B"], "seg")
    buttons = []
    for index, name in enumerate(names):
        part = by_segment.get(name, [])
        color = ""
        if returns_known(part):
            color = "good" if volume(part, "returned") >= O.RETURN_TARGET * volume(part) else "bad"
        buttons.append(f'<button type="button" class="{color}" data-segment="{index}" '
                       f'aria-pressed="{str(index == 0).lower()}">{escape(name or "Все")}</button>')
    return '<div class="badges">' + "".join(buttons) + "</div>"


def export_clients(month, rows, field, minimum=0, limit=None):
    ranked = sorted(group(rows, "inn").items(), key=lambda item: (-volume(item[1], field), item[0]))
    result = []
    for inn, part in ranked[:limit]:
        if volume(part, field) < minimum:
            break
        lead = max(part, key=lambda r: r[field])
        known = returns_known(part)
        result.append([month.strftime("%Y-%m"), str(inn), org_label(lead["company_name"], inn, lead["seg"] in STRICT_SEGMENTS),
                       ", ".join(sorted({r["seg"] for r in part})), ", ".join(sorted({r["gosb_name"] for r in part})),
                       volume(part), volume(part, "returned") if known else None, volume(part, "kept") if known else None])
    return result


def returns_known(rows):
    return bool(rows) and all(O._truth(r["return_source"]) for r in rows)


def quality_rows(rows, category):
    return [r for r in rows if any(t["quality"] == category for t in r["out_task_list"])]


def roles_table(rows, known):
    by_role = defaultdict(list)
    worked = defaultdict(list)
    aliases = {"НО": "НО/НУ", "НУ": "НО/НУ", "НО/НУ": "НО/НУ",
               "ЗУПР РБ": "ЗУПР", "ЗУПР": "ЗУПР", "РН": "РН"}
    for r in rows:
        role_tasks = defaultdict(list)
        for task in r["out_task_list"]:
            raw = O._text(task.get("role_code"), "Роль не указана")
            key = " ".join(raw.upper().split()).replace(" /", "/").replace("/ ", "/")
            role_tasks[aliases.get(key, raw)].append(task)
        for name, tasks in role_tasks.items():
            by_role[name].append(r)
            if any(closed(t) for t in tasks):
                worked[name].append(r)
    mass = {"РН по Сервису", "СЗП", "МЗП"}
    required = {"РН", "НО/НУ", "ЗУПР"}
    leads = required | {"ДУ", "УПР", "ЗАМУПР", "ЗАМПРЕД", "ИД"}
    present = set(by_role)
    boxes, buttons = [], []
    for label, selected in (("Все", present | required), ("Массовые", mass & present),
                            ("Руководители", (leads & present) | required)):
        items = []
        for role in sorted(selected):
            part = by_role[role]
            returned = volume(part, "returned") if known else None
            items.append((O.ROLE_LABEL.get(role, role), num(volume(part)), num(volume(worked[role])),
                          num(returned), pct(returned, volume(part))))
        active = label == "Все"
        buttons.append(f'<button type="button" data-role="{label}" aria-pressed="{str(active).lower()}">{label}</button>')
        boxes.append(f'<div data-group="{label}"{"" if active else " hidden"}>'
                     + table(("Роль", "Выст. ФЛ", "Отраб.", "Вернули", "%"), items) + "</div>")
    return ('<div class="roles"><header><h3>Эффективность роли</h3><div>' + "".join(buttons)
            + "</div></header>" + "".join(boxes) + "</div>")


def closed(task):
    return O._truth(task.get("is_task_closed")) or O._truth(task.get("is_task_closed_success"))


def funnel(rows, known, compact=False):
    covered = [r for r in rows if r["out_tasks"]]
    worked = [r for r in covered if any(closed(t) for t in r["out_task_list"])]
    stages = [("Для отработки", rows, "gone"), ("Выставлено", covered, "gone"),
              ("Отработано", worked, "gone"), ("Возвращено из выставленных", covered, "returned")]
    if not compact:
        stages.append(("Возвращено всего", rows, "returned"))
    result = ['<h3>Покрытие задачами <small>ЮЛ / ФЛ</small></h3>']
    for i, (label, part, field) in enumerate(stages):
        subset = [r for r in part if r[field] > 0]
        ok = field != "returned" or known
        result.append(f'<div class="stage"><span>{label}</span><b>{pair(subset, field) if ok else "—"}</b>'
                      + bar(volume(subset, field) if ok else None, volume(rows),
                            "green" if compact else ("blue" if i == 0 else "amber")) + "</div>")
    return "".join(result)


def reason_block(rows, known):
    reasons = group([r for r in rows if r["reason_known"]], "reason")
    base = sum(volume(p) for p in reasons.values())
    breakdown = [(reason, pct(volume(part), base), pct(volume(part, "returned"), volume(part)) if known else "—")
                 for reason, part in sorted(reasons.items(), key=lambda x: -volume(x[1]))]
    more = ('<details><summary>Остальные причины</summary>' + table(("Причина", "Доля", "Возврат"), breakdown[3:])
            + "</details>") if len(breakdown) > 3 else ""
    return ('<div class="reasons"><h3>Причины</h3>' + table(("Причина", "Доля ФЛ", "Возврат"), breakdown[:3])
            + more + f'<small>Без причины — {num(volume(rows)-base)} ФЛ</small></div>')


def operations(rows, tasks_ok):
    known = returns_known(rows)
    if not tasks_ok:
        return '<p>Срез задач недоступен.</p>'
    promise = quality_rows(rows, reason_quality.PROMISED)
    missing = [r for r in promise if r["kept"] > 0]
    confirmed = quality_rows(rows, reason_quality.CONFIRMED)
    returned = [r for r in promise if r["returned"]]
    quality = [("К возврату", pair(promise)), ("Вернулись", pair(returned, "returned") if known else "—"),
               ("%", pct(volume(returned,"returned"),volume(promise)) if known else "—"),
               ("Осталось", pair(missing,"kept") if known else "—")]
    quality_grid = "".join(f"<div><small>{title}</small><b>{value}</b></div>" for title,value in quality)
    return (funnel(rows, known) + reason_block(rows, known)
            + '<h3>Качество работы с задачами</h3>'
            + f'<strong class="quality">{pair(missing,"kept") if known else "—"}</strong>'
            + '<small>ЮЛ / ФЛ · обещали вернуть, но не вернули</small>'
            + f'<div class="quality-grid">{quality_grid}</div>'
            + '<details><summary>Возврат в подтверждённом оттоке</summary>'
            + (pair([r for r in confirmed if r["returned"]], "returned") if known else "—")
            + ' ЮЛ / ФЛ</details>' + roles_table(rows, known))


def focus(index, rows, previous, comparable, tasks_ok, prior, bank_id, inn_labels):
    known = returns_known(rows)
    segments = O._segments(rows, previous, comparable, known)["B2B"]["rows"]
    if index < 2:
        items = []
        for seg in segments:
            if seg["total"]:
                continue
            delta = seg["change"]["percent"]
            change = "—" if delta is None else f"{delta:+.1f}%".replace(".", ",")
            items.append((seg["name"], num(seg["gone"]), change, pct(seg["returned"], seg["gone"]),
                          num(seg["gone"]-seg["returned"]) if known else "—"))
        grid = table(("Сегмент", "Ушло", "Г/г", "Возврат", "Потери"), items)
    if index == 0:
        covered = {r["inn"] for r in rows if r["out_tasks"]}
        worked = {r["inn"] for r in rows if any(closed(t) for t in r["out_task_list"])}
        concentration = []
        for card in O._cards(rows, bank_id):
            if card["items"]:
                first = card["items"][0]
                concentration.append((card["title"], first["name"], num(first["gone"]), pct(first["gone"], card["total"])))
        return ((funnel(rows, known, compact=True) + f'<p class="callout">Фокус · Отработано <b>{pct(len(worked),len(covered))}</b> выставленных ЮЛ.</p>' if tasks_ok else "<p>Срез задач недоступен.</p>")
                + "<h3>Отток B2B по сегментам</h3>" + grid + "<h3>Концентрация</h3>"
                + table(("Разрез", "Лидер", "ФЛ", "Доля"), concentration)
                + "<details><summary>Топ-5 ИНН по оттоку B2B</summary>"
                + top(rows, "gone", inn_labels) + "</details>")
    promise = quality_rows(rows, reason_quality.PROMISED)
    outstanding = [r for r in promise if r["kept"]]
    headline = (f'<h3>Качество работы с задачами</h3><strong class="quality">{pair(outstanding,"kept")}</strong><small>ЮЛ / ФЛ · обещали вернуть, но не вернули</small>'
                if known and tasks_ok else "<p>Для оценки обещаний нужны срезы задач и возвратов.</p>")
    if index == 1:
        return headline + "<h3>Отток и возврат по сегментам</h3>" + grid + (reason_block(rows, known) if tasks_ok else "") + "<details><summary>Кого вернуть в первую очередь</summary>" + (top(outstanding, "kept") if tasks_ok and known else "—") + "</details>"
    repeat = [r for r in rows if (r["old_gosb_id"],r["inn"]) in (prior or set())]
    return (headline + (roles_table(rows, known) if tasks_ok else "") + "<h3>Топ-5 · обещали, но не вернули</h3>"
            + (top(outstanding, "kept") if tasks_ok and known else "—")
            + "<h3>Топ-5 · новый отток у организаций с возвратом по прошлому месяцу</h3>"
            + (top(repeat, "gone") if prior is not None else "<p>Нет среза возвратов за предыдущий месяц.</p>"))


def bank_views(records, source, prior, names, bank_id, inn_labels):
    dates = source.dates["out_months"]
    by_date = group(records, "report_dt")
    screens = [[], [], []]
    books = [[[], [], []] for _ in names]
    for i, (month, old) in enumerate(zip(dates, source.dates["out_prev_months"])):
        rows, prev = by_date[month], by_date[old]
        current_segments, previous_segments = group(rows, "seg"), group(prev, "seg")
        comparable = old in source.available
        prev_month = (pd.Period(month, "M")-1).end_time.date()
        earlier = prior.get(prev_month)
        variants = [[], [], []]
        for n, segment in enumerate(names):
            current = rows if segment is None else current_segments[segment]
            last_year = prev if segment is None else previous_segments[segment]
            b2b = [r for r in current if r["kind"] == "B2B"]
            if month in source.available:
                contents = (overview(current, last_year, comparable), operations(b2b, source.tasks_ok),
                            focus(i, b2b, last_year, comparable, source.tasks_ok, earlier, bank_id, inn_labels))
                books[n][0].extend(export_clients(month, current, "gone", minimum=30))
                if source.tasks_ok and returns_known(b2b):
                    pending = [r for r in quality_rows(b2b, reason_quality.PROMISED) if r["kept"]]
                    books[n][1].extend(export_clients(month, pending, "kept", limit=5))
                if earlier is not None:
                    repeat = [r for r in b2b if (r["old_gosb_id"], r["inn"]) in earlier]
                    books[n][2].extend(export_clients(month, repeat, "gone", limit=5))
            else:
                contents = ["<p>Нет среза оттока за месяц.</p>"] * 3
            for parts, body in zip(variants, contents):
                parts.append(f'<div class="segment-body" data-series="{n}"{"" if n==0 else " hidden"}>{body}</div>')
        title = month_ru(month.strftime("%m.%Y")).capitalize()
        badge = ("Отчётный", "Т−1", "Т−2")[i]
        for idx, parts in enumerate(variants):
            buttons = segment_buttons(rows, names) if idx == 0 else ""
            screens[idx].append(f'<article><header><h2>{title}</h2><span class="period">{badge}</span></header>'
                                + "".join(parts) + buttons + "</article>")
    return screens, books


def render(source, prior, demo=False):
    records, _ = O._records(source, None)
    dates = source.dates["out_months"]
    names = [None] + sorted({r["seg"] for r in records})
    by_bank = group(records, "tb_id")
    bank_names = {key: part[0]["tb_name"] for key, part in by_bank.items()}
    banks = [None] + sorted(by_bank, key=lambda key: (bank_names[key], key))
    screens = [[], [], []]
    books = []
    inn_labels = veil.Hidden("concentration-inn")
    for index, bank_id in enumerate(banks):
        bank_records = records if bank_id is None else by_bank[bank_id]
        cards, workbook = bank_views(bank_records, source, prior, names, bank_id, inn_labels)
        books.append(workbook)
        for screen, articles in zip(screens, cards):
            hidden = " hidden" if index else ""
            screen.append(f'<div class="bank-panels" data-bank="{index}"{hidden}>'
                          + "".join(articles) + "</div>")
    bank_options = "".join(f'<option value="{i}">{escape(bank_names.get(key, "Все ТБ"))}</option>'
                           for i, key in enumerate(banks))
    options = "".join(f'<option value="{i}">{escape(name or "Все сегменты")}</option>' for i,name in enumerate(names))
    holder, expression = veil.hide(books, "monthly-export")
    writer = (Path(veil.__file__).with_name("xlsx.js.txt")).read_text(encoding="utf-8")
    labels = ("Объёмы и возврат", "Работа с задачами", "Фокусы руководителя")
    order = (0, 2, 1)
    links = "".join(f'<a href="#screen-{i}">{labels[i]}</a>' for i in order)
    panels = "".join(f'<section id="screen-{i}" aria-label="{labels[i]}">{"".join(screens[i])}</section>'
                     for i in order)
    template = Path(__file__).with_name("layout.html").read_text(encoding="utf-8")
    return (template.replace("{{css}}", Path(__file__).with_name("slides.css").read_text(encoding="utf-8")).replace("{{nav}}", links).replace("{{sample}}", " · Тестовые данные" if demo else "")
            .replace("{{dates}}", " / ".join(month_ru(m.strftime("%m.%Y")).split()[0] for m in dates) + f" {dates[0].year}" if dates[0].year == dates[-1].year else " / ".join(month_ru(m.strftime("%m.%Y")) for m in dates)).replace("{{banks}}", bank_options).replace("{{options}}", options).replace("{{export-data}}", holder + veil.DECODER + inn_labels.script())
            .replace("{{book}}", expression).replace("{{writer}}", writer).replace("{{panels}}", panels))


@dashboard("outflow_monthly")
def build(ctx):
    today = date.today()
    closed_month = (pd.Period(today, "M") - 1).end_time.date()
    source = O.load(ctx.engine, {"ref_closed": closed_month, "ref_funnel": today}, set())
    if source.error or not source.dates:
        raise ValueError(source.error or "Нет закрытых месяцев оттока")
    months = [(pd.Period(m, "M")-1).end_time.date() for m in source.dates["out_months"]]
    prior = defaultdict(set)
    try:
        history = read_sql(ctx.engine, PRIOR_RETURNS, dict(zip(("p1","p2","p3"), months)))
        for row in history.itertuples(index=False):
            clients = prior[pd.Timestamp(row.report_dt).date()]
            if pd.notna(row.org) and pd.notna(row.gosb):
                clients.add((int(row.gosb), int(row.org)))
    except KerberosTicketError:
        raise
    except Exception as err:
        progress.warn(f"Не удалось прочитать предыдущие возвраты: {err}")
    html = render(source, prior, demo=config.CONTOUR == "open")
    return compact_report(html, "Зарплатные проекты · Отток по месяцам")
