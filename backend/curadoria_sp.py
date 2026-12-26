"""Curadoria principal do Bóra: a planilha feita à mão (curadoria_sp.json).

Cada linha vira um lugar da Seleção no arquivo do app, com:
- os dados da planilha (nome, nível A-D, categoria, "por que é único", horário, endereço, coordenadas, place ID);
- o que a nossa base (OSM + Overture) souber do mesmo lugar: telefone, site, Instagram, foto livre;
- a ficha feita à mão da seleção antiga, quando o lugar já estava nela (medidores, dica, o que pedir);
- para os demais, medidores, tags e emoji calculados por regra (marcados com "sa": estimativa automática).

O lugar equivalente da base sai do arquivo, para não aparecer duas vezes.
"""
import json
import math
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "curadoria_sp.json"), encoding="utf-8") as _f:
    ROWS = json.load(_f)

# Estavam na seleção antiga, não estão na planilha e os guias dão como fechados: saem da seleção.
MAYBE_CLOSED = {"all black", "the queen's head", "benzina bar", "casa 92", "apothek cocktails & co."}

_hand = os.path.join(HERE, "curadoria_emoji.json")     # emoji escolhido à mão, por nome
EMOJI_HAND = json.load(open(_hand, encoding="utf-8")) if os.path.exists(_hand) else {}

_fichas = os.path.join(HERE, "curadoria_fichas.json")   # ficha pesquisada lugar a lugar, por nome, com fonte
FICHAS = json.load(open(_fichas, encoding="utf-8")) if os.path.exists(_fichas) else {}

HOURS_SOURCE = "Curadoria do Bóra, conferido à mão"


def strip(s):
    return unicodedata.normalize("NFKD", str(s or "").lower()).encode("ascii", "ignore").decode()


# ---------------------------------------------------------------- horário (português -> formato do OSM)

DAYS = {"seg": "Mo", "ter": "Tu", "qua": "We", "qui": "Th", "sex": "Fr", "sab": "Sa", "dom": "Su"}
ORDER = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
RANGE = re.compile(r"(\d{1,2})h(\d{2})?\s*(?:-|–|as|a)\s*(\d{1,2})h(\d{2})?")


def _days(text):
    text = strip(text).replace(".", "").strip(" ,:")
    if not text or "todos os dias" in text or "diariamente" in text:
        return "Mo-Su"
    out = []
    for part in re.split(r"\s*(?:,| e )\s*", text):
        part = part.strip()
        if not part:
            continue
        ends = [DAYS.get(x.strip()[:3]) for x in re.split(r"\s*(?:-|–| a )\s*", part)]
        if not ends or any(e is None for e in ends) or len(ends) > 2:
            return None
        if len(ends) == 2 and ORDER.index(ends[0]) > ORDER.index(ends[1]):     # "Qui-Ter" dá a volta na semana
            out += [f"{ends[0]}-Su" if ends[0] != "Su" else "Su", f"Mo-{ends[1]}" if ends[1] != "Mo" else "Mo"]
            continue
        out.append("-".join(ends))
    return ",".join(out) or None


AMPM = re.compile(r"(\d{1,2})h(\d{2})?\s*-\s*(\d{1,2})(?::(\d{2}))?\s*(AM|PM)", re.I)


def _clean(text):
    """Tira horários secundários ("/ [Delivery] ...") e conserta finais em AM/PM ("12h-8PM" -> "12h-20h")."""
    text = str(text or "").split("/ [")[0].strip()
    parts = [x.strip() for x in text.split("|")]
    if len(parts) > 1:     # "Lugar: ... | Cozinha: ..." -> vale o primeiro, a não ser que ele seja só um turno
        first_label = strip(parts[0].split(":")[0]) if ":" in parts[0] else ""
        text = "; ".join(parts) if first_label in ("brunch", "almoco", "jantar", "cozinha") else parts[0]

    def fix(m):
        a, am, b, bm, half = int(m.group(1)), m.group(2) or "", int(m.group(3)), m.group(4) or "", m.group(5).upper()
        if half == "PM" and b < 12:
            b += 12
            if a < 6:          # "1h-4:30PM" veio de "1-4:30PM": o começo também é à tarde
                a += 12
        if half == "AM" and b == 12:
            b = 0
        return f"{a}h{am}-{b}h{bm}"
    return AMPM.sub(fix, text)


