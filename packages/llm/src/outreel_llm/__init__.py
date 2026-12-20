"""One interface over several LLM providers, built on Pydantic AI.

Example:
    >>> from outreel_llm import LLM
    >>> llm = LLM.load()  # reads config/llm.toml and keys; no network
    >>> script = llm.generate(
    ...     "video_script", instructions=SYSTEM, prompt=brief, output_type=ScriptDraft
    ... )

Which provider and model serve a task is set in config/llm.toml, not in code.
"""

from .config import ConfigError
from .errors import LLMError
from .gateway import LLM, BudgetExceeded, NoProviderAvailable
from .ledger import LedgerError, UsageRecord
from .log import LogLevel, configure_logging

__all__ = [
    "LLM",
    "BudgetExceeded",
    "ConfigError",
    "LLMError",
    "LedgerError",
    "LogLevel",
    "NoProviderAvailable",
    "UsageRecord",
    "configure_logging",
]
