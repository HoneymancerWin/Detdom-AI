"""Коротко показывает, как устроены счета в новом API xRocket (для настройки оплаты).

Запуск: python3 /opt/kinderheim/service/deploy/xrocket_schema.py
"""
import json
import urllib.request

URL = "https://pay.api.xrocket.exchange/api/docs-json"
req = urllib.request.Request(URL, headers={"User-Agent": "curl/8.0", "Accept": "application/json"})
spec = json.load(urllib.request.urlopen(req, timeout=30))
schemas = spec.get("components", {}).get("schemas", {})


def resolve(s, depth=0):
    if not isinstance(s, dict):
        return s
    if "$ref" in s:
        return resolve(schemas.get(s["$ref"].split("/")[-1], {}), depth)
    if "allOf" in s:
        merged = {"properties": {}, "required": []}
        for part in s["allOf"]:
            p = resolve(part, depth)
            merged["properties"].update(p.get("properties", {}))
            merged["required"] += p.get("required", [])
        return merged
    return s


def fields(s, indent="  ", depth=0):
    s = resolve(s)
    if s.get("type") == "array":
        print(f"{indent}[массив]")
        return fields(s.get("items", {}), indent, depth)
    required = set(s.get("required", []))
    for name, prop in s.get("properties", {}).items():
        p = resolve(prop)
        kind = p.get("type", "object")
        enum = f" {p['enum'][:12]}" if p.get("enum") else ""
        print(f"{indent}{name}{'*' if name in required else ''}: {kind}{enum}")
        if depth < 2 and (p.get("properties") or p.get("type") == "array" or "$ref" in prop):
            fields(prop, indent + "  ", depth + 1)


import sys

if "--short" in sys.argv:
    print("Серверы:", [x.get("url") for x in spec.get("servers", [])])
    print("Авторизация:", list(spec.get("components", {}).get("securitySchemes", {}).items())[:3])
    for path, ops in spec.get("paths", {}).items():
        if "invoice" in path.lower():
            print(path, "->", ", ".join(m.upper() for m in ops if m in ("get", "post", "put", "patch", "delete")))
    for path, ops in spec.get("paths", {}).items():
        if "invoice" in path.lower() and "post" in ops:
            body = ops["post"].get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            print(f"\nPOST {path}, тело:")
            if body:
                fields(body, "  ", 2)
    sys.exit()

print("Авторизация:", json.dumps(spec.get("components", {}).get("securitySchemes", {}), ensure_ascii=False))
for path in ("/api/v1/invoice", "/api/v1/invoices"):
    for method, op in spec.get("paths", {}).get(path, {}).items():
        print(f"\n=== {method.upper()} {path}")
        for prm in op.get("parameters", []):
            print(f"  параметр {prm.get('name')} ({prm.get('in')}){'*' if prm.get('required') else ''}")
        body = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
        if body:
            print(" тело запроса:")
            fields(body)
        for code, resp in op.get("responses", {}).items():
            if code.startswith("2"):
                schema = resp.get("content", {}).get("application/json", {}).get("schema")
                if schema:
                    print(f" ответ {code}:")
                    fields(schema)