def hours_to_osm(text):
    """'Ter-Qui, Dom 18h-2h; Sex-Sáb 18h-4h' -> 'Tu-Th,Su 18:00-02:00; Fr,Sa... ' (None se não entender)."""
    rules = []
    text = re.sub(r"\s*\([^)]*\)", "", _clean(text))       # "(fecha quarta; agendamento prévio)" vai fora
    for rule in re.split(r"\s*[;|]\s*", text):
        if not rule:
            continue
        plain = strip(rule)
        if "fechado" in plain:
            continue
        spans = list(RANGE.finditer(plain))
        if not spans:
            if "24h" in plain or "24 h" in plain:
                days = _days(re.sub(r"24\s*h(oras)?", "", plain))
                if days is None:
                    return None
                rules.append("24/7" if days == "Mo-Su" else f"{days} 00:00-24:00")
                continue
            return None
        days = _days(re.sub(r"^[^:]*:\s*", "", plain[:spans[0].start()]))
        if days is None:
            return None
        times = []
        for m in spans:
            a = f"{int(m.group(1)):02d}:{m.group(2) or '00'}"
            b = f"{int(m.group(3)):02d}:{m.group(4) or '00'}"
            times.append(f"{a}-{b}")
        rules.append(f"{days} {','.join(times)}")
    merged = {}                       # mesmos dias em duas regras: junta os horários (no OSM a última venceria)
    for rule in rules:
        if rule == "24/7":
            return "24/7"
        days, times = rule.split(" ", 1)
        merged[days] = merged[days] + "," + times if days in merged else times
    return "; ".join(f"{d} {t}" for d, t in merged.items()) or None


def season_note(row):
    """Aviso de temporada e datas especiais (só algumas abas da planilha têm essas colunas)."""
    parts = []
    changes = row.get("Muda na temporada?")
    high, low = row.get("Horário na alta temporada") or "", row.get("Horário na baixa temporada") or ""
    known = [t for t in (high, low) if t and "confirmar" not in strip(t)]
    if changes in ("Sim", "Provável"):
        if known and high != low:
            if high in known:
                parts.append(f"Alta temporada: {high}.")
            if low in known:
                parts.append(f"Baixa temporada: {low}.")
        else:
            parts.append("O horário pode mudar na temporada; confirme com o lugar.")
    if row.get("Datas especiais"):
        parts.append(f"Datas especiais: {row['Datas especiais']}.")
    return " ".join(parts)


def _closing_opening(osm):
    """(abre mais cedo, fecha mais tarde) em minutos; fechar depois da meia-noite conta como +24h."""
    first, last = 24 * 60, 0
    if not osm:
        return None, None
    if "24/7" in osm:
        return 0, 30 * 60
    for a, b, c, d in re.findall(r"(\d\d):(\d\d)-(\d\d):(\d\d)", osm):
        o, cl = int(a) * 60 + int(b), int(c) * 60 + int(d)
        if cl <= o:
            cl += 24 * 60
        first, last = min(first, o), max(last, cl)
    return first, last


# ---------------------------------------------------------------- categoria -> tipo do app, medidores, tags

