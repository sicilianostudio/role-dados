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
import overture_source
import places_v2
import app_export
import curadoria_sp

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

QUERY = """
[out:json][timeout:300];
area["wikidata"="Q174"]["admin_level"="8"]->.sp;
(
  nwr["amenity"~"^(bar|pub|nightclub|biergarten|restaurant|cafe|ice_cream|theatre|cinema|arts_centre|music_venue|karaoke_box)$"]["name"](area.sp);
  nwr["shop"~"^(books|bakery|pastry|confectionery|chocolate|ice_cream)$"]["name"](area.sp);
  nwr["tourism"~"^(museum|gallery)$"]["name"](area.sp);
  nwr["leisure"~"^(bowling_alley|amusement_arcade|escape_game)$"]["name"](area.sp);
  nwr["craft"="brewery"]["name"](area.sp);
);
out center tags;
"""
OLD_AMENITIES = {"bar", "pub", "nightclub", "biergarten", "restaurant"}  # o que a versão atual do app lê

KEEP_TAGS = {
    "name", "amenity", "opening_hours", "check_date", "check_date:opening_hours",
    "addr:street", "addr:housenumber", "addr:suburb", "phone", "contact:phone",
    "website", "contact:website", "contact:instagram", "cuisine", "description",
    "live_music", "lgbtq", "outdoor_seating", "microbrewery", "dog", "reservation",
    "cocktails", "music", "music:genre", "image", "wikimedia_commons",
    # tipo do lugar além de amenity
    "shop", "tourism", "leisure", "craft", "karaoke",
    # infos extras para o futuro
    "brand", "brand:wikidata", "wikidata", "contact:facebook", "contact:tiktok", "email",
    "wheelchair", "toilets:wheelchair", "internet_access", "smoking", "air_conditioning",
    "diet:vegan", "diet:vegetarian", "diet:gluten_free", "takeaway", "delivery",
    "payment:pix", "payment:credit_cards", "payment:debit_cards", "payment:cash",
    "drink:beer", "drink:craft_beer", "drink:wine", "drink:cocktail", "happy_hours",
    "opening_hours:kitchen", "start_date", "capacity", "sport", "fee", "level",
}

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
OUT_FILE = os.path.join(OUT_DIR, "bares-sp.json")
STATUS_FILE = os.path.join(OUT_DIR, "status.json")
OUT_V2 = os.path.join(OUT_DIR, "lugares-sp.json")
OUT_APP = os.path.join(OUT_DIR, "lugares-sp-app.json")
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


