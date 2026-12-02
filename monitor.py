#!/usr/bin/env python3
"""
Monitor de pisos en alquiler (larga estancia) para Porta, Congrés, La Sagrera,
Sant Andreu, Navas y todo el distrito de Sant Martí (Barcelona).

Revisa Fotocasa (que hoy comparte inventario con Habitaclia), Pisos.com,
Milanuncios y las webs propias de algunas inmobiliarias de la zona.
Cada piso nuevo que cumple los filtros abre un "issue" en el repositorio de
GitHub: GitHub te manda un email (y una notificación push si tenés su app).

Corre solo en GitHub Actions cada ~10 minutos. No necesita ninguna máquina tuya.
"""
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urljoin, urlparse

# ----------------------------------------------------------------- FILTROS ---
MAX_PRICE = 1250          # €/mes, innegociable
MIN_ROOMS = 2             # innegociable (3 = ideal, se marca con ⭐)
MIN_SURFACE = 50          # m²; si el anuncio no lo dice, se deja pasar
REQUIRE_OUTDOOR = True    # terraza o balcón, innegociable

# Barrios aceptados (nombres tal como los usan los portales, en minúsculas)
ZONE_HOODS = [
    "porta",
    "el congrés i els indians", "congrés", "congres",
    "la sagrera", "sagrera",
    "sant andreu de palomar", "sant andreu",
    "navas",
    # distrito de Sant Martí completo
    "el camp de l'arpa del clot", "camp de l'arpa", "camp de larpa",
    "el clot", "clot",
    "el parc i la llacuna del poblenou", "llacuna",
    "la vila olímpica del poblenou", "vila olímpica", "vila olimpica",
    "el poblenou", "poblenou",
    "diagonal mar i el front marítim del poblenou", "diagonal mar",
    "el besòs i el maresme", "el besós i el maresme", "besòs", "besós", "maresme",
    "provençals del poblenou", "provençals", "provencals",
    "sant martí de provençals", "sant martí", "sant marti",
    "la verneda i la pau", "verneda",
]
# Para textos libres (Milanuncios, webs de agencias): calles y paradas típicas
ZONE_TEXT = re.compile(
    r"\b(porta\s*\(|barri(o)? (de )?porta|fabra i puig|congr[eé]s|indians|sagrera|"
    r"sant andreu|navas|camp de l.?arpa|\bclot\b|poblenou|llacuna|bogatell|"
    r"vila ol[ií]mpica|diagonal mar|besò?s|maresme|proven[cç]als|sant mart[ií]|"
    r"verneda|gl[oò]ries|selva de mar|el maresme|rambla del poblenou|"
    r"meridiana|pere iv|guipúscoa|guipuscoa)\b", re.I)

OUTDOOR = re.compile(r"terraza|terrassa|balc[oó]n|balc[oó]\b|balcony|terrace|balconera", re.I)
SMALL_BALCONY = re.compile(r"balc[oó]n(cito|es)? (peque|franc[eé]s)|balc[oó]n franc|balconcito|french balcony|balconera", re.I)
SEASONAL = re.compile(
    r"temporada|temporal|alquiler de corta|corta estancia|mid.?term|short.?term|"
    r"m[aá]ximo \d+ meses|hasta \d+ meses|\b(1|2|3|4|5|6|7|8|9|10|11) meses\b|"
    r"de \d+ a 11 meses|32 d[ií]as|estudiantes|students|por habitaciones|habitaci[oó]n en piso compartido",
    re.I)
_FURN = re.compile(r"amueblad|moblat|furnished", re.I)
_UNFURN = re.compile(r"(no|sin|sense)[\s-]+(amueblad|amueblar|muebles|moblat|moblar)|unfurnished|not furnished", re.I)


class _Furnished:
    """'amueblado' pero no 'no amueblado' / 'sin amueblar'."""
    @staticmethod
    def search(text):
        return bool(_FURN.search(text or "")) and not _UNFURN.search(text or "")