#            tipo do app        [fama, agito, a dois, preço, dá pra conversar]   tags
CATS = {
    "Bar": ("bar", [3, 3, 3, 3, 3], []),
    "Bar secreto": ("bar", [3, 3, 4, 4, 4], ["drinks", "date"]),
    "Listening bar": ("bar", [5, 2, 4, 4, 3], ["hype", "drinks"]),
    "Rooftop": ("bar", [4, 3, 4, 4, 3], ["vista", "drinks"]),
    "Bar de vinhos": ("vinho", [4, 2, 4, 4, 4], ["vinho", "date"]),
    "Cervejaria": ("cervejaria", [3, 3, 2, 3, 4], ["cerveja", "grupo"]),
    "Boteco histórico": ("bar", [3, 3, 2, 2, 4], ["raiz", "classico", "cerveja"]),
    "Izakaya": ("bar", [4, 3, 3, 3, 4], ["comer_bem"]),
    "Karaokê": ("karaoke", [3, 5, 2, 3, 1], ["grupo", "agitado"]),
    "Balada": ("balada", [4, 5, 2, 4, 1], ["dancar", "agitado"]),
    "LGBTQ+": ("bar", [4, 5, 2, 3, 2], ["lgbt"]),
    "Casa de música": ("show", [4, 4, 3, 3, 2], ["musica_ao_vivo"]),
    "Samba": ("show", [3, 5, 2, 2, 2], ["musica_ao_vivo", "dancar", "raiz"]),
    "Forró": ("show", [3, 5, 3, 2, 2], ["musica_ao_vivo", "dancar"]),
    "Comédia": ("show", [3, 3, 3, 3, 2], ["grupo"]),
    "Teatro": ("teatro_cinema", [3, 1, 4, 3, 1], []),
    "Cinema": ("teatro_cinema", [3, 1, 4, 3, 1], []),
    "Restaurante": ("restaurante", [3, 2, 4, 3, 4], ["comer_bem"]),
    "Cantina": ("restaurante", [3, 3, 3, 3, 4], ["comer_bem", "classico"]),
    "Pizzaria": ("restaurante", [3, 3, 3, 3, 4], ["comer_bem"]),
    "Hamburgueria": ("restaurante", [3, 3, 2, 2, 4], ["comer_bem"]),
    "Lanchonete": ("restaurante", [2, 3, 1, 1, 3], ["comer_bem"]),
    "Café": ("cafe", [3, 1, 3, 2, 5], ["tranquilo", "tarde"]),
    "Casa de chá": ("cafe", [4, 1, 4, 3, 5], ["tranquilo", "tarde"]),
    "Padaria": ("padaria", [2, 2, 2, 2, 4], ["tarde"]),
    "Confeitaria": ("doce", [3, 1, 3, 3, 4], ["tarde"]),
    "Sorveteria": ("doce", [3, 2, 3, 2, 4], ["tarde"]),
    "Chocolate": ("doce", [3, 1, 3, 3, 4], ["tarde"]),
    "Museu": ("cultura", [4, 1, 3, 2, 3], ["tranquilo", "tarde"]),
    "Centro cultural": ("cultura", [4, 2, 3, 1, 3], ["tarde"]),
    "Galeria": ("cultura", [4, 1, 3, 1, 4], ["tranquilo", "tarde"]),
    "Exposição": ("cultura", [4, 2, 3, 3, 3], ["tarde"]),
    "Biblioteca": ("cultura", [3, 1, 2, 1, 1], ["tranquilo", "tarde"]),
    "Ateliê": ("cultura", [4, 1, 3, 3, 4], ["tranquilo", "tarde"]),
    "Livraria": ("livraria", [3, 1, 3, 2, 3], ["tranquilo", "tarde"]),
    "Loja de discos": ("livraria", [4, 2, 2, 3, 4], ["tarde"]),
    "Passeio": ("cultura", [3, 2, 3, 2, 4], ["tarde"]),
    "Parque": ("cultura", [3, 2, 3, 1, 5], ["tranquilo", "tarde"]),
    "Mirante": ("cultura", [4, 1, 5, 1, 5], ["vista", "tranquilo", "tarde"]),
    "Feira": ("cultura", [3, 4, 2, 2, 3], ["tarde", "grupo"]),
    "Mercado": ("cultura", [3, 4, 2, 2, 3], ["tarde", "grupo"]),
    "Jogos": ("jogos", [3, 4, 2, 3, 3], ["grupo"]),
    "Esporte": ("jogos", [3, 4, 2, 3, 3], ["grupo"]),
    "Spa": ("cultura", [4, 1, 4, 5, 3], ["tranquilo"]),
    "Loja": ("cultura", [3, 1, 2, 3, 4], ["tarde"]),
    "Brechó": ("cultura", [4, 2, 2, 2, 4], ["tarde"]),
}
DEFAULT_CAT = ("cultura", [3, 2, 3, 3, 3], [])

# (padrão no nome + descrição, [fama, agito, a dois, preço, conversa])
NUDGES = [
    (r"intimist|aconchegant|romantic|a luz de velas|a dois", [0, -1, 1, 0, 1]),
    (r"balada|pista|\bdj\b|festa|lotad|agitad|animad", [0, 1, 0, 0, -1]),
    (r"popular|barat|de bairro|simples|raiz|pe-sujo|pe sujo|boteco", [-1, 0, 0, -1, 0]),
    (r"sofisticad|alta gastronomia|estrela|premiad|autoral|degustacao|hotel|luxo|michelin", [0, 0, 1, 1, 0]),
    (r"tranquil|calm|silenc|sossego", [0, -1, 0, 0, 1]),
    (r"ao vivo|\bshow", [0, 0, 0, 0, -1]),
    (r"famos|icone|iconic|referencia|badalad|disputad|concorrid|hype", [1, 0, 0, 0, 0]),
    (r"escondid|secret|discret|pouco conhecid", [-1, 0, 0, 0, 0]),
]
KEY_TAGS = [
    (r"vista|rooftop|mirante|terraco|cobertura|por do sol|skyline", "vista"),
    (r"drink|coquete|cocktail|gin\b|negroni", "drinks"),
    (r"cervej|chope|chopp", "cerveja"),
    (r"vinho|wine", "vinho"),
    (r"ao vivo|\bshow|jazz|samba|forro|roda de", "musica_ao_vivo"),
    (r"turist|cartao-postal|cartao postal|ponto turistico", "turistao"),
    (r"tradicional|desde 1[89]|histor|classic|centenari|mais antig", "classico"),
    (r"danc|pista", "dancar"),
    (r"lgbt|gay|drag|queer", "lgbt"),
    (r"grupo|galera|turma|compartilhar", "grupo"),
]
TAG_ORDER = ["date", "grupo", "agitado", "tranquilo", "dancar", "musica_ao_vivo", "drinks", "cerveja", "vinho",
             "comer_bem", "vista", "raiz", "hype", "classico", "turistao", "lgbt", "madrugada", "tarde"]


