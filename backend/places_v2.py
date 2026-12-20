"""
Base v2 do Rolê: junta OpenStreetMap + Overture, classifica em tipos de rolê,
tira repetidos, marca redes grandes e grava data/lugares-sp.json.
"""
import re
import unicodedata

# Tipos de lugar (a ordem é a da fileira de filtros no app).
KINDS = [
    "bar", "balada", "show", "cervejaria", "vinho", "karaoke", "jogos",
    "restaurante", "cafe", "padaria", "doce", "livraria", "teatro_cinema", "cultura",
]
DEFAULT_ON = {"bar", "balada", "show", "cervejaria", "vinho", "karaoke", "jogos"}

# Overture: confiança mínima para entrar (descarta páginas abandonadas / lugares fantasmas).
MIN_CONFIDENCE = 0.5

CHAINS = re.compile(
    r"\b(mc ?donald|burger king|habib|subway|starbucks|outback|bob'?s|giraffas|kfc|popeyes|domino|"
    r"pizza hut|china in box|spoleto|casa do pao de queijo|kopenhagen|cacau show|brasil cacau|havanna|"
    r"ragazzo|jeronimo|divino fogao|the fifties|applebee|frango assado|patroni|montana grill|"
    r"mania de churrasco|vivenda do camarao|gendai|jin jin|baked potato|rei do mate|"
    r"fran'?s cafe|cafe do ponto|ofner|chiquinho|bacio di latte|amor aos pedacos|"
    r"sodie|dunkin|kalzone|lanchonete da cidade|madero|z deli|johnny rockets)\b"
)

# ---------------------------------------------------------------- texto ---

def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


STOP = {"bar", "restaurante", "restaurant", "cafe", "the", "o", "a", "do", "da", "de", "dos", "das",
        "e", "&", "and", "ltda", "me", "sp", "sao", "paulo", "lanchonete", "pizzaria", "padaria", "unidade"}


def name_key(s):
    words = [w for w in re.split(r"[^a-z0-9]+", norm(s)) if w and w not in STOP]
    return " ".join(words)


def same_name(a, b):
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return norm(a) == norm(b)
    if ka == kb or ka in kb or kb in ka:
        return True
    sa, sb = set(ka.split()), set(kb.split())
    return len(sa & sb) / max(1, min(len(sa), len(sb))) >= 0.67


def by_name(kind, name):
    """Ajustes pelo nome que valem para as duas fontes."""
    n = norm(name)
    if "karaok" in n:
        return "karaoke"
    if kind in ("restaurante", "cafe") and re.search(r"\blistening\b|\bspeakeasy\b|\bpub\b|\bgastrobar\b|\bboteco\b|\bbotequim\b", n):
        return "bar"
    if kind in ("bar", "restaurante") and re.search(r"\b(vinho|vinhos|wine|enoteca|vinoteca)\b", n):
        return "vinho"
    if kind in ("bar", "restaurante") and re.search(r"\b(cervejaria|brewpub|brewing|brew|chopperia|taproom)\b", n):
        return "cervejaria"
    if kind in ("restaurante", "cafe", "doce") and re.search(r"\b(padaria|panificadora|panificacao)\b", n):
        return "padaria"
    if kind in ("restaurante", "cafe", "padaria") and re.search(r"\b(sorvet|gelat|doceria|confeitaria|brigadeir|chocolat)", n):
        return "doce"
    if re.search(r"\blivraria\b", n):
        return "livraria"
    return kind


def is_rooftop(name):
    return bool(re.search(r"\b(rooftop|roof top|terraco|cobertura)\b", norm(name)))

# ------------------------------------------------------------------ OSM ---

def osm_kind(tags):
    a, shop, tour, leis = tags.get("amenity"), tags.get("shop"), tags.get("tourism"), tags.get("leisure")
    if a == "nightclub":
        return "balada"
    if a == "karaoke_box" or tags.get("karaoke") == "yes":
        return "karaoke"
    if tags.get("craft") == "brewery" or (a in ("bar", "pub", "biergarten") and tags.get("microbrewery") == "yes"):
        return "cervejaria"
    if a in ("bar", "pub", "biergarten"):
        return "bar"
    if a == "music_venue":
        return "show"
    if a == "restaurant":
        return "restaurante"
    if a == "cafe":
        return "cafe"
    if a == "ice_cream" or shop in ("ice_cream", "pastry", "confectionery", "chocolate"):
        return "doce"
    if shop == "bakery":
        return "padaria"
    if shop == "books":
        return "livraria"
    if a in ("theatre", "cinema"):
        return "teatro_cinema"
    if a == "arts_centre" or tour in ("museum", "gallery"):
        return "cultura"
    if leis in ("bowling_alley", "amusement_arcade", "escape_game"):
        return "jogos"
    return None


