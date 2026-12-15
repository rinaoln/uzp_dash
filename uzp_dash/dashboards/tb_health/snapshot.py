"""Сравнение прогноза за неделю по снимкам в output/snapshots.

Доступная витрина отдаёт прогноз на месяц. Для сравнения берём последнее
сохранённое значение за 7–8 календарных дней назад по Москве на тот же
прогнозный месяц. Без такого снимка плашка сравнения скрыта.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from itertools import chain
from pathlib import Path
from zoneinfo import ZoneInfo

from ... import progress

DIR_NAME = "snapshots"
MOSCOW = ZoneInfo("Europe/Moscow")
KEEP_DAYS = 30


def _dir(output_dir) -> Path:
    return Path(output_dir) / DIR_NAME


def save(output_dir, ref_cur: str, levels: list, captured_at: datetime) -> Path | None:
    """Записать снимок текущей сборки. `levels` — список объектов Analysis."""
    data = {
        "built_at": captured_at.isoformat(),
        "ref_cur": str(ref_cur),
        # ЧТО ИМЕННО ЛЕЖИТ В СНИМКЕ. Сравнение за неделю идёт по ПРОГНОЗУ:
        # и в этой сборке, и в базовой берётся prediction_amt витрины на один и
        # тот же месяц. Факт закрытого месяца в снимок не попадает намеренно — он
        # после закрытия не меняется, и дельта по нему была бы нулевой.
        "source": "uzp_dwh_metrics.prediction_amt",
        "levels": {str(a.tb_id): _level_snap(a) for a in levels},
    }
    d = _dir(output_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"tb_health_{captured_at:%Y%m%d_%H%M%S_%f}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        # снимок — служебный файл, из-за него отчёт падать не должен
        progress.done(f"Снимок прогноза для сравнения за неделю не сохранён ({e})")
        return None
    _rotate(d)
    progress.done(f"Снимок прогноза сохранён: {path.name}")
    return path


def _level_snap(a) -> dict:
    v = a.verdict or {}
    return {
        "name": a.tb_short,
        "rcp": _mk(v.get("rcp", {})),
        "fot": _mk(v.get("fot", {})),
        "units": {str(c["gosb_id"]): {"fc": float(c["forecast"]),
                                      "plan": float(c["plan"]),
                                      "exec": float(c["exec"] or 0)}
                  for c in (a.gosb_cards or [])},
    }


def _mk(v: dict) -> dict:
    """Числа уровня для снимка.

    `fact` в вердикте уровня — это ПРОГНОЗ витрины на отчётный месяц (см.
    analyze._portfolio: verdict["rcp"]["fact"] = prediction_amt), поэтому в
    снимке оно и называется `fc`. Ключ `src` пишется рядом со значением, чтобы
    происхождение числа было видно в самом файле снимка.
    """
    return {"fc": float(v.get("fact") or 0), "plan": float(v.get("plan") or 0),
            "exec": float(v.get("exec") or 0), "src": "prediction_amt"}


def _rotate(d: Path) -> None:
    files = list(d.glob("tb_health_*.json"))
    recent_days = set(sorted({f.name.split("_")[2] for f in files})[-KEEP_DAYS:])
    for f in files:
        if f.name.split("_")[2] in recent_days:
            continue
        try:
            f.unlink()
        except OSError:
            pass


def load_base(output_dir, ref_cur: str, report_date: date) -> dict | None:
    """Последний снимок за 7–8 дней назад для того же прогнозного месяца."""
    targets = {report_date - timedelta(days=age) for age in (7, 8)}
    folder = _dir(output_dir)
    candidates = chain.from_iterable(
        folder.glob(f"tb_health_{target:%Y%m%d}_*.json") for target in targets
    )
    base = None
    for f in candidates:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or str(data.get("ref_cur")) != str(ref_cur):
                continue
            built = datetime.fromisoformat(str(data.get("built_at")))
        except (OSError, ValueError):
            continue
        # Ранее пром сохранял локальное время без указания пояса.
        built = built.astimezone(MOSCOW) if built.tzinfo else built.replace(tzinfo=MOSCOW)
        if built.date() in targets and (base is None or built > base["_built"]):
            data["_built"] = built
            base = data
    return base


def compare(base: dict | None, a) -> dict:
    """Что изменилось в этом уровне со времён базовой сборки.

    Возвращает пустой словарь, если сравнивать не с чем: тогда отчёт скрывает
    плашку и строки динамики.
    """
    if not base:
        return {}
    lvl = (base.get("levels") or {}).get(str(a.tb_id))
    if not lvl:
        return {}
    built = base["_built"] if isinstance(base.get("_built"), datetime) else None
    out = {
        "label": f"{built:%d.%m}" if built else "",
        # абсолютные числа базовой сборки — чтобы дельту можно было проверить,
        # не открывая снимок: они уходят в подсказку строки динамики
        "was": {"rcp": float((lvl.get("rcp") or {}).get("fc") or 0),
                "fot": float((lvl.get("fot") or {}).get("fc") or 0)},
        "full": f"{built:%d.%m.%Y}" if built else "",
        "rcp": _delta(lvl.get("rcp"), (a.verdict or {}).get("rcp")),
        "fot": _delta(lvl.get("fot"), (a.verdict or {}).get("fot")),
        "units": {},
    }
    prev_units = lvl.get("units") or {}
    for c in (a.gosb_cards or []):
        was = prev_units.get(str(c["gosb_id"]))
        if not was:
            continue
        previous_plan = float(was.get("plan") or 0)
        current_plan = float(c["plan"])
        previous_gap = max(0, previous_plan - float(was.get("fc") or 0))
        current_gap = max(0, current_plan - float(c["forecast"]))
        out["units"][c["gosb_id"]] = {
            "was": float(was.get("fc") or 0),
            "fc": float(c["forecast"]) - float(was.get("fc") or 0),
            "plan": float(c["plan"]) - float(was.get("plan") or 0),
            "exec": float(c["exec"] or 0) - float(was.get("exec") or 0),
            "gap": current_gap - previous_gap if previous_plan > 0 and current_plan > 0 else None,
        }
    return out


def _delta(was: dict | None, now: dict | None) -> dict | None:
    if not was or not now:
        return None
    before_plan, after_plan = (float(row.get("plan") or 0) for row in (was, now))
    before_fc, after_fc = float(was.get("fc") or 0), float(now.get("fact") or 0)
    return {
        "fc": after_fc - before_fc,
        "plan": after_plan - before_plan,
        "exec": float(now.get("exec") or 0) - float(was.get("exec") or 0),
        "gap": (max(0, after_plan - after_fc) - max(0, before_plan - before_fc)
                if before_plan > 0 and after_plan > 0 else None),
        "exec_comparable": before_plan > 0 and after_plan > 0
                           and now.get("exec") is not None,
    }
