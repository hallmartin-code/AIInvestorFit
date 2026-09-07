"""Claude API integration.

The deterministic engine remains the source of every number. Claude is used for
the two jobs a rule engine is genuinely bad at:

1. **Reading the deck** (:mod:`extraction`) — pulling structured, cited fields
   out of arbitrary slide layouts, where regex rules are brittle.
2. **Writing the analysis** (:mod:`narrative`) — turning the computed scores and
   evidence into the prose an investor actually reads.

Both stages are optional and both degrade cleanly: with no API key, or on any
API failure, the application falls back to the rule-based path and says so.
"""

from .client import ClaudeClient, LLMRefusal, LLMUnavailable, Usage, get_client, reset_client
from .config import LLMSettings, load_llm_settings
from .extraction import ExtractionOutcome, extract_with_claude
from .narrative import NarrativeOutcome, write_narrative

__all__ = [
    "ClaudeClient",
    "ExtractionOutcome",
    "LLMRefusal",
    "LLMSettings",
    "LLMUnavailable",
    "NarrativeOutcome",
    "Usage",
    "extract_with_claude",
    "get_client",
    "load_llm_settings",
    "reset_client",
    "write_narrative",
]
