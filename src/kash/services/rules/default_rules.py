"""Universal default rules and categories configuration for bootstrap and presets."""

from typing import Any

# Categories that mean "money moved between my own accounts" (never income/spending).
DEFAULT_TRANSFER_CATEGORY_NAMES = ("Transfers", "Credit Card Payment")

DEFAULT_CATEGORY_GROUPS: list[dict[str, Any]] = [
    {
        "name": "Essentials & Living",
        "sort_order": 1,
        "categories": [
            {"name": "Housing & Rent", "icon": "home", "color": "#0ea5e9", "sort_order": 1},
            {"name": "Groceries", "icon": "shopping-cart", "color": "#10b981", "sort_order": 2},
            {"name": "Utilities", "icon": "zap", "color": "#f59e0b", "sort_order": 3},
            {"name": "Transport", "icon": "car", "color": "#6366f1", "sort_order": 4},
            {"name": "Health", "icon": "heart", "color": "#ef4444", "sort_order": 5},
            {"name": "Insurance", "icon": "shield-check", "color": "#8b5cf6", "sort_order": 6},
        ],
    },
    {
        "name": "Discretionary & Lifestyle",
        "sort_order": 2,
        "categories": [
            {"name": "Dining & Takeout", "icon": "utensils", "color": "#f97316", "sort_order": 1},
            {"name": "Shopping", "icon": "shopping-bag", "color": "#ec4899", "sort_order": 2},
            {"name": "Subscriptions", "icon": "credit-card", "color": "#06b6d4", "sort_order": 3},
            {"name": "Leisure", "icon": "film", "color": "#a855f7", "sort_order": 4},
            {"name": "Personal Care", "icon": "smile", "color": "#14b8a6", "sort_order": 5},
            {"name": "Travel & Vacation", "icon": "plane", "color": "#3b82f6", "sort_order": 6},
        ],
    },
    {
        "name": "Income",
        "kind": "income",
        "sort_order": 3,
        "categories": [
            {"name": "Salary & Income", "icon": "dollar-sign", "color": "#059669", "sort_order": 1},
            {
                "name": "Freelance & Consulting",
                "icon": "briefcase",
                "color": "#10b981",
                "sort_order": 2,
            },
            {
                "name": "Investments & Dividends",
                "icon": "trending-up",
                "color": "#3b82f6",
                "sort_order": 3,
            },
            {"name": "Other Income", "icon": "gift", "color": "#84cc16", "sort_order": 4},
        ],
    },
    {
        "name": "Transfers & Financial",
        "sort_order": 4,
        "categories": [
            {
                "name": "Transfers",
                "icon": "arrow-left-right",
                "color": "#64748b",
                "sort_order": 1,
                "is_transfer": True,
            },
            {
                "name": "Credit Card Payment",
                "icon": "credit-card",
                "color": "#475569",
                "sort_order": 2,
                "is_transfer": True,
            },
            {"name": "Taxes & Fees", "icon": "receipt", "color": "#94a3b8", "sort_order": 3},
            {
                # Money sent to other people (Zelle, Cash App...). Real spending,
                # unlike Transfers. Money received this way stays uncategorized
                # ("other income") so you can file it as a payback yourself.
                "name": "Person to Person",
                "icon": "smartphone",
                "color": "#0891b2",
                "sort_order": 4,
            },
        ],
    },
]


