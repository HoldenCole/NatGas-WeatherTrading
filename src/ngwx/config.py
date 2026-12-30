"""Every number the strategies depend on lives here."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"

CAPITAL = {"steady": 5000.0, "regular": 3500.0, "highrisk": 1500.0}
RISK_PER_TRADE = {"steady": 50.0, "regular": 100.0, "highrisk": 200.0}
STOP_LOSS = {"steady": 500.0, "regular": 525.0, "highrisk": 450.0}

# Fixed before any strategy result was viewed.
GAS_HOLDOUT = "2025-01-01"
KALSHI_HOLDOUT = "2026-01-01"

# Kalshi series -> (settlement station, standard-time UTC offset in hours)
CITIES = {
    "KXHIGHNY": ("KNYC", -5),
    "KXHIGHCHI": ("KMDW", -6),
    "KXHIGHMIA": ("KMIA", -5),
    "KXHIGHAUS": ("KAUS", -6),
    "KXHIGHDEN": ("KDEN", -7),
    "KXHIGHPHIL": ("KPHL", -5),
    "KXHIGHLAX": ("KLAX", -8),
}

# Rough share of US gas heating/cooling demand near each station (my weights).
GAS_STATIONS = {
    "KORD": 0.17, "KDTW": 0.10, "KMSP": 0.07, "KCLE": 0.09, "KNYC": 0.15,
    "KPHL": 0.08, "KBOS": 0.07, "KDCA": 0.06, "KATL": 0.06, "KDFW": 0.08,
    "KDEN": 0.04, "KSTL": 0.03,
}

# Daily-low markets for the same cities, listed since December 2025.
LOWS = {"KXLOWTNYC": ("KNYC", -5), "KXLOWTCHI": ("KMDW", -6), "KXLOWTMIA": ("KMIA", -5), "KXLOWTAUS": ("KAUS", -6),
        "KXLOWTDEN": ("KDEN", -7), "KXLOWTPHIL": ("KPHL", -5), "KXLOWTLAX": ("KLAX", -8)}
LOWS_HOLDOUT = "2026-07-01"
