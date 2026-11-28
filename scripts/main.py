#!/usr/bin/env python3
"""RENFE DOSSIER PRESIDENCIA — Orquestador principal.

Modos:
  --mode scheduled   Informe programado diario (ventana [hora-1día, hora]).
  --mode manual      Informe bajo demanda (ventana [hora programada, ahora]),
                     excluyendo cualquier noticia ya publicada antes.
"""
import argparse
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
sys.path.insert(0, BASE_DIR)

import classifier
import config_loader
import emailer
import fetcher
import history
import renderer

TZ = ZoneInfo("Europe/Madrid")
SITE_DIR = os.environ.get("SITE_DIR", os.path.join(ROOT_DIR, "site"))
REPO_URL = os.environ.get("REPO_URL", "")
VENTANA_MINUTOS = 15  # el workflow se ejecuta cada 15 minutos


def log(msg):
    print(f"[dossier] {msg}", flush=True)


def _scheduled_datetime(now, scheduled_time):
    hh, mm = map(int, scheduled_time.split(":"))
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def agrupar_por_hecho(items):
    """Agrupa noticias del mismo hecho informativo: una ficha por asunto,
    conservando todas las versiones (medio + enlace + titular original)."""
    grupos = {}
    for it in items:
        clave = fetcher._norm(it.get("grupo", ""))[:70] or fetcher._norm(
            it.get("titulo", "")
        )[:70]
        grupos.setdefault(clave, []).append(it)
    resultado = []
    for miembros in grupos.values():
        miembros.sort(key=lambda i: -int(i.get("prioridad", 0)))
        rep = miembros[0]
        rep["versiones"] = [
            {"medio": m.get("medio", ""), "url": m.get("url", ""), "titulo": m.get("titulo", "")}
            for m in miembros
        ]
        rep["num_fuentes"] = len(miembros)
        resultado.append(rep)
    return resultado


# La sección internacional no sigue el semáforo: solo Renfe, Ouigo, Iryo,
# Leo Express y el proyecto Aramain.
OPERADORES_INTL = ("renfe", "ouigo", "iryo", "leo express", "aramain")


def es_internacional_relevante(it):
    if it.get("ambito") != "INTERNACIONAL":
        return True
    texto = fetcher._norm(
        " ".join(
            [it.get("titulo", ""), it.get("resumen_ejecutivo", ""), it.get("resumen", "")]
            + [v.get("titulo", "") for v in it.get("versiones", [])]
        )
    )
    return any(op in texto for op in OPERADORES_INTL)


def main():
    parser = argparse.ArgumentParser(description="Generador del Dossier Presidencia RENFE")
    parser.add_argument("--mode", choices=["scheduled", "manual"], default="scheduled")
    args = parser.parse_args()
    tipo = "PROGRAMADO" if args.mode == "scheduled" else "MANUAL"

    settings = config_loader.load_settings()
    now = datetime.now(TZ).replace(second=0, microsecond=0)
    target = _scheduled_datetime(now, settings.get("scheduled_time", "07:05"))

    if args.mode == "scheduled":
        # El workflow corre cada 15 min: solo generamos en la ventana de la hora configurada.
        if not (target <= now < target + timedelta(minutes=VENTANA_MINUTOS)):
            log(
                f"Fuera de ventana (programado {settings.get('scheduled_time')}, "
                f"ahora {now.strftime('%H:%M')} Madrid). Sin ejecución."
            )
            return 0
        date_to = target
        date_from = target - timedelta(days=1)
        if history.report_exists(SITE_DIR, "PROGRAMADO", date_to):
            log("Ya existe un informe PROGRAMADO para este periodo. Sin ejecución.")
            return 0
    else:
        date_to = now
        date_from = target if target <= now else target - timedelta(days=1)

    log(f"Modo {tipo} | Periodo: {date_from:%Y-%m-%d %H:%M} -> {date_to:%Y-%m-%d %H:%M}")

    seen = history.load_seen(SITE_DIR)
    items = fetcher.fetch_all(settings, date_from, date_to, log)
    log(f"Noticias candidatas: {len(items)}")

    forzar = os.environ.get("FORZAR", "").lower() in ("1", "true", "yes")
    if args.mode == "manual" and forzar:
        log("Modo FORZADO: se incluyen también noticias ya publicadas (sin deduplicación).")
    elif args.mode == "manual":
        antes = len(items)
        items = [it for it in items if not history.is_seen(seen, it)]
        log(f"Excluidas {antes - len(items)} noticias ya publicadas en informes anteriores.")
        if not items:
            log("No hay noticias nuevas desde el último informe. No se genera informe manual.")
            log("Sugerencia: relanza con la opción 'forzar' para generarlo igualmente.")
            return 0

    items = fetcher.dedupe(items)
    items = classifier.classify(items, settings, log)
    if not items:
        log("No quedan noticias relevantes tras el filtro de relevancia. Sin informe.")
        return 0
    items = agrupar_por_hecho(items)
    antes = len(items)
    items = [it for it in items if es_internacional_relevante(it)]
    if len(items) < antes:
        log(f"Internacional: {antes - len(items)} asuntos fuera de ámbito (Renfe/Ouigo/Iryo/Leo Express/Aramain) descartados.")
    log(f"Asuntos tras agrupar por hecho informativo: {len(items)}")

    orden = {"ROJO": 0, "AMARILLO": 1, "VERDE": 2}
    items.sort(key=lambda i: (orden.get(i.get("color", "VERDE"), 3), -int(i.get("prioridad", 0))))

    meta = {
        "tipo": tipo,
        "created": now.strftime("%Y-%m-%d %H:%M"),
        "date_from": date_from.strftime("%Y-%m-%d %H:%M"),
        "date_to": date_to.strftime("%Y-%m-%d %H:%M"),
    }
    meta["resumen_jornada"] = classifier.resumen_jornada(items, settings, log)

    report = renderer.render_report(settings, meta, items, SITE_DIR, log)
    history.register_report(SITE_DIR, settings, meta, report, items, REPO_URL, log)
    history.mark_seen(SITE_DIR, seen, items)
    emailer.send_report(settings, meta, report, items, log)

    log(f"Informe generado: {report['url_html']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
