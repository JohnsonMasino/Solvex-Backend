"""OpenAPI examples + frontend guide for the Trading Signals endpoints."""
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, inline_serializer
from rest_framework import serializers

# ---------------------------------------------------------------------------
# Frontend guide (rendered as markdown in Swagger on GET /signals/eligibility/)
# ---------------------------------------------------------------------------
ELIGIBILITY_GUIDE = """
Tells the frontend whether the **logged-in user** may open the Trading Signal page and, if so,
**which ONE signal and which USD price** to show them.

The user is identified from the JWT. **Do not send an email or user id.** The backend reads the
account email from the token and looks it up in the list admins maintain in
*Admin console > Trading Signals > Eligible emails*. Each row of that list holds
**email + signal + amount (USD)**.

- Match is **case-insensitive** (`Jane@Mail.com` == `jane@mail.com`).
- Only rows with **Is active = ticked** count.
- Admin changes apply **immediately**. There is no cache. Always call this endpoint on every page open.
- A non-eligible user gets **HTTP 200** with `eligible: false` and `signal: null`. This is not an error,
  so do not put it in your `catch`.
- Only real errors (`401`) arrive as error responses.

> **What changed from the previous version:** the 10 plans and their prices are **no longer a constant
> array in the frontend**. The page now renders **exactly one signal** (`data.signal`), with the price set
> by the admin for that user. Delete the `SIGNALS` array and the `tierFor(price)` helper. Keep only the
> tier-to-colour/icon map.

---
### Response shape

| Field | Type | Meaning |
|---|---|---|
| `data.eligible` | boolean | May this user open the page? |
| `data.message` | string | User-facing text, safe to show as-is |
| `data.signal` | object \\| null | The signal assigned to this user. `null` when `eligible` is false |
| `data.signal.id` | number | Signal id, 1 to 10 (same ids as before) |
| `data.signal.name` | string | e.g. `Volatility Expansion` |
| `data.signal.description` | string | Preset description of the signal |
| `data.signal.tier` | string | `Bronze`, `Silver`, `Gold`, `Platinum`, `Sapphire`, `Emerald`, `Ruby`, `Amethyst`, `Diamond` or `Royal Diamond` |
| `data.signal.price` | number | USD amount the admin set for **this user** (JSON number, e.g. `1500.0`) |

**Tier is now fixed per signal, not derived from the price.** Admins can set any amount, so do not
compute the tier from `price`. Use `signal.tier` to pick the colour and icon:

| Tier | Colour | Icon (lucide) |
|---|---|---|
| Bronze | `#E0894B` | Medal |
| Silver | `#C3CFDB` | Star (filled) |
| Gold | `#FFC83D` | Star (filled) |
| Platinum | `#8FE3F0` | Award |
| Sapphire | `#5B9DFF` | Gem |
| Emerald | `#3DDC97` | Gem |
| Ruby | `#FF6B81` | Gem |
| Amethyst | `#B58CFF` | Gem |
| Diamond | `#7DF3FF` | Gem (shimmer) |
| Royal Diamond | `#FFD76A` | Crown (filled, shimmer) |

---
### Frontend flow: end to end

**1. Page load: check eligibility and get the signal**

```js
// SignalsPage mount
const res = await api.get("/api/signals/eligibility/");
const { eligible, message, signal } = res.data.data;

if (!eligible) {
  // show the "not eligible" card (or toast.error(message) and navigate("/dashboard"))
  return;
}

// signal = { id: 6, name: "Volatility Expansion", description: "...", tier: "Emerald", price: 1500.0 }
setSignal(signal);
```

Show a loading state until this resolves. **Do not flash the signal card** before the answer arrives.
On `401`, follow your normal refresh-token / logout flow.

**2. Render ONE signal card**

Render a single card from `data.signal` (no list, no grid of 10). Name, description, tier and price all
come from the response. Use `signal.price` everywhere the old code used `signal.price`
(e.g. `usdFmt.format(signal.price)`), so `calcAmounts(signal.price, rates)` and the pop-up keep
working unchanged.

```js
const tier = TIER_STYLES[signal.tier];   // { color, Icon, filled, shimmer }
```

**3. User clicks the card: show the pop-up**

The modal must tell the user to **send the exact USD amount of the signal** and display the equivalent in
**USDT, BTC and ETH**:
usdt = price / USDT_USD_RATE
btc = price / BTC_USD_RATE
eth = price / ETH_USD_RATE

Use the same rate source as before so the numbers match the Deposit page. Suggested display precision:
USDT 2 dp, BTC 8 dp, ETH 6 dp. Do not let the user edit the amount in the pop-up.

**4. Pop-up "Proceed to deposit": go to Deposit with prefill**

```js
navigate("/dashboard/deposit", {
  state: {
    fromSignal: {
      id: signal.id, name: signal.name, usd: signal.price,
      usdt, btc, eth,   // computed in step 3
    },
  },
});
```

Treat the prefill as a convenience only. The deposit endpoints still validate everything server-side.

**5. What the backend does NOT do**

This app only answers "is this email on the list, and which signal at what price?". It does not create
orders, charge users, activate signals or send signals. The payment is a normal wallet deposit. The
backend also does **not** check that the deposited amount matches `signal.price`. An admin confirms
that by hand.

**6. After payment: see who has purchased**

Once an admin confirms a payment, they add the buyer's email to the purchased list. See
`GET /signals/purchases/` for how the frontend reads it.

---
### Admin guide (non-technical)

*Admin console > Trading Signals > Eligible emails*

| Task | How |
|---|---|
| Make a user eligible | **Add eligible email**, enter the exact email they registered with, **choose the Signal** from the dropdown (10 options), **enter the Amount in USD**, **Save** |
| Change the signal or price for a user | Open the row, change **Signal** and/or **Amount**, **Save**. Applies immediately |
| Remove a user | Open the row > **Delete**, or tick rows in the list and use *Delete selected* |
| Pause without deleting | Untick **Is active** (also toggleable directly in the list), or use the bulk actions |
| Edit an email | Open the row, change it, **Save** |
| Find someone | Use the search box (email or note). Filter by signal or active status on the right |

Each email can have **only one row**, so a user sees exactly one signal. To switch their signal, edit
their row instead of adding a new one. Duplicates are rejected, and `Jane@x.com` and `jane@x.com`
count as the same email.

Example: `example@gmail.com` + `Volatility Expansion` + `1500.00` means that user sees only
*Volatility Expansion* priced at **$1,500.00**.
"""

