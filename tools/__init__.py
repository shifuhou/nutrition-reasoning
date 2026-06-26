"""Tools subsystem — pluggable integrations attached to recommended recipes.

The abstraction lives in :mod:`tools.base` (``Tool`` / ``ToolContext`` /
``ToolResult`` / ``ToolRegistry``). Concrete integrations register themselves on
the process-wide ``registry`` here, so the web layer only needs::

    from tools import registry
    registry.descriptors()        # -> menu items for GET /api/tools
    registry.run(name, ctx)       # -> ToolResult for POST /api/tools/run

Currently registered:
    shop  →  ShopTool(WalmartProvider)   # finished-products-first store search
"""

from .base import Tool, ToolContext, ToolResult, ToolRegistry, registry
from .shop import Product, ShopProvider, ShopTool, rank_products
from .walmart import WalmartProvider

# Register the built-in tools. The tools menu item id "shop" maps to a
# Walmart-backed ShopTool; swapping/adding stores is just another provider.
registry.register(ShopTool(provider=WalmartProvider()))

__all__ = [
    "Tool",
    "ToolContext",
    "ToolResult",
    "ToolRegistry",
    "registry",
    "Product",
    "ShopProvider",
    "ShopTool",
    "rank_products",
    "WalmartProvider",
]
