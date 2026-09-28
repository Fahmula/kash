"""Pytest fixtures and configuration."""

import os

# Ensure tests run with the in-memory demo data provider by default,
# protecting live user database files and transactions from test modifications.
os.environ["DATA_PROVIDER"] = "demo"
