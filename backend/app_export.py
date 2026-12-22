"""
Arquivo enxuto para o app (data/lugares-sp-app.json): só o que a tela usa,
com emoji e "vibes" (categorias em alta) já calculados.
"""
import json
import os
import re

from places_v2 import norm

# Curadoria à mão: backend/curadoria.json
# [{"nome": "Nome do lugar", "vibes": ["listening"], "emoji": "🎧"}, ...]
_CUR_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "curadoria.json")
try:
    with open(_CUR_FILE, encoding="utf-8") as _f:
        CURADORIA = {norm(c["nome"]): c for c in json.load(_f)}
except (OSError, ValueError):
    CURADORIA = {}

# Seleção do Rolê: backend/selecao.json (lugares escolhidos à mão, com descrição, notas e tags).
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "selecao.json"), encoding="utf-8") as _f:
        SELECAO = {c["id"]: c for c in json.load(_f)}
except (OSError, ValueError):
    SELECAO = {}

KIND_EMOJI = {
    "bar": "🍺", "balada": "🪩", "show": "🎶", "cervejaria": "🍻", "vinho": "🍷", "karaoke": "🎤",
    "jogos": "🎳", "restaurante": "🍽️", "cafe": "☕", "padaria": "🥖", "doce": "🍰",
    "livraria": "📚", "teatro_cinema": "🎭", "cultura": "🏛️",
}

# (padrão, emoji): a primeira regra que bater ganha. Vale primeiro para o nome,
# depois para categoria + cozinha.
EMOJI_RULES = [
    (r"karaok|videok", "🎤"),
    (r"\blistening\b|hi-?fi|\bvinyl|record bar|audiofil|\bvinil\b(?!.*burger)", "🎧"),
    (r"\bjazz|\bblues", "🎷"),
    (r"\bsamba|\bpagode|roda de|\bchoro\b", "🥁"),
    (r"\brock|\bmetal\b|\bpunk", "🎸"),
    (r"forro|sertanej|vanera|\bcountry\b", "🤠"),
    (r"\bfunk|\bbaile\b", "🔊"),
    (r"techno|\bhouse\b|eletronic|\brave\b|\bdj\b", "🎛️"),
    (r"reggae", "🌴"),
    (r"\bgay\b|lgbt|queer|\bdrag\b|gay_bar", "🏳️‍🌈"),
    (r"rooftop|roof top|terraco|cobertura", "🌇"),
    (r"speakeasy|\bsecret\b|clandestin", "🗝️"),
    (r"\btiki\b|tropical|havai|hawai", "🍹"),
    (r"stand ?up|comedy|comedia|comedy_club", "😂"),
    (r"cinema|\bcine\b|movie", "🎬"),
    (r"teatro|theat", "🎭"),
    (r"museu|museum", "🏛️"),
    (r"galeria|gallery|art_gallery", "🖼️"),
    (r"comic|gibi|quadrinh", "💥"),
    (r"livrari|bookstore|\bsebo\b|\blivros?\b", "📚"),
    (r"sinuca|snooker|billiard|bilhar|pool_hall", "🎱"),
    (r"boliche|bowling", "🎳"),
    (r"fliper|arcade|games?\b|videogame", "🕹️"),
    (r"escape", "🔐"),
    (r"narguil|hookah|tabacaria", "💨"),
    (r"sports? bar|esporte|futebol|telao|sports_bar", "⚽"),
    (r"\bpub\b|irish", "☘️"),
    (r"izakaya", "🏮"),
    (r"\bsake\b|\bsaque\b", "🍶"),
    (r"whisk|bourbon", "🥃"),
    (r"cocktail|coquetel|\bdrinks?\b|mixolog|\bgin\b|cocktail_bar|lounge", "🍸"),
    (r"cervej|brew|chopp|chope|\bbeer|taproom|beer_", "🍻"),
    (r"\badega\b", "🍾"),
    (r"vinho|\bwine|enoteca|vinoteca|winery", "🍷"),
    (r"pizz", "🍕"),
    (r"sushi|japon|japan|temaki|nikkei|japanese", "🍣"),
    (r"ramen|lamen|noodle|\budon\b|\bpho\b|yakisoba", "🍜"),
    (r"espetinh|espeto|yakitori", "🍢"),
    (r"pesqueiro|pesque", "🎣"),
    (r"hot ?dog|cachorro.quente|hot_dog", "🌭"),
    (r"burger|hamburg|\bsmash", "🍔"),
    (r"\btaco|mexic|burrito|taqueria|texmex", "🌮"),
    (r"kebab|shawarma|doner|kebab_", "🥙"),
    (r"\barab|libanes|lebanese|esfih|esfirr|falafel|middle_eastern|armenian|turkish", "🧆"),
    (r"churrasc|steak|parrilla|\bgrill|bbq|barbecue|picanha|costela|argentin|\bcarnes?\b", "🥩"),
    (r"frango|chicken|galeto", "🍗"),
    (r"poke", "🥗"),
    (r"peixe|\bfish|seafood|frutos do mar|camar|ostra|oyster|ceviche|peru", "🦐"),
    (r"italian|italiano|massas?\b|pasta|cantina|trattoria|osteria", "🍝"),
    (r"chines|chinese|dim sum|dumpling|\bwok\b", "🥡"),
    (r"korean|corean", "🍲"),
    (r"indian|indiano|curry", "🍛"),
    (r"\bthai|tailand", "🌶️"),
    (r"vegan|vegetarian|natural|salad|salada", "🥗"),
    (r"brunch|breakfast|cafe da manha", "🥞"),
    (r"crepe|panqueca|pancake|waffle", "🥞"),
    (r"\bacai", "🍇"),
    (r"sorvet|gelat|ice.?cream|picole|frozen", "🍦"),
    (r"chocolat|brigadeir|cacau|chocolatier", "🍫"),
    (r"donut|rosquinh", "🍩"),
    (r"bolo|\bcake|confeit|doceria|patisser|cupcake|\bdoces?\b|dessert|candy", "🍰"),
    (r"padaria|panific|bakery|\bpaes?\b|\bpao\b|boulanger", "🥖"),
    (r"bubble|boba", "🧋"),
    (r"\bcha\b|\btea\b|tea_room", "🍵"),
    (r"\bcafe|coffee|espresso|cafeteria", "☕"),
    (r"pastel|empada|salgad|coxinha", "🥟"),
    (r"feijoad|mineir|nordest|baian|brazilian|brasileir|regional|caipira", "🫘"),
    (r"boteco|botequim|buteco|petisc", "🍺"),
    (r"portugu|bacalhau", "🐟"),
    (r"music_venue|performing_arts|show|ao vivo|\blive\b", "🎶"),
]
EMOJI_RULES = [(re.compile(p), e) for p, e in EMOJI_RULES]


