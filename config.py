"""
config.py — все настройки программы в одном месте.

Хотите поменять скорость, таймауты или имена файлов — меняйте здесь,
а не ищите числа по всему коду.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Папка, где лежит программа. Все файлы ищем/создаём относительно неё,
# поэтому неважно, из какой папки вы запускаете main.py.
BASE_DIR = Path(__file__).resolve().parent

# --- Секреты из .env ----------------------------------------------------------
# load_dotenv читает файл .env и кладёт его строки в переменные окружения.
# Сам .env в git не попадает (.gitignore), в репозитории только .env.example.
load_dotenv(BASE_DIR / ".env")

# Пустая строка или отсутствие переменной = webhook выключен (None).
WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip() or None

# --- Файлы --------------------------------------------------------------------

AVAILABLE_FILE = BASE_DIR / "available.txt"  # свободные ники
ERRORS_FILE = BASE_DIR / "errors.txt"        # ники, которые не удалось проверить
CHECKED_FILE = BASE_DIR / "checked.txt"      # всё проверенное: ник<TAB>результат
PROGRESS_FILE = BASE_DIR / "progress.json"   # прогресс текущего шаблона
NAMES_FILE = BASE_DIR / "names.txt"          # свой список ников

# --- Webhook ------------------------------------------------------------------

WEBHOOK_BATCH_INTERVAL = 5.0   # копим найденные ники и шлём раз в N секунд
WEBHOOK_TIMEOUT = 10           # секунд ждать ответа от Discord
WEBHOOK_MAX_RETRIES = 3        # попыток отправить одно сообщение
WEBHOOK_MAX_WAIT = 30.0        # если 429 просит ждать дольше — отложим отправку
WEBHOOK_USERNAME = "Username Checker"  # имя, под которым пишет вебхук
WEBHOOK_COLOR_FOUND = 0x57F287    # зелёный — найденные ники
WEBHOOK_COLOR_SUMMARY = 0x5865F2  # фирменный синий Discord — итог

# --- Discord: проверка ника ---------------------------------------------------

# Неофициальный эндпоинт формы регистрации Discord. Токен не нужен.
CHECK_URL = "https://discord.com/api/v9/unique-username/username-attempt-unauthed"

REQUEST_TIMEOUT = 10  # секунд ждать ответа, потом считаем это сетевой ошибкой

# Честно представляемся своим именем, а не притворяемся браузером.
USER_AGENT = "discord-username-checker/1.0 (+python-requests)"

# --- Адаптивная пауза между запросами -----------------------------------------

START_DELAY = 1.0        # с какой паузы начинаем, секунд
MIN_DELAY = 0.2          # быстрее этого не разгоняемся никогда
MAX_DELAY = 30.0         # медленнее этого не замедляемся (защита от "залипания")
SPEEDUP_EVERY = 10       # каждые N успешных запросов подряд...
SPEEDUP_FACTOR = 0.9     # ...пауза умножается на 0.9 (минус 10%)
SLOWDOWN_FACTOR = 1.5    # после 429 пауза умножается на 1.5

DEFAULT_RETRY_AFTER = 5.0  # сколько ждать после 429, если Discord не сказал сам

# --- Ошибки (не 429) ----------------------------------------------------------

MAX_ATTEMPTS = 5      # столько раз пробуем ник при ошибках, потом -> errors.txt
ERROR_BACKOFF = 2.0   # пауза после ошибки: 2 с, 4 с, 6 с... (растёт с каждой)