def scores_and_tags(row, osm_hours):
    kind, base, tags = CATS.get(row["Categoria"], DEFAULT_CAT)
    text = strip(row["Nome"] + " " + (row.get("Por que é único") or ""))
    sc = list(base)
    for pat, delta in NUDGES:
        if re.search(pat, text):
            sc = [a + b for a, b in zip(sc, delta)]
    sc = [min(5, max(1, v)) for v in sc]
    tags = set(tags)
    for pat, tag in KEY_TAGS:
        if re.search(pat, text):
            tags.add(tag)
    if sc[2] >= 4:
        tags.add("date")
    if sc[1] >= 4:
        tags.add("agitado")
        tags.discard("tranquilo")
    if sc[1] == 1:
        tags.add("tranquilo")
    first, last = _closing_opening(osm_hours)
    if last is not None and last >= 27 * 60 and kind in ("bar", "balada", "show", "karaoke", "cervejaria", "vinho", "restaurante", "jogos"):
        tags.add("madrugada")
    if first is not None and first <= 15 * 60:
        tags.add("tarde")
    ordered = [t for t in TAG_ORDER if t in tags]
    # no máximo 5, mantendo "tarde"/"madrugada" só se couber
    return kind, sc, ordered[:5]


# ---------------------------------------------------------------- emoji

