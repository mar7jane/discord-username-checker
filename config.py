"""All settings in one place."""

import os
from pathlib import Path

from dotenv import load_dotenv

VERSION = "1.0.0-alpha"

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip() or None

# Files
AVAILABLE_FILE = BASE_DIR / "available.txt"
ERRORS_FILE = BASE_DIR / "errors.txt"
CHECKED_FILE = BASE_DIR / "checked.txt"
PROGRESS_FILE = BASE_DIR / "progress.json"
NAMES_FILE = BASE_DIR / "names.txt"

# Webhook
WEBHOOK_BATCH_INTERVAL = 5.0   # seconds
WEBHOOK_TIMEOUT = 10           # seconds
WEBHOOK_MAX_RETRIES = 3
WEBHOOK_MAX_WAIT = 30.0        # longer 429 waits postpone the batch instead
WEBHOOK_USERNAME = "Username Checker"
WEBHOOK_COLOR_FOUND = 0x57F287
WEBHOOK_COLOR_SUMMARY = 0x5865F2

# UI
LARGE_TASK_WARNING = 10_000
SHUFFLE_LIMIT = 1_000_000      # shuffling loads all candidates into memory
REQUEST_LATENCY_ESTIMATE = 0.25  # seconds, used for the time estimate
FEED_SIZE = 10

# Discord endpoint (unofficial, used by the sign-up form; no token needed)
CHECK_URL = "https://discord.com/api/v9/unique-username/username-attempt-unauthed"
REQUEST_TIMEOUT = 10  # seconds
USER_AGENT = f"discord-username-checker/{VERSION} (+python-requests)"

# Adaptive delay, seconds
START_DELAY = 1.0
MIN_DELAY = 0.2
MAX_DELAY = 30.0
SPEEDUP_EVERY = 10
SPEEDUP_FACTOR = 0.9
SLOWDOWN_FACTOR = 1.5

DEFAULT_RETRY_AFTER = 5.0  # when a 429 has no retry_after

# Errors other than 429
MAX_ATTEMPTS = 5
ERROR_BACKOFF = 2.0   # 2, 4, 6, 8 s
