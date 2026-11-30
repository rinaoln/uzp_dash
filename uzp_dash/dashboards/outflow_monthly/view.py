"""Три месяца оттока в одном самостоятельном отчёте."""
from collections import defaultdict
from datetime import date
from html import escape
from pathlib import Path

import pandas as pd

from ...anonymize import STRICT_SEGMENTS, org_label
from ...db import KerberosTicketError, read_sql
from ...registry import dashboard
from ...render.components import month_ru
from ... import config, progress
from ..tb_health import outflows as O, reason_quality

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


def top(rows, field):
    grouped = group(rows, "inn")
    ranked = sorted(grouped.items(), key=lambda item: (-volume(item[1], field), item[0]))
    items = []
    for inn, part in ranked[:5]:
        lead = max(part, key=lambda r: r[field])
        name = org_label(lead["company_name"], inn, lead["seg"] in STRICT_SEGMENTS)
        units = ", ".join(sorted({r["gosb_name"] for r in part}))
        items.append((name, units, num(volume(part, field))))
    return table(("Организация", "ГОСБ", "ФЛ"), items)


def overview(rows, previous, available):
    result = []
    for label, kind, target in (("Общий отток", None, None), ("B2B", "B2B", O.RETURN_TARGET),
                                 ("1–2 получателя", "B2C", O.RETURN_TARGET_B2C)):
        part = [r for r in rows if kind is None or r["kind"] == kind]
        old = [r for r in previous if kind is None or r["kind"] == kind]
        gone = volume(part)
        delta = O.change(gone, volume(old) if available else None)["percent"]
        change = "—" if delta is None else f"{delta:+.1f}%".replace(".", ",")
        result.append(f'<div class="metric"><h3>{label} · ФЛ</h3><strong>{num(gone)}</strong>'
                      f'<span>{change} г/г</span></div>')
        if target:
            returned = volume(part, "returned") if returns_known(part) else None
            result.append(f'<p>Возврат <b>{pct(returned, gone)}</b> · цель {pct(target,1)}</p>')
    return "".join(result)


def returns_known(rows):
    return bool(rows) and all(O._truth(r["return_source"]) for r in rows)


def quality_rows(rows, category):
    return [r for r in rows if any(t["quality"] == category for t in r["out_task_list"])]


def roles_table(rows, known):
    by_role = defaultdict(list)
    worked = defaultdict(list)
    for r in rows:
        for role, tasks in group(r["out_task_list"], "role_code").items():
            name = O._text(role, "Роль не указана")
            by_role[name].append(r)
            if any(closed(t) for t in tasks):
                worked[name].append(r)
    mass = {"РН по Сервису", "СЗП", "МЗП"}
    leads = {"РН", "НО", "НУ", "ДУ", "ЗУПР РБ", "УПР", "ЗАМУПР", "ЗАМПРЕД", "ИД"}
    boxes = []
    for label, selected in (("Массовые", mass), ("Руководители", leads), ("Все", set(by_role))):
        items = []
        for role in sorted(selected & by_role.keys()):
            part = by_role[role]
            returned = volume(part, "returned") if known else None
            items.append((O.ROLE_LABEL.get(role, role), num(volume(part)), num(volume(worked[role])),
                          num(returned), pct(returned, volume(part))))
        boxes.append(f'<details{" open" if label == "Массовые" else ""}><summary>{label}</summary>'
                     + table(("Роль", "Выст. ФЛ", "Отраб.", "Вернули", "%"), items) + "</details>")
    return "".join(boxes)


def closed(task):
    return O._truth(task.get("is_task_closed")) or O._truth(task.get("is_task_closed_success"))