FURNISHED = _Furnished()

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state.json")
AGENCIES_FILE = os.path.join(HERE, "agencias_vigiladas.json")


# ----------------------------------------------------------------- HELPERS ---
def fetch(url):
    """Descarga con curl (siempre disponible en GitHub Actions)."""
    r = subprocess.run(
        ["curl", "-sL", "--compressed", "--max-time", "25", "-A", UA,
         "-H", "Accept-Language: es-ES,es;q=0.9", "-w", "\n__HTTP__%{http_code}", url],
        capture_output=True)
    out = r.stdout.decode("utf-8", "ignore")
    body, _, code = out.rpartition("\n__HTTP__")
    if code != "200":
        raise RuntimeError(f"HTTP {code or 'error'} en {url}")
    return body


def load_adevinta_props(s):
    """Fotocasa/Habitaclia/Milanuncios embeben los datos como JSON."""
    m = re.search(r'<script[^>]*id="__initial_props__"[^>]*>(.*?)</script>', s, re.S)
    if m:
        return json.loads(m.group(1))
    m = re.search(r'window\.__INITIAL_PROPS__ = JSON\.parse\((".*?")\);?\s*</script>', s, re.S)
    if m:
        return json.loads(json.loads(m.group(1)))
    raise RuntimeError("no encontré datos embebidos (¿cambió la web?)")


def num(s):
    if s is None:
        return None
    m = re.search(r"\d[\d.]*", str(s))
    return int(m.group(0).replace(".", "")) if m else None


def in_zone_hood(hood):
    h = (hood or "").lower()
    return any(h == z or h.startswith(z) for z in ZONE_HOODS)


def passes(l):
    """Aplica los filtros duros. Devuelve (ok, motivo)."""
    if l.get("price") is not None and l["price"] > MAX_PRICE:
        return False, "precio"
    if l.get("rooms") is not None and l["rooms"] < MIN_ROOMS:
        return False, "habitaciones"
    if l.get("surface") is not None and 0 < l["surface"] < MIN_SURFACE:
        return False, "m2"
    if l.get("seasonal"):
        return False, "temporada"
    if REQUIRE_OUTDOOR and not l.get("outdoor"):
        return False, "sin terraza/balcón"
    return True, ""


# ----------------------------------------------------------------- FUENTES ---
FOTOCASA_URLS = [
    "https://www.fotocasa.es/es/alquiler/viviendas/barcelona-capital/sant-marti/l",
    "https://www.fotocasa.es/es/alquiler/viviendas/barcelona-capital/sant-andreu/l",
    "https://www.fotocasa.es/es/alquiler/viviendas/barcelona-capital/nou-barris/l",
]


def src_fotocasa():
    out = []
    for base in FOTOCASA_URLS:
        url = f"{base}?sortType=publicationDate&maxPrice={MAX_PRICE}&minRooms={MIN_ROOMS}"
        d = load_adevinta_props(fetch(url))
        for it in d["initialSearch"]["result"]["realEstates"]:
            f = {x["key"]: x["value"] for x in it.get("features", [])}
            desc = it.get("description") or ""
            hood = (it.get("address") or {}).get("neighborhood")
            if not in_zone_hood(hood):
                continue
            outdoor_kind = "terraza" if f.get("terrace") else ("balcón" if f.get("balcony") else None)
            if not outdoor_kind and OUTDOOR.search(desc):
                outdoor_kind = "terraza" if re.search(r"terraza|terrassa|terrace", desc, re.I) else "balcón"
            out.append({
                "id": f"fotocasa:{it['id']}",
                "source": "Fotocasa / Habitaclia",
                "url": "https://www.fotocasa.es" + list(it["detail"].values())[0],
                "price": it.get("rawPrice"),
                "rooms": f.get("rooms"),
                "surface": f.get("surface"),
                "hood": hood,
                "agency": it.get("clientAlias") or "Particular",
                "phone": it.get("phone"),
                "outdoor": outdoor_kind,
                "furnished": not f.get("not_furnished") and (bool(f.get("furnished")) or bool(FURNISHED.search(desc))),
                "seasonal": bool(it.get("isTemporaryRental")) or bool(SEASONAL.search(desc)),
                "text": desc[:600],
            })
        time.sleep(1.5)
    return out


