"""P2-8: legacy compatibility layer.

The pre-native ``ReActAgent`` loop lives here so ``entelechy.core`` stays free
of legacy execution code. Desktop/API/background/swarm production paths use
the native kernel (``entelechy.core.kernel`` / ``NativeAgentRunner``); this
package remains only for the interactive CLI and historical regression tests
until they are migrated or removed.
"""
from entelechy.legacy.agent import ReActAgent

__all__ = ["ReActAgent"]