PURCHASES_GUIDE = """
Returns the list of emails that have **purchased a trading signal**, plus a flag telling the
frontend whether the **logged-in user** is one of them.

The user is identified from the JWT. **Do not send an email or user id.** The list is maintained by
admins in *Admin console > Trading Signals > Purchased emails*, exactly like the Eligible emails list.

- Only rows with **Is active = ticked** are returned.
- Emails are returned in **lowercase**, newest purchase first.
- `data.purchased` is `true` when the **logged-in user's own email** is on the list (case-insensitive).
- `data.count` is the number of items in `data.emails`.
- An empty list is **not an error**: you get HTTP 200 with `count: 0` and `emails: []`.
- Admin changes apply **immediately**. There is no cache. Call this endpoint every time the page opens.
- Only real errors (`401`) arrive as error responses.

---
### Response shape

| Field | Type | Meaning |
|---|---|---|
| `data.count` | number | How many purchased emails are returned |
| `data.purchased` | boolean | Has the logged-in user purchased? |
| `data.emails` | array | Each item: `{ "email": string, "purchased_at": ISO datetime }` |

`purchased_at` is the moment the admin added the email (UTC, ISO 8601).

---
### Frontend flow

```js
// Load the purchases list
const res = await api.get("/api/signals/purchases/");
const { count, purchased, emails } = res.data.data;

if (purchased) {
  // The logged-in user has bought a signal: show the "purchased" state
}

// Render the list
emails.forEach(({ email, purchased_at }) => {
  // e.g. show email + new Date(purchased_at).toLocaleDateString()
});
```

Show a loading state until the request resolves. On `401`, follow your normal refresh-token / logout flow.

**What the backend does NOT do:** it does not detect payments or add emails automatically. An admin
adds the email by hand after confirming the user's deposit.

---
### Admin guide (non-technical)

*Admin console > Trading Signals > Purchased emails*

| Task | How |
|---|---|
| Record a purchase | **Add purchased email**, enter the exact email the user registered with, **Save** |
| Hide a purchase | Untick **Is active** (also toggleable directly in the list), or use the bulk actions |
| Remove a purchase | Open the row > **Delete**, or tick rows in the list and use *Delete selected* |
| Edit an email | Open the row, change it, **Save** |
| Find someone | Use the search box (email or note) |

Duplicates are rejected, and `Jane@x.com` and `jane@x.com` count as the same email.
"""

ELIGIBLE_EXAMPLE = {
    "success": True,
    "message": "Success",
    "data": {
        "eligible": True,
        "message": "You are eligible to activate a trading signal.",
        "signal": {
            "id": 6,
            "name": "Volatility Expansion",
            "description": "Monitors potential increases in market volatility",
            "tier": "Emerald",
            "price": 1500.0,
        },
    },
}

NOT_ELIGIBLE_EXAMPLE = {
    "success": True,
    "message": "Success",
    "data": {
        "eligible": False,
        "message": "You are not eligible for a trading signal at this time.",
        "signal": None,
    },
}

PURCHASES_EXAMPLE = {
    "success": True,
    "message": "Success",
    "data": {
        "count": 2,
        "purchased": True,
        "emails": [
            {"email": "jane@mail.com", "purchased_at": "2026-10-28T14:32:10.123456Z"},
            {"email": "john@mail.com", "purchased_at": "2026-10-20T09:05:44.987654Z"},
        ],
    },
}

PURCHASES_EMPTY_EXAMPLE = {
    "success": True,
    "message": "Success",
    "data": {"count": 0, "purchased": False, "emails": []},
}

# --------------------------------------------------------------------------- #
# Error docs
# --------------------------------------------------------------------------- #
_ERROR_SERIALIZER = inline_serializer(
    name="SignalsErrorEnvelope",
    fields={
        "success": serializers.BooleanField(default=False),
        "message": serializers.CharField(),
        "code": serializers.CharField(),
        "errors": serializers.DictField(
            child=serializers.ListField(child=serializers.CharField()), required=False
        ),
        "data": serializers.JSONField(allow_null=True, required=False),
    },
)


def signals_error(description, *variants):
    examples = [
        OpenApiExample(
            v["code"],
            value={
                "success": False, "message": v["message"], "code": v["code"],
                "errors": v.get("errors") or {}, "data": v.get("data"),
            },
            response_only=True,
        )
        for v in variants
    ]
    return OpenApiResponse(response=_ERROR_SERIALIZER, description=description, examples=examples)


UNAUTHENTICATED = signals_error(
    "Missing, invalid or expired access token.",
    {"code": "not_authenticated", "message": "Authentication credentials were not provided."},
    {"code": "token_not_valid", "message": "Given token not valid for any token type."},
)