def emoji_for(p):
    name = norm(p["n"])
    for rx, e in EMOJI_RULES:
        if rx.search(name):
            return e
    t = p["t"]
    other = norm(" ".join(filter(None, [t.get("ovt:category", "").replace("_", " ") + " " + t.get("ovt:category", ""),
                                         (t.get("cuisine") or "").replace(";", " ").replace("_", " ")])))
    for rx, e in EMOJI_RULES:
        if rx.search(other):
            return e
    return KIND_EMOJI.get(p["k"], "📍")


# Categorias "em alta": (id, regra sobre o lugar)
def vibes_for(p):
    n = norm(p["n"])
    t = p["t"]
    cat = t.get("ovt:category", "")
    k = p["k"]
    v = []
    def nm(rx):
        return re.search(rx, n) is not None
    if k in ("bar", "cafe", "show", "balada") and nm(r"\blistening\b|hi-?fi|\bvinil|\bvinyl|record bar|audiofil"):
        v.append("listening")
    if k in ("bar", "balada", "vinho") and (cat == "speakeasy" or nm(r"speakeasy|\bsecret\b|clandestin")):
        v.append("speakeasy")
    if t.get("rooftop"):
        v.append("rooftop")
    if k in ("bar", "balada") and (cat in ("cocktail_bar", "lounge") or t.get("cocktails") == "yes"
                                   or nm(r"cocktail|coquetel|mixolog|\bdrinks?\b")):
        v.append("coquetelaria")
    if nm(r"\bjazz|\bblues") or cat == "jazz_and_blues":
        v.append("jazz")
    if nm(r"\bsamba|\bpagode|roda de|\bchoro\b"):
        v.append("samba")
    if cat == "gay_bar" or t.get("lgbtq") in ("primary", "welcome") or nm(r"\bgay\b|lgbt|queer|\bdrag\b"):
        v.append("lgbt")
    if k == "bar" and nm(r"boteco|botequim|buteco|\bbar d[oa]s? |petisc|\bpe sujo"):
        v.append("boteco")
    if nm(r"izakaya") or (k == "bar" and nm(r"\bsake\b|japones")):
        v.append("izakaya")
    if cat == "hookah_bar" or nm(r"narguil|hookah"):
        v.append("narguile")
    if cat == "sports_bar" or nm(r"sports? bar|\btelao\b"):
        v.append("esporte")
    if cat == "comedy_club" or nm(r"stand ?up|comedy|comedia"):
        v.append("comedia")
    if k in ("bar", "show", "balada") and (t.get("live_music") == "yes" or k == "show" or nm(r"ao vivo|\blive\b")):
        v.append("aovivo")
    if k in ("bar", "balada", "show") and nm(r"underground|\bporao\b|inferninho"):
        v.append("underground")
    if k == "cafe" and nm(r"especial|torref|roaster|coffee lab|specialty|\bgrao"):
        v.append("cafe_especial")
    if cat in ("breakfast_and_brunch_restaurant",) or nm(r"brunch"):
        v.append("brunch")
    if t.get("outdoor_seating") == "yes" or cat == "beer_garden":
        v.append("ar_livre")
    if t.get("dog") == "yes":
        v.append("pet")
    if cat in ("vegan_restaurant", "vegetarian_restaurant") or t.get("diet:vegan") in ("yes", "only") or nm(r"vegan|vegetarian"):
        v.append("vegano")
    if nm(r"\badega\b") and k in ("bar", "vinho"):
        v.append("adega")
    return v


