/* Panel Administrativo · Dossier Presidencia RENFE */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const DOT = { ROJO: "🔴", AMARILLO: "🟠", VERDE: "🟢" };

async function fetchJSON(url, fallback) {
  try {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) return fallback;
    return await r.json();
  } catch {
    return fallback;
  }
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

/* Deriva https://github.com/<owner>/<repo> a partir de la URL de GitHub Pages,
   sin depender de data/status.json (que solo existe tras el primer informe). */
function guessRepoUrl() {
  if (location.hostname.endsWith("github.io")) {
    const owner = location.hostname.split(".")[0];
    const repo = location.pathname.split("/").filter(Boolean)[0];
    if (owner && repo) return `https://github.com/${owner}/${repo}`;
    if (owner) return `https://github.com/${owner}`;
  }
  return "";
}

const REPO_URL = guessRepoUrl();
let ACTIVE_REPO_URL = REPO_URL;
let LAST_RUN_MARK = ""; // marca de la última ejecución conocida (para detectar la nueva)

function wireRepoLinks(repoUrl) {
  ACTIVE_REPO_URL = repoUrl || REPO_URL;
  if (ACTIVE_REPO_URL) {
    $("#link-settings").href = ACTIVE_REPO_URL + "/edit/main/config/settings.json";
  }
  $("#hint-generar").textContent =
    "Lanza el informe manual desde aquí. La página se actualizará sola al terminar.";
}

/* --------------------- Generar informe desde el panel --------------------- */
const TOKEN_KEY = "renfe_dossier_pat";
const getToken = () => localStorage.getItem(TOKEN_KEY) || "";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let RUNNING = false;

function showRunStatus(text, mode) {
  const box = $("#run-status");
  box.className = "run-status" + (mode ? " " + mode : "");
  $("#run-spinner").style.display = mode === "error" || mode === "ok" ? "none" : "";
  $("#run-text").textContent = text;
}

function hideRunStatus() {
  $("#run-status").className = "run-status hidden";
}

function setGenerarEnabled(enabled, label) {
  const btn = $("#btn-generar");
  btn.disabled = !enabled;
  btn.textContent = label || "▶ Generar informe ahora";
}

