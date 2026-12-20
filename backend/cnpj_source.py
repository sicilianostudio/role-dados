"""
Bares, restaurantes e danceterias ativos de São Paulo a partir dos dados abertos
do CNPJ (Receita Federal), localizados no mapa pelo CNEFE (IBGE, Censo 2022).

As duas bases são dados públicos do governo e podem ser guardadas e redistribuídas.
"""
import csv
import io
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import urllib.request
import zipfile
import zlib
from base64 import b64encode
from xml.etree import ElementTree

RECEITA_WEBDAV = "https://arquivos.receitafederal.gov.br/public.php/webdav/"
RECEITA_TOKEN = "YggdBLfdninEJX9"  # token público do compartilhamento de dados abertos
IBGE_CNEFE_DIR = ("https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/"
                  "Censo_Demografico_2022/Arquivos_CNEFE/CSV/Municipio/")
OPENCNPJ_ZIP = "https://file.opencnpj.org/releases/receita/data.zip"  # espelho público (OpenCNPJ) da mesma base
SP_RECEITA = "7107"       # código do município de São Paulo na tabela da Receita
SP_IBGE = "3550308"       # código IBGE do município de São Paulo

# CNAE fiscal principal → amenity do OpenStreetMap
CNAES = {
    "5611201": "restaurant",   # Restaurantes e similares
    "5611204": "bar",          # Bares ... sem entretenimento
    "5611205": "bar",          # Bares ... com entretenimento
    "9329801": "nightclub",    # Discotecas, danceterias, salões de dança e similares
}
UA = {"User-Agent": "RoleSP-collector/1.0"}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- Receita ---

def _auth():
    return "Basic " + b64encode(f"{RECEITA_TOKEN}:".encode()).decode()