# Regras por palavra (começo de palavra). Vale primeiro o que bate no NOME, depois o que bate na descrição.
# "L" = só para lugares que não são de comer/beber (praça, parque, museu...), para "bar na praça" não virar ⛲.
EMOJI_RULES = [
    (r"arco e flecha|arqueria|archery", "🏹"), (r"boliche|bowling", "🎳"), (r"sinuca|bilhar|snooker", "🎱"),
    (r"kart", "🏎️"), (r"escalada|boulder", "🧗"), (r"patina", "⛸️"), (r"escape", "🗝️"), (r"tabuleiro|board ?game|ludo", "🎲"),
    (r"fliperama|arcade|pinball", "🕹️"), (r"games?\b|e-?sports|videogame", "🎮"), (r"paintball|laser", "🔫"),
    (r"trampoli|jump", "🤸"), (r"skate", "🛹"), (r"surf|onda", "🏄"), (r"bike|bicicleta|ciclo", "🚲"),
    (r"futebol|estadio|pacaembu|allianz|neo quimica", "⚽"), (r"tenis\b|beach tennis|padel", "🎾"), (r"golfe?\b", "⛳"),
    (r"dardo|axe", "🎯"), (r"poker|baralho|carteado", "🃏"), (r"xadrez", "♟️"),
    (r"trem\b|ferrovi|maria-fumaca|locomotiva|vagao", "🚂"), (r"zoo|safari", "🦁"), (r"aquario", "🐠"), (r"borboleta", "🦋"),
    (r"planetario|observatorio|astronom", "🔭"), (r"mirante|skyline|vista 360", "🌆", "L"), (r"praia", "🏖️", "P"), (r"forte\b|fortaleza d", "🏰", "P"), (r"ruinas?\b", "🏚️", "P"), (r"farol", "🗼", "P"), (r"quilombo", "🛖", "P"), (r"cachoeira", "💦"),
    (r"trilha|pico d|serra\b|mata atlantica", "🥾", "L"), (r"jardim botanico|orquid|flores\b", "🌺"), (r"jardim oriental|jardim japones", "⛩️"),
    (r"represa|lago\b|pedalinho", "🛶", "L"), (r"cemiterio", "🪦"), (r"igreja|catedral|mosteiro|capela|basilica", "⛪", "L"),
    (r"templo|budis|zen\b", "☸️"), (r"castelo|palacio|solar\b", "🏰"), (r"grafite|street art|beco do batman|mural", "🎨"),
    (r"fotograf", "📷"), (r"cinemateca|cinema|cine\b|filmes?\b", "🎬"), (r"circo", "🎪"), (r"teatro|theatro|palco", "🎭"),
    (r"comedia|comedy|stand-?up|humor", "😂"), (r"magica|ilusion", "🎩"), (r"opera\b|sinfonic|orquestra|concertos?\b", "🎻"),
    (r"samba|pagode|roda de", "🪘"), (r"forro|sanfona|xote", "🪗"), (r"jazz|blues|sax", "🎷"), (r"piano", "🎹"),
    (r"rock|metal\b|punk", "🎸"), (r"sertanej|country", "🤠"), (r"reggae", "🇯🇲"), (r"karaoke|videoke", "🎤"),
    (r"vinil|discos|records|listening|hi-?fi|toca-?discos", "💿"), (r"techno|eletronic|house music|rave", "🪩"),
    (r"drag|queer|lgbt|gay\b", "🌈"), (r"cofre|secreto|speakeasy|escondid|senha", "🔐"), (r"tiki|havai|polines", "🗿"),
    (r"rooftop|cobertura|terraco", "🌇"), (r"piscina", "🏊"), (r"barco|navio|veleiro|pirata", "⛵"), (r"aviao|aeroporto|aeronave", "✈️"),
    (r"irland|irish", "🍀", "F"), (r"ingles\b|british|pub\b", "🍺", "F"),
    (r"whisk|bourbon|scotch", "🥃", "F"), (r"gin\b|gim\b", "🍸", "F"), (r"negroni|vermut|aperitiv|spritz", "🍊", "F"),
    (r"caipirinh|cachac", "🍋", "F"), (r"saque\b|sake\b", "🍶", "F"), (r"vinhos?\b|wine|enoteca|adega", "🍷", "F"), (r"espumante|champ", "🥂", "F"),
    (r"cervej|chope|chopp|brew|taproom|beers?\b", "🍺", "F"), (r"drinks?\b|coquete|cocktail", "🍹", "F"),
    (r"lamen|ramen|udon|soba\b|noodle", "🍜", "F"), (r"sushi|omakase|sashimi|temaki", "🍣", "F"), (r"izakaya|yakitori", "🏮", "F"),
    (r"japon|nipon|taiyaki|okonomi", "🍱", "F"), (r"corean|bibimbap|k-?bbq|kimchi", "🇰🇷", "F"), (r"chines|dim sum|cantones|dumpling|guioza|gyoza|bao\b", "🥟", "F"),
    (r"tailand|thai|vietnam|pho\b|asiatic", "🍛", "F"), (r"indian|curry|samosa", "🫓", "F"), (r"arabe|liban|sirio|esfiha|kebab|falafel|palestin|turc|armeni", "🧆", "F"),
    (r"grego|grega", "🇬🇷", "F"), (r"african|etiop|angola|senegal", "🌍", "F"),
    (r"mexican|taco|burrito|nacho|tex-?mex", "🌮", "F"), (r"peruan|ceviche", "🐟", "F"), (r"frutos do mar|peixe|ostra|camar|bacalhau|polvo|caranguej", "🦐", "F"),
    (r"churras|parrilla|steak|carnes?\b|costela|picanha|argentin|uruguai|bbq|defumad", "🥩", "F"), (r"porco|pernil|torresmo|leitao", "🐷", "F"),
    (r"frango|galeto|coxinha", "🍗", "F"), (r"hamburg|burger|burguer|smash", "🍔", "F"), (r"hot ?dog|cachorro-?quente|dog\b", "🌭", "F"),
    (r"pizza", "🍕", "F"), (r"massas?\b|cantina|italian|trattoria|nhoque|lasanha|osteria|pasta\b", "🍝", "F"), (r"portugues|pastel de nata", "🇵🇹", "F"),
    (r"frances|bistro|brasserie|crepe", "🥖", "F"), (r"espanhol|tapas|paella", "🥘", "F"), (r"alema|salsicha|joelho de porco", "🥨", "F"),
    (r"nordestin|baiao|carne de sol|tapioca|acaraje|baian", "🌵", "F"), (r"mineir|caipira|fazenda|roca\b", "🧀", "F"),
    (r"amazon|paraense|tacaca|acai", "🫐", "F"), (r"feijoada|pf\b|prato feito|caseir|comida brasileira", "🍛", "F"),
    (r"vegan|vegetarian|plant|natural", "🥗", "F"), (r"sanduiche|sandwich|lanches?\b|bauru|mortadela", "🥪", "F"),
    (r"pastel|pasteis", "🥟", "F"), (r"empanada", "🥟", "F"), (r"batata", "🍟", "F"), (r"brunch|ovos\b|waffle|panqueca", "🥞", "F"),
    (r"sorvet|gelat|picole", "🍦", "F"), (r"chocolat|cacau|bombom|brigadeir", "🍫", "F"), (r"donut|rosquinha", "🍩", "F"), (r"cookie|biscoit", "🍪", "F"),
    (r"bolos?\b|confeit|tortas?\b|doces?\b|patisserie|macaron", "🍰", "F"), (r"croissant|padaria|paes\b|pao\b|boulang|bakery", "🥐", "F"),
    (r"cha\b|chas\b|casa de cha|matcha|tea\b|chazeria", "🍵", "F"), (r"cafes?\b|coffee|caffe|torra|espresso|barista", "☕", "F"),
    (r"gatos?\b|cat cafe|felin", "🐈"), (r"pets?\b|cachorros?\b", "🐶"), (r"livr[ao]|sebo\b|biblioteca|literat", "📚"),
    (r"quadrinho|hqs?\b|geek|nerd|anime|manga\b|otaku|heroi|hero", "🦸"), (r"lego|brinqued|boneco", "🧸"),
    (r"antiguidade|antiquario|brecho|vintage|retro", "🕰️"), (r"mercado|mercadao|emporio", "🧺", "L"), (r"feira", "🧺", "L"),
    (r"ceramica|atelie|artesanato", "🏺"), (r"museu|acervo|memorial", "🏛️", "L"), (r"galeria|exposi|artes?\b", "🖼️", "L"),
    (r"ciencia|catavento|laborat", "🔬"), (r"lingua portuguesa|idioma", "🗣️"),
    (r"parque|bosque|horto", "🌳", "P"), (r"praca", "⛲", "P"), (r"spa\b|massagem|sauna|onsen", "🧖"), (r"barbe", "💈"), 
]
EMOJI_RULES = [(re.compile(r"\b(?:" + r[0] + ")"), r[1], r[2] if len(r) > 2 else "") for r in EMOJI_RULES]
FOOD_DRINK = {"Bar", "Bar secreto", "Listening bar", "Rooftop", "Bar de vinhos", "Cervejaria", "Boteco histórico", "Izakaya",
              "Karaokê", "Balada", "LGBTQ+", "Restaurante", "Cantina", "Pizzaria", "Hamburgueria", "Lanchonete", "Café",
              "Padaria", "Confeitaria", "Sorveteria", "Casa de chá", "Chocolate", "Casa de música", "Samba", "Forró"}
