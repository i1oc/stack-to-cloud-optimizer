"""Verification of how API items are turned into prices (no internet needed).
The items are synthetic, with the fields of the Azure Retail Prices API."""
import pytest

from fetch_prices import select_prices

PLANS = {"on_demand": {"type": "on_demand"},
         "reserved_1y": {"type": "reserved", "months": 12},
         "reserved_3y": {"type": "reserved", "months": 36},
         "spot": {"type": "interruptible"}}


def item(price, type_="Consumption", sku="D4s v5", product="Virtual Machines Dsv5 Series",
         term=None, start="2026-01-01T00:00:00Z"):
    it = {"retailPrice": price, "type": type_, "skuName": sku, "productName": product,
          "unitOfMeasure": "1 Hour", "effectiveStartDate": start}
    if term:
        it["reservationTerm"] = term
    return it


def test_selects_linux_on_demand_spot_and_reservations():
    items = [
        item(0.20),                                                     # Linux on demand
        item(0.38, product="Virtual Machines Dsv5 Series Windows"),     # Windows: ignored
        item(0.04, sku="D4s v5 Spot"),                                  # spot
        item(0.03, sku="D4s v5 Low Priority"),                          # low priority: ignored
        item(1100.0, type_="Reservation", term="1 Year"),              # total of 12 months
        item(2100.0, type_="Reservation", term="3 Years"),             # total of 36 months
        item(0.19, type_="DevTestConsumption"),                         # dev/test: ignored
    ]
    prices, _ = select_prices(items, PLANS)
    assert prices["on_demand"] == 0.20
    assert prices["spot"] == 0.04
    assert prices["reserved_1y"] == pytest.approx(1100 / (730 * 12), abs=1e-6)
    assert prices["reserved_3y"] == pytest.approx(2100 / (730 * 36), abs=1e-6)


def test_uses_latest_price_and_reports_missing_plans():
    items = [item(0.20, start="2025-01-01T00:00:00Z"), item(0.22, start="2026-03-01T00:00:00Z")]
    prices, notes = select_prices(items, PLANS)
    assert prices == {"on_demand": 0.22}
    assert any("spot: not offered" in n for n in notes)