def previous_osm_v2():
    """Lugares do OSM da coleta v2 anterior, no formato do Overpass compactado."""
    try:
        with open(OUT_V2, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return []
    types = {"n": "node", "w": "way", "r": "relation"}
    out = []
    for p in old.get("places", []):
        if p.get("s") in ("o", "ov") and p["id"][:1] in types:
            tags = {k: v for k, v in p["t"].items() if k in KEEP_TAGS}
            tags["name"] = p["n"]
            out.append({"type": types[p["id"][0]], "id": int(p["id"][1:]), "lat": p["la"], "lon": p["lo"], "tags": tags})
    return out


def previous_overture_v2():
    try:
        with open(OUT_V2, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return []
    return [p for p in old.get("places", []) if p.get("s") == "v"]


def write_v2(osm_compact, args, status):
    osm = [p for p in (places_v2.from_osm(e) for e in osm_compact) if p]
    status["osm_v2"] = len(osm)
    ovt = []
    if not args.skip_overture:
        try:
            rows = overture_source.fetch(status)
            skipped, unmatched = {}, {}
            for r in rows:
                p, why = places_v2.from_overture(r)
                if p:
                    ovt.append(p)
                    continue
                skipped[why] = skipped.get(why, 0) + 1
                if why == "categoria":
                    lab = places_v2._labels(r)
                    key = lab[1] if len(lab) > 1 else (lab[0] if lab else "?")
                    unmatched[key] = unmatched.get(key, 0) + 1
            status["overture_kept"] = len(ovt)
            status["overture_skipped"] = skipped
            status["overture_unmatched_top"] = dict(sorted(unmatched.items(), key=lambda kv: -kv[1])[:60])
            cats = {}
            for p in ovt:
                c = p["t"].get("ovt:category", "?")
                cats[f'{p["k"]}:{c}'] = cats.get(f'{p["k"]}:{c}', 0) + 1
            status["overture_kind_category_top"] = dict(sorted(cats.items(), key=lambda kv: -kv[1])[:120])
        except Exception as e:  # noqa: BLE001
            status["overture_error"] = f"{type(e).__name__}: {e}"[:500]
            status["overture_trace"] = traceback.format_exc()[-2000:]
            log("Overture falhou:", e)
            ovt = previous_overture_v2()
            status["overture_kept_from_previous"] = len(ovt)

    allp = places_v2.merge(osm, ovt, status)
    allp.sort(key=lambda p: p["id"])
    by_kind, by_src = {}, {}
    for p in allp:
        by_kind[p["k"]] = by_kind.get(p["k"], 0) + 1
        by_src[p["s"]] = by_src.get(p["s"], 0) + 1
    extras = {}
    for p in allp:
        for k in p["t"]:
            extras[k] = extras.get(k, 0) + 1
    summary = {
        "count": len(allp),
        "byKind": by_kind,
        "bySource": by_src,
        "chains": sum(1 for p in allp if p.get("ch")),
        "chainsByKind": {k: sum(1 for p in allp if p.get("ch") and p["k"] == k) for k in places_v2.KINDS},
        "withHours": sum(1 for p in allp if "opening_hours" in p["t"]),
        "withInstagram": sum(1 for p in allp if "contact:instagram" in p["t"]),
        "withWebsite": sum(1 for p in allp if "website" in p["t"]),
        "withPhone": sum(1 for p in allp if "phone" in p["t"] or "contact:phone" in p["t"]),
        "rooftops": sum(1 for p in allp if p["t"].get("rooftop")),
    }
    out = {
        "version": 2,
        "updated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "license": ("Dados © colaboradores do OpenStreetMap (ODbL); Overture Maps Foundation (CDLA Permissive 2.0) "
                    "e Foursquare (Apache 2.0, Copyright 2024 Foursquare Labs, Inc.)"),
        "kinds": places_v2.KINDS,
        "defaultOn": sorted(places_v2.DEFAULT_ON),
        **summary,
        "places": allp,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_V2, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    status["v2"] = summary
    write_app(allp, out["updated"], out["license"], status)
    status["v2_fields"] = dict(sorted(extras.items(), key=lambda kv: -kv[1]))
    status["v2_size_mb"] = round(os.path.getsize(OUT_V2) / 1e6, 2)
    log("v2:", json.dumps(summary, ensure_ascii=False))


def write_app(allp, updated, license_text, status):
    recs = [app_export.record(p) for p in allp]
    # Curadoria feita à mão (planilha): vira a seleção principal e entra na frente da base.
    recs, cur_info = curadoria_sp.merge(recs)
    status.update(cur_info)
    vibes = {}
    for r in recs:
        for v in r.get("x", []):
            vibes[v] = vibes.get(v, 0) + 1
    out = {"v": 2, "updated": updated, "license": license_text, "count": len(recs),
           "kinds": places_v2.KINDS, "defaultOn": sorted(places_v2.DEFAULT_ON), "p": recs}
    with open(OUT_APP, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    status["app_size_mb"] = round(os.path.getsize(OUT_APP) / 1e6, 2)
    status["app_vibes"] = dict(sorted(vibes.items(), key=lambda kv: -kv[1]))
    status["app_picks"] = sum(1 for r in recs if r.get("pk"))
    status["app_picks_missing"] = sorted(set(app_export.SELECAO) - {p["id"] for p in allp})[:50]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", help="arquivo JSON do Overpass (para testar sem internet)")
    ap.add_argument("--with-cnpj", action="store_true", help="também tenta a base da Receita (desligado)")
    ap.add_argument("--skip-overture", action="store_true", help="não lê o Overture")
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
            places = previous_osm_v2() or [p for k, p in previous.items() if not k.startswith("cnpj-")]
            status["osm_error"] = str(e)
            status["osm_kept_from_previous"] = len(places)
            log(f"{e} -> usando os {len(places)} lugares do OSM da coleta anterior")
            if not places:
                raise
    places.sort(key=lambda p: (p["type"], p["id"]))
    log(f"OSM: {len(places)} lugares com nome")
    status["osm"] = len(places)

    # Base v2 (OSM + Overture, todos os tipos) — o app novo lê esta.
    write_v2(places, args, status)

    # Base v1, só com os tipos que a versão atual do app entende.
    places = [p for p in places if p["tags"].get("amenity") in OLD_AMENITIES]

    # Bares e restaurantes da Receita Federal que o OSM não tem.
    if args.with_cnpj:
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
