"""Universal default rules and categories configuration for bootstrap and presets."""

from typing import Any

DEFAULT_CATEGORY_GROUPS: list[dict[str, Any]] = [
    {
        "name": "Essentials & Living",
        "sort_order": 1,
        "categories": [
            {"name": "Housing & Rent", "icon": "home", "color": "#0ea5e9", "sort_order": 1},
            {"name": "Groceries", "icon": "shopping-cart", "color": "#10b981", "sort_order": 2},
            {"name": "Utilities", "icon": "zap", "color": "#f59e0b", "sort_order": 3},
            {"name": "Transportation", "icon": "car", "color": "#6366f1", "sort_order": 4},
            {"name": "Health & Medical", "icon": "heart", "color": "#ef4444", "sort_order": 5},
            {"name": "Insurance", "icon": "shield-check", "color": "#8b5cf6", "sort_order": 6},
        ],
    },
    {
        "name": "Discretionary & Lifestyle",
        "sort_order": 2,
        "categories": [
            {"name": "Dining & Takeout", "icon": "utensils", "color": "#f97316", "sort_order": 1},
            {"name": "Shopping", "icon": "shopping-bag", "color": "#ec4899", "sort_order": 2},
            {"name": "Entertainment", "icon": "film", "color": "#a855f7", "sort_order": 3},
            {"name": "Subscriptions", "icon": "credit-card", "color": "#06b6d4", "sort_order": 4},
            {"name": "Personal Care", "icon": "smile", "color": "#14b8a6", "sort_order": 5},
            {"name": "Travel & Vacation", "icon": "plane", "color": "#3b82f6", "sort_order": 6},
        ],
    },
    {
        "name": "Income",
        "sort_order": 3,
        "categories": [
            {"name": "Salary & Wages", "icon": "dollar-sign", "color": "#059669", "sort_order": 1},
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
                "name": "Account Transfers",
                "icon": "arrow-left-right",
                "color": "#64748b",
                "sort_order": 1,
            },
            {
                "name": "Credit Card Payment",
                "icon": "credit-card",
                "color": "#475569",
                "sort_order": 2,
            },
            {"name": "Taxes", "icon": "receipt", "color": "#94a3b8", "sort_order": 3},
        ],
    },
]


UNIVERSAL_DEFAULT_RULES: list[dict[str, Any]] = [
    {
        "name": "Streaming Subscriptions",
        "priority": 10,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "contains", "value": "NETFLIX"},
            {"field": "description", "op": "contains", "value": "SPOTIFY"},
            {"field": "description", "op": "contains", "value": "DISNEY"},
            {"field": "description", "op": "contains", "value": "HULU"},
            {"field": "description", "op": "contains", "value": "HBO"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Subscriptions"},
        ],
    },
    {
        "name": "Rideshare (Uber & Lyft)",
        "priority": 10,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "starts_with", "value": "UBER"},
            {"field": "description", "op": "starts_with", "value": "LYFT"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Transportation"},
        ],
    },
    {
        "name": "Amazon Online Shopping",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "starts_with", "value": "AMAZON"},
            {"field": "description", "op": "starts_with", "value": "AMZN"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Shopping"},
            {"op": "set_merchant", "value": "Amazon"},
        ],
    },
    {
        "name": "Salary / Direct Deposit",
        "priority": 5,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "regex", "value": r"SALARY|PAYROLL|DIRECT\s+DEP"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Salary & Wages"},
        ],
    },
    {
        "name": "App Stores & Cloud",
        "priority": 15,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "contains", "value": "APPLE.COM/BILL"},
            {"field": "description", "op": "starts_with", "value": "GOOGLE *"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Subscriptions"},
        ],
    },
    {
        "name": "Supermarkets & Groceries",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "contains", "value": "TRADER JOE"},
            {"field": "description", "op": "contains", "value": "WHOLE FOODS"},
            {"field": "description", "op": "contains", "value": "SAFEWAY"},
            {"field": "description", "op": "contains", "value": "KROGER"},
            {"field": "description", "op": "contains", "value": "ALDI"},
        ],
        "actions": [
            {"op": "set_category_named", "value": "Groceries"},
        ],
    },
    {
        "name": "Coffee & Fast Food",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {"field": "description", "op": "contains", "value": "STARBUCKS"},
            {"field": "description", "op": "contains", "value": "MCDONALD"},
            {"field": "description", "op": "contains", "value": "CHIPOTLE"},
            {"field": "description", "op": "contains", "value": "DOORDASH"},
            {"field": "description", "op": "contains", "value": "TACO BELL"},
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
    {
        "name": "Gaming & Entertainment",
        "priority": 20,
        "conditions_op": "or",
        "conditions": [
            {
                "field": "description",
                "op": "regex",
                "value": (
                    r"XSOLLA|MONOPOLY|GARDENSCAPES|MERGE COOK|FISHDOM|"
                    r"STEAM|PLAYSTATION|XBOX|NINTENDO"
                ),
            },
        ],
        "actions": [
            {"op": "set_category_named", "value": "Entertainment"},
        ],
    },
]
