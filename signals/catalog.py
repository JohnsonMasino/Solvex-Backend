"""
The fixed catalog of the 10 trading signals.

IDs match the ids the frontend already used (1 to 10). Only the *name, description and tier*
live here. The USD amount is NOT part of the catalog: the admin sets it per user.

Tier is fixed per signal (it used to be derived from the price on the frontend). The frontend maps
the tier title to its colour and icon.
"""

SIGNALS = [
    {"id": 1, "name": "Momentum Signals", "description": "Identifies strengthening price movement", "tier": "Bronze"},
    {"id": 2, "name": "Oversold Reversal", "description": "Watches for potential rebounds after declines", "tier": "Silver"},
    {"id": 3, "name": "Breakout Signals", "description": "Tracks potential moves beyond key price levels", "tier": "Gold"},
    {"id": 4, "name": "Premium Trend Signals", "description": "Follows established market trends", "tier": "Platinum"},
    {"id": 5, "name": "Support & Resistance", "description": "Identifies reactions near important price levels", "tier": "Sapphire"},
    {"id": 6, "name": "Volatility Expansion", "description": "Monitors potential increases in market volatility", "tier": "Emerald"},
    {"id": 7, "name": "Divergence Signals", "description": "Tracks differences between price and indicator movement", "tier": "Ruby"},
    {"id": 8, "name": "Multi-Timeframe Confluence", "description": "Combines analysis across multiple timeframes", "tier": "Amethyst"},
    {"id": 9, "name": "Liquidity Flow Signals", "description": "Studies liquidity and trading activity", "tier": "Diamond"},
    {
        "id": 10,
        "name": "Institutional Market Insights",
        "description": "Premium branding for a comprehensive market-analysis package",
        "tier": "Royal Diamond",
    },
]

SIGNAL_BY_ID = {s["id"]: s for s in SIGNALS}

# Used as `choices` on the model, so the admin gets a dropdown of the 10 signals.
SIGNAL_CHOICES = [(s["id"], s["name"]) for s in SIGNALS]