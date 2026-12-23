"""Company figures from the official SEC filings (US-listed companies only, read-only).

Uses the free SEC EDGAR APIs: the ticker list (company_tickers.json) and the XBRL "company facts"
of each company. Every figure comes with the form (10-K / 10-Q), the period end and the filing date,
so the page can show where it came from. Nothing is estimated: a figure that is not in the filings
is returned as None and the page says "sin dato".

The SEC asks every program to identify itself with a name and an e-mail address in the User-Agent.
Set SEC_USER_AGENT (for example "AI Trader tu-email@ejemplo.com") in .env.
"""
from __future__ import annotations

import os
import time
from datetime import date

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
FILING_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=10-K"
REQUEST_TIMEOUT = 15
CACHE_SECONDS = 12 * 3600

# Each figure is searched under these XBRL names, in order (companies use different names).
CONCEPTS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "operating_income": ["OperatingIncomeLoss"],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "eps_diluted": ["EarningsPerShareDiluted", "EarningsPerShareBasic"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "long_term_debt": ["LongTermDebtNoncurrent", "LongTermDebt", "ConvertibleNotesPayable"],
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
}
DURATION = {"revenue", "net_income", "operating_income", "operating_cash_flow", "capex", "eps_diluted"}

_cache: dict = {}


class FundamentalsError(ValueError):
    pass


def _user_agent() -> str:
    return os.environ.get("SEC_USER_AGENT") or "AI-Trader-PAPER personal-research (set SEC_USER_AGENT)"


def _get_json(url: str, http_get):
    key = ("json", url)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        response = http_get(url, headers={"User-Agent": _user_agent(), "Accept": "application/json"},
                            timeout=REQUEST_TIMEOUT)
    except Exception as error:
        raise FundamentalsError(f"SEC no disponible: {type(error).__name__}") from None
    if response.status_code == 403:
        raise FundamentalsError("La SEC rechazó la petición: pon tu nombre y e-mail en SEC_USER_AGENT (.env)")
    if response.status_code != 200:
        raise FundamentalsError(f"La SEC respondió {response.status_code}")
    try:
        data = response.json()
    except ValueError:
        raise FundamentalsError("Respuesta de la SEC no válida") from None
    _cache[key] = (time.monotonic(), data)
    return data


def find_cik(ticker: str, http_get) -> tuple | None:
    """(cik, company name) for a US ticker, or None when the SEC does not list it."""
    wanted = ticker.upper().replace(".", "-")
    for row in (_get_json(TICKERS_URL, http_get) or {}).values():
        if str(row.get("ticker", "")).upper() == wanted:
            return int(row["cik_str"]), str(row.get("title") or ticker)
    return None


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _entries(facts: dict, names: list, unit_hint: str):
    """Rows of the XBRL name with the most recent data (companies switch names over the years)."""
    best = (None, [], "")
    for name in names:
        units = ((facts.get("facts") or {}).get("us-gaap") or {}).get(name, {}).get("units") or {}
        for unit, rows in units.items():
            if rows and (unit == unit_hint or (unit_hint == "USD/shares" and unit.startswith("USD/"))):
                newest = max(str(r.get("end", "")) for r in rows)
                if newest > best[2]:
                    best = (name, rows, newest)
    return best[0], best[1]


def _latest_by_end(rows):
    """One value per period end, keeping the most recently filed one (restatements win)."""
    best = {}
    for row in rows:
        end = row.get("end")
        if not end or row.get("val") is None:
            continue
        if end not in best or str(row.get("filed", "")) > str(best[end].get("filed", "")):
            best[end] = row
    return [best[end] for end in sorted(best)]


def _point(row, concept):
    return {"value": float(row["val"]), "end": row["end"], "start": row.get("start"),
            "form": row.get("form"), "filed": row.get("filed"), "concept": concept}


def annual_series(facts: dict, key: str, years: int = 4) -> list:
    """Last ``years`` full fiscal years (about 12-month periods) of a flow figure."""
    unit = "USD/shares" if key == "eps_diluted" else "USD"
    concept, rows = _entries(facts, CONCEPTS[key], unit)
    yearly = [r for r in rows if r.get("start") and 330 <= _days(r["start"], r["end"]) <= 380]
    return [_point(r, concept) for r in _latest_by_end(yearly)][-years:]


def latest_instant(facts: dict, key: str) -> dict | None:
    concept, rows = _entries(facts, CONCEPTS[key], "USD")
    rows = [r for r in rows if not r.get("start")]
    latest = _latest_by_end(rows)
    return _point(latest[-1], concept) if latest else None


