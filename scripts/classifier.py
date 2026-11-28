#!/usr/bin/env python3
"""Clasificación y priorización de noticias con Gemini API (con fallback heurístico)."""
import json
import re

import requests

# Google retira modelos con frecuencia: el modelo es configurable en
# settings.json ("gemini_model") y hay lista de fallback por si vuelve a pasar.
MODELOS_FALLBACK = [
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
BATCH_SIZE = 12
COLORES = ("ROJO", "AMARILLO", "VERDE")

PALABRAS_ROJO = [
    "accidente", "accidentado", "investigación", "investigan", "crisis",
    "ciberataque", "descarril", "huelga", "sanción", "sancionan",
    "incidente grave", "muerte", "muerto", "fallec", "herido", "colisión",
    "atropello", "caos", "evacuad", "incendio", "agresión", "detenid",
]
PALABRAS_AMARILLO = [
    "competencia", "retraso", "infraestructura", "reclamación", "reclaman",
    "regulación", "regulador", "avería", "demora", "supresión", "suprim",
    "queja", "multa", "cnmc", "liberalización", "ouigo", "iryo", "obras",
    "interrupción", "suspens",
]
PALABRAS_VERDE = [
    "innovación", "innovador", "resultados", "premio", "nuevo servicio",
    "sostenib", "acuerdo", "récord", "inversión", "mejora", "ampliación",
    "crece", "crecimiento", "alianza", "contrato", "modernización", "hidrógeno",
]

MEDIOS_INTERNACIONALES = {
    "Railway Gazette", "International Railway Journal",
    "Global Railway Review", "Railway-News", "RailTech",
}

PROMPT_TEMPLATE = """Eres el analista senior de medios de la Presidencia de Renfe (agente "Hot Top News Renfe").
Analiza las siguientes noticias y clasifícalas según el criterio editorial del dossier diario de Presidencia.

RELEVANCIA (muy importante):
- Marca "relevante": false si la noticia NO guarda relación con Renfe, el sector ferroviario o asuntos que puedan afectar a Renfe (p. ej. "ave" como animal, movilidad urbana no ferroviaria, deportes, contenido genérico sin vínculo ferroviario). Sé estricto: ante una duda razonable, marca false.

SEMÁFORO:
- ROJO (riesgo reputacional, operativo, institucional o económico relevante): accidentes y seguridad; incidencias relevantes; huelgas/conflictos laborales; críticas directas a Renfe o a su Presidencia; Rodalies/Cercanías de elevado impacto; puntualidad o fiabilidad; CNMC y cuestiones regulatorias; problemas con material rodante; crisis de atención al viajero; asuntos políticos con repercusión directa sobre Renfe.
- AMBAR (asunto que requiere seguimiento): competencia (Iryo, Ouigo, etc.); Adif y Ministerio de Transportes; inversiones; nuevas licitaciones; liberalización; proyectos europeos; modificaciones del servicio; decisiones autonómicas con impacto ferroviario; sindicatos; contratos y fabricantes.
- VERDE (información positiva u oportunidad de posicionamiento): crecimiento de viajeros; buenos resultados; nuevas conexiones; inversiones y nueva flota; innovación; accesibilidad; sostenibilidad; premios; internacionalización; acuerdos institucionales; iniciativas sociales.

Para CADA noticia devuelve un objeto JSON con EXACTAMENTE estos campos:
- "id": el id numérico de la noticia (sin comillas).
- "relevante": true o false.
- "color": "ROJO", "AMARILLO" o "VERDE".
- "prioridad": entero entre 1 y 100. Prioriza: seguridad ferroviaria, incidencias, puntualidad, fiabilidad, viajeros, Cercanías, Rodalies, Alta Velocidad, Larga Distancia, Adif, Ministerio de Transportes, competencia, CNMC, sindicatos, material rodante, fabricantes, inversiones, internacionalización, accesibilidad, innovación, sostenibilidad y reputación corporativa.
- "grupo": identificador corto y estable del hecho informativo en español (2-5 palabras, sin fechas ni medios). Las noticias sobre el MISMO hecho informativo deben compartir exactamente el mismo "grupo".
- "ambito": "NACIONAL" o "INTERNACIONAL".
- "resumen_ejecutivo": párrafo objetivo de 3-5 líneas explicando qué ha ocurrido y por qué importa para Renfe. No inventes datos ni hagas inferencias no respaldadas por la fuente.
- "impacto_reputacional": 1 frase.
- "impacto_operativo": 1 frase.
- "impacto_politico": 1 frase.

Responde ÚNICAMENTE con un array JSON válido, sin texto adicional ni markdown.

NOTICIAS:
{noticias}
"""

PROMPT_RESUMEN_JORNADA = """Eres el analista senior de medios de la Presidencia de Renfe.
Redacta el "Resumen ejecutivo de la jornada": un único párrafo de 5-8 líneas con el balance del día,
destacando los 3-5 asuntos de mayor importancia para Presidencia, el tono predominante de la información
y si existe o no riesgo reputacional alto. Sin listas, sin markdown, en español, en tono ejecutivo sobrio.
No inventes datos: apóyate únicamente en estos asuntos (ya ordenados por prioridad):

{asuntos}

Responde ÚNICAMENTE con el párrafo, sin título ni texto adicional."""


def _fallback_one(item):
    """Clasificación heurística por palabras clave cuando Gemini no está disponible."""
    text = (item.get("titulo", "") + " " + item.get("resumen", "")).lower()
    rojo = sum(1 for w in PALABRAS_ROJO if w in text)
    amarillo = sum(1 for w in PALABRAS_AMARILLO if w in text)
    verde = sum(1 for w in PALABRAS_VERDE if w in text)

    if rojo > 0:
        color, prioridad = "ROJO", min(95, 70 + rojo * 5)
    elif amarillo > 0:
        color, prioridad = "AMARILLO", min(69, 40 + amarillo * 5)
    else:
        color, prioridad = "VERDE", min(39, 15 + verde * 5)

    resumen = item.get("resumen") or item.get("titulo", "")
    item.update(
        {
            "color": color,
            "prioridad": prioridad,
            "relevante": True,
            "grupo": " ".join(item.get("titulo", "").lower().split()[:5]),
            "ambito": "INTERNACIONAL" if item.get("medio") in MEDIOS_INTERNACIONALES else "NACIONAL",
            "resumen_ejecutivo": resumen[:400],
            "impacto_reputacional": "Valoración automática pendiente de revisión.",
            "impacto_operativo": "Valoración automática pendiente de revisión.",
            "impacto_politico": "Valoración automática pendiente de revisión.",
        }
    )
    return item


def _gemini_call(prompt, api_key, model):
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192},
    }
    resp = requests.post(url, json=body, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]