CAT_EMOJI = {
    "Bar": ["🍻", "🍹", "🥂", "🍸", "🫒", "🍋", "🥜", "🧉"], "Bar secreto": ["🔐", "🤫", "🕯️", "🗝️", "🚪"],
    "Listening bar": ["🎧", "💿", "📻", "🎚️", "🔈"], "Rooftop": ["🌇", "🌃", "🏙️", "🌆", "🌅"],
    "Bar de vinhos": ["🍷", "🍇", "🥂", "🧀", "🫒"], "Cervejaria": ["🍺", "🍻", "🛢️", "🌾", "🚰"],
    "Boteco histórico": ["🍻", "🥃", "🧆", "🥜", "🪑"], "Izakaya": ["🏮", "🍶", "🍢", "🍙", "🎏"],
    "Karaokê": ["🎤", "🎶", "🎵", "📺"], "Balada": ["🪩", "🕺", "💃", "⚡", "🔊", "🌀"],
    "LGBTQ+": ["🌈", "💃", "🦄", "✨"], "Casa de música": ["🎶", "🎺", "🎷", "🎸", "🎹", "🥁", "🎙️"],
    "Samba": ["🪘", "🥁", "🎶", "💃"], "Forró": ["🪗", "💃", "🎶", "🌵"], "Comédia": ["😂", "🎙️", "🤡", "🎭"],
    "Teatro": ["🎭", "🎟️", "🎪", "🩰"], "Cinema": ["🎬", "🍿", "🎞️", "📽️"],
    "Restaurante": ["🍽️", "🍴", "🥘", "🍲", "🥗", "🧑‍🍳", "🫕", "🍛"], "Cantina": ["🍝", "🍷", "🧄", "🍅", "🇮🇹"],
    "Pizzaria": ["🍕", "🔥", "🧀", "🍅", "🌿"], "Hamburgueria": ["🍔", "🍟", "🥓", "🧅", "🥤"],
    "Lanchonete": ["🥪", "🌭", "🥤", "🍟", "🥙"], "Café": ["☕", "🥐", "🫖", "🧁", "🍪", "🥯"],
    "Casa de chá": ["🍵", "🫖", "🌸", "🎋"], "Padaria": ["🥐", "🥖", "🍞", "🥨", "🧈"],
    "Confeitaria": ["🍰", "🧁", "🎂", "🍮", "🥧"], "Sorveteria": ["🍦", "🍨", "🍧"], "Chocolate": ["🍫", "🍬", "🍩"],
    "Museu": ["🏛️", "🖼️", "🗿", "🏺", "🦕", "📜"], "Centro cultural": ["🎨", "🏛️", "🎪", "🎭", "📚"],
    "Galeria": ["🖼️", "🎨", "🖌️", "✏️"], "Exposição": ["✨", "🖼️", "💡", "🎟️"], "Biblioteca": ["📚", "📖", "🔖"],
    "Ateliê": ["🏺", "🖌️", "🧵", "✂️"], "Livraria": ["📚", "📖", "📕", "🔖", "✒️"],
    "Loja de discos": ["💿", "📀", "🎧", "📻"], "Passeio": ["🧭", "🚶", "📸", "🗺️", "🎟️", "🚠"],
    "Parque": ["🌳", "🌲", "🍃", "🦆", "🌿", "🌻"], "Mirante": ["🌆", "🔭", "⛰️"], "Feira": ["🧺", "🍓", "🥟", "🎪"],
    "Mercado": ["🧺", "🛒", "🍉", "🧀"], "Jogos": ["🎲", "🎮", "🕹️", "🎯", "🃏", "🎳"], "Esporte": ["🏃", "🏐", "🏀", "🎯", "🛼"],
    "Spa": ["🧖", "💆", "🛁"], "Loja": ["🛍️", "🎁"], "Brechó": ["🕰️", "👗", "🧥"],
}