function repoParts() {
  const m = (ACTIVE_REPO_URL || "").match(/github\.com\/([^/]+)\/([^/#?]+)/);
  if (!m) return null;
  return { owner: m[1], repo: m[2].replace(/\.git$/, "").replace(/\/$/, "") };
}

async function dispatchWorkflow(token) {
  const parts = repoParts();
  if (!parts) throw { message: "No se pudo determinar el repositorio desde la URL." };
  for (const ref of ["main", "master"]) {
    const resp = await fetch(
      `https://api.github.com/repos/${parts.owner}/${parts.repo}/actions/workflows/dossier.yml/dispatches`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
        },
        body: JSON.stringify({ ref }),
      }
    );
    if (resp.status === 204) return;
    if (resp.status === 401 || resp.status === 403) {
      localStorage.removeItem(TOKEN_KEY);
      throw { auth: true };
    }
    if (resp.status !== 404 && resp.status !== 422) {
      throw { message: "GitHub API respondió " + resp.status };
    }
    // 404/422: probar con la otra rama
  }
  throw {
    message:
      "No se encontró el workflow 'dossier.yml'. Compruebe que el fichero " +
      ".github/workflows/dossier.yml existe en la rama principal del repositorio.",
  };
}

async function esperarInforme() {
  // Espera a que data/status.json cambie (el informe tarda 1-3 minutos).
  for (let i = 0; i < 30; i++) {
    await sleep(20000);
    const st = await fetchJSON("data/status.json?cb=" + Date.now(), null);
    const mark = st && st.last_run ? st.last_run.created + "|" + st.generated_at : "";
    if (mark && mark !== LAST_RUN_MARK) return true;
  }
  return false;
}

async function generarInforme(token) {
  RUNNING = true;
  $("#token-panel").classList.add("hidden");
  setGenerarEnabled(false, "⏳ Ejecutando…");
  showRunStatus("Enviando orden a GitHub Actions…");
  try {
    await dispatchWorkflow(token);
    showRunStatus(
      "Ejecutando… el informe tarda entre 1 y 3 minutos. La página se actualizará sola al terminar."
    );
    const ok = await esperarInforme();
    if (ok) {
      showRunStatus("Informe generado. Recargando…", "ok");
      setTimeout(() => location.reload(), 1500);
    } else {
      showRunStatus(
        "El informe sigue en ejecución. Recargue la página en unos minutos.",
        "error"
      );
      setGenerarEnabled(true);
    }
  } catch (e) {
    if (e && e.auth) {
      showRunStatus("Token no válido o sin permisos. Introdúzcalo de nuevo.", "error");
      $("#token-error").textContent =
        "El token anterior fue rechazado (401/403). Genere uno nuevo con permisos repo + workflow.";
      $("#token-panel").classList.remove("hidden");
    } else {
      showRunStatus("No se pudo lanzar el informe: " + (e && e.message ? e.message : e), "error");
    }
    setGenerarEnabled(true);
  } finally {
    RUNNING = false;
  }
}

function showTokenPanel() {
  $("#token-error").textContent = "";
  $("#token-panel").classList.remove("hidden");
  $("#token-input").focus();
}

$("#btn-generar").addEventListener("click", () => {
  if (RUNNING) return;
  const token = getToken();
  if (token) generarInforme(token);
  else showTokenPanel();
});

$("#token-guardar").addEventListener("click", () => {
  const token = $("#token-input").value.trim();
  if (!token) {
    $("#token-error").textContent = "Pegue el token antes de continuar.";
    return;
  }
  localStorage.setItem(TOKEN_KEY, token);
  $("#token-input").value = "";
  $("#token-panel").classList.add("hidden");
  if (PENDING_ACTION === "fuentes") {
    PENDING_ACTION = null;
    guardarFuentes(token);
  } else if (PENDING_ACTION === "config") {
    PENDING_ACTION = null;
    guardarConfig(token);
  } else if (!RUNNING) {
    generarInforme(token);
  }
});

$("#token-cancelar").addEventListener("click", () => {
  $("#token-panel").classList.add("hidden");
});

/* ------------------------------ Tabs ------------------------------ */
$$(".tab").forEach((btn) =>
  btn.addEventListener("click", () => {
    $$(".tab").forEach((b) => b.classList.remove("active"));
    $$(".tab-content").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    $("#tab-" + btn.dataset.tab).classList.add("active");
  })
);

/* ------------------------------ Estado ------------------------------ */
let REPORTS = [];
let SEARCH_INDEX = [];
let SOURCES = [];
let SOURCES_ENABLED = []; // nombres habilitados; [] equivaldría a "todas"
let SETTINGS_OBJ = {};

async function init() {
  const [status, reports, index, settings, sources] = await Promise.all([
    fetchJSON("data/status.json", null),
    fetchJSON("data/reports.json", []),
    fetchJSON("data/search_index.json", []),
    fetchJSON("data/settings.json", {}),
    fetchSources(),
  ]);
  REPORTS = reports || [];
  SEARCH_INDEX = index || [];
  SOURCES = sources || [];
  SETTINGS_OBJ = settings || {};
  SOURCES_ENABLED = SETTINGS_OBJ.enabled_sources || [];

  renderStatus(status);
  renderRecientes();
  renderHistorico();
  renderBuscador();
  renderFuentes();
  renderConfig(settings || {}, status);
}

/* Lee data/sources.json del sitio; si aún no existe (antes del primer informe),
   lo trae directamente del repositorio. */
async function fetchSources() {
  const local = await fetchJSON("data/sources.json", null);
  if (local) return local;
  const parts = repoParts();
  if (!parts) return [];
  return fetchJSON(
    `https://raw.githubusercontent.com/${parts.owner}/${parts.repo}/main/config/sources.json`,
    []
  );
}

function renderStatus(status) {
  wireRepoLinks(status && status.repo_url);
  if (status && status.last_run) {
    LAST_RUN_MARK = status.last_run.created + "|" + status.generated_at;
  }
  if (!status) {
    $("#kpi-hora").textContent = "07:05";
    $("#kpi-ultima").textContent = "Sin ejecuciones";
    $("#kpi-proxima").textContent = "—";
    $("#kpi-total").textContent = "0";
    return;
  }
  $("#kpi-hora").textContent = status.scheduled_time || "—";
  const last = status.last_run;
  if (last) {
    $("#kpi-ultima").textContent = last.created || "—";
    $("#kpi-ultima-detalle").textContent =
      `${last.tipo} · ${last.total} noticias`;
    $("#kpi-rojo").textContent = last.rojo ?? "—";
    $("#kpi-amarillo").textContent = last.amarillo ?? "—";
    $("#kpi-verde").textContent = last.verde ?? "—";
    if (last.url) $("#btn-ultimo").href = last.url;
  }
  $("#kpi-proxima").textContent = status.next_run || "—";
  $("#kpi-total").textContent = status.total_reports ?? REPORTS.length;
  $("#footer-updated").textContent = "Actualizado: " + (status.generated_at || "—");
}

/* ------------------------------ Tablas ------------------------------ */
function filaInforme(r, conEnlaces) {
  const td = (c) => `<td>${c}</td>`;
  let cols =
    td(`<span class="pill ${esc(r.tipo)}">${esc(r.tipo)}</span>`) +
    td(esc(r.created)) +
    td(`${esc(r.date_from)} → ${esc(r.date_to)}`) +
    td(r.rojo) + td(r.amarillo) + td(r.verde) + td(`<strong>${r.total}</strong>`);
  if (conEnlaces) {
    cols += td(`<a href="${esc(r.url_html)}" target="_blank">HTML</a>`);
    cols += td(r.url_pdf ? `<a href="${esc(r.url_pdf)}" target="_blank">PDF</a>` : "—");
  } else {
    cols += td(`<a href="${esc(r.url_html)}" target="_blank">Abrir</a>`);
  }
  return `<tr>${cols}</tr>`;
}

function renderRecientes() {
  const tbody = $("#tabla-recientes tbody");
  const rows = REPORTS.slice(0, 10).map((r) => filaInforme(r, false)).join("");
  tbody.innerHTML = rows || `<tr><td colspan="8" class="empty">Todavía no hay informes.</td></tr>`;
}

function renderHistorico() {
  const fecha = $("#hist-fecha").value;
  const tipo = $("#hist-tipo").value;
  const filtrados = REPORTS.filter((r) => {
    if (fecha && !(r.created || "").startsWith(fecha)) return false;
    if (tipo && r.tipo !== tipo) return false;
    return true;
  });
  const tbody = $("#tabla-historico tbody");
  tbody.innerHTML =
    filtrados.map((r) => filaInforme(r, true)).join("") ||
    `<tr><td colspan="9" class="empty">Sin resultados.</td></tr>`;
}

["hist-fecha", "hist-tipo"].forEach((id) =>
  document.addEventListener("input", (e) => {
    if (e.target.id === id) renderHistorico();
  })
);
document.addEventListener("click", (e) => {
  if (e.target.id === "hist-limpiar") {
    $("#hist-fecha").value = "";
    $("#hist-tipo").value = "";
    renderHistorico();
  }
});

/* ------------------------------ Buscador ------------------------------ */
function renderBuscador() {
  const texto = ($("#buscar-texto").value || "").toLowerCase().trim();
  const fecha = $("#buscar-fecha").value;
  const color = $("#buscar-color").value;

  const res = SEARCH_INDEX.filter((n) => {
    if (color && n.color !== color) return false;
    if (fecha && !(n.fecha || "").startsWith(fecha)) return false;
    if (texto) {
      const hay = `${n.titular} ${n.medio} ${n.resumen}`.toLowerCase();
      if (!hay.includes(texto)) return false;
    }
    return true;
  }).slice(0, 100);

  $("#buscar-count").textContent = `${res.length} resultado(s)`;
  $("#resultados").innerHTML =
    res
      .map(
        (n) => `
      <div class="result ${esc(n.color)}">
        <h4>${DOT[n.color] || "⚪"} <a href="${esc(n.url_noticia)}" target="_blank" rel="noopener">${esc(n.titular)}</a></h4>
        <div class="r-meta">${esc(n.medio)} · ${esc(n.fecha)} · Prioridad ${n.prioridad}/100</div>
        <div class="r-resumen">${esc(n.resumen)}</div>
        <div class="r-informe">Informe: <a href="${esc(n.url_informe)}" target="_blank">${esc(n.informe)}</a></div>
      </div>`
      )
      .join("") ||
    `<div class="empty">Sin resultados. Pruebe con otros términos.</div>`;
}

["buscar-texto", "buscar-fecha", "buscar-color"].forEach((id) =>
  document.addEventListener("input", (e) => {
    if (e.target.id === id) renderBuscador();
  })
);
document.addEventListener("click", (e) => {
  if (e.target.id === "buscar-limpiar") {
    $("#buscar-texto").value = "";
    $("#buscar-fecha").value = "";
    $("#buscar-color").value = "";
    renderBuscador();
  }
});

/* ------------------------------ Fuentes ------------------------------ */
function isEnabled(nombre) {
  return SOURCES_ENABLED.length === 0 || SOURCES_ENABLED.includes(nombre);
}

function renderFuentes() {
  const texto = (($("#fuentes-buscar") || {}).value || "").toLowerCase().trim();
  const cat = (($("#fuentes-filtro-cat") || {}).value || "");
  const visibles = SOURCES.filter((s) => {
    if (cat && s.categoria !== cat) return false;
    if (texto) {
      const hay = `${s.nombre} ${s.url || ""} ${s.google_query || ""}`.toLowerCase();
      if (!hay.includes(texto)) return false;
    }
    return true;
  });
  const tbody = $("#tabla-fuentes tbody");
  $("#fuentes-count").textContent =
    `(${visibles.length} de ${SOURCES.length})`;
  tbody.innerHTML =
    visibles.map((s) => {
      const i = SOURCES.indexOf(s);
      const origen = s.url
        ? esc(s.url)
        : s.google_query
          ? "Google News: " + esc(s.google_query)
          : "—";
      return `<tr>
        <td><input type="checkbox" class="fuente-activa" data-i="${i}" ${isEnabled(s.nombre) ? "checked" : ""}></td>
        <td><strong>${esc(s.nombre)}</strong></td>
        <td>${esc(s.categoria)}</td>
        <td class="f-origen">${origen}</td>
        <td><button class="btn-link fuente-del" data-i="${i}" type="button" title="Eliminar">✕</button></td>
      </tr>`;
    }).join("") ||
    `<tr><td colspan="5" class="empty">Sin fuentes que coincidan con el filtro.</td></tr>`;
}

document.addEventListener("input", (e) => {
  if (e.target.id === "fuentes-buscar" || e.target.id === "fuentes-filtro-cat") {
    renderFuentes();
  }
});

document.addEventListener("click", (e) => {
  if (e.target.id === "fuentes-limpiar") {
    $("#fuentes-buscar").value = "";
    $("#fuentes-filtro-cat").value = "";
    renderFuentes();
  }
});

document.addEventListener("change", (e) => {
  if (!e.target.classList.contains("fuente-activa")) return;
  const nombre = SOURCES[Number(e.target.dataset.i)].nombre;
  // Normalizar a lista explícita para poder desactivar individualmente.
  if (SOURCES_ENABLED.length === 0) SOURCES_ENABLED = SOURCES.map((s) => s.nombre);
  if (e.target.checked) {
    if (!SOURCES_ENABLED.includes(nombre)) SOURCES_ENABLED.push(nombre);
  } else {
    SOURCES_ENABLED = SOURCES_ENABLED.filter((n) => n !== nombre);
  }
});

document.addEventListener("click", (e) => {
  if (e.target.classList.contains("fuente-del")) {
    const i = Number(e.target.dataset.i);
    SOURCES.splice(i, 1);
    renderFuentes();
  }
});

$("#fuente-add").addEventListener("click", () => {
  const nombre = $("#fuente-nombre").value.trim();
  const categoria = $("#fuente-categoria").value;
  const url = $("#fuente-url").value.trim();
  const query = $("#fuente-query").value.trim();
  if (!nombre) {
    $("#fuentes-hint").textContent = "Indique al menos el nombre del medio.";
    return;
  }
  if (SOURCES.some((s) => s.nombre === nombre)) {
    $("#fuentes-hint").textContent = "Esa fuente ya existe.";
    return;
  }
  const nueva = { nombre, categoria };
  if (url) nueva.url = url;
  else if (query) nueva.google_query = query;
  else {
    $("#fuentes-hint").textContent = "Indique una URL de RSS o una búsqueda de Google News.";
    return;
  }
  SOURCES.push(nueva);
  $("#fuente-nombre").value = $("#fuente-url").value = $("#fuente-query").value = "";
  renderFuentes();
  $("#fuentes-hint").textContent = `«${nombre}» añadida. Pulse "Guardar cambios" para aplicarla.`;
});

/* Guarda config/sources.json (y enabled_sources en settings.json) en el repo. */
async function readRepoFile(path, token) {
  const parts = repoParts();
  const r = await fetch(
    `https://api.github.com/repos/${parts.owner}/${parts.repo}/contents/${path}?ref=main`,
    { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json" } }
  );
  if (!r.ok) return { sha: null, obj: null };
  const data = await r.json();
  const text = decodeURIComponent(escape(atob(data.content.replace(/\n/g, ""))));
  return { sha: data.sha, obj: JSON.parse(text) };
}

async function writeRepoFile(path, obj, sha, token) {
  const parts = repoParts();
  const content = btoa(unescape(encodeURIComponent(JSON.stringify(obj, null, 2) + "\n")));
  const body = { message: `Actualiza ${path} desde el panel`, content, branch: "main" };
  if (sha) body.sha = sha;
  const r = await fetch(
    `https://api.github.com/repos/${parts.owner}/${parts.repo}/contents/${path}`,
    {
      method: "PUT",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    }
  );
  if (!r.ok) throw new Error(`GitHub API respondió ${r.status} al guardar ${path}`);
}

let PENDING_ACTION = null; // "fuentes" | "config" | null (acción tras guardar el token)

async function guardarFuentes(token) {
  const hint = $("#fuentes-hint");
  $("#fuentes-guardar").disabled = true;
  hint.textContent = "Guardando en el repositorio…";
  try {
    const src = await readRepoFile("config/sources.json", token);
    await writeRepoFile("config/sources.json", SOURCES, src.sha, token);

    // enabled_sources: si están todas activas, guardar lista vacía (= todas).
    const todas = SOURCES.every((s) => isEnabled(s.nombre));
    const st = await readRepoFile("config/settings.json", token);
    const settings = st.obj || {};
    settings.enabled_sources = todas ? [] : SOURCES_ENABLED;
    await writeRepoFile("config/settings.json", settings, st.sha, token);

    hint.textContent = "Cambios guardados. Se aplicarán en la próxima ejecución del informe.";
  } catch (e) {
    if (String(e.message).includes("401") || String(e.message).includes("403")) {
      localStorage.removeItem(TOKEN_KEY);
      hint.textContent = "Token no válido. Vuelva a pulsar Guardar e introdúzcalo de nuevo.";
    } else {
      hint.textContent = "Error al guardar: " + e.message;
    }
  } finally {
    $("#fuentes-guardar").disabled = false;
  }
}

$("#fuentes-guardar").addEventListener("click", () => {
  const token = getToken();
  if (token) {
    guardarFuentes(token);
  } else {
    PENDING_ACTION = "fuentes";
    showTokenPanel();
  }
});

/* ------------------------------ Configuración ------------------------------ */
function renderConfig(settings, status) {
  $("#cfg-hora").value =
    settings.scheduled_time || (status && status.scheduled_time) || "07:05";
  $("#cfg-email").value = settings.admin_email || "";
  $("#cfg-asunto").value =
    settings.email_subject || "DOSSIER PARA PRESIDENCIA DE RENFE";
  $("#cfg-email-enabled").checked = settings.email_enabled !== false;

  const filas = [
    ["Máx. noticias por informe", settings.max_news_per_report ?? 40],
    ["Palabras clave", (settings.keywords || []).join(", ")],
    ["Modelo Gemini", settings.gemini_model || "gemini-3.6-flash"],
    ["Fuentes habilitadas",
      (settings.enabled_sources && settings.enabled_sources.length)
        ? settings.enabled_sources.join(", ")
        : "Todas"],
    ["URL pública (GitHub Pages)", (status && status.pages_url) || settings.pages_url || "—"],
    ["Clave Gemini API", "•••••••• (configurada en secreto o en settings.json)"],
  ];
  $("#tabla-config tbody").innerHTML = filas
    .map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`)
    .join("");
}

async function guardarConfig(token) {
  const hint = $("#cfg-hint");
  $("#cfg-guardar").disabled = true;
  hint.textContent = "Guardando en el repositorio…";
  try {
    const st = await readRepoFile("config/settings.json", token);
    const settings = st.obj || {};
    settings.scheduled_time = $("#cfg-hora").value || "07:05";
    settings.admin_email = $("#cfg-email").value.trim();
    settings.email_subject =
      $("#cfg-asunto").value.trim() || "DOSSIER PARA PRESIDENCIA DE RENFE";
    settings.email_enabled = $("#cfg-email-enabled").checked;
    await writeRepoFile("config/settings.json", settings, st.sha, token);
    hint.textContent =
      "Configuración guardada. Se aplicará en la próxima ejecución del informe.";
  } catch (e) {
    if (String(e.message).includes("401") || String(e.message).includes("403")) {
      localStorage.removeItem(TOKEN_KEY);
      hint.textContent = "Token no válido. Vuelva a pulsar Guardar e introdúzcalo de nuevo.";
    } else {
      hint.textContent = "Error al guardar: " + e.message;
    }
  } finally {
    $("#cfg-guardar").disabled = false;
  }
}

$("#cfg-guardar").addEventListener("click", () => {
  const token = getToken();
  if (token) {
    guardarConfig(token);
  } else {
    PENDING_ACTION = "config";
    showTokenPanel();
  }
});

init();
