"""Walmart shop provider.

Implements :class:`ShopProvider` against the Walmart I/O Affiliate API. The HTTP
layer is stdlib (``urllib``) to match the project's no-runtime-deps philosophy;
request signing needs ``cryptography`` and is only imported when credentials are
present.

Credentials (gitignored ``.env`` at the repo root)::

    WALMART_CONSUMER_ID      = <your consumer id / client id>
    WALMART_PRIVATE_KEY      = <PKCS8 RSA private key, PEM, newlines OK>
       (or)  WALMART_PRIVATE_KEY_PATH = /path/to/private_key.pem
    WALMART_KEY_VERSION      = 1                 # optional, default "1"
    WALMART_API_HOST         = developer.api.walmart.com   # optional

Without credentials (or without ``cryptography``) the provider degrades to
deterministic **demo** data so the whole feature is usable offline. Demo "buy"
links point at a real Walmart search URL, so they still work.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
import urllib.parse
import urllib.request

from .shop import CAT_PREPARED, Product, ShopProvider

logger = logging.getLogger(__name__)

DEFAULT_HOST = "developer.api.walmart.com"
# Affiliate product search path on Walmart I/O.
SEARCH_PATH = "/api-proxy/service/affil/product/v2/search"
WALMART_SEARCH_URL = "https://www.walmart.com/search?q="


def _walmart_search_link(query: str) -> str:
    return WALMART_SEARCH_URL + urllib.parse.quote_plus(query)


class WalmartProvider(ShopProvider):
    name = "walmart"

    def __init__(self):
        # Pull creds from the same .env the LLM hooks use.
        try:
            from reasoning.llm import load_dotenv
            load_dotenv()
        except Exception:
            pass

        self.consumer_id = os.environ.get("WALMART_CONSUMER_ID") or ""
        self.key_version = os.environ.get("WALMART_KEY_VERSION") or "1"
        self.host = os.environ.get("WALMART_API_HOST") or DEFAULT_HOST
        self._private_key_pem = self._load_private_key()

        # "live" requires creds AND a working signing library.
        self.live = bool(self.consumer_id and self._private_key_pem
                         and self._signer_available())
        if self.consumer_id and not self.live:
            logger.warning("Walmart creds present but signing unavailable "
                           "(missing key or `cryptography`); using demo data.")

    # ---------- credential / signing plumbing ----------
    def _load_private_key(self) -> bytes | None:
        pem = os.environ.get("WALMART_PRIVATE_KEY")
        if pem:
            # allow single-line .env values with literal "\n"
            return pem.replace("\\n", "\n").encode()
        path = os.environ.get("WALMART_PRIVATE_KEY_PATH")
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        return None

    @staticmethod
    def _signer_available() -> bool:
        try:
            import cryptography  # noqa: F401
            return True
        except Exception:
            return False

    def _auth_headers(self) -> dict:
        """Build the WM_SEC.AUTH_SIGNATURE headers for one request.

        Signature = RSA-SHA256 over "consumerId\\ntimestamp\\nkeyVersion\\n",
        base64-encoded — per the Walmart I/O signed-request scheme.
        """
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        ts = str(int(time.time() * 1000))
        message = f"{self.consumer_id}\n{ts}\n{self.key_version}\n".encode()
        key = serialization.load_pem_private_key(self._private_key_pem, password=None)
        sig = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
        return {
            "WM_CONSUMER.ID": self.consumer_id,
            "WM_CONSUMER.INTIMESTAMP": ts,
            "WM_SEC.KEY_VERSION": self.key_version,
            "WM_SEC.AUTH_SIGNATURE": base64.b64encode(sig).decode(),
            "Accept": "application/json",
        }

    # ---------- ShopProvider ----------
    def search(self, query: str, *, category: str, limit: int) -> list[Product]:
        if self.live:
            try:
                return self._search_live(query, category, limit)
            except Exception as e:
                logger.warning("Walmart live search failed for %r: %s; "
                               "falling back to demo data.", query, e)
        return self._search_demo(query, category, limit)

    def _search_live(self, query: str, category: str, limit: int) -> list[Product]:
        qs = urllib.parse.urlencode({"query": query, "numItems": max(1, limit)})
        url = f"https://{self.host}{SEARCH_PATH}?{qs}"
        req = urllib.request.Request(url, headers=self._auth_headers())
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))

        out: list[Product] = []
        for it in (payload.get("items") or [])[:limit]:
            out.append(Product(
                title=it.get("name") or query,
                price=_to_float(it.get("salePrice") or it.get("msrp")),
                currency="USD",
                image_url=it.get("thumbnailImage") or it.get("largeImage"),
                product_url=(it.get("affiliateAddToCartUrl")
                             or it.get("productTrackingUrl")
                             or _walmart_search_link(query)),
                rating=_to_float(it.get("customerRating")),
                num_reviews=_to_int(it.get("numReviews")),
                in_stock=bool(it.get("availableOnline", True)),
                category=category,
                matched_term=query,
                source="walmart",
            ))
        return out

    # ---------- deterministic demo data ----------
    _BRANDS = ["Great Value", "Marketside", "Goya", "La Costeña",
               "Sam's Choice", "Member's Mark", "Del Monte"]

    def _search_demo(self, query: str, category: str, limit: int) -> list[Product]:
        seed = int(hashlib.md5(f"{query}|{category}".encode()).hexdigest(), 16)
        n = max(1, min(limit, 4))
        out: list[Product] = []
        link = _walmart_search_link(query)
        title_q = query.strip().title()
        for i in range(n):
            s = seed >> (i * 11)
            brand = self._BRANDS[s % len(self._BRANDS)]
            price = round(1.98 + (s % 1300) / 100.0, 2)         # $1.98–$14.98
            rating = round(min(5.0, 3.4 + (s % 16) / 10.0), 1)  # 3.4–5.0
            reviews = 6 + (s % 880)
            if category == CAT_PREPARED:
                title = f"{brand} {title_q}, Ready-to-Heat"
            else:
                title = f"{brand} {title_q}"
            out.append(Product(
                title=title,
                price=price,
                currency="USD",
                image_url=None,                # frontend renders a fallback tile
                product_url=link,              # real Walmart search — actually works
                rating=rating,
                num_reviews=reviews,
                in_stock=(s % 7) != 0,
                category=category,
                matched_term=query,
                source="demo",
            ))
        return out


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