def from_osm(e):
    t = e["tags"]
    kind = osm_kind(t)
    if not kind:
        return None
    kind = by_name(kind, t["name"])
    p = {
        "id": e["type"][0] + str(e["id"]),
        "n": t["name"],
        "k": kind,
        "la": e["lat"],
        "lo": e["lon"],
        "s": "o",
        "t": {k: v for k, v in t.items() if k != "name"},
    }
    if t.get("brand") or t.get("brand:wikidata") or CHAINS.search(norm(t["name"])):
        p["ch"] = 1
    if is_rooftop(t["name"]):
        p["t"]["rooftop"] = "yes"
    return p

# ------------------------------------------------------------- Overture ---

NOT_BAR = {"juice_bar", "snack_bar", "salad_bar", "sushi_bar", "oyster_bar", "milk_bar", "acai_bar",
           "coffee_bar", "espresso_bar", "candy_bar", "nail_bar", "oxygen_bar", "dessert_bar", "raw_bar",
           "noodle_bar", "poke_bar", "hot_dog_bar", "bar_and_grill", "barber", "barbecue", "barbershop",
           "bar_supply", "bartending_school", "sandwich_bar", "smoothie_bar", "brow_bar", "blow_dry_bar",
           "smoothie_juice_bar"}

# Categorias que pareciam rolê mas não são.
NOT_ROLE = {"smoothie_juice_bar", "movie_television_studio", "restaurant_equipment_and_supply",
            "food_beverage_distributor", "food_delivery_service", "pizza_delivery_service",
            "music_production", "music_school", "dance_studio", "theatrical_production"}


def _labels(r):
    tx = r.get("taxonomy") or {}
    labels = []
    if r.get("basic_category"):
        labels.append(r["basic_category"])
    if isinstance(tx, dict):
        labels += [tx.get("primary") or ""] + list(tx.get("hierarchy") or [])
        labels += list(tx.get("alternates") or tx.get("alternate") or [])
    return [l for l in labels if l]


def overture_kind(r):
    labels = _labels(r)
    primary = [l for l in labels[:2] if l]       # basic_category + taxonomy.primary
    def has(pattern, where=None):
        return any(re.search(pattern, l) for l in (where or labels))
    def tok(word, where=None):
        return any(word in l.split("_") and l not in NOT_BAR for l in (where or labels))

    if any(l in NOT_ROLE for l in primary):
        return None
    if has(r"karaoke"):
        return "karaoke"
    if any(l == "nightlife_venue" for l in primary):
        return "balada"
    if has(r"night_?club|dance_club|discotheque|disco\b", primary) or has(r"night_?club|dance_club"):
        return "balada"
    if has(r"wine_bar|wine_tasting|winery", primary):
        return "vinho"
    if has(r"brewery|brewpub|beer_garden|beer_bar|taproom|beer_hall", primary):
        return "cervejaria"
    if has(r"music_venue|live_music|concert|jazz|comedy_club|samba|^performing_arts_venue", primary):
        return "show"
    if has(r"bowling|billiard|pool_hall|snooker|arcade|escape_room|escape_game|amusement_center|game_room", primary):
        return "jogos"
    if has(r"theat(er|re)|cinema|movie", primary):
        return "teatro_cinema"
    if has(r"museum|art_gallery|cultural_cent|arts_cent|art_cent|exhibition", primary):
        return "cultura"
    tax_primary = [labels[1]] if len(labels) > 1 else labels[:1]
    if has(r"bookstore|book_store|book_shop|bookshop|comic_book", tax_primary):
        return "livraria"
    if has(r"ice_cream|gelato|frozen_yogurt|dessert|candy|chocolat|patisser|pastry|cake|confection|donut|acai|creperie", primary):
        return "doce"
    if has(r"bakery|bakeries|bread", primary):
        return "padaria"
    if has(r"internet_cafe|cat_cafe", primary):
        return None
    if has(r"\bcafe|coffee|tea_room|tea_house|bubble_tea|cafeteria", primary):
        return "cafe"
    if any(l == "bar" or (l.endswith("_bar") and l not in NOT_BAR) or l in ("pub", "lounge", "tavern", "speakeasy",
           "cocktail_lounge", "hookah_bar", "gastropub", "botequim", "boteco") for l in primary):
        return "bar"
    if has(r"restaurant|eatery|diner|steakhouse|pizzeria|pizza|sushi|churrasc|grill|bistro|brasserie|"
           r"food_court|bar_and_grill|buffet|tapas|noodle|ramen|burger|taqueria|creperie", primary):
        return "restaurante"
    # Categoria primária não ajudou: tenta pela hierarquia toda.
    if any(l == "bar" or l == "pub" for l in labels):
        return "bar"
    if any(l in ("restaurant", "restaurants", "eat_and_drink", "food_and_drink") for l in labels) and \
            not has(r"grocery|supermarket|market|store|shop|butcher|catering|distribut|wholesale|food_truck|delivery"):
        return "restaurante"
    return None


