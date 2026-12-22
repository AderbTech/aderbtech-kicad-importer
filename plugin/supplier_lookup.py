"""Supplier lookup clients for DigiKey API v4 and RS Components.

Both clients read credentials from environment variables and skip gracefully
when unconfigured so offline or LCSC-only imports continue uninterrupted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import logging
import os
import time
from typing import Any
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

logger = logging.getLogger(__name__)

_CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "ZAR": "R",
    "EUR": "€",
    "GBP": "£",
}


@dataclass(frozen=True)
class SupplierPartResult:
    """Normalized result returned by a secondary supplier lookup."""

    supplier: str
    part_number: str
    unit_price: float | None = None
    currency: str = "USD"
    description: str = ""
    manufacturer: str = ""
    mpn: str = ""
    price_date: str = ""

    def formatted_price(self) -> str:
        """Return a formatted unit price string (e.g. $0.0123 or R1.50)."""
        if self.unit_price is None:
            return ""
        cur = (self.currency or "USD").upper()
        sym = _CURRENCY_SYMBOLS.get(cur)
        formatted = f"{self.unit_price:.4f}".rstrip("0")
        if formatted.endswith("."):
            formatted += "00"
        elif len(formatted.split(".")[1]) == 1:
            formatted += "0"
        if sym:
            return f"{sym}{formatted}"
        return f"{cur} {formatted}"


def _http_post_form(
    url: str,
    data: dict[str, str],
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    body = urllib_parse.urlencode(data).encode("utf-8")
    req_headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib_request.Request(url, data=body, headers=req_headers, method="POST")
    with urllib_request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    method: str = "POST",
    timeout: float = 15.0,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Accept": "application/json"}
    if body is not None:
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    req = urllib_request.Request(url, data=body, headers=req_headers, method=method)
    with urllib_request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class DigiKeyClient:
    """DigiKey Product Information API v4 client (OAuth2 client-credentials)."""

    PROD_BASE_URL = "https://api.digikey.com"
    SANDBOX_BASE_URL = "https://sandbox-api.digikey.com"

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        sandbox: bool | None = None,
        locale_site: str | None = None,
        locale_currency: str | None = None,
        locale_language: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.client_id = (client_id if client_id is not None else os.environ.get("DIGIKEY_CLIENT_ID", "")).strip()
        self.client_secret = (
            client_secret if client_secret is not None else os.environ.get("DIGIKEY_CLIENT_SECRET", "")
        ).strip()
        if sandbox is None:
            sandbox_env = os.environ.get("DIGIKEY_SANDBOX", "").strip().lower()
            self.sandbox = sandbox_env in ("1", "true", "yes")
        else:
            self.sandbox = bool(sandbox)
        self.locale_site = (locale_site or os.environ.get("DIGIKEY_LOCALE_SITE", "ZA")).strip() or "ZA"
        self.locale_currency = (
            locale_currency or os.environ.get("DIGIKEY_LOCALE_CURRENCY", "ZAR")
        ).strip() or "ZAR"
        self.locale_language = (
            locale_language or os.environ.get("DIGIKEY_LOCALE_LANGUAGE", "en")
        ).strip() or "en"
        self.timeout = timeout
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    @property
    def base_url(self) -> str:
        return self.SANDBOX_BASE_URL if self.sandbox else self.PROD_BASE_URL

    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _get_access_token(self) -> str:
        now = time.time()
        if self._access_token and now < self._token_expires_at - 30:
            return self._access_token

        token_url = f"{self.base_url}/v1/oauth2/token"
        data = _http_post_form(
            token_url,
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            },
            timeout=self.timeout,
        )
        token = str(data.get("access_token", "")).strip()
        if not token:
            raise RuntimeError("DigiKey OAuth2 response did not include an access_token")
        expires_in = float(data.get("expires_in", 600))
        self._access_token = token
        self._token_expires_at = now + expires_in
        return token

    def lookup_by_mpn(self, mpn: str) -> SupplierPartResult | None:
        """Search DigiKey v4 keyword endpoint by MPN and return the best match."""
        mpn = (mpn or "").strip()
        if not mpn or not self.is_configured():
            return None

        try:
            token = self._get_access_token()
            url = f"{self.base_url}/products/v4/search/keyword"
            headers = {
                "Authorization": f"Bearer {token}",
                "X-DIGIKEY-Client-Id": self.client_id,
                "X-DIGIKEY-Locale-Site": self.locale_site,
                "X-DIGIKEY-Locale-Currency": self.locale_currency,
                "X-DIGIKEY-Locale-Language": self.locale_language,
            }
            resp = _http_json(
                url,
                payload={"Keywords": mpn, "Limit": 5},
                headers=headers,
                method="POST",
                timeout=self.timeout,
            )
        except (urllib_error.URLError, urllib_error.HTTPError, TimeoutError, RuntimeError, ValueError) as exc:
            logger.warning("DigiKey API v4 lookup failed for %s: %s", mpn, exc)
            return None

        products = resp.get("Products") or []
        if not isinstance(products, list) or not products:
            return None

        mpn_lower = mpn.lower()
        chosen = None
        for prod in products:
            cand = str(prod.get("ManufacturerProductNumber", "")).strip().lower()
            if cand == mpn_lower:
                chosen = prod
                break
        if chosen is None:
            chosen = products[0]

        dk_pn = ""
        unit_price: float | None = None
        variations = chosen.get("ProductVariations") or []
        if isinstance(variations, list) and variations:
            first_var = variations[0]
            dk_pn = str(first_var.get("DigiKeyProductNumber", "")).strip()
            std_pricing = first_var.get("StandardPricing") or []
            if isinstance(std_pricing, list) and std_pricing:
                raw_price = std_pricing[0].get("UnitPrice")
                if raw_price is not None:
                    try:
                        unit_price = float(raw_price)
                    except (TypeError, ValueError):
                        unit_price = None

        if not dk_pn:
            dk_pn = str(chosen.get("DigiKeyPartNumber", "")).strip()
        if unit_price is None and chosen.get("UnitPrice") is not None:
            try:
                unit_price = float(chosen["UnitPrice"])
            except (TypeError, ValueError):
                unit_price = None

        desc_obj = chosen.get("Description") or {}
        if isinstance(desc_obj, dict):
            description = str(
                desc_obj.get("ProductDescription")
                or desc_obj.get("DetailedDescription")
                or ""
            ).strip()
        else:
            description = str(desc_obj).strip()

        mfr_obj = chosen.get("Manufacturer") or {}
        manufacturer = str(mfr_obj.get("Name", "")).strip() if isinstance(mfr_obj, dict) else str(mfr_obj).strip()
        resolved_mpn = str(chosen.get("ManufacturerProductNumber", mpn)).strip()
        currency = str(
            (resp.get("SearchLocaleUsed") or {}).get("Currency") or self.locale_currency
        ).strip() or self.locale_currency

        today = date.today().isoformat() if unit_price is not None else ""
        return SupplierPartResult(
            supplier="DigiKey",
            part_number=dk_pn,
            unit_price=unit_price,
            currency=currency,
            description=description,
            manufacturer=manufacturer,
            mpn=resolved_mpn,
            price_date=today,
        )


class RSComponentsClient:
    """RS Components lookup client (gracefully skips when unconfigured)."""

    def __init__(
        self,
        api_key: str | None = None,
        api_url: str | None = None,
        currency: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("RS_API_KEY", "")).strip()
        self.api_url = (api_url if api_url is not None else os.environ.get("RS_API_URL", "")).strip().rstrip("/")
        self.currency = (currency or os.environ.get("RS_CURRENCY", "ZAR")).strip() or "ZAR"
        self.timeout = timeout

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_url)

    def lookup_by_mpn(self, mpn: str) -> SupplierPartResult | None:
        """Query the configured RS Components endpoint by MPN."""
        mpn = (mpn or "").strip()
        if not mpn or not self.is_configured():
            return None

        try:
            query = urllib_parse.urlencode({"mpn": mpn})
            url = f"{self.api_url}?{query}"
            headers = {
                "X-API-Key": self.api_key,
                "Authorization": f"Bearer {self.api_key}",
            }
            resp = _http_json(url, payload=None, headers=headers, method="GET", timeout=self.timeout)
        except (urllib_error.URLError, urllib_error.HTTPError, TimeoutError, RuntimeError, ValueError) as exc:
            logger.warning("RS Components lookup failed for %s: %s", mpn, exc)
            return None

        items = resp.get("products") or resp.get("results") or resp.get("items") or []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or not items:
            return None

        chosen = items[0]
        rs_pn = str(
            chosen.get("rsStockNumber")
            or chosen.get("stockNumber")
            or chosen.get("partNumber")
            or ""
        ).strip()
        raw_price = chosen.get("unitPrice", chosen.get("price"))
        unit_price: float | None = None
        if raw_price is not None:
            try:
                unit_price = float(raw_price)
            except (TypeError, ValueError):
                unit_price = None

        currency = str(chosen.get("currency") or self.currency).strip() or self.currency
        description = str(chosen.get("description") or "").strip()
        manufacturer = str(chosen.get("manufacturer") or chosen.get("brand") or "").strip()
        resolved_mpn = str(chosen.get("mpn") or chosen.get("manufacturerPartNumber") or mpn).strip()
        today = date.today().isoformat() if unit_price is not None else ""

        return SupplierPartResult(
            supplier="RS",
            part_number=rs_pn,
            unit_price=unit_price,
            currency=currency,
            description=description,
            manufacturer=manufacturer,
            mpn=resolved_mpn,
            price_date=today,
        )


def lookup_secondary_supplier(mpn: str) -> SupplierPartResult | None:
    """Look up an MPN on DigiKey API v4 first, then RS Components if configured."""
    dk = DigiKeyClient()
    if dk.is_configured():
        result = dk.lookup_by_mpn(mpn)
        if result is not None:
            return result

    rs = RSComponentsClient()
    if rs.is_configured():
        return rs.lookup_by_mpn(mpn)

    return None
