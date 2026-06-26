"""Tool abstraction layer.

A *Tool* is a self-contained capability that can be attached to a recommended
recipe and produce a structured, JSON-able result the frontend can render.
This is the seam for integrating external services (shopping, delivery,
nutrition databases, …) without touching the reasoning engine.

Contract
--------
    ctx  = ToolContext(...)             # everything a tool knows about a recipe
    res  = registry.run("shop", ctx)    # -> ToolResult
    res.to_jsonable()                   # -> dict for the HTTP layer

Every tool advertises a descriptor (``name``/``label``/``description``/``icon``)
that the UI uses to build the per-recipe tools menu (``GET /api/tools``).
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


# ============================================================
# Tool I/O
# ============================================================

@dataclass
class ToolContext:
    """Everything a tool is handed about the recipe it was invoked on.

    Resolved server-side from the unified graph so tools always see the
    authoritative recipe record, not whatever the browser happened to hold.
    """
    recipe_id: str
    recipe_name: str
    recipe_index: int | None = None
    main_ingredients: list[str] = field(default_factory=list)
    seasonings: list[str] = field(default_factory=list)
    tipo_es: str = ""
    patient_summary: str = ""
    # Free-form per-invocation knobs from the request body (e.g. {"limit": 8}).
    params: dict = field(default_factory=dict)


@dataclass
class ToolResult:
    """Structured tool output.

    ``kind`` tells the frontend which renderer to use (currently only
    ``"products"``). ``data`` is the kind-specific, already-JSON-able payload.
    """
    tool: str
    title: str
    kind: str
    source: str                       # provenance, e.g. "walmart" / "demo"
    data: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_jsonable(self) -> dict:
        return {
            "tool": self.tool,
            "title": self.title,
            "kind": self.kind,
            "source": self.source,
            "data": self.data,
            "notes": self.notes,
        }


# ============================================================
# Tool base + registry
# ============================================================

class Tool(ABC):
    """Base class for every integration. Subclasses set the descriptor fields
    and implement :meth:`run`."""

    name: str = "tool"            # machine id (menu item id, API selector)
    label: str = "Tool"          # display label in the tools menu
    description: str = ""
    icon: str = "🔧"

    def descriptor(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "description": self.description,
            "icon": self.icon,
        }

    @abstractmethod
    def run(self, ctx: ToolContext) -> ToolResult:
        ...


class ToolRegistry:
    """Holds the available tools and runs them by name."""

    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            logger.warning("tool %r already registered; overwriting", tool.name)
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def descriptors(self) -> list[dict]:
        return [t.descriptor() for t in self._tools.values()]

    def run(self, name: str, ctx: ToolContext) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"unknown tool: {name!r}")
        return tool.run(ctx)


# Process-wide default registry. Populated in tools/__init__.py.
registry = ToolRegistry()