def _propfind(url):
    req = urllib.request.Request(url, method="PROPFIND",
                                 headers={"Depth": "1", "Authorization": _auth(), **UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        tree = ElementTree.fromstring(r.read())
    ns = {"d": "DAV:"}
    return [urllib.request.unquote(h.text) for h in tree.findall(".//d:href", ns) if h.text]


def latest_month_files():
    hrefs = _propfind(RECEITA_WEBDAV)
    months = sorted({m for h in hrefs for m in re.findall(r"/(\d{4}-\d{2})/?$", h)})
    if not months:
        raise RuntimeError(f"nenhuma pasta de mês no WebDAV ({hrefs[:5]})")
    month = months[-1]
    files = _propfind(RECEITA_WEBDAV + month + "/")
    est = sorted({f.rsplit("/", 1)[-1] for f in files if re.search(r"Estabelecimentos\d+\.zip$", f)})
    if not est:
        raise RuntimeError(f"sem arquivos Estabelecimentos em {month}")
    return month, [RECEITA_WEBDAV + month + "/" + name for name in est]


def _workdir():
    d = os.environ.get("CNPJ_TMP") or tempfile.gettempdir()
    os.makedirs(d, exist_ok=True)
    return tempfile.mkdtemp(dir=d)


def _download(url, path, auth=True):
    headers = dict(UA)
    if auth:
        headers["Authorization"] = _auth()
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=600) as r, open(path, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
            return
        except Exception as e:  # noqa: BLE001
            log(f"  download falhou ({attempt + 1}/4): {e}")
            time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"não baixou {url}")


def _title(s):
    small = {"de", "da", "do", "das", "dos", "e", "a", "o", "em", "na", "no"}
    words = s.strip().lower().split()
    out = []
    for i, w in enumerate(words):
        out.append(w if (i > 0 and w in small) else w[:1].upper() + w[1:])
    return " ".join(out)


def _place(cnpj, name, cnae, tipo, logradouro, numero, bairro, cep, ddd, tel, since):
    return {
        "cnpj": cnpj,
        "name": _title(name),
        "amenity": CNAES[cnae],
        "cnae": cnae,
        "street": _title(f"{tipo} {logradouro}".strip()),
        "number": (numero or "").strip(),
        "suburb": _title(bairro or ""),
        "cep": re.sub(r"\D", "", cep or ""),
        "phone": f"({ddd}) {tel}" if ddd and tel else "",
        "since": since or "",
    }


def fetch_cnpj_places(status):
    """Ativos de SP nos CNAEs do rolê: direto da Receita; se o servidor dela não
    responder (ele costuma recusar acessos de fora do Brasil), pelo espelho OpenCNPJ."""
    try:
        found = fetch_from_receita(status)
        status["cnpj_source"] = "receita"
    except Exception as e:  # noqa: BLE001
        log(f"Receita indisponível ({e}); usando o espelho OpenCNPJ")
        status["cnpj_receita_error"] = f"{type(e).__name__}: {e}"[:300]
        found = fetch_from_opencnpj(status)
        status["cnpj_source"] = "opencnpj"
    status["cnpj_found"] = len(found)
    return found


def fetch_from_opencnpj(status):
    tmp = _workdir()
    path = os.path.join(tmp, "opencnpj.zip")
    t0 = time.time()
    log(f"OpenCNPJ: baixando {OPENCNPJ_ZIP}")
    _download(OPENCNPJ_ZIP, path, auth=False)
    status["opencnpj_zip_mb"] = round(os.path.getsize(path) / 1e6)
    log(f"  {status['opencnpj_zip_mb']} MB em {time.time() - t0:.0f}s")
    found = []
    key_city = f'"codigo_municipio":"{SP_RECEITA}"'
    with zipfile.ZipFile(path) as z:
        for member in z.namelist():
            with z.open(member) as raw:
                for line in io.TextIOWrapper(raw, encoding="utf-8", errors="ignore"):
                    if key_city not in line or ('"cnae_principal":"5611' not in line and '"cnae_principal":"9329801"' not in line):
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    cnae = r.get("cnae_principal", "")
                    if cnae not in CNAES or (r.get("situacao_cadastral") or "") != "Ativa":
                        continue
                    if r.get("codigo_municipio") != SP_RECEITA:
                        continue
                    name = (r.get("nome_fantasia") or "").strip()
                    if len(name) < 2 or name.isdigit():
                        continue
                    tel = next((t for t in r.get("telefones") or [] if not t.get("is_fax")), {})
                    found.append(_place(r.get("cnpj", ""), name, cnae, r.get("tipo_logradouro", ""),
                                        r.get("logradouro", ""), r.get("numero", ""), r.get("bairro", ""),
                                        r.get("cep", ""), tel.get("ddd", ""), tel.get("numero", ""),
                                        r.get("data_inicio_atividade", "")))
    os.remove(path)
    log(f"OpenCNPJ: {len(found)} lugares ({time.time() - t0:.0f}s)")
    return found


def fetch_from_receita(status):
    """Lê os arquivos Estabelecimentos e devolve os ativos de SP nos CNAEs do rolê."""
    month, urls = latest_month_files()
    status["cnpj_month"] = month
    log(f"Receita: base {month}, {len(urls)} arquivos")
    found = []
    tmp = _workdir()
    for url in urls:
        path = os.path.join(tmp, "est.zip")
        t0 = time.time()
        _download(url, path)
        n = 0
        with zipfile.ZipFile(path) as z:
            for member in z.namelist():
                with z.open(member) as raw:
                    text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
                    for line in text:
                        # Filtro rápido antes de interpretar o CSV.
                        if f'"{SP_RECEITA}"' not in line or '"5611' not in line and '"9329801"' not in line:
                            continue
                        row = next(csv.reader([line], delimiter=";"))
                        if len(row) < 23 or row[20] != SP_RECEITA or row[5] != "02":
                            continue
                        amenity = CNAES.get(row[11])
                        if not amenity:
                            continue
                        name = row[4].strip()
                        if len(name) < 2 or name.isdigit():
                            continue  # sem nome fantasia: pula (a razão social costuma ser o nome do dono)
                        n += 1
                        found.append(_place(row[0] + row[1] + row[2], name, row[11], row[13], row[14],
                                            row[15], row[17], row[18], row[21], row[22], row[10]))
        os.remove(path)
        log(f"  {url.rsplit('/', 1)[-1]}: {n} lugares ({time.time() - t0:.0f}s)")
    return found


# ------------------------------------------------------------------- IBGE ---

def _cnefe_zip_url():
    with urllib.request.urlopen(urllib.request.Request(IBGE_CNEFE_DIR, headers=UA), timeout=120) as r:
        html = r.read().decode("utf-8", "ignore")
    folders = re.findall(r'href="([^"]*35[^"]*/)"', html)
    if not folders:
        raise RuntimeError("pasta de SP não encontrada no CNEFE")
    sp_dir = IBGE_CNEFE_DIR + folders[0].split("/")[-2] + "/"
    with urllib.request.urlopen(urllib.request.Request(sp_dir, headers=UA), timeout=120) as r:
        html = r.read().decode("utf-8", "ignore")
    files = re.findall(rf'href="([^"]*{SP_IBGE}[^"]*\.zip)"', html)
    if not files:
        raise RuntimeError("arquivo de São Paulo não encontrado no CNEFE")
    return sp_dir + files[0].split("/")[-1]


def _num(s):
    m = re.match(r"\d+", (s or "").strip())
    return m.group(0) if m else ""


def geocode(places, status):
    """Coordenada pelo endereço exato (CEP + número); senão, o centro do CEP."""
    ceps = {p["cep"] for p in places if p["cep"]}
    url = _cnefe_zip_url()
    status["cnefe_file"] = url.rsplit("/", 1)[-1]
    log(f"IBGE: baixando {url}")
    path = os.path.join(_workdir(), "cnefe.zip")
    _download(url, path, auth=False)

    exact = {}               # (cep, numero) → [soma_lat, soma_lon, n]
    centroid = {}            # cep → [soma_lat, soma_lon, n]
    with zipfile.ZipFile(path) as z:
        member = next(m for m in z.namelist() if m.lower().endswith(".csv"))
        with z.open(member) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", errors="ignore", newline="")
            reader = csv.reader(text, delimiter=";")
            header = [h.strip().upper() for h in next(reader)]
            status["cnefe_header"] = header
            i_cep, i_num = header.index("CEP"), header.index("NUM_ENDERECO")
            i_lat, i_lon = header.index("LATITUDE"), header.index("LONGITUDE")
            for row in reader:
                cep = re.sub(r"\D", "", row[i_cep])
                if cep not in ceps:
                    continue
                try:
                    lat, lon = float(row[i_lat].replace(",", ".")), float(row[i_lon].replace(",", "."))
                except ValueError:
                    continue
                for d, key in ((centroid, cep), (exact, (cep, _num(row[i_num])))):
                    acc = d.setdefault(key, [0.0, 0.0, 0])
                    acc[0] += lat
                    acc[1] += lon
                    acc[2] += 1
    os.remove(path)

    located = []
    by_exact = by_cep = 0
    for p in places:
        acc = exact.get((p["cep"], _num(p["number"])))
        if acc:
            by_exact += 1
        else:
            acc = centroid.get(p["cep"])
            if acc:
                by_cep += 1
        if acc:
            p["lat"], p["lon"] = round(acc[0] / acc[2], 6), round(acc[1] / acc[2], 6)
            p["precise"] = acc is exact.get((p["cep"], _num(p["number"])))
            located.append(p)
    status["geocoded_exact"] = by_exact
    status["geocoded_cep"] = by_cep
    status["not_located"] = len(places) - len(located)
    log(f"IBGE: {by_exact} pelo número, {by_cep} pelo CEP, {len(places) - len(located)} sem local")
    return located


# ------------------------------------------------------------ Junção OSM ---

def _norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(bar|restaurante|lanchonete|ltda|me|eireli|e|do|da|de)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def merge_with_osm(osm_places, cnpj_places, status):
    """Acrescenta os lugares da Receita que ainda não estão no OSM (mesmo nome a até ~250 m)."""
    grid = {}
    for p in osm_places:
        key = (round(p["lat"], 2), round(p["lon"], 2))
        grid.setdefault(key, []).append((_norm(p["tags"].get("name", "")), p["lat"], p["lon"]))

    added = []
    dup = 0
    for c in cnpj_places:
        n = _norm(c["name"])
        is_dup = False
        for dlat in (-0.01, 0, 0.01):
            for dlon in (-0.01, 0, 0.01):
                for on, la, lo in grid.get((round(c["lat"] + dlat, 2), round(c["lon"] + dlon, 2)), []):
                    if abs(la - c["lat"]) < 0.0025 and abs(lo - c["lon"]) < 0.0025 and n and on and (n in on or on in n):
                        is_dup = True
        if is_dup:
            dup += 1
            continue
        tags = {"name": c["name"], "amenity": c["amenity"], "source": "cnpj"}
        if c["street"]:
            tags["addr:street"] = c["street"]
        if c["number"] and c["number"].upper() not in ("SN", "S/N"):
            tags["addr:housenumber"] = c["number"]
        if c["suburb"]:
            tags["addr:suburb"] = c["suburb"]
        if c["phone"]:
            tags["phone"] = c["phone"]
        if c["cnae"] == "5611205":
            tags["live_music"] = "yes"   # "bar com entretenimento"
        if not c.get("precise"):
            tags["location_approx"] = "cep"
        cid = int(c["cnpj"]) if c["cnpj"].isdigit() else 10**15 + zlib.crc32(c["cnpj"].encode())  # CNPJ alfanumérico
        added.append({"type": "cnpj", "id": cid, "lat": c["lat"], "lon": c["lon"], "tags": tags})
    status["cnpj_duplicates_of_osm"] = dup
    status["cnpj_added"] = len(added)
    return added
