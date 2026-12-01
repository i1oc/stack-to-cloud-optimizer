"""Build a catalog with real prices from the Azure Retail Prices API.

Usage:
    python fetch_prices.py data/catalogs/specs/azure_westeurope_specs.json

Input: a specs file with everything the API does not give (vCPU, RAM, GPU,
speed, interruption rate, waits). Output:
    data/catalogs/<provider>_<region>.json              catalog used by the model
    data/catalogs/raw/<provider>_<region>_<date>.json   raw API answer, for reproducibility

The API is public and needs no authentication:
    https://prices.azure.com/api/retail/prices
Only Linux prices are used. Reservation prices come as the total of the term;
they are converted to the hourly equivalent of the model document:
    C[i,k] = total / (730 * M[k]).
"""
import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
API = "https://prices.azure.com/api/retail/prices"
HOURS_PER_MONTH = 730
TERM_MONTHS = {"1 Year": 12, "3 Years": 36, "5 Years": 60}


def fetch_items(region, currency, arm_sku):
    """All API items for one VM size in one region (follows the pagination)."""
    query = (f"serviceName eq 'Virtual Machines' and armRegionName eq '{region}' "
             f"and armSkuName eq '{arm_sku}'")
    url = f"{API}?currencyCode='{currency}'&$filter={urllib.parse.quote(query)}"
    items = []
    while url:
        with urllib.request.urlopen(url, timeout=60) as resp:
            page = json.load(resp)
        items.extend(page.get("Items", []))
        url = page.get("NextPageLink")
        time.sleep(0.2)                      # be gentle with the public API
    return items


def _is_linux(item):
    return "Windows" not in item.get("productName", "")


def _latest(items):
    return max(items, key=lambda it: it.get("effectiveStartDate", "")) if items else None


def select_prices(items, plans):
    """Hourly price for each plan of the specs file, from the API items.
    Returns (prices, notes): prices maps plan -> price per hour."""
    linux = [it for it in items if _is_linux(it) and it.get("unitOfMeasure") == "1 Hour"]
    consumption = [it for it in linux if it.get("type") == "Consumption"]
    regular = [it for it in consumption
               if "Spot" not in it["skuName"] and "Low Priority" not in it["skuName"]]
    spot = [it for it in consumption if "Spot" in it["skuName"]]
    reserved = [it for it in linux if it.get("type") == "Reservation"]

    prices, notes = {}, []
    on_demand = _latest(regular)
    for plan_id, plan in plans.items():
        if plan["type"] == "on_demand":
            if on_demand:
                prices[plan_id] = on_demand["retailPrice"]
        elif plan["type"] == "interruptible":
            item = _latest(spot)
            if item:
                prices[plan_id] = item["retailPrice"]
        elif plan["type"] == "reserved":
            item = _latest([it for it in reserved
                            if TERM_MONTHS.get(it.get("reservationTerm")) == plan["months"]])
            if item:
                total = item["retailPrice"]
                hourly = total / (HOURS_PER_MONTH * plan["months"])
                # Safety check: if the API already gave an hourly price, use it as is
                if on_demand and total < on_demand["retailPrice"]:
                    hourly = total
                    notes.append(f"{plan_id}: price already hourly in the API")
                prices[plan_id] = round(hourly, 6)
        if plan_id not in prices:
            notes.append(f"{plan_id}: not offered in the API")
    return prices, notes


def main():
    parser = argparse.ArgumentParser(description="Build a catalog with Azure prices.")
    parser.add_argument("specs", help="specs JSON file (machines without prices)")
    parser.add_argument("--out", help="output catalog (default: data/catalogs/<provider>_<region>.json)")
    args = parser.parse_args()

    specs_path = Path(args.specs)
    specs = json.loads(specs_path.read_text(encoding="utf-8"))
    region, currency = specs["region"], specs["currency"]
    today = date.today().isoformat()

    machines, raw = [], {}
    for m in specs["machines"]:
        arm_sku = f"Standard_{m['id']}"
        print(f"{m['id']:<18}", end=" ", flush=True)
        try:
            items = fetch_items(region, currency, arm_sku)
        except OSError as err:
            sys.exit(f"\nCannot reach the Azure API: {err}")
        raw[m["id"]] = items
        prices, notes = select_prices(items, specs["plans"])
        print(", ".join(f"{k} {v:.4f}" for k, v in prices.items()) or "no prices",
              ("| " + "; ".join(notes)) if notes else "")
        if not prices:
            continue
        machine = {k: v for k, v in m.items() if k != "interruption_rate_per_h"}
        machine["price_per_h"] = prices
        if any(specs["plans"][k]["type"] == "interruptible" for k in prices):
            machine["interruption_rate_per_h"] = m["interruption_rate_per_h"]
        machine.pop("wait_h", None)
        waits = {k: v for k, v in m.get("wait_h", {}).items() if k in prices}
        if waits:
            machine["wait_h"] = waits
        machines.append(machine)

    catalog = {
        "format_version": 1,
        "provider": specs["provider"], "region": region, "currency": currency,
        "query_date": today,
        "source": f"{API} (Linux, retail prices); specs and assumptions: {specs_path.as_posix()}",
        "illustrative_prices": False,
        "speed_reference": specs["speed_reference"],
        "notes": specs.get("notes", {}),
        "plans": specs["plans"],
        "default_wait_h": specs["default_wait_h"],
        "machines": machines,
    }

    name = f"{specs['provider'].lower()}_{region}"
    out = Path(args.out) if args.out else PROJECT_ROOT / "data" / "catalogs" / f"{name}.json"
    out.write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")
    raw_dir = PROJECT_ROOT / "data" / "catalogs" / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_file = raw_dir / f"{name}_{today}.json"
    raw_file.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nCatalog: {out}\nRaw API answer: {raw_file}")


if __name__ == "__main__":
    main()
