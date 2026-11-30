"""
fetch_tgr_sicilia.py

Recupera le ultime edizioni VOD del TGR Sicilia da rainews.it e le aggiunge
in cima alla playlist senza sovrascrivere le puntate precedenti.

La data/ora di ogni puntata NON viene più presa dall'orologio, ma dal campo
"description" del JSON del relinker Rai, che ha la forma:
    watchfolder_TGRREGIONESicilia_1930_20261129.mp4  ->  29 novembre 2026, ore 19:30

Dipendenze: requests, beautifulsoup4
"""

import html
import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

PLAYLIST_FILE = "tgr_sicilia.m3u"
LOGO = "https://i.ibb.co/rRjXmMZQ/images.jpg"

PAGE_URL = "https://www.rainews.it/tgr/sicilia/notiziari"
ARCHIVE_URL = "https://www.rainews.it/tgr/sicilia/notiziari/tgr/archivio"
# Usato solo per ripulire le vecchie voci del Worker dalla playlist
WORKER_URL = "https://tgrsicilia.xer94x.workers.dev/stream.m3u8"
MAX_VOD = 50
MAX_CANDIDATES = 20

TZ_IT = ZoneInfo("Europe/Rome")

MESI = [
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
]

# Una puntata è valida solo se la description contiene questa stringa
# (esclude Buongiorno Italia, Buongiorno Regione, GR Regionale, ...)
INCLUDE_DESC = "tgrregionesicilia"

# Filtro di sicurezza sugli URL
EXCLUDE_KEYWORDS = ("buongiorno", "rubriche")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*",
    "Accept-Language": "it-IT,it;q=0.9",
    "Referer": PAGE_URL,
    "Origin": "https://www.rainews.it",
}


# ---------------------------------------------------------------- date/titoli

def format_title(dt):
    return f"{dt.day} {MESI[dt.month - 1]} {dt.year} - ore {dt:%H:%M}"


def data_italiana():
    now = datetime.now(TZ_IT)
    return f"{now.day} {MESI[now.month - 1]} {now.year}"


def parse_desc(desc):
    """'..._1930_20261129.mp4' -> datetime(2026, 11, 29, 19, 30, ora italiana)."""
    m = re.search(r"_(\d{2})(\d{2})_(\d{4})(\d{2})(\d{2})(?:\D|$)", desc or "")
    if not m:
        return None
    h, mi, y, mo, d = map(int, m.groups())
    try:
        return datetime(y, mo, d, h, mi, tzinfo=TZ_IT)
    except ValueError:
        return None


def title_to_dt(title):
    """Rilegge un titolo già in playlist ('29 novembre 2026 - ore 19:30')."""
    m = re.match(r"\s*(\d{1,2}) ([a-zà]+) (\d{4})(?: - ore (\d{1,2}):(\d{2}))?", title or "")
    if not m or m.group(2) not in MESI:
        return None
    d, mese, y, h, mi = m.groups()
    try:
        return datetime(int(y), MESI.index(mese) + 1, int(d),
                        int(h or 0), int(mi or 0), tzinfo=TZ_IT)
    except ValueError:
        return None


def is_excluded(url):
    u = (url or "").lower()
    return any(k in u for k in EXCLUDE_KEYWORDS)


# ------------------------------------------------------------ ricerca puntate

def clean_url(url):
    # Taglia al primo delimitatore: l'URL può essere dentro un JSON incorporato
    # nella pagina, dove le virgolette appaiono come &quot;, \u0022, \" o %22
    url = re.split(r"&quot;|&#34;|&#x22;|\\u0022|\\\"|%22|\"|'|<|\s", url)[0]
    url = html.unescape(url).replace("\\u0026", "&").replace("\\/", "/")
    return url.rstrip("\\,;)")


def extract_urls(text, soup=None):
    found = []
    if soup is not None:
        for tag in soup.find_all(attrs={"data-mediapolicontenturl": True}):
            found.append(clean_url(tag["data-mediapolicontenturl"]))
    for m in re.finditer(r'https?://mediapolis[^\s"\'<>]+', text):
        found.append(clean_url(m.group(0)))
    for m in re.finditer(r'https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*', text):
        found.append(clean_url(m.group(0)))
    return found


def collect_candidates():
    """Raccoglie gli URL dei video presenti nella pagina notiziari."""
    urls = []
    # Archivio TGR (solo edizioni 14:00/19:30) per primo, poi la pagina notiziari
    for src in (ARCHIVE_URL,):
        try:
            ra = requests.get(src, headers=HEADERS, timeout=20)
            ra.raise_for_status()
            found = extract_urls(ra.text, BeautifulSoup(ra.text, "html.parser"))
            print(f"  📚 Archivio: {len(found)} URL trovati")
            urls += found
        except Exception as e:
            print(f"  ⚠️  Errore archivio: {e}")
    try:
        r = requests.get(PAGE_URL, headers=HEADERS, timeout=20)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        urls += extract_urls(r.text, soup)

        if not urls:
            print("  🔄 Nessun video nella pagina, provo i link agli articoli...")
            links = []
            for a in soup.select("a[href*='/tgr/sicilia/']"):
                href = a.get("href", "")
                if "/articoli" in href or "/video" in href:
                    links.append(href if href.startswith("http")
                                 else "https://www.rainews.it" + href)
            for link in list(dict.fromkeys(links))[:5]:
                try:
                    ra = requests.get(link, headers=HEADERS, timeout=20)
                    ra.raise_for_status()
                    urls += extract_urls(ra.text, BeautifulSoup(ra.text, "html.parser"))
                except Exception as e:
                    print(f"  ⚠️  Errore articolo {link}: {e}")
    except Exception as e:
        print(f"  ⚠️  Errore lettura pagina: {e}")

    unique = [u for u in dict.fromkeys(urls) if not is_excluded(u)]
    return unique[:MAX_CANDIDATES]


