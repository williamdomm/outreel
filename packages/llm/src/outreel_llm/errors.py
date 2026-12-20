"""The base error of outreel-llm, kept apart so every module can raise it without import cycles."""

from __future__ import annotations


class LLMError(RuntimeError):
    """An LLM call failed: every model errored, or no valid output came back."""