UNIVERSAL_DEFAULT_RULES: list[dict[str, Any]] = [
    {
        "name": "Transport",
        "priority": 10,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"PILOT|FLYING / J|PETRO|TA #|TA / #|LOVE'S|SHEETZ|SHELL / OIL|BP#|"
                    r"AG / TRAVEL PLAZA|NOURIA|RUTTERS|SUPERCHARGE|E-Z\*PASS|UBER / \*TRIP|"
                    r"LYFT|CAR WASH|PARKING|SOUTHWES|SWA\*|Harrisburg Middletown"
                ),
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Transport"},
        ],
    },
    {
        "name": "Transfers",
        "priority": 10,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"Transfer to \*|Transfer from /|Transfer TO / :|Transfer FROM:|Withdrawal,|"
                    r"BARCLAYCARD|AMEX / EPAYMENT|DISCOVER DC / PYMNTS|SYF PAYMNT|"
                    r"Stewart Oshane Visa Direct|PAYPAL / INSTANT TRANSFER"
                ),
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Transfers"},
        ],
    },
    {
        "name": "Person to Person",
        "priority": 10,
        "conditions_op": "and",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": r"Zelle|ZELLE|CASH / APP|CASH APP|XOOM|VENMO|Venmo",
            },
            {"field": "amount", "op": "lt", "value": "0"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Person to Person"},
        ],
    },
    {
        "name": "Shopping",
        "priority": 10,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"AMAZON|WAL-MART|WALMART|TARGET|DOLLAR / TREE|BJS / WHOLESALE|BURLINGTON|"
                    r"MARSHALLS|ROSS / STORES|PRIMARK|HOME DEPOT|WALGREENS|AFFIRM|"
                    r"ZIP\* / GOOGLE PAY|BOSS / MONEY|LIME \(JAMAICA\)|MAILPAC|"
                    r"Accrue / for Snipes|SoNo Collection"
                ),
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Shopping"},
        ],
    },
    {
        "name": "Subscriptions",
        "priority": 15,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"YouTubePremium|YOUTUBEPREMIUM|SPOTIFY|Google / One|GOOGLE.*ONE|Workspace|"
                    r"WORKSPACE|GOOGLE.*CLOUD|SVCSFAHMULATRUC|Twitch|TWITCH|Trucker Path|"
                    r"TRUCKER PATH|CHATGPT|OPENAI|STARLINK|FRONTIER|TESLA.*SUBSCRIPTIO|"
                    r"SIMPLEFIN|DRUNKENSLUG|DKWEBHOSTIN|AMZNFreeTime"
                ),
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Subscriptions"},
        ],
    },
    {
        "name": "Groceries",
        "priority": 15,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": r"PRICERITE|FOOD / BAZAAR|GALA / FOODS|C TOWN|SHOPRITE",
            },
            {
                "field": "description",
                "op": "contains",
                "value": "Point Of Sale Withdrawal / BJS.COM EXP 800-257-2582 MAUS",
            },
        ],
        "actions": [
            {"op": "set_category_named", "value": "Groceries"},
        ],
    },
    {
        "name": "Personal Care",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": r"WIG N / COLOR|HAIR / PLUS|SHUBH / BEAUTY|SUPER BUBBLES",
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Personal Care"},
        ],
    },
    {
        "name": "Taxes & Fees",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": r"NSF FEE|International Fee|DISTRICT COURT|PASSPORT|ATI\*",
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Taxes & Fees"},
        ],
    },
    {
        "name": "Salary & Income",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": r"SALARY|PAYROLL|DIRECT DEPOSIT",
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Salary & Income"},
        ],
    },
    {
        "name": "Health",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"NATIONAL / INCOME LIFE|NATIONAL INCOME LIFE|"
                    r"EDGE / FITNESS|THE EDGE FITNESS"
                ),
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Health"},
        ],
    },
    {
        "name": "Leisure",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": r"Merge Cooking|Fishdom|MONOPOLY GO|MonopolyGo|STEAM GAMES|GWL / POCONOS",
            },
            {
                "field": "description",
                "op": "contains",
                "value": "Point Of Sale Withdrawal GIRL / SCOUTS OF THE USA 800-811-9342 NYUS",
            },
        ],
        "actions": [
            {"op": "set_category_named", "value": "Leisure"},
        ],
    },
    {
        "name": "Fast Food & Dining",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"MCDONALD|TACO BELL|HARDEE|CHICK-FIL-A|CHIPOTLE|WENDY|"
                    r"BURGER KING|SUBWAY|STARBUCKS|DUNKIN|CHEESECAKE"
                ),
            }
        ],
        "actions": [
            {"op": "set_category_named", "value": "Dining & Takeout"},
        ],
    },
    {
        "name": "Investments & Brokerage",
        "priority": 5,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"PURCHASE INTO CORE ACCOUNT|MONEY MARKET|SPAXX|"
                    r"FIDELITY|SCHWAB|VANGUARD|ROBINHOOD"
                ),
            },
        ],
        "actions": [
            {"op": "set_category_named", "value": "Investments & Dividends"},
        ],
    },
]

