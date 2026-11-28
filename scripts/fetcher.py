#!/usr/bin/env python3
"""Recolección de noticias desde feeds RSS y Google News."""
import hashlib
import re
import time
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup

import config_loader

TZ = ZoneInfo("Europe/Madrid")
UA = {
    "User-Agent": "Mozilla/5.0 (compatible; RenfeDossierBot/1.0; +https://github.com)",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}
MAX_ENTRIES_PER_FEED = 60
# Margen de tolerancia: algunos medios publican con fechas imprecisas.
TOLERANCIA_FIN = timedelta(hours=2)


def _fetch_entries(feed_url, log):
    """Descarga y parsea un feed. Devuelve la lista de entradas o None si falla."""
    try:
        resp = requests.get(feed_url, headers=UA, timeout=25)
        resp.raise_for_status()
        return feedparser.parse(resp.content).entries
    except Exception as exc:
        log(f"  [fetch] Aviso: {feed_url}: {exc}")
        return None


def _dominio(url):
    try:
        return url.split("//", 1)[1].split("/")[0]
    except (IndexError, AttributeError):
        return ""


def google_news_feed(query):
    return (
        "https://news.google.com/rss/search?q="
        + quote(query)
        + "&hl=es&gl=ES&ceid=ES:es"
    )


def clean_html(text):
    if not text:
        return ""
    if "<" not in text:  # evita MarkupResemblesLocatorWarning con texto plano
        return " ".join(text.split())
    return BeautifulSoup(text, "html.parser").get_text(" ", strip=True)


def parse_date(entry):
    """Devuelve datetime aware en hora de Madrid o None."""
    for attr in ("published_parsed", "updated_parsed"):
        st = getattr(entry, attr, None)
        if st:
            try:
                dt = datetime(*st[:6], tzinfo=ZoneInfo("UTC"))
                return dt.astimezone(TZ)
            except Exception:
                continue
    return None


def _norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower().strip()


# Keywords ambiguas que solo cuentan si hay contexto ferroviario en el texto.
# ("AVE" también es un club de fútbol portugués: Rio Ave.)
PALABRAS_AMBIGUAS = {"ave"}
CONTEXTO_FERROVIARIO = [
    "tren", "trenes", "renfe", "ferrocarril", "adif", "alta velocidad",
    "cercanías", "cercanias", "rodalies", "estación", "estacion", "viajeros",
    "convoy", "ferroviario", "ferroviaria", "railway",
    # términos de operación ferroviaria
    "retraso", "retrasos", "billete", "billetes", "horario", "horarios",
    "trayecto", "trayectos", "supresión", "suprimido", "suprimida",
    "línea ferroviaria", "corredor", "intercity", "avlo", "alvia", "talgo",
    "ave madrid", "ave barcelona", "ave sevilla", "ave málaga", "ave valencia",
    # grandes rutas AVE frecuentes en titulares
    "barcelona-madrid", "madrid-barcelona", "madrid-sevilla", "madrid-málaga",
    "madrid-valencia", "madrid-barcelona", "madrid-bilbao", "madrid-a coruña",
]

# Consultas especiales de Google News para keywords ambiguas.
GOOGLE_QUERY_ESPECIAL = {
    "AVE": '"AVE" (tren OR renfe OR ferrocarril OR adif OR "alta velocidad")',
}


def build_keyword_patterns(keywords):
    """Patrones con límite de palabra. Las ambiguas exigen contexto ferroviario."""
    normales, ambiguos = [], []
    for kw in keywords:
        kw_n = _norm(kw)
        if not kw_n:
            continue
        p = re.compile(r"(?<!\w)" + re.escape(kw_n) + r"(?!\w)")
        (ambiguos if kw_n in PALABRAS_AMBIGUAS else normales).append(p)
    contexto = [
        re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)") for t in CONTEXTO_FERROVIARIO
    ]
    return normales, ambiguos, contexto


def matches_keywords(text, patterns):
    normales, ambiguos, contexto = patterns
    text_n = _norm(text)
    if any(p.search(text_n) for p in normales):
        return True
    if any(p.search(text_n) for p in ambiguos) and any(
        p.search(text_n) for p in contexto
    ):
        return True
    return False


