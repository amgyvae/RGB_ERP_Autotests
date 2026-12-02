#!/usr/bin/env python3
"""
Автономный серверный бэкенд модуля «Автотестирование» RGB ERP (порт 8095).

Полностью заменяет dev-middleware Vite (`vite-autotest-backend.ts`) в продакшн/тестовом
Docker-окружении и включает встроенный точный планировщик (06:00:00 Asia/Almaty, UTC+5).

Запуск локально:
    python3 autotest_server.py

Запуск в Docker:
    docker compose -f docker-compose.autotest.yml up -d --build
"""

from __future__ import annotations

import base64
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import requests

ERP_ROOT = Path(__file__).resolve().parent
LOGS_DIR = ERP_ROOT / "logs"
SCREENS_DIR = ERP_ROOT / "screens"
CERTS_DIR = ERP_ROOT / "certs"
ENV_PATH = ERP_ROOT / ".env"
CUSTOM_CONFIG_PATH = LOGS_DIR / "autotest_portal_config.json"

ALMATY_TZ = timezone(timedelta(hours=5))
GOOGLE_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/"
    "1EoM1ckRUfeGoz0ag48F8VSGpL7OcpLjEXW6QFbijfZU/edit?usp=sharing"
)
PYTHON_BIN = sys.executable or "python3"
PORT = int(os.environ.get("AUTOTEST_SERVER_PORT", "8095"))
HOST = os.environ.get("AUTOTEST_SERVER_HOST", "0.0.0.0")