def hand_emoji(name):
    """Emoji escolhido à mão: vale o nome exato ou o começo do nome (o mais comprido que bater)."""
    if name in EMOJI_HAND:
        return EMOJI_HAND[name]
    keys = [k for k in EMOJI_HAND if name.startswith(k)]
    return EMOJI_HAND[max(keys, key=len)] if keys else None


def emoji_candidates(row):
    hand = hand_emoji(row["Nome"])
    if hand:
        return [hand]
    name, desc = strip(row["Nome"]), strip(row.get("Por que é único") or "")
    cat = row["Categoria"]
    food = cat in FOOD_DRINK or cat in ("Mercado", "Feira", "Jogos", "Comédia")

    def allowed(scope):
        if scope == "L":
            return cat not in FOOD_DRINK
        if scope == "P":
            return cat in ("Parque", "Passeio", "Mirante")
        if scope == "F":
            return food
        return True
    out = []
    for text in (name, desc):
        out += [e for pat, e, scope in EMOJI_RULES if allowed(scope) and pat.search(text)]
    out += CAT_EMOJI.get(row["Categoria"], ["📍"])
    seen, uniq = set(), []
    for e in out:
        if e not in seen:
            seen.add(e)
            uniq.append(e)
    return uniq


# ---------------------------------------------------------------- distância e casamento com a base

def meters(a_la, a_lo, b_la, b_lo):
    dy = (a_la - b_la) * 111_320
    dx = (a_lo - b_lo) * 111_320 * math.cos(math.radians(a_la))
    return math.hypot(dx, dy)


STOP = {"bar", "restaurante", "e", "de", "do", "da", "dos", "das", "the", "cafe", "casa", "o", "a", "sp", "sao", "paulo",
        "pizzaria", "hamburgueria", "cervejaria", "padaria", "club", "clube", "unidade", "loja", "em", "no", "na", "&"}


def _tokens(name):
    return {t for t in re.findall(r"[a-z0-9]+", strip(name)) if t not in STOP and len(t) > 1}


SOFT = {"vila", "madalena", "pinheiros", "jardins", "itaim", "bibi", "moema", "centro", "paulista", "liberdade",
        "santana", "mooca", "lapa", "perdizes", "augusta", "bixiga", "tatuape", "brooklin", "higienopolis", "sp",
        "quintal", "cultura", "cantina", "boteco", "emporio", "galeria", "museu", "parque", "teatro", "cine", "cinema",
        "jardim", "espaco", "bistro", "burger", "pizza", "coffee", "sesc", "feira", "mercado", "praca", "club", "pub"}


def similarity(a, b):
    """0 a 1: quão parecidos são dois nomes (0 = não é o mesmo lugar)."""
    na, nb = re.sub(r"[^a-z0-9]", "", strip(a)), re.sub(r"[^a-z0-9]", "", strip(b))
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    inter = ta & tb
    if not (inter - SOFT):
        return 0.0
    if ta <= tb or tb <= ta:
        return 0.9
    jac = len(inter) / len(ta | tb)
    return jac if jac >= 0.5 else 0.0


def same_place(a, b):
    return similarity(a, b) > 0


CELL = 0.002   # ~220 m


def _cell(la, lo):
    return (int(la / CELL), int(lo / CELL))


HAND_KEYS = ("sc", "tg", "mu", "tp", "fx", "e")      # ficha feita à mão na seleção antiga
BASE_KEYS = ("ph", "w", "ig", "fb", "cu", "img", "f", "x")