PISOS_URLS = [
    "https://www.pisos.com/alquiler/pisos-sant_marti/fecharecientedesde-desc/",
    "https://www.pisos.com/alquiler/pisos-sant_andreu/fecharecientedesde-desc/",
    "https://www.pisos.com/alquiler/pisos-nou_barris/fecharecientedesde-desc/",
]


def src_pisoscom():
    out = []
    for url in PISOS_URLS:
        s = fetch(url)
        starts = [m.start() for m in re.finditer(r'<div[^>]*class="ad-preview\s', s)] + [len(s)]
        for a, b in zip(starts, starts[1:]):
            card = s[a:b]
            mid = re.search(r'id="([^"]+)"', card)
            href = re.search(r'href="(/alquilar/[^"]+)"', card)
            if not mid or not href:
                continue
            pm = re.search(r'ad-preview__price">\s*([\d.]+)', card)
            price = num(pm.group(1)) if pm else None
            sub = html.unescape(re.sub(r"<[^>]+>", "", (re.search(r'ad-preview__subtitle">(.*?)</p>', card, re.S) or [None, ""])[1] or "")).strip()
            chars = [html.unescape(c) for c in re.findall(r'ad-preview__char[^"]*">(.*?)</p>', card, re.S)]
            rooms = next((num(c) for c in chars if re.search(r"hab", c)), None)
            surface = next((num(c) for c in chars if "m²" in c or "m&#xB2;" in c or "m2" in c), None)
            desc = html.unescape(re.sub(r"<[^>]+>", "", (re.search(r'ad-preview__description">(.*?)</p>', card, re.S) or [None, ""])[1] or ""))
            agency = (re.search(r'data-lnk-href="/inmobiliaria-([^/"]+)/', card) or [None, "Particular"])[1]
            hood = sub.split("(")[0].strip()
            if not in_zone_hood(hood):
                continue
            out.append({
                "id": f"pisos:{mid.group(1)}",
                "source": "Pisos.com",
                "url": "https://www.pisos.com" + href.group(1),
                "price": price, "rooms": rooms, "surface": surface, "hood": hood,
                "agency": agency.replace("-", " "),
                "outdoor": ("terraza" if re.search(r"terraza|terrassa|terrace", desc, re.I) else "balcón") if OUTDOOR.search(desc) else None,
                "furnished": bool(FURNISHED.search(desc)),
                "seasonal": bool(SEASONAL.search(desc)),
                "text": desc[:600],
                "needs_detail": True,   # la descripción de la lista viene cortada
            })
        time.sleep(1.5)
    return out


def src_milanuncios():
    out = []
    url = ("https://www.milanuncios.com/alquiler-de-pisos-en-barcelona-barcelona/"
           f"?hasta={MAX_PRICE}&dormitorios={MIN_ROOMS}&orden=date")
    d = load_adevinta_props(fetch(url))
    for a in d["adListPagination"]["adList"]["ads"]:
        title = a.get("title") or ""
        desc = a.get("description") or ""
        if re.match(r"\s*busco", title + " " + desc, re.I):
            continue
        text = f"{title} {desc}"
        if not ZONE_TEXT.search(text):
            continue
        tags = {t.get("type"): t.get("text") for t in a.get("tags") or [] if isinstance(t, dict)}
        out.append({
            "id": f"milanuncios:{a['id']}",
            "source": "Milanuncios",
            "url": "https://www.milanuncios.com" + a["url"],
            "price": num(((a.get("price") or {}).get("cashPrice") or {}).get("value")),
            "rooms": num(tags.get("dormitorios")),
            "surface": num(tags.get("metros cuadrados")),
            "hood": (ZONE_TEXT.search(text).group(0)).strip(),
            "agency": "Profesional" if a.get("sellerType") == "professional" else "Particular",
            "outdoor": ("terraza" if re.search(r"terraza|terrassa", text, re.I) else "balcón") if OUTDOOR.search(text) else None,
            "furnished": bool(FURNISHED.search(text)),
            "seasonal": bool(SEASONAL.search(text)),
            "text": desc[:600],
            "zone_guess": True,
        })
    return out


