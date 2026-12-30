#!/usr/bin/env python3
"""Fill a Shopify development store with mock products, customers and orders.

Reads SHOPIFY_URL, SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET from docker/cdata/.env.
The app needs write_products, write_customers and write_orders; customers and orders
also need protected customer data access. Everything created is tagged "trino-mock".

    python3 bin/shopify_mock.py [--products 20] [--customers 10] [--orders 15]
"""
import argparse
import json
import pathlib
import random
import urllib.error
import urllib.parse
import urllib.request

API = "2026-01"
ENV = pathlib.Path(__file__).resolve().parent.parent / ".env"


def env():
    pairs = (line.strip().split("=", 1) for line in ENV.read_text().splitlines() if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


def post(url, data, headers):
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code} from {url}: {e.read()[:300].decode(errors='replace')}")


class Shop:
    def __init__(self, cfg):
        self.url = cfg["SHOPIFY_URL"].rstrip("/")
        form = {"grant_type": "client_credentials", "client_id": cfg["SHOPIFY_CLIENT_ID"], "client_secret": cfg["SHOPIFY_CLIENT_SECRET"]}
        reply = post(f"{self.url}/admin/oauth/access_token", urllib.parse.urlencode(form).encode(), {})
        self.token = reply["access_token"]
        self.scopes = set(filter(None, reply.get("scope", "").split(",")))

    def gql(self, query, variables=None):
        """Returns data, or None after printing why Shopify refused."""
        body = json.dumps({"query": query, "variables": variables or {}}).encode()
        reply = post(f"{self.url}/admin/api/{API}/graphql.json", body, {"Content-Type": "application/json", "X-Shopify-Access-Token": self.token})
        if reply.get("errors"):
            print("  refused:", json.dumps(reply["errors"])[:300])
            return None
        data = reply["data"]
        errors = [e for payload in data.values() if isinstance(payload, dict) for e in payload.get("userErrors", [])]
        if errors:
            print("  rejected:", json.dumps(errors)[:300])
            return None
        return data


def products(shop, n, rng):
    made = []
    for i in range(n):
        kind = rng.choice(["Shirt", "Mug", "Backpack", "Notebook", "Bottle", "Cap", "Poster", "Lamp"])
        data = shop.gql(
            """mutation($p: ProductCreateInput!) { productCreate(product: $p) {
                 product { id variants(first: 1) { nodes { id } } } userErrors { field message } } }""",
            {"p": {"title": f"Mock {kind} {i + 1:03d}", "productType": kind, "vendor": rng.choice(["Acme", "Globex", "Initech"]), "status": "ACTIVE", "tags": ["trino-mock"]}})
        if not data:
            break
        product = data["productCreate"]["product"]
        variant, price = product["variants"]["nodes"][0]["id"], f"{rng.randint(5, 120)}.{rng.choice(['00', '49', '99'])}"
        shop.gql(
            """mutation($id: ID!, $v: [ProductVariantsBulkInput!]!) { productVariantsBulkUpdate(productId: $id, variants: $v) {
                 userErrors { field message } } }""",
            {"id": product["id"], "v": [{"id": variant, "price": price}]})
        made.append((variant, price))
    return made


def customers(shop, n, rng):
    made = []
    for i in range(n):
        first, last = rng.choice(["Asha", "Ben", "Chen", "Dina", "Emil", "Fay"]), rng.choice(["Rao", "Smith", "Li", "Khan", "Novak"])
        email = f"mock.{first}.{last}.{i + 1}@example.com".lower()
        data = shop.gql(
            "mutation($c: CustomerInput!) { customerCreate(input: $c) { customer { id } userErrors { field message } } }",
            {"c": {"firstName": first, "lastName": last, "email": email, "tags": ["trino-mock"]}})
        if not data:
            break
        made.append(email)
    return made


def orders(shop, n, rng, variants, emails):
    made = 0
    for _ in range(n if variants else 0):
        lines = [{"variantId": v, "quantity": rng.randint(1, 3)} for v, _ in rng.sample(variants, min(len(variants), rng.randint(1, 3)))]
        order = {"lineItems": lines, "tags": ["trino-mock"], "financialStatus": "PAID"}
        if emails:
            order["email"] = rng.choice(emails)
        data = shop.gql(
            "mutation($o: OrderCreateOrderInput!) { orderCreate(order: $o) { order { id } userErrors { field message } } }", {"o": order})
        if not data:
            break
        made += 1
    return made


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--products", type=int, default=20)
    parser.add_argument("--customers", type=int, default=10)
    parser.add_argument("--orders", type=int, default=15)
    args = parser.parse_args()

    shop = Shop(env())
    missing = {"write_products", "write_customers", "write_orders"} - shop.scopes
    if missing:
        print("App lacks scopes:", ", ".join(sorted(missing)), "- those parts will be refused")
    rng = random.Random(7)  # same data on every run
    variants = products(shop, args.products, rng)
    print("products created:", len(variants))
    emails = customers(shop, args.customers, rng)
    print("customers created:", len(emails))
    print("orders created:", orders(shop, args.orders, rng, variants, emails))


if __name__ == "__main__":
    main()