def shares_outstanding(facts: dict) -> dict | None:
    rows = (((facts.get("facts") or {}).get("dei") or {}).get("EntityCommonStockSharesOutstanding", {})
            .get("units", {}).get("shares") or [])
    latest = _latest_by_end(rows)
    return _point(latest[-1], "EntityCommonStockSharesOutstanding") if latest else None


def _c(value: float) -> str:
    """One decimal with a decimal comma (Spanish)."""
    return f"{value:.1f}".replace(".", ",")


def _growth(series):
    if len(series) < 2 or not series[-2]["value"]:
        return None
    return round((series[-1]["value"] / series[-2]["value"] - 1) * 100, 1)


def company_figures(ticker: str, *, price: float | None = None, http_get=None) -> dict:
    """Annual figures, ratios and their sources for one US ticker. Raises FundamentalsError."""
    if http_get is None:
        import requests
        http_get = requests.get
    found = find_cik(ticker, http_get)
    if not found:
        raise FundamentalsError("La SEC no tiene esta empresa (solo empresas que cotizan en EE. UU.)")
    cik, name = found
    facts = _get_json(FACTS_URL.format(cik=cik), http_get)
    annual = {key: annual_series(facts, key) for key in DURATION}
    instant = {key: latest_instant(facts, key) for key in ("cash", "long_term_debt", "equity")}
    shares = shares_outstanding(facts)

    def last(key):
        series = annual[key]
        return series[-1]["value"] if series else None

    revenue, net_income = last("revenue"), last("net_income")
    ocf, capex = last("operating_cash_flow"), last("capex")
    ratios = {
        "revenue_growth_pct": _growth(annual["revenue"]),
        "net_margin_pct": round(net_income / revenue * 100, 1) if revenue and net_income is not None else None,
        "operating_margin_pct": (round(last("operating_income") / revenue * 100, 1)
                                 if revenue and last("operating_income") is not None else None),
        "free_cash_flow": ocf - capex if ocf is not None and capex is not None else None,
        "cash_minus_debt": (instant["cash"]["value"] - (instant["long_term_debt"] or {"value": 0})["value"]
                            if instant["cash"] else None),
        "debt_to_equity": (round(instant["long_term_debt"]["value"] / instant["equity"]["value"], 2)
                           if instant["long_term_debt"] and instant["equity"] and instant["equity"]["value"] > 0
                           else None),
    }
    market_cap = price * shares["value"] if price and shares else None
    ratios["market_cap"] = market_cap
    ratios["price_to_sales"] = round(market_cap / revenue, 2) if market_cap and revenue and revenue > 0 else None
    ratios["price_to_earnings"] = (round(market_cap / net_income, 1)
                                   if market_cap and net_income and net_income > 0 else None)
    return {
        "source": "SEC EDGAR (informes oficiales 10-K)", "cik": cik, "company": name,
        "filings_url": FILING_URL.format(cik=cik),
        "annual": annual, "latest": instant, "shares": shares, "ratios": ratios,
    }


def score_company(figures: dict | None) -> dict | None:
    """-2..+2 from growth, profitability, cash flow and debt, with one reason per point."""
    if not figures:
        return None
    r = figures["ratios"]
    score, reasons = 0.0, []
    growth = r.get("revenue_growth_pct")
    if growth is not None:
        if growth >= 10:
            score += 1; reasons.append(f"Las ventas crecieron un {_c(growth)}% en el último año.")
        elif growth < 0:
            score -= 1; reasons.append(f"Las ventas bajaron un {_c(abs(growth))}% en el último año.")
        else:
            reasons.append(f"Las ventas crecieron poco ({_c(growth)}%).")
    margin = r.get("net_margin_pct")
    if margin is not None:
        if margin > 5:
            score += 1; reasons.append(f"Gana dinero: margen neto del {_c(margin)}%.")
        elif margin < 0:
            score -= 1; reasons.append(f"Pierde dinero: margen neto del {_c(margin)}%.")
        else:
            reasons.append(f"Gana poco: margen neto del {_c(margin)}%.")
    fcf = r.get("free_cash_flow")
    if fcf is not None:
        if fcf > 0:
            score += 0.5; reasons.append("Genera caja libre (el negocio produce efectivo).")
        else:
            score -= 0.5; reasons.append("Consume caja (el negocio gasta más efectivo del que genera).")
    net_cash = r.get("cash_minus_debt")
    if net_cash is not None:
        if net_cash >= 0:
            score += 0.5; reasons.append("Tiene más efectivo que deuda a largo plazo.")
        else:
            score -= 0.5; reasons.append("Tiene más deuda a largo plazo que efectivo.")
    if not reasons:
        return None
    return {"score": max(-2.0, min(2.0, score)), "reasons": reasons}