def _read_json_check_list(rel_path: str) -> list[str]:
    full = ERP_ROOT / "tests" / rel_path
    if not full.exists():
        return []
    try:
        data = json.loads(full.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [
                item if isinstance(item, str) else str(item.get("name", item))
                for item in data
            ]
    except Exception:
        pass
    return []


MODULE_DEFINITIONS: list[dict[str, Any]] = [
    {
        "key": "contracts",
        "title": "Договоры",
        "category": "ecp",
        "ecpRequired": True,
        "scriptPath": "tests/contracts/contract_workflow_new_design.py",
        "checks": [
            "Создание документа договора",
            "Указание подписантов (1-й — Заказчик Талгат Ерланович, 2-й — Контрагент Ерлан Талгатович)",
            "Прикрепление документа и предмет договора",
            "Маршрут согласования (только Sh Margulan Ju) и согласование",
            "Двухстороннее подписание ЭЦП (NCALayer) и перевод в статус «Завершён»",
        ],
    },
    {
        "key": "waybills",
        "title": "Накладные",
        "category": "ecp",
        "ecpRequired": True,
        "scriptPath": "tests/waybills/waybill_workflow_new_design.py",
        "checks": [
            "Создание документа накладной",
            "Заполнение материалов накладной",
            "Маршрут согласования (Sh Margulan Ju)",
            "Указание подписантов (Заказчик — Талгат Ерланович, Контрагент — Ерлан Талгатович)",
            "Подписание ЭЦП обоими участниками через NCALayer до статуса «Подписан»",
        ],
    },
    {
        "key": "invoices",
        "title": "Заявки на оплату (Счёт)",
        "category": "ecp",
        "ecpRequired": True,
        "scriptPath": "tests/invoices/invoice_workflow_ecp.py",
        "checks": [
            "Создание документа счёта (Получатель + Наблюдатель Талгат Ерланович)",
            "Указание предмета/платежа",
            "Маршрут согласования (Sh Margulan Ju)",
            "Тип оплаты: Постоплата",
            "Тип оплаты: Постоплата (под гарантию)",
            "Тип оплаты: Постоплата (под залог)",
            "Тип оплаты: Предоплата (100%)",
            "Тип оплаты: Частичные платежи",
        ],
    },
    {
        "key": "acts",
        "title": "Акты (АВР, КС-2, Ф-2В)",
        "category": "ecp",
        "ecpRequired": True,
        "scriptPath": "tests/acts/test-akt.py",
        "checks": [
            "Акты: выбор договора и ставки НДС",
            "Акты: заполнение даты, номера и периода закрытия",
            "Акты: заполнение строки закрытия",
            "Акты: создание и открытие карточки (/documents/acts/<id>)",
            "Акты: проверка реквизитов карточки и статуса «Черновик»",
            "Акты: настройка маршрута согласования (Sh Margulan Ju)",
            "Акты: сохранение подписантов (Заказчик Талгат Ерланович, Контрагент Ерлан Талгатович)",
            "Акты: отправка на согласование и согласование",
            "Акты: подписание двумя аккаунтами через ЭЦП до статуса «Подписан»",
        ],
    },
    {
        "key": "gpr",
        "title": "Графики (ГПР)",
        "category": "ecp",
        "ecpRequired": True,
        "scriptPath": "tests/gpr/gpr_test.py",
        "checks": [
            "Вход в раздел ГПР и проверка элементов страницы",
            "Фильтры этапов проектов и переключение вида «Сетка/Лист»",
            "Поиск проектов и очистка поиска",
            "Форма создания ГПР: открытие, крестик, отмена и валидация пустой формы",
            "Создание ГПР и открытие карточки созданного ГПР",
            "Изменение причины версии ГПР",
            "Открытие графика, вкладки и добавление строки графика",
            "История графика и возврат к карточке",
            "Маршрут ГПР: этап и согласующий (Sh Margulan Ju)",
            "Назначение утверждающего ГПР",
            "Обсуждение ГПР: комментарий и вкладка «История»",
            "Отправка ГПР на согласование и согласование",
            "Утверждение ГПР и подписание ЭЦП (NCALayer)",
            "Наличие созданного ГПР в списке проекта",
        ],
    },
    {
        "key": "passport",
        "title": "Паспорт проектов",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/passport/pasportProjects.py",
        "checks": _read_json_check_list("passport/passport_checks.json"),
    },
    {
        "key": "smeta",
        "title": "Смета",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/smeta/smeta.py",
        "checks": _read_json_check_list("smeta/smeta_checks.json"),
    },
    {
        "key": "finance",
        "title": "Финансы (ДДС / ГФР)",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/finance/finance.py",
        "checks": _read_json_check_list("finance/finance_checks.json"),
    },
    {
        "key": "supply",
        "title": "Снабжение",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/supply/supply.py",
        "checks": _read_json_check_list("supply/supply_checks.json"),
    },
    {
        "key": "quality",
        "title": "Контроль качества",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/quality/quality.py",
        "checks": _read_json_check_list("quality/quality_checks.json"),
    },
    {
        "key": "tasks",
        "title": "Задачи и поручения",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/tasks/zadashi.py",
        "checks": [
            "Вход и открытие раздела «Мои задачи»",
            "Проверка фильтров, поиска и переключения вкладок (Задачи / Поручения / Календарь)",
            "Создание новой задачи с проектом, исполнителем и наблюдателем (Талгат Ерланович)",
            "Открытие карточки задачи, комментарии и вложения",
            "Перевод задачи по жизненному циклу: На исполнении ➔ На проверке ➔ Исполнено",
            "Создание поручения, назначение исполнителя и проверка исполнения",
            "Создание мероприятия в Календаре и проверка отображения",
        ],
    },
    {
        "key": "contacts",
        "title": "Контакты",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/contacts/contacts_test.py",
        "checks": _read_json_check_list("contacts/contacts_checks.json"),
    },
    {
        "key": "discussions",
        "title": "Обсуждения",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/discussions/obsuzhdenie.py",
        "checks": _read_json_check_list("discussions/discussions_checks.json"),
    },
    {
        "key": "wiki",
        "title": "База знаний WIKI",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/wiki/wiki.py",
        "checks": _read_json_check_list("wiki/wiki_checks.json"),
    },
    {
        "key": "news",
        "title": "Лента новостей",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/news/news.py",
        "checks": _read_json_check_list("news/news_checks.json"),
    },
    {
        "key": "manager",
        "title": "Панель руководителя",
        "category": "web",
        "ecpRequired": False,
        "scriptPath": "tests/manager/panelrukovoditelya.py",
        "checks": _read_json_check_list("manager/manager_checks.json"),
    },
]

LIST_URL_ENDINGS = (
    "/documents/waybills",
    "/documents/invoices",
    "/documents/contracts",
    "/documents/acts",
    "/documents/custom",
    "/documents",
    "/schedules/gpr",
    "/schedules",
    "/contacts",
    "/projects",
    "/projects/create",
    "/tasks",
    "/news",
    "/wiki",
    "/discussions",
    "/supply",
    "/supply/stock",
    "/supply/equipment",
    "/estimates",
    "/estimates/versions",
    "/finance",
    "/finance/cashflow",
    "/finance/gfr",
    "/financing-schedules",
    "/financing-schedules/versions",
    "/quality",
    "/quality/issue-registration",
    "/quality/biot",
    "/quality/inspection",
)

STATE_LOCK = threading.Lock()
ACTIVE_RUNS: dict[str, dict[str, Any]] = {}
ACTIVE_PROCESSES: dict[str, subprocess.Popen[str]] = {}
CACHED_BOT_USERNAME = ""
LAST_SCHEDULED_DATE = ""


def parse_dot_env() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            trimmed = line.strip()
            if not trimmed or trimmed.startswith("#") or "=" not in trimmed:
                continue
            k, v = trimmed.split("=", 1)
            out[k.strip()] = v.strip()
    # Переменные окружения контейнера дополняют .env (если не заданы в файле)
    for key in (
        "RGB_ACCOUNT1_LOGIN",
        "RGB_ACCOUNT1_PASSWORD",
        "RGB_ACCOUNT2_LOGIN",
        "RGB_ACCOUNT2_PASSWORD",
        "RGB_ACCOUNT3_LOGIN",
        "RGB_ACCOUNT3_PASSWORD",
        "NCA_KEY1_PASSWORD",
        "NCA_KEY2_PASSWORD",
        "TG_TOKEN",
        "TG_CHATS",
        "TG_ENABLED",
        "GOOGLE_SPREADSHEET_ID",
        "HEADLESS",
        "AUTOTEST_SCHEDULE_TIME",
        "AUTOTEST_SCHEDULE_ENABLED",
    ):
        if key not in out and os.environ.get(key):
            out[key] = os.environ[key]
    return out


def update_dot_env_key(key: str, value: str) -> None:
    lines = (
        ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
        if ENV_PATH.exists()
        else []
    )
    found = False
    updated: list[str] = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            updated.append(f"{key}={value}")
            found = True
        else:
            updated.append(line)
    if not found:
        updated.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(updated) + "\n", encoding="utf-8")


