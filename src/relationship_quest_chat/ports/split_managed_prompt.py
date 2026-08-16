"""One-cycle alias module (hex alignment D) — re-exports `ports.managed_prompt`.

The combined-runtime `ManagedPromptVerifier` moved to `legacy.managed_prompt`; this name
now belongs to the chapter runtime's three role verifiers.
"""

from relationship_quest_chat.ports.managed_prompt import *  # noqa: F403
from relationship_quest_chat.ports.managed_prompt import __all__  # noqa: F401
