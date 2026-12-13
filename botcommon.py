"""Общие команды для всех телеграм-ботов каталога services/.

  /force  — каждый бот отвечает в чате "мяу!"
  /stats  — аптайм бота/хоста, дата запуска, load average, память

Модуль импортируется из точки входа бота, который должен добавить
каталог services/ в sys.path:

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from botcommon import FORCE_REPLY, stats_message
"""

from __future__ import annotations

import datetime
import json
import os
import time

FORCE_REPLY = "мяу!"

_STARTED_AT = time.time()
_STARTED_DT = datetime.datetime.now()


def _fmt_uptime(seconds) -> str:
    if seconds is None:
        return "n/a"
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{days}d {hours:02d}:{minutes:02d}:{secs:02d}"


def _host_uptime_seconds():
    try:
        with open("/proc/uptime", encoding="ascii") as fh:
            return float(fh.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _cpu_load():
    try:
        one, five, fifteen = os.getloadavg()
        return round(one, 2), round(five, 2), round(fifteen, 2)
    except (OSError, ValueError):
        return None, None, None


def _process_rss_mb():
    try:
        with open("/proc/self/statm", encoding="ascii") as fh:
            pages = int(fh.read().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024), 1)
    except (OSError, ValueError, IndexError):
        return None


def _host_memory_mb():
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            raw = fh.read()
    except OSError:
        return None, None

    values = {}
    for line in raw.splitlines():
        key, sep, rest = line.partition(":")
        if not sep:
            continue
        parts = rest.split()
        if parts:
            try:
                values[key.strip()] = int(parts[0])  # кБ
            except ValueError:
                continue

    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    if total is None:
        return None, None
    used = total - available if available is not None else None
    return (round(used / 1024) if used is not None else None, round(total / 1024))


def stats(bot_name: str) -> dict:
    load1, load5, load15 = _cpu_load()
    mem_used, mem_total = _host_memory_mb()
    return {
        "bot": bot_name,
        "start_date": _STARTED_DT.strftime("%Y-%m-%d %H:%M:%S"),
        "bot_uptime": _fmt_uptime(time.time() - _STARTED_AT),
        "host_uptime": _fmt_uptime(_host_uptime_seconds()),
        "cpu_load_1": load1,
        "cpu_load_5": load5,
        "cpu_load_15": load15,
        "memory_rss_mb": _process_rss_mb(),
        "memory_host_used_mb": mem_used,
        "memory_host_total_mb": mem_total,
    }


def stats_message(bot_name: str) -> str:
    body = json.dumps(stats(bot_name), ensure_ascii=False, indent=4)
    return f"```json\n{body}\n```"
