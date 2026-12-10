"""Реестр дэшбордов. Дэш регистрируется декоратором @dashboard("имя").

generate_dashboard() — единственная точка входа для управляющего ноутбука.
"""
from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from typing import Callable

from . import config, llm, progress
from .db import get_engine
from .llm import complete

# Контекст, который прокидывается в генератор дэша.
@dataclass
class Context:
    engine: object          # SQLAlchemy Engine
    llm: Callable[..., str] # llm.complete
    params: dict
    output_dir: Path
    variants: dict[str, str] = field(default_factory=dict)


_REGISTRY: dict[str, Callable[[Context], str]] = {}
_LOADED = False
_DISABLED = {"rgs_slides"}


def dashboard(name: str):
    """Декоратор регистрации. Функция принимает Context, возвращает HTML-строку."""
    def deco(fn: Callable[[Context], str]):
        if name not in _DISABLED:
            _REGISTRY[name] = fn
        fn._dashboard_name = name  # type: ignore[attr-defined]
        return fn
    return deco


def _ensure_loaded() -> None:
    """Импортировать все модули пакета dashboards, чтобы сработали декораторы.

    Пропуск одного дэша не должен ронять остальные: о сбое импорта сообщаем и
    идём дальше. Сообщения печатаются всегда, минуя progress: это проблема
    доставки кода, а не хода расчёта, и увидеть её нужно даже при verbose=False.
    """
    global _LOADED
    if _LOADED:
        return
    from . import dashboards as pkg
    seen: set[str] = set()
    for mod in pkgutil.iter_modules(pkg.__path__):
        seen.add(mod.name)
        if mod.name in _DISABLED:
            continue
        try:
            importlib.import_module(f"{pkg.__name__}.{mod.name}")
        except Exception as e:                 # noqa: BLE001 — сообщаем и живём дальше
            print(f"⚠ Дэш «{mod.name}» не загрузился и в список не попадёт: "
                  f"{type(e).__name__}: {e}. Полная трассировка — "
                  f"import {pkg.__name__}.{mod.name}", flush=True)
    _warn_not_packages(pkg, seen)
    _LOADED = True


def _warn_not_packages(pkg, seen: set[str]) -> None:
    """Папка дэша лежит на месте, но пакетом не является — сказать об этом.

    pkgutil видит подпапку как модуль только при наличии __init__.py. Если файл
    не доехал (типичное при переносе кода на пром: он короткий и на вид пустой),
    дэша просто нет в списке — без единой ошибки. Такое молчание дороже лишней
    строки в выводе, поэтому проверяем папки сами.
    """
    for root in pkg.__path__:
        d = Path(root)
        if not d.is_dir():
            continue
        for sub in sorted(d.iterdir()):
            if (sub.name in _DISABLED or sub.name in seen or sub.name.startswith(("_", "."))
                    or not sub.is_dir() or not any(sub.glob("*.py"))):
                continue
            print(f"⚠ Папка «{sub.name}» в {d} не подключена: нет файла "
                  f"__init__.py, дэша в списке не будет. Скопируйте на пром "
                  f"файл {sub.name}/__init__.py целиком.", flush=True)


def list_dashboards() -> list[str]:
    _ensure_loaded()
    return sorted(_REGISTRY)


def generate_dashboard(name: str, conn: str | None = None, params: dict | None = None,
                       contour: str | None = None, verbose: bool = True,
                       show_sql: bool = False, show_llm: bool = False,
                       llm_opts: dict | None = None, *, stable_names: bool = False) -> str:
    """Сгенерировать дэш по имени. Возвращает путь к .html.

    conn     — SQLAlchemy URL (если не задан, берётся из .env UZP_DB_URL).
    params   — параметры конкретного дэша (напр. {"tb": "ЮЗБ", "llm_top_n": 20}).
    contour  — 'open' (DeepSeek) | 'closed' (GLM/Qwen). Управляется из тетрадки.
    verbose  — печатать прогресс генерации (для тетрадки). По умолчанию True.
    show_sql — дополнительно печатать SQL-запросы.
    show_llm — дополнительно печатать текст запросов/ответов LLM.
    llm_opts — настройки вызова LLM: {"max_tokens": 4000, "extra": {...},
               "timeout": (10, 120)}. Полные логи всегда пишутся в output/llm_logs/.
    stable_names — обновлять файлы по постоянным именам без даты в имени.
    """
    if name in _DISABLED:
        raise ValueError(f"Сборка отчёта {name} временно отключена.")
    _ensure_loaded()
    if name not in _REGISTRY:
        # При повторном запуске ячейки пакет мог появиться после первого
        # обхода. Прямой импорт view работает и для папки без __init__.py.
        if name.isidentifier():
            importlib.invalidate_caches()
            module = f"{__package__}.dashboards.{name}.view"
            try:
                importlib.import_module(module)
            except ModuleNotFoundError as exc:
                if exc.name not in (module, module.rsplit(".", 1)[0]):
                    raise
                raise KeyError(f"Не найден модуль отчёта {name}. Перенесите папку "
                               f"uzp_dash/dashboards/{name} целиком, включая assets.") from exc
        if name not in _REGISTRY:
            raise KeyError(f"Дэш '{name}' не зарегистрирован. Доступные: {list_dashboards()}")

    progress.enable(verbose=verbose, show_sql=show_sql, show_llm=show_llm)
    config.set_contour(contour)
    opts = llm.configure(**(llm_opts or {}))
    model = llm._model_for(config.CONTOUR, None)
    progress.done(f"LLM: модель {model}"
                  + ("" if opts.get("model") else " (из .env, llm_opts['model'] не задан)")
                  + f" · max_tokens={opts['max_tokens']} · extra={opts['extra']} · "
                  f"timeout={opts['timeout']} · логи → {progress.LOG_DIR}")
    progress.step(f"Дэш «{name}» · контур {config.CONTOUR} · подключение к БД")
    engine = get_engine(config.db_url(conn))
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ctx = Context(engine=engine, llm=complete, params=params or {}, output_dir=config.OUTPUT_DIR)

    html = _REGISTRY[name](ctx)

    suffix = "" if stable_names else datetime.now().strftime("_%Y%m%d_%H%M%S")
    out = config.OUTPUT_DIR / f"{name}{suffix}.html"
    outputs = {out: html}
    for variant, content in ctx.variants.items():
        outputs[config.OUTPUT_DIR / f"{name}_{variant}{suffix}.html"] = content
    for path, content in outputs.items():
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_text(content, encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        progress.done(f"Готово: {path} ({path.stat().st_size / 1024:,.0f} КБ)")
    return str(out)
