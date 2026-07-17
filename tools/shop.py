"""Shopping capability — provider-agnostic primitives built on the Tool layer.

A ``ShopProvider`` knows how to search one store (Walmart, …) and return
``Product`` rows. ``ShopTool`` turns any provider into a recipe tool: it issues
a *prepared-product* query (the recipe name itself) plus one query per main
ingredient, tags and ranks the results **finished-products-first** (成品优先),
and packages them as a ``ToolResult``.

Adding another store later = implement ``ShopProvider`` and register a second
``ShopTool`` — the ranking/UX here is reused unchanged.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .base import Tool, ToolContext, ToolResult

logger = logging.getLogger(__name__)

# Product categories, in display/priority order. "prepared" = a ready-made
# version of the dish; "ingredient" = a raw component to cook it yourself.
CAT_PREPARED = "prepared"
CAT_INGREDIENT = "ingredient"


@dataclass
class Product:
    """One purchasable item from a store search."""
    title: str
    price: float | None = None
    currency: str = "USD"
    image_url: str | None = None
    product_url: str | None = None
    rating: float | None = None        # 0–5
    num_reviews: int | None = None
    in_stock: bool = True
    category: str = CAT_INGREDIENT     # CAT_PREPARED | CAT_INGREDIENT
    matched_term: str = ""             # the query that surfaced this item
    source: str = "demo"               # "walmart" (live) | "demo" (mock)
    score: float = 0.0                 # ranking score (filled by rank_products)

    def to_jsonable(self) -> dict:
        return {
            "title": self.title,
            "price": self.price,
            "currency": self.currency,
            "image_url": self.image_url,
            "product_url": self.product_url,
            "rating": self.rating,
            "num_reviews": self.num_reviews,
            "in_stock": self.in_stock,
            "category": self.category,
            "matched_term": self.matched_term,
            "source": self.source,
            "score": round(self.score, 3),
        }


# ============================================================
# Provider interface
# ============================================================

class ShopProvider(ABC):
    """A searchable store backend."""

    name: str = "shop"
    live: bool = False   # True when real API credentials are configured

    @abstractmethod
    def search(self, query: str, *, category: str, limit: int) -> list[Product]:
        """Return up to ``limit`` products for ``query``. ``category`` is the
        intent of the query (prepared dish vs raw ingredient) and providers
        should stamp it onto each returned product."""
        ...


# ============================================================
# Ranking — finished products first (成品优先)
# ============================================================

# Big constant gap so any prepared product outranks any ingredient, then we
# sort within a tier by a quality signal (rating × log-ish review volume) and
# mild availability/price sanity.
_CATEGORY_RANK = {CAT_PREPARED: 1_000.0, CAT_INGREDIENT: 0.0}


def _quality(p: Product) -> float:
    r = p.rating if p.rating is not None else 3.5
    n = p.num_reviews or 0
    # diminishing returns on review count without importing math.log
    volume = min(n, 2000) / 400.0
    stock = 0.0 if p.in_stock else -50.0
    return r * 20.0 + volume + stock


def rank_products(products: list[Product]) -> list[Product]:
    """Score in place (prepared-first) and return a new list sorted best→worst,
    stable on title so the order is deterministic."""
    for p in products:
        p.score = _CATEGORY_RANK.get(p.category, 0.0) + _quality(p)
    return sorted(products, key=lambda p: (-p.score, p.title))


# ============================================================
# The tool
# ============================================================

DEFAULT_LIMIT_PREPARED = 4     # results for the "buy it ready-made" query
DEFAULT_LIMIT_INGREDIENT = 3   # results per ingredient
MAX_INGREDIENTS = 6            # cap queries so one recipe can't fan out forever


class ShopTool(Tool):
    """Recipe → shoppable goods, finished products prioritized."""

    name = "shop"
    label = "Shop"
    icon = "🛒"

    def __init__(self, provider: ShopProvider):
        self.provider = provider
        self.description = f"Find shoppable goods for this recipe via {provider.name.title()}"

    def run(self, ctx: ToolContext) -> ToolResult:
        limit_prep = int(ctx.params.get("limit_prepared", DEFAULT_LIMIT_PREPARED))
        limit_ing = int(ctx.params.get("limit_ingredient", DEFAULT_LIMIT_INGREDIENT))

        products: list[Product] = []

        # 1) Prepared / ready-made: search the dish name itself.
        if ctx.recipe_name:
            products += self._safe_search(ctx.recipe_name, CAT_PREPARED, limit_prep)

        # 2) Ingredients: one query each (deduped, capped).
        seen, ingredients = set(), []
        for raw in ctx.main_ingredients:
            key = (raw or "").strip().lower()
            if key and key not in seen:
                seen.add(key)
                ingredients.append(raw)
        for ing in ingredients[:MAX_INGREDIENTS]:
            products += self._safe_search(ing, CAT_INGREDIENT, limit_ing)

        ranked = rank_products(products)

        prepared = [p.to_jsonable() for p in ranked if p.category == CAT_PREPARED]
        ingredient = [p.to_jsonable() for p in ranked if p.category == CAT_INGREDIENT]

        source = "walmart" if self.provider.live else "demo"
        notes: list[str] = []
        if not self.provider.live:
            notes.append(
                "Showing demo results — no Walmart API credentials configured. "
                "Add WALMART_CONSUMER_ID + WALMART_PRIVATE_KEY (PEM) to .env for "
                "live products. Buy links still go to a real Walmart search."
            )
        if not ranked:
            notes.append("No matching goods found.")

        return ToolResult(
            tool=self.name,
            title=f"Shop · {ctx.recipe_name}",
            kind="products",
            source=source,
            data={
                "recipe_name": ctx.recipe_name,
                "provider": self.provider.name,
                "live": self.provider.live,
                "groups": [
                    {"category": CAT_PREPARED, "label": "Ready-made",
                     "products": prepared},
                    {"category": CAT_INGREDIENT, "label": "Ingredients",
                     "products": ingredient},
                ],
                "total": len(ranked),
            },
            notes=notes,
        )

    def _safe_search(self, query: str, category: str, limit: int) -> list[Product]:
        try:
            return list(self.provider.search(query, category=category, limit=limit))
        except Exception as e:   # a flaky store must not break the whole tool
            logger.warning("shop search failed for %r (%s): %s", query, category, e)
            return []