NOT_PROP = re.compile(r"local|oficina|parking|garaje|aparcament|nave|traspaso|venta|vendre|comprar|"
                      r"blog|contact|cookies|legal|privac|\.pdf|\.jpg|\.png", re.I)


def src_agencias():
    """Webs propias de inmobiliarias: detecta enlaces a fichas nuevas."""
    out = []
    try:
        agencies = json.load(open(AGENCIES_FILE, encoding="utf-8"))
    except FileNotFoundError:
        return out
    for ag in agencies:
        try:
            s = fetch(ag["url"])
        except Exception as e:
            print(f"  [agencia] {ag['name']}: {e}", file=sys.stderr)
            continue
        host = urlparse(ag["url"]).netloc.replace("www.", "")
        for m in re.finditer(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', s, re.S | re.I):
            u = urljoin(ag["url"], html.unescape(m.group(1))).split("#")[0]
            p = urlparse(u)
            if p.netloc.replace("www.", "") != host or NOT_PROP.search(p.path):
                continue
            if not re.search(r"\d{3,}", p.path + p.query) or len(p.path) < 9:
                continue
            out.append({
                "id": f"web:{u}",
                "source": f"Web de {ag['name']}",
                "url": u, "price": None, "rooms": None, "surface": None,
                "hood": None, "agency": ag["name"], "phone": ag.get("phone"),
                "outdoor": None, "furnished": False, "seasonal": False, "text": "",
                "needs_detail": True, "zone_guess": True,
            })
        time.sleep(1)
    # mismo piso puede aparecer en varios enlaces: deduplicar por URL
    return list({l["id"]: l for l in out}.values())


def enrich_from_detail(l):
    """Para fuentes con poca info en la lista: abre la ficha y lee el texto."""
    try:
        s = fetch(l["url"])
    except Exception:
        return l
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)))
    if l["price"] is None:
        m = re.search(r"(\d{1,2}[.\s]?\d{3}|\d{3,4})\s?(€|eur)\s?(/\s?mes|al mes|mensual)?", text, re.I)
        l["price"] = num(m.group(1).replace(" ", "")) if m else None
    if l["rooms"] is None:
        m = re.search(r"(\d)\s*(habitaciones|habitacions|dormitorios|hab\.|bedrooms?)", text, re.I)
        l["rooms"] = int(m.group(1)) if m else None
    if l["surface"] is None:
        m = re.search(r"(\d{2,3})\s?m(²|2|&sup2;)", text, re.I)
        l["surface"] = int(m.group(1)) if m else None
    if not l.get("outdoor") and OUTDOOR.search(text):
        l["outdoor"] = "terraza" if re.search(r"terraza|terrassa|terrace", text, re.I) else "balcón"
    l["furnished"] = l["furnished"] or bool(FURNISHED.search(text))
    l["seasonal"] = l["seasonal"] or bool(re.search(r"alquiler de temporada|alquiler temporal|lloguer de temporada", text, re.I))
    if l.get("zone_guess") and not l.get("hood"):
        z = ZONE_TEXT.search(text)
        l["hood"] = z.group(0) if z else None
    if not l["text"]:
        l["text"] = text[:600]
    l["small_balcony"] = bool(SMALL_BALCONY.search(text))
    l["enriched"] = True
    return l


# ------------------------------------------------------------ NOTIFICACIÓN ---
def describe(l):
    bits = [f"{l['price']} €" if l.get("price") else "precio ?",
            f"{l['rooms']} hab" if l.get("rooms") else "hab ?",
            f"{l['surface']} m²" if l.get("surface") else None,
            (l.get("outdoor") or "").upper() or None,
            "amueblado" if l.get("furnished") else None,
            l.get("hood")]
    star = "⭐ " if (l.get("rooms") or 0) >= 3 or l.get("outdoor") == "terraza" else ""
    return star + " · ".join(b for b in bits if b) + f" — {l['source']}"