LABELS = {
    "cocktail_bar": "Coquetelaria", "dive_bar": "Bar raiz", "gastropub": "Gastropub", "hookah_bar": "Narguilé",
    "sports_bar": "Sports bar", "gay_bar": "Bar LGBTQIA+", "speakeasy": "Speakeasy", "tapas_bar": "Tapas",
    "lounge": "Lounge", "pub": "Pub", "beer_bar": "Bar de cerveja", "brewery": "Cervejaria", "beer_garden": "Beer garden",
    "wine_bar": "Bar de vinho", "winery": "Vinícola / adega", "dance_club": "Balada", "music_venue": "Casa de show",
    "comedy_club": "Stand-up", "karaoke_venue": "Karaokê", "pizza_restaurant": "Pizzaria",
    "brazilian_restaurant": "Brasileiro", "burger_restaurant": "Hamburgueria", "fast_food_restaurant": "Fast food",
    "italian_restaurant": "Italiano", "japanese_restaurant": "Japonês", "sushi_restaurant": "Sushi",
    "buffet_restaurant": "Buffet", "bar_and_grill_restaurant": "Bar e grill", "barbecue_restaurant": "Churrasco",
    "steakhouse": "Churrascaria", "middle_eastern_restaurant": "Árabe", "lebanese_restaurant": "Libanês",
    "arabian_restaurant": "Árabe", "chinese_restaurant": "Chinês", "korean_restaurant": "Coreano",
    "mexican_restaurant": "Mexicano", "peruvian_restaurant": "Peruano", "seafood_restaurant": "Frutos do mar",
    "vegetarian_restaurant": "Vegetariano", "vegan_restaurant": "Vegano", "french_restaurant": "Francês",
    "portuguese_restaurant": "Português", "thai_restaurant": "Tailandês", "indian_restaurant": "Indiano",
    "chicken_restaurant": "Frango", "sandwich_shop": "Lanches", "diner": "Lanchonete", "bakery": "Padaria",
    "ice_cream_shop": "Sorveteria", "gelato_shop": "Gelateria", "dessert_shop": "Doceria", "chocolatier": "Chocolates",
    "candy_store": "Doces", "donut_shop": "Donuts", "coffee_shop": "Café", "cafe": "Café", "tea_room": "Casa de chá",
    "bubble_tea_shop": "Bubble tea", "bookstore": "Livraria", "comic_books_store": "Quadrinhos",
    "movie_theater": "Cinema", "theatre_venue": "Teatro", "museum": "Museu", "art_gallery": "Galeria",
    "cultural_center": "Centro cultural", "bowling_alley": "Boliche", "pool_billiards": "Sinuca",
    "arcade": "Fliperama", "escape_room": "Escape room", "breakfast_and_brunch_restaurant": "Brunch",
    "ramen_restaurant": "Lámen", "poke_restaurant": "Poke", "hot_dog_restaurant": "Hot dog",
    "asian_restaurant": "Asiático", "german_restaurant": "Alemão", "spanish_restaurant": "Espanhol",
}


