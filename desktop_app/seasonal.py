"""Automatic Seasonal Theme Engine for Fusync AI.

Detects the active season from the local calendar date using a South Asian /
Bangladesh-aware mapping (with standard meteorological months also represented),
and returns a refined executive palette that the desktop UI applies via CSS
custom properties.

Season mapping (Bangladesh / South Asia):
    Winter   Dec 1  - Feb 28
    Spring   Mar 1  - Mar 31   (transitional, emerald leaf)
    Summer   Apr 1  - May 31   (warm solar champagne & amber gold)
    Monsoon  Jun 1  - Sep 30   (deep sapphire & rain-mist cyan)
    Autumn   Oct 1  - Nov 30   (golden harvest & warm bronze)
"""

from __future__ import annotations

import calendar
from datetime import date, datetime
from typing import Dict, Optional

SEASONS = ("winter", "spring", "summer", "monsoon", "autumn")

# Months -> season (Bangladesh / South Asian climate mapping)
MONTH_SEASON = {
    1: "winter",
    2: "winter",
    3: "spring",
    4: "summer",
    5: "summer",
    6: "monsoon",
    7: "monsoon",
    8: "monsoon",
    9: "monsoon",
    10: "autumn",
    11: "autumn",
    12: "winter",
}

SEASON_META = {
    "summer": {
        "label": "Summer",
        "icon": "☀",
        "name": "Warm Solar Champagne",
        "description": "Warm horizon glow with champagne & amber gold accents",
    },
    "monsoon": {
        "label": "Monsoon",
        "icon": "☂",
        "name": "Deep Sapphire & Rain-Mist",
        "description": "Sapphire blues with subtle rain-shimmer glass",
    },
    "autumn": {
        "label": "Autumn",
        "icon": "❧",
        "name": "Golden Harvest & Bronze",
        "description": "Warm bronze and harvest amber tones",
    },
    "winter": {
        "label": "Winter",
        "icon": "❄",
        "name": "Arctic Frost & Ice Platinum",
        "description": "Crisp frosted glass borders with ice platinum accents",
    },
    "spring": {
        "label": "Spring",
        "icon": "✿",
        "name": "Emerald Leaf & Soft Gold",
        "description": "Fresh emerald accents with soft champagne highlights",
    },
}

PALETTES = {
    "summer": {
        "accent": "#E5C158",
        "accent-bright": "#F59E0B",
        "accent-soft": "#F3D98B",
        "accent-deep": "#B8892E",
        "accent-rgb": "229, 193, 88",
        "glow-a": "rgba(245, 158, 11, 0.20)",
        "glow-b": "rgba(229, 193, 88, 0.12)",
        "header-tint": "linear-gradient(110deg, rgba(245,158,11,0.10) 0%, rgba(229,193,88,0.03) 45%, transparent 75%)",
        "border-tint": "rgba(229, 193, 88, 0.20)",
        "glass-effect": "warm-horizon",
    },
    "monsoon": {
        "accent": "#38BDF8",
        "accent-bright": "#0284C7",
        "accent-soft": "#7DD3FC",
        "accent-deep": "#0369A1",
        "accent-rgb": "56, 189, 248",
        "glow-a": "rgba(2, 132, 199, 0.22)",
        "glow-b": "rgba(56, 189, 248, 0.10)",
        "header-tint": "linear-gradient(110deg, rgba(2,132,199,0.13) 0%, rgba(56,189,248,0.04) 45%, transparent 75%)",
        "border-tint": "rgba(56, 189, 248, 0.22)",
        "glass-effect": "rain-shimmer",
    },
    "autumn": {
        "accent": "#FBBF24",
        "accent-bright": "#D97706",
        "accent-soft": "#FDE68A",
        "accent-deep": "#B45309",
        "accent-rgb": "251, 191, 36",
        "glow-a": "rgba(217, 119, 6, 0.20)",
        "glow-b": "rgba(251, 191, 36, 0.10)",
        "header-tint": "linear-gradient(110deg, rgba(217,119,6,0.12) 0%, rgba(251,191,36,0.03) 45%, transparent 75%)",
        "border-tint": "rgba(251, 191, 36, 0.20)",
        "glass-effect": "harvest",
    },
    "winter": {
        "accent": "#60A5FA",
        "accent-bright": "#E2E8F0",
        "accent-soft": "#BFDBFE",
        "accent-deep": "#3B82F6",
        "accent-rgb": "96, 165, 250",
        "glow-a": "rgba(96, 165, 250, 0.16)",
        "glow-b": "rgba(226, 232, 240, 0.08)",
        "header-tint": "linear-gradient(110deg, rgba(96,165,250,0.10) 0%, rgba(226,232,240,0.04) 45%, transparent 75%)",
        "border-tint": "rgba(226, 232, 240, 0.28)",
        "glass-effect": "frosted",
    },
    "spring": {
        "accent": "#10B981",
        "accent-bright": "#F3D98B",
        "accent-soft": "#6EE7B7",
        "accent-deep": "#059669",
        "accent-rgb": "16, 185, 129",
        "glow-a": "rgba(16, 185, 129, 0.17)",
        "glow-b": "rgba(243, 217, 139, 0.08)",
        "header-tint": "linear-gradient(110deg, rgba(16,185,129,0.11) 0%, rgba(243,217,139,0.04) 45%, transparent 75%)",
        "border-tint": "rgba(16, 185, 129, 0.20)",
        "glass-effect": "bloom",
    },
}


def detect_season(on_date: Optional[date] = None) -> str:
    """Return the season key for the given local date (defaults to today)."""
    d = on_date or date.today()
    return MONTH_SEASON.get(d.month, "summer")


def resolve_season(override: Optional[str] = None, on_date: Optional[date] = None) -> Dict:
    """Resolve active season with optional manual override.

    `override` may be 'auto' (or empty/None) for calendar auto-detection,
    or one of SEASONS to preview/lock a season.
    """
    auto = detect_season(on_date)
    override_key = (override or "auto").strip().lower()
    if override_key not in SEASONS:
        override_key = "auto"
    active = auto if override_key == "auto" else override_key
    d = on_date or date.today()
    meta = dict(SEASON_META[active])
    palette = dict(PALETTES[active])
    return {
        "auto_season": auto,
        "active_season": active,
        "override": override_key,
        "mode": "Auto" if override_key == "auto" else "Manual",
        "date": d.isoformat(),
        "month": calendar.month_name[d.month],
        "label": meta["label"],
        "icon": meta["icon"],
        "name": meta["name"],
        "description": meta["description"],
        "palette": palette,
        "available": [
            {"key": s, "label": SEASON_META[s]["label"], "icon": SEASON_META[s]["icon"]}
            for s in SEASONS
        ],
    }


def css_variables(season: str) -> str:
    """Return CSS custom property declarations for a season."""
    p = PALETTES.get(season, PALETTES["summer"])
    return "\n".join(f"  --season-{k}: {v};" for k, v in p.items())
