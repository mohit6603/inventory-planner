"""Settings. Business rules are plain constants; anything that differs per machine comes from the environment."""

import os
from pathlib import Path

# --- Business rules -------------------------------------------------------------------------------

HISTORY_DAYS = 126  # 18 weeks of sales feed the forecast
COVER_DAYS = 14  # an order should last two weeks after it arrives
SERVICE_Z = 1.65  # safety stock sized so a product stays in stock in about 95% of cases
UNDERCUT_GAP = 0.05  # a competitor counts as undercutting once we are more than 5% dearer
MIN_MARGIN = 0.20  # never suggest a price that keeps less than 20% of it as margin
MIN_EVIDENCE_UNITS = 30  # expected sales needed before we trust a product's own reaction to a price gap
SNOOZE_DAYS = 3  # a rejected suggestion does not come back for this many days

# --- This machine ---------------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "inventory.db"

# Claude. Without credentials the built-in rules decide instead.
CLAUDE_MODEL = os.getenv("PLANNER_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = os.getenv("PLANNER_EFFORT", "medium")
CLAUDE_CHECKS_PER_DAY = int(os.getenv("CLAUDE_CHECKS_PER_DAY", "20"))  # spending guard for a public demo

# Azure Blob Storage, used to keep the database when the container restarts. Optional.
STORAGE_ACCOUNT_URL = os.getenv("STORAGE_ACCOUNT_URL", "")
STORAGE_CONTAINER = os.getenv("STORAGE_CONTAINER", "planner")

# Run one check automatically each day (UTC).
DAILY_CHECK = os.getenv("DAILY_CHECK", "on") == "on"
