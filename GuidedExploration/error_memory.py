"""Session + persistent error lines for negative constraints in prompts."""
from __future__ import annotations

from collections import deque
from typing import Deque, List, Optional, Tuple

from TestDBMS.knowledge.knowledge_manager import KnowledgeManager

# Environment / connectivity failures — not SQL quality issues; do not feed to LLM.
_INFRA_ERROR_MARKERS: Tuple[str, ...] = (
    "connection refused",
    "could not connect to server",
    "could not translate host name",
    "no route to host",
    "connection timed out",
    "server closed the connection unexpectedly",
    "connection to server was lost",
    "is the server running locally",
    "password authentication failed",
)


def is_infrastructure_error(message: str) -> bool:
    lower = (message or "").lower()
    return any(m in lower for m in _INFRA_ERROR_MARKERS)


class ErrorMemoryFormatter:
    """Formats recent errors for the guided generation prompt."""

    def __init__(
        self,
        max_items: int = 15,
        knowledge: Optional[KnowledgeManager] = None,
    ):
        self.max_items = max_items
        self.knowledge = knowledge
        self._session: Deque[str] = deque(maxlen=max_items)

    def add(self, message: str, sql: Optional[str] = None) -> None:
        if is_infrastructure_error(message):
            return
        line = message.strip().split("\n")[0][:400]
        if sql:
            snippet = sql.replace("\n", " ").strip()[:180]
            line = f"- Error: {line} | SQL snippet: {snippet}"
        else:
            line = f"- Error: {line}"
        self._session.append(line)
        if self.knowledge:
            self.knowledge.add_error(message, sql or "")

    def format_list(self) -> str:
        lines: List[str] = list(self._session)
        if self.knowledge and self.knowledge.error_stats:
            for err, _ in sorted(
                self.knowledge.error_stats.items(), key=lambda x: x[1], reverse=True
            )[:12]:
                if is_infrastructure_error(err):
                    continue
                short = err.strip()[:300]
                entry = f"- Error (historical): {short}"
                if entry not in lines:
                    lines.append(entry)
        if not lines:
            return "(No recorded errors yet — still avoid known fragile patterns for this DBMS.)"
        return "\n".join(lines[-self.max_items :])
