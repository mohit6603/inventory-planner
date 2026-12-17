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
BUYING_LIMIT_CENTS = 2_000_000  # $20,000 of orders a day, so there is not always money for everything
MAX_COVER_DAYS = 45  # an order may not pile up more than this many days of sales
MIN_ORDER_DAYS = 7  # an order for less than a week of sales is not worth a delivery
BIG_ORDER_CENTS = 500_000  # the agent must test an order this big against weaker demand before suggesting it

# --- This machine ---------------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "inventory.db"

# The agent's AI model: any service that speaks the OpenAI chat format and can call tools. The defaults are Google
# Gemini's free tier. With no key the built-in rules decide instead.
AGENT_API_KEY = os.getenv("AGENT_API_KEY", "")
AGENT_BASE_URL = os.getenv("AGENT_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
# In order of preference. Each free model has its own allowance and is sometimes overloaded, so the next takes over.
AGENT_MODELS = os.getenv(
    "AGENT_MODELS",
    "gemini-3-flash-preview,gemini-3.6-flash,gemini-3.1-flash-lite,gemini-3.5-flash-lite",
).split(",")
AGENT_TIMEOUT = float(os.getenv("AGENT_TIMEOUT", "25"))  # seconds to wait for one answer before trying another model
AGENT_MAX_TURNS = 30  # a run that has not finished by then is stopped
AGENT_RUNS_PER_DAY = int(os.getenv("AGENT_RUNS_PER_DAY", "30"))  # so one visitor cannot use up the free allowance

# Azure Blob Storage, used to keep the database when the container restarts. Optional.
STORAGE_ACCOUNT_URL = os.getenv("STORAGE_ACCOUNT_URL", "")
STORAGE_CONTAINER = os.getenv("STORAGE_CONTAINER", "planner")

# Run one check automatically each day (UTC).
DAILY_CHECK = os.getenv("DAILY_CHECK", "on") == "on"
