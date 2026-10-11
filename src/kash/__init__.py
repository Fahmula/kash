"""Kash - self-hosted personal finance and budgeting application."""

from importlib.metadata import version

# The one place the version is set is pyproject.toml (scripts/release.sh bumps it and
# tags the release with the same number).
__version__ = version("kash")