DEFAULT_MATCHING_RULES: list[dict[str, Any]] = [
    {
        "name": "Transfer Exact Match",
        "rule_type": "transfer",
        "priority": 10,
        "is_active": True,
        "action_mode": "links",
        "config": {
            "different_accounts": True,
            "amount_match_mode": "exact",
            "days_early": 2,
            "days_late": 2,
            "unique_candidate": True,
        },
    },
    {
        "name": "Recurring Payment Match",
        "rule_type": "recurring",
        "priority": 10,
        "is_active": True,
        "action_mode": "links",
        # Links bank payments to bill due dates (services/bills/service.py).
        # Without days_early/days_late the window depends on the bill's frequency.
        "config": {
            "same_account": True,
            "amount_match_mode": "within_percent",
            "amount_tolerance_percent": 25,
        },
    },
]


# --- Business profiles (ADR-023, docs/BUSINESS_PROFILE.md section 3) ---------------------
#
# Generic, for any small business; every name can be edited or hidden. They follow the
# expense lines of the US Schedule C, which also cover an S corporation's deductions; no
# tax lines are stored.

SALES_CATEGORY = "Sales & services"  # where deposits go by default
OWNER_DRAWS = "Owner draws"  # business -> owner (also the owner's income tax payments)
OWNER_CONTRIBUTIONS = "Owner contributions"  # owner -> business


def _cat(name: str, icon: str, color: str, order: int, **extra: Any) -> dict[str, Any]:
    return {"name": name, "icon": icon, "color": color, "sort_order": order, **extra}


BUSINESS_CATEGORY_GROUPS: list[dict[str, Any]] = [
    {
        "name": "Revenue",
        "kind": "income",
        "sort_order": 1,
        "categories": [
            _cat(SALES_CATEGORY, "dollar-sign", "#059669", 1),
            _cat("Other business income", "trending-up", "#10b981", 2),
        ],
    },
    {
        "name": "Cost of goods sold",
        "kind": "cost_of_sales",
        "sort_order": 2,
        "categories": [_cat("Inventory & materials", "package", "#a16207", 1)],
    },
    {
        "name": "Operating expenses",
        "kind": "expense",
        "sort_order": 3,
        "categories": [
            _cat(name, icon, color, order)
            for order, (name, icon, color) in enumerate(
                [
                    ("Advertising & marketing", "sparkles", "#ec4899"),
                    ("Vehicle & fuel", "car", "#6366f1"),
                    ("Commissions & fees", "receipt", "#f97316"),
                    ("Contract labor", "users", "#0ea5e9"),
                    ("Equipment", "box", "#64748b"),
                    ("Employee benefits", "heart", "#ef4444"),
                    ("Insurance", "lock", "#8b5cf6"),
                    ("Interest & loan fees", "landmark", "#475569"),
                    ("Legal & professional", "book-open", "#0f766e"),
                    ("Office expenses", "building", "#0891b2"),
                    ("Retirement plans", "target", "#059669"),
                    ("Rent & leases", "home", "#0284c7"),
                    ("Repairs & maintenance", "settings", "#b45309"),
                    ("Supplies", "shopping-bag", "#d946ef"),
                    ("Taxes & licenses", "receipt", "#94a3b8"),
                    ("Travel", "arrow-up-right", "#3b82f6"),
                    ("Meals", "utensils", "#f59e0b"),
                    ("Utilities", "zap", "#eab308"),
                    ("Phone & internet", "smartphone", "#06b6d4"),
                    ("Wages & payroll", "user", "#16a34a"),
                    ("Software & subscriptions", "database", "#7c3aed"),
                    ("Bank & payment fees", "bank", "#78716c"),
                    ("Shipping & postage", "package", "#ea580c"),
                    ("Education & training", "book-open", "#2563eb"),
                    ("Dues & memberships", "users", "#9333ea"),
                    ("Other expenses", "tag", "#64748b"),
                ],
                start=1,
            )
        ],
    },
    {
        # Moving money, never revenue or expense.
        "name": "Owner & financing",
        "kind": "expense",
        "sort_order": 4,
        "categories": [
            _cat(OWNER_DRAWS, "arrow-up-right", "#64748b", 1, is_transfer=True),
            _cat(OWNER_CONTRIBUTIONS, "arrow-down-left", "#64748b", 2, is_transfer=True),
            _cat("Transfers", "arrow-left-right", "#64748b", 3, is_transfer=True),
            _cat("Credit card payment", "credit-card", "#475569", 4, is_transfer=True),
            _cat("Loans", "landmark", "#475569", 5, is_transfer=True),
        ],
    },
]