def notify(l):
    title = "🏠 " + describe(l)
    warn = []
    if l.get("zone_guess"):
        warn.append("⚠️ La zona se dedujo del texto: confirmá el barrio.")
    if l.get("small_balcony"):
        warn.append("⚠️ El texto sugiere un balcón chico o francés.")
    if l.get("price") is None or l.get("rooms") is None:
        warn.append("⚠️ No pude leer precio o habitaciones: revisá la ficha.")
    body = "\n".join([
        f"**[Abrir anuncio]({l['url']})**", "",
        f"- Fuente: {l['source']}",
        f"- Anunciante: {l.get('agency') or '?'}",
        f"- Teléfono: {l['phone']}" if l.get("phone") else "- Teléfono: ver en el anuncio",
        f"- Barrio: {l.get('hood') or '?'}", "",
        *warn, "",
        "> " + (l.get("text") or "").replace("\n", " ")[:500], "",
        f"@{os.environ.get('GITHUB_REPOSITORY_OWNER', '')} — llamá ya y mandá la carta de presentación.",
    ])
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("\n" + title + "\n" + body + "\n")
        return
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues",
        data=json.dumps({"title": title[:250], "body": body, "labels": ["piso"]}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "User-Agent": "monitor-pisos"}, method="POST")
    urllib.request.urlopen(req, timeout=20).read()


# -------------------------------------------------------------------- MAIN ---
def main():
    dry = "--dry-run" in sys.argv
    try:
        state = json.load(open(STATE_FILE))
    except (FileNotFoundError, json.JSONDecodeError):
        state = {"seen": {}, "first_run_done": False}
    seen = state["seen"]
    first = not state.get("first_run_done")

    sources = [("fotocasa", src_fotocasa), ("pisos.com", src_pisoscom),
               ("milanuncios", src_milanuncios), ("agencias", src_agencias)]
    alerts, errors = [], []
    for name, fn in sources:
        try:
            listings = fn()
        except Exception as e:
            errors.append(f"{name}: {e}")
            print(f"[{name}] ERROR {e}", file=sys.stderr)
            continue
        new = [l for l in listings if l["id"] not in seen]
        print(f"[{name}] {len(listings)} anuncios en zona, {len(new)} nuevos")
        for l in new:
            seen[l["id"]] = int(time.time())
            # En la primera pasada de las webs de agencias solo se memoriza
            # lo que ya está publicado (si no, llegarían decenas de avisos viejos).
            if first and name == "agencias":
                continue
            if l.get("needs_detail"):
                ok, _ = passes({**l, "outdoor": "?"} if not l.get("outdoor") else l)
                if not ok:
                    continue
                l = enrich_from_detail(l)
                time.sleep(1)
            ok, why = passes(l)
            if not ok and why == "sin terraza/balcón" and not l.get("enriched"):
                # la lista no siempre marca el balcón: mirar la ficha completa
                l = enrich_from_detail(l)
                ok, why = passes(l)
            if l.get("zone_guess") and not l.get("hood"):
                ok = False
            if ok:
                alerts.append(l)

    for l in alerts:
        if dry:
            print("ALERTA:", describe(l), l["url"])
        else:
            notify(l)
    state["first_run_done"] = True
    # no dejar crecer el archivo para siempre: olvidar lo visto hace > 120 días
    cutoff = time.time() - 120 * 86400
    state["seen"] = {k: v for k, v in seen.items() if v > cutoff}
    state["last_run"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    state["last_errors"] = errors
    if not dry:
        json.dump(state, open(STATE_FILE, "w"), indent=0)
    print(f"Alertas enviadas: {len(alerts)} | errores: {errors or 'ninguno'}")


if __name__ == "__main__":
    main()
