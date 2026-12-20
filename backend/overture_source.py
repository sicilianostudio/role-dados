"""
Lugares de São Paulo no Overture Maps (dados abertos: CDLA Permissive 2.0 / Apache 2.0).

Lê só o retângulo de SP direto dos arquivos GeoParquet públicos na Amazon (S3),
sem baixar a base do mundo inteiro. Precisa do pacote `duckdb`.
"""
import json
import re
import sys
import time
import urllib.request

BUCKET = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com"
# Município de São Paulo (com uma folga pequena; o que cai em cidades vizinhas
# é filtrado depois pelo endereço quando ele existe).
BBOX = {"xmin": -46.83, "xmax": -46.36, "ymin": -24.01, "ymax": -23.35}

# Palavras que indicam que a categoria pode interessar (o filtro fino é em places_v2).
SQL_PATTERN = (
    r"(bar|pub|lounge|cocktail|tavern|club|karaoke|brew|beer|wine|restaurant|eatery|diner|"
    r"steak|pizz|sushi|grill|bistro|cafe|coffee|tea_|bakery|patisser|pastry|dessert|ice_cream|"
    r"gelato|candy|chocolat|confection|donut|acai|book|music|concert|venue|theat|cinema|movie|"
    r"museum|gallery|cultural|arts|bowling|billiard|pool_hall|snooker|arcade|escape|amusement|"
    r"game|food|churrasc|bbq|barbecue|botec|samba|dance|comedy|jazz|live)"
)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def latest_release():
    """Descobre a release mais nova listando o bucket público."""
    url = f"{BUCKET}/?list-type=2&prefix=release/&delimiter=/"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "RoleSP"}), timeout=60) as r:
        xml = r.read().decode()
    rels = re.findall(r"<Prefix>release/(\d{4}-\d{2}-\d{2}\.\d+)/</Prefix>", xml)
    if not rels:
        raise RuntimeError("nenhuma release do Overture encontrada")
    return sorted(rels)[-1]


def fetch(status):
    import duckdb  # noqa: PLC0415

    release = latest_release()
    status["overture_release"] = release
    log(f"Overture: release {release}")
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'; SET http_retries=5;")
    path = f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
    t0 = time.time()
    q = f"""
    SELECT id,
           to_json(names)      AS names,
           basic_category,
           to_json(taxonomy)   AS taxonomy,
           confidence,
           CAST(operating_status AS VARCHAR) AS operating_status,
           to_json(websites)   AS websites,
           to_json(socials)    AS socials,
           to_json(phones)     AS phones,
           to_json(emails)     AS emails,
           to_json(brand)      AS brand,
           to_json(addresses)  AS addresses,
           to_json(sources)    AS sources,
           (bbox.xmin + bbox.xmax) / 2 AS lon,
           (bbox.ymin + bbox.ymax) / 2 AS lat
    FROM read_parquet('{path}', hive_partitioning = 1)
    WHERE bbox.xmin BETWEEN {BBOX['xmin']} AND {BBOX['xmax']}
      AND bbox.ymin BETWEEN {BBOX['ymin']} AND {BBOX['ymax']}
      AND regexp_matches(lower(coalesce(basic_category, '') || ' ' || coalesce(CAST(to_json(taxonomy) AS VARCHAR), '')),
                         '{SQL_PATTERN}')
    """
    rows = con.execute(q).fetchall()
    cols = [d[0] for d in con.description]
    log(f"Overture: {len(rows)} candidatos em {time.time() - t0:.0f}s")
    status["overture_candidates"] = len(rows)
    out = []
    for row in rows:
        r = dict(zip(cols, row))
        for k in ("names", "taxonomy", "websites", "socials", "phones", "emails", "brand", "addresses", "sources"):
            v = r.get(k)
            if isinstance(v, str):
                try:
                    r[k] = json.loads(v)
                except ValueError:
                    r[k] = None
        out.append(r)
    return out