def _first(lst):
    return lst[0] if isinstance(lst, list) and lst else None


def from_overture(r):
    names = r.get("names") or {}
    name = (names.get("primary") if isinstance(names, dict) else None) or ""
    name = name.strip()
    if len(name) < 2 or r.get("lat") is None or norm(name) in ("unnamed venue", "unnamed", "sem nome"):
        return None, "sem_nome"
    if (r.get("operating_status") or "open").lower() not in ("open", "none", ""):
        return None, "fechado"
    conf = r.get("confidence")
    if conf is not None and conf < MIN_CONFIDENCE:
        return None, "confianca_baixa"
    kind = overture_kind(r)
    if not kind:
        return None, "categoria"
    addrs = r.get("addresses") or []
    addr = addrs[0] if isinstance(addrs, list) and addrs and isinstance(addrs[0], dict) else {}
    loc = norm(addr.get("locality") or "")
    if loc and "sao paulo" not in loc and loc not in ("sp",):
        return None, "outra_cidade"
    kind = by_name(kind, name)
    t = {}
    web = _first(r.get("websites"))
    if web:
        t["website"] = web
    for s in r.get("socials") or []:
        if "instagram.com" in s and "contact:instagram" not in t:
            t["contact:instagram"] = s
        elif "facebook.com" in s and "contact:facebook" not in t:
            t["contact:facebook"] = s
    ph = _first(r.get("phones"))
    if ph:
        t["phone"] = ph
    if addr.get("freeform"):
        t["addr:full"] = addr["freeform"]
    if addr.get("postcode"):
        t["addr:postcode"] = addr["postcode"]
    brand = r.get("brand") or {}
    bname = ((brand.get("names") or {}).get("primary") if isinstance(brand, dict) else None)
    if bname:
        t["brand"] = bname
    labels = _labels(r)
    if labels:
        t["ovt:category"] = (r.get("taxonomy") or {}).get("primary") or labels[0]
    srcs = sorted({s.get("dataset") for s in (r.get("sources") or []) if isinstance(s, dict) and s.get("dataset")})
    if srcs:
        t["ovt:sources"] = ";".join(srcs)
    p = {
        "id": "v" + str(r["id"]),
        "n": name,
        "k": kind,
        "la": round(float(r["lat"]), 6),
        "lo": round(float(r["lon"]), 6),
        "s": "v",
        "t": t,
    }
    if conf is not None:
        p["c"] = round(float(conf), 2)
    if bname or CHAINS.search(norm(name)):
        p["ch"] = 1
    if is_rooftop(name):
        t["rooftop"] = "yes"
    return p, None

# --------------------------------------------------------------- junção ---

MAX_DIST = 0.0014  # ~150 m em graus


def merge(osm, ovt, status):
    """Lugares do Overture que já estão no OSM viram um só (os dados se completam)."""
    grid = {}

    def cell(la, lo):
        return (round(la / 0.002), round(lo / 0.002))

    def near(p):
        cla, clo = cell(p["la"], p["lo"])
        for dla in (-1, 0, 1):
            for dlo in (-1, 0, 1):
                for q in grid.get((cla + dla, clo + dlo), []):
                    if abs(q["la"] - p["la"]) < MAX_DIST and abs(q["lo"] - p["lo"]) < MAX_DIST and same_name(q["n"], p["n"]):
                        return q
        return None

    def add(p):
        grid.setdefault(cell(p["la"], p["lo"]), []).append(p)

    out = []
    for p in osm:
        add(p)
        out.append(p)
    merged = dup_ovt = 0
    # Mais confiáveis primeiro, para o repetido interno do Overture ficar com o melhor.
    for p in sorted(ovt, key=lambda x: -(x.get("c") or 0)):
        q = near(p)
        if q is None:
            add(p)
            out.append(p)
            continue
        if q["s"] == "v":
            dup_ovt += 1
        else:
            merged += 1
            q["s"] = "ov"
        for k, v in p["t"].items():
            q["t"].setdefault(k, v)
        if "c" in p and "c" not in q:
            q["c"] = p["c"]
        if p.get("ch"):
            q["ch"] = 1
    status["merged_osm_overture"] = merged
    status["overture_internal_duplicates"] = dup_ovt
    return out