def operations(rows, tasks_ok):
    known = returns_known(rows)
    if not tasks_ok:
        return '<p>Срез задач недоступен.</p>'
    covered = [r for r in rows if r["out_tasks"]]
    worked = [r for r in covered if any(closed(t) for t in r["out_task_list"])]
    funnel = [("Для отработки", pair(rows)), ("Выставлено", pair(covered)),
              ("Отработано", pair(worked))]
    for label, part in (("Возвращено из выставленных", covered), ("Возвращено всего", rows)):
        funnel.append((label, pair([r for r in part if r["returned"]], "returned") if known else "—"))
    reasons = group([r for r in rows if r["reason_known"]], "reason")
    base = sum(volume(p) for p in reasons.values())
    breakdown = [(reason, pct(volume(part), base), pct(volume(part, "returned"), volume(part)) if known else "—")
                 for reason, part in sorted(reasons.items(), key=lambda x: -volume(x[1]))]
    promise = quality_rows(rows, reason_quality.PROMISED)
    missing = [r for r in promise if r["kept"] > 0]
    confirmed = quality_rows(rows, reason_quality.CONFIRMED)
    quality = [("К возврату", pair(promise)), ("Вернулись", pair([r for r in promise if r["returned"]], "returned") if known else "—"),
               ("Обещали, но не вернули", pair(missing, "kept") if known else "—"),
               ("Вернулись в подтверждённом оттоке", pair([r for r in confirmed if r["returned"]], "returned") if known else "—")]
    return ("<h3>Покрытие задачами</h3>" + table(("Этап", "ЮЛ / ФЛ"), funnel)
            + "<h3>Причины</h3>" + table(("Причина", "Доля ФЛ¹", "Возврат"), breakdown)
            + f"<p>¹ Среди ФЛ с известной причиной. Без причины — {num(volume(rows)-base)} ФЛ.</p>"
            + "<h3>Качество работы</h3>" + table(("Результат", "ЮЛ / ФЛ"), quality)
            + "<h3>Эффективность роли</h3>" + roles_table(rows, known))


def focus(index, rows, previous, comparable, tasks_ok, prior):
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
        for card in O._cards(rows, None):
            if card["items"]:
                first = card["items"][0]
                concentration.append((card["title"], first["name"], num(first["gone"]), pct(first["gone"], card["total"])))
        return ((f"<p>Отработано <b>{pct(len(worked),len(covered))}</b> выставленных ЮЛ.</p>" if tasks_ok else "<p>Срез задач недоступен.</p>")
                + "<h3>Отток B2B по сегментам</h3>" + grid + "<h3>Концентрация</h3>"
                + table(("Разрез", "Лидер", "ФЛ", "Доля"), concentration))
    promise = quality_rows(rows, reason_quality.PROMISED)
    outstanding = [r for r in promise if r["kept"]]
    headline = (f'<p>Обещали вернуть · осталось <b>{pair(outstanding,"kept")} ЮЛ / ФЛ</b></p>'
                if known and tasks_ok else "<p>Для оценки обещаний нужны срезы задач и возвратов.</p>")
    if index == 1:
        return headline + "<h3>Отток и возврат по сегментам</h3>" + grid + "<h3>Кого вернуть в первую очередь</h3>" + (top(outstanding, "kept") if tasks_ok and known else "—")
    repeat = [r for r in rows if (r["old_gosb_id"],r["inn"]) in (prior or set())]
    return (headline + "<h3>Топ-5 · обещали, но не вернули</h3>"
            + (top(outstanding, "kept") if tasks_ok and known else "—")
            + "<h3>Топ-5 · новый отток у организаций с возвратом по прошлому месяцу</h3>"
            + (top(repeat, "gone") if prior is not None else "<p>Нет среза возвратов за предыдущий месяц.</p>"))


def render(source, prior, demo=False):
    records, _ = O._records(source, None)
    dates = source.dates["out_months"]
    by_date = group(records, "report_dt")
    screens = [[], [], []]
    for i, (month, old) in enumerate(zip(dates, source.dates["out_prev_months"])):
        rows, prev = by_date[month], by_date[old]
        b2b = [r for r in rows if r["kind"] == "B2B"]
        comparable = old in source.available
        prev_month = (pd.Period(month, "M")-1).end_time.date()
        if month in source.available:
            contents = (overview(rows, prev, comparable), operations(b2b, source.tasks_ok),
                        focus(i, b2b, prev, comparable, source.tasks_ok, prior.get(prev_month)))
        else:
            contents = ["<p>Нет среза оттока за месяц.</p>"] * 3
        title = month_ru(month.strftime("%m.%Y")).capitalize()
        for screen, body in zip(screens, contents):
            screen.append(f"<article><h2>{title}</h2>{body}</article>")
    labels = ("Объёмы и возврат", "Работа с задачами", "Фокусы руководителя")
    links = "".join(f'<a href="#screen-{i}">{s}</a>' for i,s in enumerate(labels))
    panels = "".join(f'<section id="screen-{i}" aria-label="{s}">{"".join(cards)}</section>'
                     for i,(s,cards) in enumerate(zip(labels,screens)))
    template = Path(__file__).with_name("layout.html").read_text(encoding="utf-8")
    return (template.replace("{{nav}}", links).replace("{{sample}}", " · Тестовые данные" if demo else "")
            .replace("{{panels}}", panels))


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
    return render(source, prior, demo=config.CONTOUR == "open")
