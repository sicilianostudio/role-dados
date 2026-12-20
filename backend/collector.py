#!/usr/bin/env python3
"""
Robô de coleta do Rolê SP.

1. Baixa do OpenStreetMap (Overpass) todos os bares, pubs, baladas, beer gardens
   e restaurantes com nome no município de São Paulo.
2. Guarda só as tags que o app usa (nome, horário, endereço, contatos, estilo...).
3. Opcional: acha o place ID do Google de cada lugar (busca "IDs Only", grátis e
   ilimitada). O place ID pode ser guardado para sempre pelas regras do Google;
   o app usa esse ID para mostrar a foto sem precisar buscar o lugar de novo.
4. Escreve data/bares-sp.json, que o app baixa.

Dados do OpenStreetMap © colaboradores do OpenStreetMap, licença ODbL.

Uso:
    python3 collector.py                      # baixa do Overpass
    python3 collector.py --input amostra.json # usa um arquivo do Overpass já baixado (teste)
Variáveis de ambiente:
    GOOGLE_PLACES_KEY   chave da Places API (New) restrita por API, não por app iOS
    GOOGLE_MAX_LOOKUPS  máximo de buscas de place ID por execução (padrão 4000)
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import traceback

import cnpj_source

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

QUERY = """
[out:json][timeout:300];
area["wikidata"="Q174"]["admin_level"="8"]->.sp;
nwr["amenity"~"^(bar|pub|nightclub|biergarten|restaurant)$"]["name"](area.sp);
out center tags;
"""

KEEP_TAGS = {
    "name", "amenity", "opening_hours", "check_date", "check_date:opening_hours",
    "addr:street", "addr:housenumber", "addr:suburb", "phone", "contact:phone",
    "website", "contact:website", "contact:instagram", "cuisine", "description",
    "live_music", "lgbtq", "outdoor_seating", "microbrewery", "dog", "reservation",
    "cocktails", "music", "music:genre", "image", "wikimedia_commons",
}

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
OUT_FILE = os.path.join(OUT_DIR, "bares-sp.json")
STATUS_FILE = os.path.join(OUT_DIR, "status.json")
USER_AGENT = "RoleSP-collector/1.0 (github actions)"


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def fetch_overpass():
    body = urllib.parse.urlencode({"data": QUERY}).encode()
    last = None
    for endpoint in OVERPASS:
        for attempt in range(2):
            try:
                log(f"Overpass: {endpoint} (tentativa {attempt + 1})")
                req = urllib.request.Request(endpoint, data=body, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=360) as r:
                    data = json.load(r)
                elements = data.get("elements", [])
                if elements:
                    return elements
                last = RuntimeError("resposta vazia")
            except Exception as e:  # noqa: BLE001
                last = e
                log("  falhou:", e)
                time.sleep(20)
    raise SystemExit(f"Não deu para baixar do Overpass: {last}")


def compact(element):
    tags = element.get("tags") or {}
    name = (tags.get("name") or "").strip()
    lat = element.get("lat") or (element.get("center") or {}).get("lat")
    lon = element.get("lon") or (element.get("center") or {}).get("lon")
    if not name or lat is None or lon is None:
        return None
    kept = {k: v for k, v in tags.items() if k in KEEP_TAGS and v}
    return {
        "type": element["type"],
        "id": element["id"],
        "lat": round(float(lat), 6),
        "lon": round(float(lon), 6),
        "tags": kept,
    }


def load_previous():
    """Mantém os place IDs já encontrados para não buscar de novo."""
    try:
        with open(OUT_FILE, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return {}
    return {f"{p['type']}-{p['id']}": p for p in old.get("elements", [])}


def google_place_id(place, key):
    """Text Search (New) só com places.id: SKU 'Essentials IDs Only', sem cobrança."""
    d = 0.003  # ~300 m
    body = json.dumps({
        "textQuery": place["tags"]["name"],
        "languageCode": "pt-BR",
        "regionCode": "BR",
        "pageSize": 1,
        "locationRestriction": {"rectangle": {
            "low": {"latitude": place["lat"] - d, "longitude": place["lon"] - d},
            "high": {"latitude": place["lat"] + d, "longitude": place["lon"] + d},
        }},
    }).encode()
    req = urllib.request.Request(
        "https://places.googleapis.com/v1/places:searchText",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": key,
            "X-Goog-FieldMask": "places.id",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    places = data.get("places") or []
    return places[0]["id"] if places else ""


def attach_google_ids(places, previous, key, max_lookups):
    today = dt.date.today().isoformat()
    lookups = found = 0
    for p in places:
        old = previous.get(f"{p['type']}-{p['id']}")
        if old and "g" in old:
            p["g"] = old["g"]
            p["gt"] = old.get("gt", today)
            # Sem resultado há mais de 60 dias? tenta de novo.
            if old["g"] or (dt.date.fromisoformat(p["gt"]) > dt.date.today() - dt.timedelta(days=60)):
                continue
        if not key or lookups >= max_lookups:
            continue
        try:
            p["g"] = google_place_id(p, key)
            p["gt"] = today
            lookups += 1
            found += bool(p["g"])
            time.sleep(0.05)
        except Exception as e:  # noqa: BLE001
            log("  Google falhou para", p["tags"].get("name"), "→", e)
            if "403" in str(e) or "401" in str(e):
                log("  Chave recusada; parando as buscas do Google.")
                break
    log(f"Google: {lookups} buscas, {found} encontrados")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="arquivo JSON do Overpass (para testar sem internet)")
    ap.add_argument("--skip-cnpj", action="store_true", help="não baixa a base da Receita")
    args = ap.parse_args()

    if args.input:
        with open(args.input, encoding="utf-8") as f:
            elements = json.load(f).get("elements", [])
    previous = load_previous()
    status = {"started": dt.datetime.now(dt.timezone.utc).isoformat()}
    if args.input:
        places = [p for p in (compact(e) for e in elements) if p]
    else:
        try:
            places = [p for p in (compact(e) for e in fetch_overpass()) if p]
        except SystemExit as e:
            # Overpass fora do ar: reaproveita os lugares do OSM da coleta anterior e segue.
            places = [p for k, p in previous.items() if not k.startswith("cnpj-")]
            status["osm_error"] = str(e)
            status["osm_kept_from_previous"] = len(places)
            log(f"{e} -> usando os {len(places)} lugares do OSM da coleta anterior")
            if not places:
                raise
    places.sort(key=lambda p: (p["type"], p["id"]))
    log(f"OSM: {len(places)} lugares com nome")
    status["osm"] = len(places)

    # Bares e restaurantes da Receita Federal que o OSM não tem.
    if not args.skip_cnpj:
        try:
            cnpj = cnpj_source.fetch_cnpj_places(status)
            cnpj = cnpj_source.geocode(cnpj, status)
            places += cnpj_source.merge_with_osm(places, cnpj, status)
        except Exception as e:  # noqa: BLE001
            status["cnpj_error"] = f"{type(e).__name__}: {e}"
            status["cnpj_trace"] = traceback.format_exc()[-2000:]
            log("Receita/IBGE falhou:", e)
            # Mantém os lugares da Receita da coleta anterior.
            kept = [p for k, p in previous.items() if k.startswith("cnpj-")]
            places += kept
            status["cnpj_kept_from_previous"] = len(kept)

    key = os.environ.get("GOOGLE_PLACES_KEY", "").strip()
    attach_google_ids(places, previous, key, int(os.environ.get("GOOGLE_MAX_LOOKUPS", "4000")))

    by_amenity = {}
    by_source = {}
    for p in places:
        by_source[p["type"] if p["type"] == "cnpj" else "osm"] = by_source.get(p["type"] if p["type"] == "cnpj" else "osm", 0) + 1
        a = p["tags"].get("amenity", "?")
        by_amenity[a] = by_amenity.get(a, 0) + 1

    out = {
        "version": 1,
        "updated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "license": "© colaboradores do OpenStreetMap (ODbL); CNPJ: Receita Federal; endereços: IBGE CNEFE 2022",
        "count": len(places),
        "withHours": sum(1 for p in places if "opening_hours" in p["tags"]),
        "withGoogleID": sum(1 for p in places if p.get("g")),
        "byAmenity": by_amenity,
        "bySource": by_source,
        "elements": places,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    summary = {k: v for k, v in out.items() if k != "elements"}
    status.update(summary)
    status["finished"] = dt.datetime.now(dt.timezone.utc).isoformat()
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    log(json.dumps(status, ensure_ascii=False, indent=2)[:4000])


if __name__ == "__main__":
    main()
