"""Runner-internal HTTP checks, executed in Superset by analytics/e2e/run.py."""

import http.cookiejar
import json
import sys
import urllib.request

expected = json.loads(sys.argv[1])
base = "http://localhost:8088"
client = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)
headers = {"Content-Type": "application/json"}


def call(method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        base + path, data=data, headers=headers, method=method
    )
    with client.open(request, timeout=30) as response:
        return json.load(response)


headers["X-CSRFToken"] = call("GET", "/api/v1/security/csrf_token/")["result"]
dataset = next(
    dataset
    for dataset in call("GET", "/api/v1/dataset/")["result"]
    if dataset["table_name"] == "確定売上明細（JST）"
)
metrics = ["sales_amount", "sales_quantity", "confirmed_orders"]


def kpis(product=None):
    filters = [{"col": "order_id", "op": "IN", "val": expected["orders"]}]
    if product is not None:
        filters.append({"col": "inventory_id", "op": "IN", "val": [product]})
    result = call(
        "POST",
        "/api/v1/chart/data",
        {
            "datasource": {"id": dataset["id"], "type": "table"},
            "force": True,
            "queries": [
                {
                    "metrics": metrics,
                    "columns": [],
                    "granularity": "confirmed_at_jst",
                    "time_range": "No filter",
                    "filters": filters,
                    "extras": {},
                    "is_timeseries": False,
                    "row_limit": 10000,
                    "orderby": [],
                }
            ],
            "result_type": "full",
            "result_format": "json",
        },
    )["result"][0]
    assert result["status"] == "success", result
    return [result["data"][0][metric] for metric in metrics]


actual = kpis()
assert actual == expected["totals"], (actual, expected)
for product in expected["products"]:
    actual = kpis(product["inventory_id"])
    assert actual == [product["amount"], product["quantity"], product["orders"]], actual

print("PASS: Superset KPIs/product filter/refresh match order DB")