def merge(recs):
    """Recebe os registros do app (base inteira) e devolve (registros com a curadoria, resumo)."""
    grid = {}
    for idx, r in enumerate(recs):
        grid.setdefault(_cell(r["la"], r["lo"]), []).append(idx)

    removed, out_new = set(), []
    info = {"cur_total": len(ROWS), "cur_matched_base": 0, "cur_kept_hand_ficha": 0, "cur_hours_failed": []}
    order = sorted(range(len(ROWS)), key=lambda i: ("ABCD".find(ROWS[i].get("Nível") or "D"), i))
    used = {}        # célula -> [(lat, lon, emoji)] para não repetir emoji entre vizinhos

    built = {}
    for i in order:
        row = ROWS[i]
        la, lo = float(row["Latitude"]), float(row["Longitude"])
        pid = row["Google Place ID"]
        osm_hours = hours_to_osm(row.get("Horário de funcionamento"))
        if row.get("Horário de funcionamento") and not osm_hours:
            info["cur_hours_failed"].append(row["Nome"])
        kind, sc, tags = scores_and_tags(row, osm_hours)

        # o mesmo lugar na nossa base: tudo que for parecido em até 150 m (a base tem duplicatas) sai do
        # arquivo e empresta o que sabe; lugar da seleção antiga vale até 600 m se o nome for praticamente igual.
        found = []
        cy, cx = _cell(la, lo)
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                for idx in grid.get((cy + dy, cx + dx), []):
                    if idx in removed:
                        continue
                    b = recs[idx]
                    sim = similarity(row["Nome"], b["n"])
                    if not sim:
                        continue
                    d = meters(la, lo, b["la"], b["lo"])
                    if d <= 150 or (b.get("pk") and sim >= 0.9 and d <= 600):
                        found.append((0 if b.get("pk") else 1, -sim, d, idx))
        found.sort()
        base = {}
        for _, _, _, idx in reversed(found):      # o melhor por último, para prevalecer
            base.update({k: v for k, v in recs[idx].items() if v})
            removed.add(idx)
        if found:
            info["cur_matched_base"] += 1
            base["i"] = recs[found[0][3]]["i"]
            if not recs[found[0][3]].get("pk"):
                base.pop("pk", None)

        # endereço sem o final "Cidade - UF, CEP, Brasil" (a cidade vai em "cy" quando não é São Paulo)
        addr = re.sub(r",?\s*[^,\-]+\s*-\s*[A-Z]{2}(,.*)?$", "", row.get("Endereço (Google)") or "").strip(" ,-")
        r = {"i": base.get("i") or f"gp-{pid}", "n": row["Nome"], "k": kind, "la": round(la, 6), "lo": round(lo, 6),
             "a": addr, "g": pid, "pk": 1, "lv": row.get("Nível") or "D", "ct": row["Categoria"],
             "d": row.get("Por que é único") or ""}
        if row.get("Cidade") and row["Cidade"] != "São Paulo":
            r["cy"] = row["Cidade"]
        if osm_hours:
            r["h"] = osm_hours
            r["hs"] = HOURS_SOURCE
        note = season_note(row)
        if note:
            r["hn"] = note
        for k in BASE_KEYS:
            if base.get(k):
                r[k] = base[k]
        hand = bool(base.get("pk") and base.get("sc"))
        if hand:
            info["cur_kept_hand_ficha"] += 1
            for k in HAND_KEYS:
                if base.get(k):
                    r[k] = base[k]
        else:
            r["sc"], r["tg"], r["sa"] = sc, tags, 1

        fic = FICHAS.get(row["Nome"])
        if fic:
            info["cur_fichas"] = info.get("cur_fichas", 0) + 1
            if fic.get("notas"):
                r["sc"] = fic["notas"]
                r.pop("sa", None)
            if fic.get("tags"):
                r["tg"] = fic["tags"]
            for k, src in (("mu", "musica"), ("tp", "dica")):
                if fic.get(src):
                    r[k] = fic[src]
            if fic.get("instagram"):
                r["ig"] = "https://www.instagram.com/%s/" % fic["instagram"].strip("@/ ")
            if fic.get("ficha"):
                r["fx"] = dict(r.get("fx") or {}, **{k: v for k, v in fic["ficha"].items() if v})

        # emoji: o feito à mão fica; senão o mais alinhado que nenhum vizinho (até 250 m) esteja usando
        near = [e for dy in (-1, 0, 1) for dx in (-1, 0, 1) for (pla, plo, e) in used.get((cy + dy, cx + dx), [])
                if meters(la, lo, pla, plo) <= 250]
        if not (hand and r.get("e")):
            cands = emoji_candidates(row)
            r["e"] = next((e for e in cands if e not in near), cands[0])
        used.setdefault((cy, cx), []).append((la, lo, r["e"]))
        built[i] = r

    out_new = [built[i] for i in range(len(ROWS))]
    dropped, kept_old = [], []
    rest = []
    for idx, r in enumerate(recs):
        if idx in removed:
            continue
        if r.get("pk"):
            if strip(r["n"]) in MAYBE_CLOSED:
                r.pop("pk")
                dropped.append(r["n"])
            else:
                r.setdefault("lv", "B")
                kept_old.append(r["n"])
        rest.append(r)
    info["cur_old_picks_kept"] = sorted(kept_old)
    info["cur_old_picks_left_out"] = sorted(dropped)
    info["cur_levels"] = {lv: sum(1 for r in out_new if r["lv"] == lv) for lv in "ABCD"}
    return out_new + rest, info