def _debug_response(label, r):
    body = (r.text or "")[:150].replace("\n", "\\n").replace("\r", "\\r")
    print(
        f"     [{label}] HTTP {r.status_code} "
        f"ct={r.headers.get('Content-Type')} len={len(r.content)} "
        f"url={r.url[:110]} body={body!r}"
    )


def get_media_info(url, debug=False):
    """Restituisce (stream_url, description). description può essere None."""
    if debug:
        print(f"  🔗 Candidato: {url[:160]}")

    if "relinkerservlet" in url.lower():
        base = re.sub(r"output=\d+&?", "", url).rstrip("&?")
        sep = "&" if "?" in base else "?"

        # 1) JSON (output=62): contiene stream e description con data/ora
        try:
            r = requests.get(f"{base}{sep}output=62", headers=HEADERS, timeout=15)
            if debug:
                _debug_response("json", r)
            if r.text.strip():
                data = r.json()
                video = data.get("video")
                stream = video[0] if isinstance(video, list) and video else video
                if stream:
                    return stream, data.get("description")
        except Exception as e:
            if debug:
                print(f"     [json] errore: {e}")

        # 2) Redirect classico verso l'm3u8 (senza description)
        try:
            r = requests.get(base, headers=HEADERS, allow_redirects=True, timeout=15)
            if debug:
                _debug_response("redirect", r)
            if ".m3u8" in r.url:
                return r.url, None
            m = re.search(r'https://[^\s"\']+\.m3u8[^\s"\']*', r.text)
            if m:
                return m.group(0), None
        except Exception as e:
            if debug:
                print(f"     [redirect] errore: {e}")
        return None, None

    if ".m3u8" in url:
        return url, None

    try:
        r = requests.get(url, headers=HEADERS, allow_redirects=True, timeout=15)
        if debug:
            _debug_response("generico", r)
        if ".m3u8" in r.url:
            return r.url, None
        m = re.search(r'https://[^\s"\']+\.m3u8[^\s"\']*', r.text)
        if m:
            return m.group(0), None
    except Exception as e:
        print(f"  ⚠️  Errore resolving stream: {e}")
    return None, None


def get_latest_vods():
    """Lista di (datetime|None, stream_url, titolo), più recenti per prime."""
    results = []
    for i, url in enumerate(collect_candidates()):
        stream, desc = get_media_info(url, debug=(i < 3))
        if not stream or is_excluded(stream):
            continue

        # Senza description non si può verificare che sia TGR Sicilia: scarta
        if not desc or INCLUDE_DESC not in desc.lower():
            print(f"  ⏭️  Saltato (non TGR Sicilia o description assente): {desc!r}")
            continue

        dt = parse_desc(desc)
        if not dt:
            print(f"  ⏭️  Saltato (data non ricavabile): {desc!r}")
            continue
        title = format_title(dt)
        print(f"  📺 Trovato: {title}")
        results.append((dt, stream, title))

    far_past = datetime(1970, 1, 1, tzinfo=TZ_IT)
    results.sort(key=lambda x: x[0] or far_past, reverse=True)
    return results


# ------------------------------------------------------------------- playlist

def parse_entries(content):
    entries = []
    lines = content.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXTINF"):
            extinf = line
            if i + 1 < len(lines):
                url = lines[i + 1].strip()
                if url and not url.startswith("#"):
                    entries.append((extinf, url))
                    i += 2
                    continue
        i += 1
    return entries


def update_playlist(vods):
    try:
        with open(PLAYLIST_FILE, "r", encoding="utf-8") as f:
            content = f.read()
    except FileNotFoundError:
        content = ""

    entries = []
    for extinf, url in parse_entries(content):
        if url.strip() == WORKER_URL:
            continue
        if is_excluded(url):
            print(f"  🗑️  Rimossa rubrica dalla playlist: {extinf[-40:]}")
            continue
        # Voci senza orario nel titolo = vecchio fallback, non verificate
        if " - ore " not in extinf:
            print(f"  🗑️  Rimossa voce non verificata: {extinf[-40:]}")
            continue
        entries.append((extinf, url))

    existing = {u.split("?")[0] for _, u in entries}
    added = 0
    for _, stream, title in vods:
        base = stream.split("?")[0]
        if base in existing:
            continue
        existing.add(base)
        entries.append((f'#EXTINF:-1 tvg-logo="{LOGO}",{title}', stream))
        added += 1
        print(f"  ✅ Aggiunta nuova puntata: {title}")
    if not added:
        print("  ℹ️  Nessuna nuova puntata da aggiungere.")

    # Ordina per data/ora della puntata, più recente in alto (ordinamento stabile:
    # le voci con titolo non interpretabile restano in fondo, nell'ordine attuale)
    far_past = datetime(1970, 1, 1, tzinfo=TZ_IT)
    entries.sort(
        key=lambda e: title_to_dt(e[0].split(",", 1)[-1]) or far_past,
        reverse=True,
    )

    if len(entries) > MAX_VOD:
        print(f"  🗑️  Rimossi {len(entries) - MAX_VOD} VOD più vecchi (limite {MAX_VOD}).")
        entries = entries[:MAX_VOD]

    lines = ["#EXTM3U"]
    for extinf, url in entries:
        lines.append(extinf)
        lines.append(url)
    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(f"  ✅ Playlist aggiornata: {len(entries)}/{MAX_VOD} VOD.")


def main():
    print("🔍 Cerco VOD TGR Sicilia...")
    vods = get_latest_vods()
    if not vods:
        print("  ❌ Nessuna puntata trovata, esco.")
        sys.exit(1)
    update_playlist(vods)


if __name__ == "__main__":
    main()