def load_portal_config() -> dict[str, Any]:
    if CUSTOM_CONFIG_PATH.exists():
        try:
            return json.loads(CUSTOM_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_portal_config(patch: dict[str, Any]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    current = load_portal_config()
    for k, v in patch.items():
        if v is not None:
            current[k] = v
    CUSTOM_CONFIG_PATH.write_text(
        json.dumps(current, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def extract_urls_from_text(text: str) -> list[str]:
    urls: list[str] = []
    for raw in re.findall(r"https://testportal\.rgbgroup\.kz/[^\s\"'<>()]+", text):
        if "openid-connect" in raw or "silent-check-sso" in raw:
            continue
        if "?tab=tasks" in raw or "?tab=orders" in raw:
            continue
        u = re.sub(r"[.,;:)'\"\]]+$", "", raw)
        u = re.sub(r"/edit$", "", u).rstrip("/")
        clean_path = u.split("?")[0].rstrip("/")
        if any(clean_path.endswith(end) for end in LIST_URL_ENDINGS):
            continue
        if u not in urls:
            urls.append(u)
    return urls[:8]


def get_latest_screenshots(prefix: str | None = None, limit: int = 8) -> list[str]:
    if not SCREENS_DIR.exists():
        return []
    files: list[tuple[float, str]] = []
    for p in SCREENS_DIR.iterdir():
        if not p.is_file() or p.suffix.lower() != ".png":
            continue
        if prefix and prefix.lower() not in p.name.lower():
            continue
        try:
            files.append((p.stat().st_mtime, p.name))
        except OSError:
            pass
    files.sort(key=lambda item: item[0], reverse=True)
    return [name for _, name in files[:limit]]


def resolve_telegram_bot_username(token: str) -> str:
    global CACHED_BOT_USERNAME
    if CACHED_BOT_USERNAME:
        return CACHED_BOT_USERNAME
    if not token:
        return "RGB_ERP_Test_Bot"
    try:
        resp = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=6)
        data = resp.json()
        if data.get("ok") and data.get("result", {}).get("username"):
            CACHED_BOT_USERNAME = str(data["result"]["username"])
            return CACHED_BOT_USERNAME
    except Exception:
        pass
    return "RGB_ERP_Test_Bot"


def kill_process_and_chrome(proc: subprocess.Popen[str] | None) -> None:
    if proc and proc.pid:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    patterns = (
        "run_all.py",
        "run_workflow_and_report.py",
        "contract_workflow_new_design.py",
        "waybill_workflow_new_design.py",
        "invoice_workflow_ecp.py",
        "test-akt.py",
        "gpr_test.py",
        "pasportProjects.py",
        "smeta.py",
        "finance.py",
        "supply.py",
        "quality.py",
        "contacts_test.py",
        "zadashi.py",
        "obsuzhdenie.py",
        "wiki.py",
        "news.py",
        "panelrukovoditelya.py",
        "chromedriver",
        "--test-type=webdriver",
    )
    for pat in patterns:
        try:
            subprocess.run(
                ["pkill", "-9", "-f", pat],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:
            pass


def start_autotest_run(payload: dict[str, Any]) -> dict[str, Any]:
    module_keys = payload.get("moduleKeys") or []
    chosen_mods = [m for m in MODULE_DEFINITIONS if m["key"] in module_keys]
    if not chosen_mods:
        raise ValueError("Выберите хотя бы один модуль для запуска")

    with STATE_LOCK:
        all_nums = [int(r.get("runNumber", 100)) for r in ACTIVE_RUNS.values()]
        next_num = (max(all_nums) if all_nums else 100) + 1
        run_id = f"run-{next_num}"

    steps: list[dict[str, Any]] = []
    step_idx = 1
    for mod in chosen_mods:
        for check_name in mod["checks"]:
            steps.append(
                {
                    "id": f"{run_id}-step-{step_idx}",
                    "index": step_idx,
                    "name": check_name,
                    "moduleKey": mod["key"],
                    "moduleTitle": mod["title"],
                    "status": "running" if step_idx == 1 else "pending",
                    "durationLabel": "выполняется..." if step_idx == 1 else "в очереди",
                    "logLines": [],
                }
            )
            step_idx += 1

    env_vars = parse_dot_env()
    # В Docker всегда HEADLESS=1 по умолчанию (если явно не передано False на машине с экраном)
    in_docker = Path("/.dockerenv").exists()
    headless_flag = True if in_docker else bool(payload.get("headless", True))
    ecp_enabled = payload.get("ecpEnabled", True) is not False
    tg_enabled = payload.get("sendTelegram", True) is not False

    now_alm = datetime.now(ALMATY_TZ)
    started_ts_ms = int(time.time() * 1000)

    creator_login = (
        payload.get("creatorLogin")
        or env_vars.get("RGB_ACCOUNT1_LOGIN")
        or "jyktmargyplay2@gmail.com"
    )
    customer_login = (
        payload.get("customerLogin")
        or env_vars.get("RGB_ACCOUNT3_LOGIN")
        or "marshar244@gmail.com"
    )
    contractor_login = (
        payload.get("contractorLogin")
        or env_vars.get("RGB_ACCOUNT2_LOGIN")
        or "hhuh8918@gmail.com"
    )

    new_run: dict[str, Any] = {
        "id": run_id,
        "runNumber": next_num,
        "title": payload.get("title") or ", ".join(m["title"] for m in chosen_mods),
        "moduleKeys": [m["key"] for m in chosen_mods],
        "modulesLabel": ", ".join(m["title"] for m in chosen_mods),
        "trigger": payload.get("trigger") or "Запущено вручную из портала",
        "startedBy": payload.get("startedBy") or "Sh Margulan Ju",
        "startedAt": now_alm.strftime("%d.%m.%Y, %H:%M:%S"),
        "startedTs": started_ts_ms,
        "durationSec": 1,
        "status": "running",
        "ecpMode": (
            "С ЭЦП (Headless NCALayer :13579)"
            if ecp_enabled
            else "Без ЭЦП (Только веб-проверка)"
        ),
        "environment": payload.get("environment") or "testportal.rgbgroup.kz",
        "accountLogin": creator_login,
        "headless": headless_flag,
        "telegramSent": tg_enabled,
        "createdUrls": [],
        "statusChain": (
            "Черновик ➔ На согласовании (Sh Margulan Ju) ➔ На подписании (Талгат ➔ Ерлан) ➔ Завершён"
            if any(m["ecpRequired"] for m in chosen_mods)
            else "Открытие раздела ➔ Создание карточки ➔ Проверка полей и сохранения"
        ),
        "latestScreenshot": (get_latest_screenshots(limit=1) or [None])[0],
        "consoleTail": [
            f"[СТАРТ] Запуск #{next_num}: {', '.join(m['title'] for m in chosen_mods)}",
            f"[КОНФИГ] Окружение: https://testportal.rgbgroup.kz | Создатель: {creator_login}",
            f"[ЭЦП] 1-й подписант (Заказчик): {customer_login} | 2-й подписант (Контрагент): {contractor_login}",
            f"[RUNNER] Вызов: {PYTHON_BIN} -u run_all.py {' '.join(m['key'] for m in chosen_mods)}",
        ],
        "steps": steps,
    }

    with STATE_LOCK:
        ACTIVE_RUNS[run_id] = new_run

    args = [PYTHON_BIN, "-u", "run_all.py", *[m["key"] for m in chosen_mods]]
    if not ecp_enabled:
        args.append("--web-only")

    child_env = os.environ.copy()
    child_env.update(env_vars)
    child_env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
            "HEADLESS": "1" if headless_flag else "0",
            "TG_ENABLED": "1" if tg_enabled else "0",
            "RGB_ACCOUNT1_LOGIN": creator_login,
            "RGB_ACCOUNT1_PASSWORD": payload.get("creatorPassword")
            or env_vars.get("RGB_ACCOUNT1_PASSWORD")
            or "12341234",
            "RGB_ACCOUNT3_LOGIN": customer_login,
            "RGB_ACCOUNT3_PASSWORD": payload.get("customerPassword")
            or env_vars.get("RGB_ACCOUNT3_PASSWORD")
            or "12341234",
            "NCA_KEY2_PASSWORD": payload.get("customerNcaPassword")
            or env_vars.get("NCA_KEY2_PASSWORD")
            or "Aa1979",
            "RGB_ACCOUNT2_LOGIN": contractor_login,
            "RGB_ACCOUNT2_PASSWORD": payload.get("contractorPassword")
            or env_vars.get("RGB_ACCOUNT2_PASSWORD")
            or "12341234",
            "NCA_KEY1_PASSWORD": payload.get("contractorNcaPassword")
            or env_vars.get("NCA_KEY1_PASSWORD")
            or "Aa200616.",
        }
    )

    proc = subprocess.Popen(
        args,
        cwd=str(ERP_ROOT),
        env=child_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        start_new_session=True,
    )
    with STATE_LOCK:
        ACTIVE_PROCESSES[run_id] = proc

    def _stream_reader() -> None:
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.rstrip("\r\n")
                if not line.strip():
                    continue
                with STATE_LOCK:
                    if new_run["status"] == "cancelled":
                        break
                    tail = new_run["consoleTail"]
                    tail.append(line)
                    if len(tail) > 150:
                        del tail[:-150]

                    for u in extract_urls_from_text(line):
                        if u not in new_run["createdUrls"]:
                            new_run["createdUrls"].append(u)

                    cur_idx = next(
                        (
                            idx
                            for idx, s in enumerate(new_run["steps"])
                            if s["status"] == "running"
                        ),
                        -1,
                    )
                    if cur_idx != -1:
                        slines = new_run["steps"][cur_idx]["logLines"]
                        slines.append(line)
                        if len(slines) > 30:
                            del slines[:-30]

                    for idx, st in enumerate(new_run["steps"]):
                        if st["name"] and st["name"] in line:
                            if any(tok in line for tok in ("✓", "[PASS]", "PASS")):
                                st["status"] = "passed"
                                st["durationLabel"] = "выполнен"
                                if (
                                    idx + 1 < len(new_run["steps"])
                                    and new_run["steps"][idx + 1]["status"] == "pending"
                                ):
                                    new_run["steps"][idx + 1]["status"] = "running"
                                    new_run["steps"][idx + 1]["durationLabel"] = (
                                        "выполняется..."
                                    )
                            elif any(tok in line for tok in ("✗", "[FAIL]", "FAIL")):
                                st["status"] = "failed"
                                st["durationLabel"] = "ошибка"
                                st["reason"] = line
                                if (
                                    idx + 1 < len(new_run["steps"])
                                    and new_run["steps"][idx + 1]["status"] == "pending"
                                ):
                                    new_run["steps"][idx + 1]["status"] = "running"
                                    new_run["steps"][idx + 1]["durationLabel"] = (
                                        "выполняется..."
                                    )

                    if any(tok in line for tok in ("[PASS]", "✓")) and any(
                        kw in line for kw in ("ЭТАП", "Форма", "сохранён", "создан")
                    ):
                        r_idx = next(
                            (
                                idx
                                for idx, s in enumerate(new_run["steps"])
                                if s["status"] == "running"
                            ),
                            -1,
                        )
                        if r_idx != -1:
                            new_run["steps"][r_idx]["status"] = "passed"
                            new_run["steps"][r_idx]["durationLabel"] = "выполнен"
                            if new_run["createdUrls"]:
                                new_run["steps"][r_idx]["createdUrl"] = new_run[
                                    "createdUrls"
                                ][-1]
                            if (
                                r_idx + 1 < len(new_run["steps"])
                                and new_run["steps"][r_idx + 1]["status"] == "pending"
                            ):
                                new_run["steps"][r_idx + 1]["status"] = "running"
                                new_run["steps"][r_idx + 1]["durationLabel"] = (
                                    "выполняется..."
                                )

                    latest = get_latest_screenshots(limit=1)
                    if latest:
                        new_run["latestScreenshot"] = latest[0]
        finally:
            code = proc.wait()
            with STATE_LOCK:
                ACTIVE_PROCESSES.pop(run_id, None)
                new_run["durationSec"] = max(
                    1, round((time.time() * 1000 - new_run["startedTs"]) / 1000)
                )
                if new_run["status"] == "cancelled":
                    return

                # Дочитываем свежие *_results_*.json из logs/
                try:
                    if LOGS_DIR.exists():
                        json_files = sorted(
                            (
                                p
                                for p in LOGS_DIR.iterdir()
                                if p.name.endswith(".json")
                                and "_results_" in p.name
                                and p.stat().st_mtime * 1000
                                >= new_run["startedTs"] - 5000
                            ),
                            key=lambda p: p.stat().st_mtime,
                            reverse=True,
                        )
                        for jf in json_files:
                            res_payload = json.loads(jf.read_text(encoding="utf-8"))
                            url_val = res_payload.get("url")
                            if url_val and url_val not in new_run["createdUrls"]:
                                new_run["createdUrls"].insert(0, url_val)
                            for row in res_payload.get("results", []):
                                for st in new_run["steps"]:
                                    if st["name"] == row.get("name"):
                                        ok = bool(row.get("ok"))
                                        st["status"] = "passed" if ok else "failed"
                                        st["durationLabel"] = (
                                            "выполнен" if ok else "ошибка"
                                        )
                                        if row.get("reason"):
                                            st["reason"] = str(row["reason"])
                except Exception:
                    pass

                for st in new_run["steps"]:
                    if st["status"] in ("running", "pending"):
                        st["status"] = "passed" if code == 0 else "failed"
                        st["durationLabel"] = "выполнен" if code == 0 else "прерван"

                has_failed = code != 0 or any(
                    st["status"] == "failed" for st in new_run["steps"]
                )
                new_run["status"] = "failed" if has_failed else "passed"
                new_run["consoleTail"].append(
                    f"[ЗАВЕРШЕНО] Код выхода: {code}. Длительность: {new_run['durationSec']} сек."
                )

    threading.Thread(target=_stream_reader, daemon=True).start()
    return new_run


def _scheduler_loop() -> None:
    """Точный ежедневный планировщик по времени Алматы (UTC+5), по умолчанию 06:00."""
    global LAST_SCHEDULED_DATE
    while True:
        try:
            env_vars = parse_dot_env()
            portal_cfg = load_portal_config()
            enabled = str(
                portal_cfg.get(
                    "scheduleEnabled",
                    env_vars.get("AUTOTEST_SCHEDULE_ENABLED", "1"),
                )
            ).lower() in ("1", "true", "yes", "on")
            target_hm = str(
                portal_cfg.get(
                    "scheduleTime",
                    env_vars.get("AUTOTEST_SCHEDULE_TIME", "06:00"),
                )
            ).strip()

            now_alm = datetime.now(ALMATY_TZ)
            today_str = now_alm.strftime("%Y-%m-%d")
            now_hm = now_alm.strftime("%H:%M")

            if enabled and now_hm == target_hm and LAST_SCHEDULED_DATE != today_str:
                with STATE_LOCK:
                    already_running = bool(ACTIVE_PROCESSES)
                if not already_running:
                    LAST_SCHEDULED_DATE = today_str
                    print(
                        f"[SCHEDULER] Запуск ежедневного автотеста в {now_alm.strftime('%d.%m.%Y %H:%M:%S')} Алматы",
                        flush=True,
                    )
                    start_autotest_run(
                        {
                            "title": "Ежедневный утренний прогон (все 16 модулей)",
                            "moduleKeys": [m["key"] for m in MODULE_DEFINITIONS],
                            "trigger": f"Автозапуск по расписанию ({target_hm} Алматы)",
                            "startedBy": "Серверный планировщик",
                            "ecpEnabled": True,
                            "headless": True,
                            "sendTelegram": True,
                        }
                    )
        except Exception as exc:
            print(f"[SCHEDULER] Ошибка: {exc}", flush=True)
        time.sleep(10)


class AutotestRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[API] {self.address_string()} {format % args}", flush=True)

    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/autotest/health":
            env_vars = parse_dot_env()
            portal_cfg = load_portal_config()
            with STATE_LOCK:
                running_cnt = len(ACTIVE_PROCESSES)
            self._send_json(
                {
                    "ok": True,
                    "timeAlmaty": datetime.now(ALMATY_TZ).strftime(
                        "%Y-%m-%d %H:%M:%S UTC+5"
                    ),
                    "runningRuns": running_cnt,
                    "scheduleTime": portal_cfg.get(
                        "scheduleTime",
                        env_vars.get("AUTOTEST_SCHEDULE_TIME", "06:00"),
                    ),
                    "scheduleEnabled": portal_cfg.get(
                        "scheduleEnabled",
                        env_vars.get("AUTOTEST_SCHEDULE_ENABLED", "1") == "1",
                    ),
                }
            )
            return

        if path.startswith("/api/autotest/screenshots/"):
            file_name = urllib.parse.unquote(
                path[len("/api/autotest/screenshots/") :]
            )
            safe_name = os.path.basename(file_name)
            full_path = SCREENS_DIR / safe_name
            if full_path.exists() and full_path.is_file():
                data = full_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self._send_cors()
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self._send_json({"error": "Screenshot not found"}, HTTPStatus.NOT_FOUND)
            return

        if path == "/api/autotest/overview":
            env_vars = parse_dot_env()
            portal_cfg = load_portal_config()
            cert_files = (
                sorted(
                    p.name
                    for p in CERTS_DIR.iterdir()
                    if p.is_file() and p.suffix.lower() in (".p12", ".pfx")
                )
                if CERTS_DIR.exists()
                else []
            )
            bot_username = resolve_telegram_bot_username(env_vars.get("TG_TOKEN", ""))
            tg_bot_url = portal_cfg.get("tgBotUrl") or (
                f"https://t.me/{bot_username}"
                if bot_username
                else "https://web.telegram.org"
            )
            tg_group_url = (
                portal_cfg.get("tgGroupUrl")
                or "https://web.telegram.org/k/#-1004330136846"
            )

            with STATE_LOCK:
                all_runs = sorted(
                    ACTIVE_RUNS.values(),
                    key=lambda r: int(r.get("runNumber", 0)),
                    reverse=True,
                )

            modules_out = []
            for m in MODULE_DEFINITIONS:
                last_run = next(
                    (r for r in all_runs if m["key"] in r.get("moduleKeys", [])),
                    None,
                )
                modules_out.append(
                    {
                        **m,
                        "checksCount": len(m["checks"]),
                        "lastStatus": last_run["status"] if last_run else "passed",
                        "lastRunAt": (
                            last_run["startedAt"] if last_run else "Готов к запуску"
                        ),
                    }
                )

            self._send_json(
                {
                    "envConfig": {
                        "baseUrl": "https://testportal.rgbgroup.kz",
                        "creatorLogin": env_vars.get(
                            "RGB_ACCOUNT1_LOGIN", "jyktmargyplay2@gmail.com"
                        ),
                        "creatorPassword": env_vars.get(
                            "RGB_ACCOUNT1_PASSWORD", "12341234"
                        ),
                        "customerLogin": env_vars.get(
                            "RGB_ACCOUNT3_LOGIN", "marshar244@gmail.com"
                        ),
                        "customerPassword": env_vars.get(
                            "RGB_ACCOUNT3_PASSWORD", "12341234"
                        ),
                        "customerNcaPassword": env_vars.get(
                            "NCA_KEY2_PASSWORD", "Aa1979"
                        ),
                        "customerCert": next(
                            (f for f in cert_files if f.startswith("GOST512")),
                            "GOST512_696b87337ae028053af0886c0df3bafc49b4bde0.p12",
                        ),
                        "contractorLogin": env_vars.get(
                            "RGB_ACCOUNT2_LOGIN", "hhuh8918@gmail.com"
                        ),
                        "contractorPassword": env_vars.get(
                            "RGB_ACCOUNT2_PASSWORD", "12341234"
                        ),
                        "contractorNcaPassword": env_vars.get(
                            "NCA_KEY1_PASSWORD", "Aa200616."
                        ),
                        "contractorCert": next(
                            (f for f in cert_files if f.startswith("GOST2015")),
                            "GOST2015_13-02-2026-18_04.p12",
                        ),
                        "availableCerts": cert_files,
                        "extraSigners": portal_cfg.get("extraSigners", []),
                        "tgEnabled": env_vars.get("TG_ENABLED", "1") == "1",
                        "tgChats": env_vars.get("TG_CHATS", "629457841,-1004330136846"),
                        "tgBotUsername": bot_username,
                        "tgBotUrl": tg_bot_url,
                        "tgGroupUrl": tg_group_url,
                        "googleSheetId": env_vars.get(
                            "GOOGLE_SPREADSHEET_ID",
                            "1EoM1ckRUfeGoz0ag48F8VSGpL7OcpLjEXW6QFbijfZU",
                        ),
                        "googleSheetUrl": GOOGLE_SHEET_URL,
                        "defaultHeadless": True,
                    },
                    "modules": modules_out,
                    "runs": all_runs,
                    "screenshots": get_latest_screenshots(limit=12),
                }
            )
            return

        if path.startswith("/api/autotest/runs/"):
            run_id = path[len("/api/autotest/runs/") :].strip("/")
            with STATE_LOCK:
                run = ACTIVE_RUNS.get(run_id)
                if run and run["status"] == "running":
                    run["durationSec"] = max(
                        1, round((time.time() * 1000 - run["startedTs"]) / 1000)
                    )
            if not run:
                self._send_json({"error": "Run not found"}, HTTPStatus.NOT_FOUND)
                return
            self._send_json(run)
            return

        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/autotest/config":
                payload = self._read_json_body()
                uploaded_certs = payload.get("uploadedCerts") or []
                if uploaded_certs:
                    CERTS_DIR.mkdir(parents=True, exist_ok=True)
                    for cert in uploaded_certs:
                        fname = cert.get("fileName")
                        b64 = cert.get("base64")
                        if fname and b64:
                            safe_name = os.path.basename(fname)
                            (CERTS_DIR / safe_name).write_bytes(base64.b64decode(b64))

                mapping = [
                    ("creatorLogin", "RGB_ACCOUNT1_LOGIN"),
                    ("creatorPassword", "RGB_ACCOUNT1_PASSWORD"),
                    ("creatorPassword", "RGB_ACCOUNT1_PASSWORD_ALT"),
                    ("customerLogin", "RGB_ACCOUNT3_LOGIN"),
                    ("customerPassword", "RGB_ACCOUNT3_PASSWORD"),
                    ("customerNcaPassword", "NCA_KEY2_PASSWORD"),
                    ("contractorLogin", "RGB_ACCOUNT2_LOGIN"),
                    ("contractorPassword", "RGB_ACCOUNT2_PASSWORD"),
                    ("contractorNcaPassword", "NCA_KEY1_PASSWORD"),
                    ("tgChats", "TG_CHATS"),
                ]
                for field, env_key in mapping:
                    if payload.get(field):
                        update_dot_env_key(env_key, str(payload[field]))

                if payload.get("customerCert"):
                    update_dot_env_key(
                        "NCA_KEY2_PATH",
                        str(CERTS_DIR / os.path.basename(str(payload["customerCert"]))),
                    )
                if payload.get("contractorCert"):
                    update_dot_env_key(
                        "NCA_KEY1_PATH",
                        str(
                            CERTS_DIR / os.path.basename(str(payload["contractorCert"]))
                        ),
                    )
                if payload.get("scheduleTime"):
                    update_dot_env_key(
                        "AUTOTEST_SCHEDULE_TIME", str(payload["scheduleTime"])
                    )
                if "scheduleEnabled" in payload:
                    update_dot_env_key(
                        "AUTOTEST_SCHEDULE_ENABLED",
                        "1" if payload["scheduleEnabled"] else "0",
                    )

                save_portal_config(
                    {
                        "extraSigners": payload.get("extraSigners", []),
                        "tgBotUrl": payload.get("tgBotUrl"),
                        "tgGroupUrl": payload.get("tgGroupUrl"),
                        "scheduleTime": payload.get("scheduleTime"),
                        "scheduleEnabled": payload.get("scheduleEnabled"),
                    }
                )
                self._send_json({"ok": True})
                return

            if path == "/api/autotest/runs":
                payload = self._read_json_body()
                run = start_autotest_run(payload)
                self._send_json(run)
                return

            if path.startswith("/api/autotest/runs/") and path.endswith("/stop"):
                run_id = path[len("/api/autotest/runs/") : -len("/stop")].strip("/")
                with STATE_LOCK:
                    proc = ACTIVE_PROCESSES.pop(run_id, None)
                    run = ACTIVE_RUNS.get(run_id)
                    if run:
                        run["status"] = "cancelled"
                        run["durationSec"] = max(
                            1, round((time.time() * 1000 - run["startedTs"]) / 1000)
                        )
                        for st in run["steps"]:
                            if st["status"] in ("running", "pending"):
                                st["status"] = "skipped"
                                st["durationLabel"] = "остановлен"
                        run["consoleTail"].append(
                            "[ОСТАНОВЛЕНО] Процесс автотеста и браузер Chrome принудительно закрыты пользователем."
                        )

                kill_process_and_chrome(proc)

                env_vars = parse_dot_env()
                token = env_vars.get("TG_TOKEN", "")
                chats = [
                    c.strip()
                    for c in env_vars.get("TG_CHATS", "").split(",")
                    if c.strip()
                ]
                if token and chats and run:
                    passed = sum(1 for s in run["steps"] if s["status"] == "passed")
                    stop_text = "\n".join(
                        [
                            f"⏹ <b>Автотест #{run['runNumber']} остановлен пользователем</b>",
                            f"📋 <b>Модули:</b> {run['title']}",
                            f"👤 <b>Остановил:</b> {run['startedBy']}",
                            f"⏱ <b>Выполнено до остановки:</b> {passed} из {len(run['steps'])} этапов ({run['durationSec']} сек)",
                            "🖥 <i>Тестовое окно браузера Chrome закрыто.</i>",
                        ]
                    )
                    for cid in chats:
                        try:
                            requests.post(
                                f"https://api.telegram.org/bot{token}/sendMessage",
                                json={
                                    "chat_id": cid,
                                    "text": stop_text,
                                    "parse_mode": "HTML",
                                },
                                timeout=8,
                            )
                        except Exception:
                            pass

                self._send_json({"ok": True, "run": run})
                return

            if path.startswith("/api/autotest/runs/") and path.endswith(
                "/send-telegram"
            ):
                run_id = path[len("/api/autotest/runs/") : -len("/send-telegram")].strip(
                    "/"
                )
                with STATE_LOCK:
                    run = ACTIVE_RUNS.get(run_id)
                if not run:
                    self._send_json({"error": "Run not found"}, HTTPStatus.NOT_FOUND)
                    return

                env_vars = parse_dot_env()
                token = env_vars.get("TG_TOKEN", "")
                chats = [
                    c.strip()
                    for c in env_vars.get("TG_CHATS", "").split(",")
                    if c.strip()
                ]
                if not token or not chats:
                    self._send_json(
                        {"error": "TG_TOKEN или TG_CHATS не заданы в .env"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return

                passed = sum(1 for s in run["steps"] if s["status"] == "passed")
                failed = sum(1 for s in run["steps"] if s["status"] == "failed")
                total = len(run["steps"])
                icon = (
                    "⏹"
                    if run["status"] == "cancelled"
                    else ("✅" if failed == 0 else "🔥")
                )
                status_word = (
                    "ОСТАНОВЛЕН"
                    if run["status"] == "cancelled"
                    else ("УСПЕШНО" if failed == 0 else "ЕСТЬ ОШИБКИ")
                )
                mins, secs = divmod(int(run["durationSec"]), 60)
                dur_str = f"{mins} мин {secs} сек" if mins > 0 else f"{secs} сек"

                lines = [
                    f"{icon} <b>Автотест: {run['title']} — {status_word}</b> ({passed}/{total})",
                    f"⏱ <b>Длительность:</b> {dur_str} · 🔐 <b>Режим:</b> {run['ecpMode']}",
                    f"👤 <b>Запустил:</b> {run['startedBy']} ({run['accountLogin']})",
                    "",
                ]
                urls = run.get("createdUrls") or []
                if len(urls) == 1:
                    lines.extend([f"🔗 <b>Созданный документ:</b> {urls[0]}", ""])
                elif len(urls) > 1:
                    lines.append("🔗 <b>Созданные документы:</b>")
                    lines.extend(f"  • {u}" for u in urls)
                    lines.append("")

                if run.get("statusChain"):
                    lines.extend(
                        [f"🔄 <b>Цепочка статусов:</b> {run['statusChain']}", ""]
                    )

                lines.append("<b>Этапы сценария:</b>")
                for st in run["steps"][:25]:
                    st_icon = (
                        "✅"
                        if st["status"] == "passed"
                        else (
                            "❌"
                            if st["status"] == "failed"
                            else ("⏳" if st["status"] == "running" else "⏸")
                        )
                    )
                    reason = f" — {st['reason']}" if st.get("reason") else ""
                    lines.append(f"{st['index']}. {st_icon} {st['name']}{reason}")

                text = "\n".join(lines)[:3900]
                for cid in chats:
                    requests.post(
                        f"https://api.telegram.org/bot{token}/sendMessage",
                        json={"chat_id": cid, "text": text, "parse_mode": "HTML"},
                        timeout=10,
                    )
                with STATE_LOCK:
                    run["telegramSent"] = True
                    run["consoleTail"].append(
                        f"[TELEGRAM] Отчёт успешно отправлен в чаты: {', '.join(chats)}"
                    )
                self._send_json({"ok": True, "chats": chats})
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    SCREENS_DIR.mkdir(parents=True, exist_ok=True)
    CERTS_DIR.mkdir(parents=True, exist_ok=True)

    threading.Thread(target=_scheduler_loop, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), AutotestRequestHandler)
    print(
        f"[AUTOTEST-SERVER] Слушаем http://{HOST}:{PORT} | Время Алматы: "
        f"{datetime.now(ALMATY_TZ).strftime('%d.%m.%Y %H:%M:%S')} (UTC+5)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[AUTOTEST-SERVER] Остановка сервера...", flush=True)
        server.server_close()


if __name__ == "__main__":
    main()