def _business_rule(name: str, pattern: str, category: str, **extra: Any) -> dict[str, Any]:
    conditions: list[dict[str, Any]] = [{"field": "description", "op": "regex", "value": pattern}]
    if extra.get("money_out"):
        conditions.append({"field": "amount", "op": "lt", "value": "0"})
    return {
        "name": name,
        "priority": extra.get("priority", 10),
        "conditions_op": "and",
        "conditions": conditions,
        "actions": [{"op": "set_category_named", "value": category}],
    }


BUSINESS_DEFAULT_RULES: list[dict[str, Any]] = [
    _business_rule(
        "Transfers",
        r"ONLINE TRANSFER|TRANSFER (TO|FROM)|INTERNAL TRANSFER",
        "Transfers",
        priority=5,
    ),
    _business_rule(
        "Card payments",
        r"PAYMENT THANK YOU|CARD PAYMENT|CRCARDPMT|EPAYMENT|AUTOPAY PAYMENT",
        "Credit card payment",
        priority=5,
    ),
    _business_rule(
        "Bank fees",
        r"SERVICE CHARGE|MONTHLY MAINTENANCE FEE|WIRE FEE|OVERDRAFT FEE|ATM FEE",
        "Bank & payment fees",
        money_out=True,
    ),
    _business_rule(
        "Payroll",
        r"\bPAYROLL\b|\bADP\b|GUSTO|PAYCHEX",
        "Wages & payroll",
        money_out=True,
    ),
    _business_rule(
        "Shipping",
        r"\bUSPS\b|\bUPS\b|FEDEX|\bDHL\b|STAMPS\.COM|PIRATE ?SHIP",
        "Shipping & postage",
        money_out=True,
    ),
    _business_rule(
        "Phone & internet",
        r"VERIZON|AT&T|T-MOBILE|TMOBILE|COMCAST|XFINITY|SPECTRUM",
        "Phone & internet",
        money_out=True,
    ),
    _business_rule(
        "Fuel",
        r"SHELL OIL|EXXON|MOBIL|CHEVRON|\bBP#|SUNOCO|CITGO|MARATHON PETRO|SPEEDWAY|"
        r"WAWA|SHEETZ|PILOT|FLYING J|LOVE'S|CIRCLE K|QUIKTRIP|CASEY'S",
        "Vehicle & fuel",
        money_out=True,
    ),
    _business_rule(
        "Software",
        r"GOOGLE \*GSUITE|GOOGLE WORKSPACE|MICROSOFT|ADOBE|DROPBOX|INTUIT|QUICKBOOKS|"
        r"ZOOM\.US|SLACK|GITHUB|AMAZON WEB SERVICES|\bAWS\b",
        "Software & subscriptions",
        money_out=True,
    ),
]

# Only pairing: a business has no bills (decision 9 hides Bills).
BUSINESS_MATCHING_RULES = [r for r in DEFAULT_MATCHING_RULES if r["rule_type"] == "transfer"]