def address_of(t):
    street = ", ".join(x for x in [t.get("addr:street"), t.get("addr:housenumber")] if x)
    if street:
        return street + (f" – {t['addr:suburb']}" if t.get("addr:suburb") else "")
    return t.get("addr:full") or t.get("addr:suburb")


def record(p):
    t = p["t"]
    r = {"i": p["id"], "n": p["n"], "k": p["k"], "e": emoji_for(p), "la": p["la"], "lo": p["lo"]}
    v = vibes_for(p)
    cur = CURADORIA.get(norm(p["n"]))
    if cur:
        v = list(dict.fromkeys(v + list(cur.get("vibes", []))))
        if cur.get("emoji"):
            r["e"] = cur["emoji"]
        if cur.get("tipo"):
            r["k"] = cur["tipo"]
    if v:
        r["x"] = v
    if p.get("ch"):
        r["ch"] = 1
    if "c" in p:
        r["c"] = p["c"]
    label = LABELS.get(t.get("ovt:category", ""))
    if label:
        r["l"] = label
    pairs = [
        ("a", address_of(t)), ("ph", t.get("phone") or t.get("contact:phone")),
        ("w", t.get("website") or t.get("contact:website")), ("ig", t.get("contact:instagram")),
        ("fb", t.get("contact:facebook")), ("h", t.get("opening_hours")),
        ("hc", t.get("check_date:opening_hours") or t.get("check_date")), ("cu", t.get("cuisine")),
        ("d", t.get("description")), ("img", t.get("wikimedia_commons") or t.get("image")),
        ("mg", t.get("music:genre") or t.get("music")),
    ]
    for k, val in pairs:
        if val:
            r[k] = val
    pick = SELECAO.get(p["id"])
    if pick:
        r["pk"] = 1
        r["d"] = pick["desc"]
        r["sc"] = pick["notas"]          # cool, agito, romance, preço, conversa (1 a 5)
        r["tg"] = pick["tags"]
        for k, src in (("mu", "musica"), ("tp", "dica"), ("ig", "instagram"), ("h", "horario"), ("hs", "horario_fonte")):
            if pick.get(src):
                r[k] = pick[src]
        if pick.get("emoji"):
            r["e"] = pick["emoji"]       # emoji escolhido à mão, pelo nome do lugar
        if pick.get("ficha"):
            # ficha completa: pedir (lista), quando, fila, ambiente, desde
            r["fx"] = {k: v for k, v in pick["ficha"].items() if v}
        if pick.get("tipo"):
            r["k"] = pick["tipo"]
        if pick.get("sem_site"):
            r.pop("w", None)
        r.pop("ch", None)
    flags = [k for k, cond in (("lm", t.get("live_music") == "yes"), ("os", t.get("outdoor_seating") == "yes"),
                                ("rs", t.get("reservation") in ("yes", "recommended")), ("dg", t.get("dog") == "yes"),
                                ("ck", t.get("cocktails") == "yes")) if cond]
    if flags:
        r["f"] = flags
    return r


VIBE_IDS = ["listening", "speakeasy", "rooftop", "coquetelaria", "jazz", "samba", "lgbt", "boteco", "izakaya",
            "narguile", "esporte", "comedia", "aovivo", "underground", "cafe_especial", "brunch", "ar_livre",
            "pet", "vegano", "adega"]
