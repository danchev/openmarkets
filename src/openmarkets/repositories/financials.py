"""Deprecated: this module moved to ``openmarkets.providers.yahoo.repositories.financials``."""

from typing import TYPE_CHECKING

from openmarkets._compat import alias_module

if TYPE_CHECKING:
    # Type checkers resolve the old path to the same public names.
    from openmarkets.providers.yahoo.repositories.financials import *  # noqa: F403

alias_module(__name__, "openmarkets.providers.yahoo.repositories.financials")