def _entry_id(link, title):
    return hashlib.sha1((link + "|" + title).encode("utf-8")).hexdigest()[:16]


def fetch_all(settings, date_from, date_to, log=print):
    """Recorre todas las fuentes y devuelve noticias filtradas por ventana temporal."""
    sources = config_loader.load_sources()
    enabled = settings.get("enabled_sources") or [s["nombre"] for s in sources]
    keywords = settings.get("keywords", [])
    patterns = build_keyword_patterns(keywords)

    feeds = []
    for s in sources:
        if s["nombre"] not in enabled:
            continue
        # "scoped": true solo para medios especializados/institucionales cuyo
        # contenido es ferroviario por definición (se saltan el filtro de keywords).
        # Los medios generalistas SIEMPRE pasan por el filtro de palabras clave.
        scoped = bool(s.get("scoped", False))
        if s.get("url"):
            feeds.append((s["nombre"], s["categoria"], s["url"], scoped))
        if s.get("google_query"):
            feeds.append((s["nombre"], s["categoria"], google_news_feed(s["google_query"]), scoped))

    # Red de seguridad: una búsqueda de Google News por palabra clave
    # (con consulta especial para términos ambiguos como "AVE").
    for kw in keywords:
        query = GOOGLE_QUERY_ESPECIAL.get(kw, f'"{kw}"')
        feeds.append((f"Google News · {kw}", "BUSCADOR", google_news_feed(query), True))

    items = []
    seen_urls = set()
    errores = 0
    for nombre, categoria, feed_url, scoped in feeds:
        time.sleep(0.4)  # cortesía: evita 429 de Google News
        entries = _fetch_entries(feed_url, log)
        if entries is None and not scoped:
            # Fallback: si el RSS directo falla (WAF, 404...), usar Google News por dominio.
            # OJO: se mantiene el filtro de palabras clave (medios generalistas).
            dominio = _dominio(feed_url)
            if dominio:
                log(f"  [fetch] {nombre}: RSS directo falló; probando Google News site:{dominio}")
                entries = _fetch_entries(google_news_feed(f"site:{dominio}"), log)
        if entries is None:
            errores += 1
            continue

        for entry in entries[:MAX_ENTRIES_PER_FEED]:
            link = (getattr(entry, "link", "") or "").strip()
            title = clean_html(getattr(entry, "title", "") or "")
            if not link or not title or link in seen_urls:
                continue
            summary = clean_html(
                getattr(entry, "summary", "") or getattr(entry, "description", "") or ""
            )
            dt = parse_date(entry)
            if dt is not None and not (date_from - TOLERANCIA_FIN <= dt < date_to + TOLERANCIA_FIN):
                continue
            if not scoped and not matches_keywords(f"{title} {summary}", patterns):
                continue

            # En feeds de Google News, el medio real viene en la etiqueta <source>.
            medio_real = nombre
            src = getattr(entry, "source", None)
            if "news.google." in feed_url and src and getattr(src, "title", None):
                medio_real = src.title

            seen_urls.add(link)
            items.append(
                {
                    "id": _entry_id(link, title),
                    "titulo": title,
                    "medio": medio_real,
                    "categoria": categoria,
                    "url": link,
                    "fecha": dt.strftime("%Y-%m-%d %H:%M") if dt else "",
                    "resumen": summary[:900],
                }
            )

    log(
        f"  [fetch] Fuentes consultadas: {len(feeds)} | con error: {errores} | "
        f"noticias en ventana: {len(items)}"
    )
    items.sort(key=lambda i: i.get("fecha") or "", reverse=True)
    return items


def dedupe(items):
    """Elimina duplicados por titular normalizado (misma noticia en varios medios/agregadores)."""
    seen_titles = set()
    out = []
    for it in items:
        key = _norm(it.get("titulo", ""))[:120]
        if not key or key in seen_titles:
            continue
        seen_titles.add(key)
        out.append(it)
    return out
