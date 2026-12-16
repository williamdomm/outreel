"""One interface over several LLM providers.

    from outreel_llm import LLM
    llm = LLM.load()                      # reads config/llm.toml + .env
    data = llm.json("video_script", system=..., user=..., schema=...)

Which provider and model serve a task is set in config/llm.toml, not in code.
"""

from .router import LLM, NoProviderAvailable
from .types import Completion

__all__ = ["LLM", "Completion", "NoProviderAvailable"]