def _resolver_modelo(prompt_prueba, api_key, modelos, log):
    """Prueba los modelos en orden y devuelve el primero que responde."""
    for model in modelos:
        try:
            _gemini_call(prompt_prueba, api_key, model)
            log(f"  [classifier] Modelo Gemini activo: {model}")
            return model
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "?"
            log(f"  [classifier] Modelo {model} no disponible (HTTP {code}); probando siguiente…")
        except Exception as exc:
            log(f"  [classifier] Modelo {model}: error {exc}; probando siguiente…")
    return None


def _parse_json_array(text):
    """Extrae el primer array JSON de la respuesta del modelo."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("La respuesta no contiene un array JSON")
    return json.loads(text[start : end + 1])


def _apply_result(item, result):
    color = str(result.get("color", "")).upper().strip()
    if color not in COLORES:
        return False
    try:
        prioridad = max(1, min(100, int(result.get("prioridad", 50))))
    except (TypeError, ValueError):
        prioridad = 50
    ambito = str(result.get("ambito", "")).upper().strip()
    item.update(
        {
            "color": color,
            "prioridad": prioridad,
            "relevante": bool(result.get("relevante", True)),
            "grupo": str(result.get("grupo", "")).strip()
            or " ".join(item.get("titulo", "").lower().split()[:5]),
            "ambito": ambito if ambito in ("NACIONAL", "INTERNACIONAL") else "NACIONAL",
            "resumen_ejecutivo": str(result.get("resumen_ejecutivo", "")).strip()
            or item.get("resumen", "")[:400],
            "impacto_reputacional": str(result.get("impacto_reputacional", "")).strip(),
            "impacto_operativo": str(result.get("impacto_operativo", "")).strip(),
            "impacto_politico": str(result.get("impacto_politico", "")).strip(),
        }
    )
    return True


def classify(items, settings, log=print):
    """Clasifica todas las noticias. Usa Gemini si hay clave; si falla, fallback."""
    api_key = settings.get("gemini_api_key", "")
    if not items:
        return items
    if not api_key:
        log("  [classifier] Sin GEMINI_API_KEY: clasificación heurística.")
        return [_fallback_one(it) for it in items]

    preferido = settings.get("gemini_model", "")
    modelos = ([preferido] if preferido else []) + [
        m for m in MODELOS_FALLBACK if m != preferido
    ]
    modelo = _resolver_modelo("Responde solo: OK", api_key, modelos, log)
    if not modelo:
        log("  [classifier] Ningún modelo Gemini disponible: clasificación heurística.")
        return [_fallback_one(it) for it in items]

    for start in range(0, len(items), BATCH_SIZE):
        batch = items[start : start + BATCH_SIZE]
        noticias_txt = "\n".join(
            f"{n}. id={n} | medio={it['medio']} | titular={it['titulo']} | "
            f"resumen={it.get('resumen', '')[:350]}"
            for n, it in enumerate(batch)
        )
        prompt = PROMPT_TEMPLATE.replace("{noticias}", noticias_txt)
        try:
            raw = _gemini_call(prompt, api_key, modelo)
            results = {int(r["id"]): r for r in _parse_json_array(raw) if "id" in r}
        except Exception as exc:
            log(f"  [classifier] Gemini falló en lote {start // BATCH_SIZE + 1}: {exc}")
            results = {}

        for n, it in enumerate(batch):
            if n in results and _apply_result(it, results[n]):
                continue
            _fallback_one(it)

    relevantes = [it for it in items if it.get("relevante", True)]
    log(
        f"  [classifier] {len(items)} noticias clasificadas; "
        f"{len(items) - len(relevantes)} descartadas por no ser ferroviarias."
    )
    return relevantes


def resumen_jornada(items, settings, log=print):
    """Genera el 'Resumen ejecutivo de la jornada' (párrafo final del dossier)."""
    api_key = settings.get("gemini_api_key", "")
    if not api_key or not items:
        return ""
    preferido = settings.get("gemini_model", "")
    modelos = ([preferido] if preferido else []) + [
        m for m in MODELOS_FALLBACK if m != preferido
    ]
    try:
        modelo = _resolver_modelo("Responde solo: OK", api_key, modelos, log)
        if not modelo:
            return ""
        asuntos = "\n".join(
            f"- [{it.get('color')}] {it.get('titulo')} ({it.get('medio')})"
            for it in items[:8]
        )
        raw = _gemini_call(
            PROMPT_RESUMEN_JORNADA.replace("{asuntos}", asuntos), api_key, modelo
        )
        texto = raw.strip().strip('"')
        log("  [classifier] Resumen ejecutivo de la jornada generado.")
        return texto
    except Exception as exc:
        log(f"  [classifier] No se pudo generar el resumen de la jornada: {exc}")
        return ""
