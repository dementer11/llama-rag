const $ = (selector) => document.querySelector(selector);

const state = {
  job: null,
  selectedPage: 1,
  events: null,
  summaryEvents: null,
  summary: null,
  summaryLoadedFor: null,
  summaryStarting: false,
  renderedRevision: -1,
  viewMode: "fit",
  serviceMode: "ocr",
  documentSummary: null,
  documentSummaryEvents: null,
};

const terminal = new Set(["done", "failed", "cancelled", "interrupted"]);
const documentSummaryExtensions = new Set([
  "pdf", "docx", "xlsx", "pptx", "odt", "rtf", "txt", "md", "csv", "tsv",
  "json", "xml", "html", "htm", "log", "eml",
]);

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { element.hidden = true; }, 5000);
}

function formatBytes(bytes) {
  if (!bytes) return "0 МБ";
  return `${(bytes / 1024 / 1024).toFixed(1)} МБ`;
}

function pluralBlocks(value) {
  const mod10 = value % 10;
  const mod100 = value % 100;
  if (mod10 === 1 && mod100 !== 11) return `${value} блок`;
  if ([2,3,4].includes(mod10) && ![12,13,14].includes(mod100)) return `${value} блока`;
  return `${value} блоков`;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>'"]/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  })[character]);
}

async function checkSystem() {
  const wrapper = $("#system-state");
  try {
    const response = await fetch("/api/health");
    if (!response.ok) throw new Error();
    const health = await response.json();
    wrapper.className = "system-state ready";
    const summaryReady = health.summary && health.summary.model_state === "ready";
    const ocrGpu = health.physical_gpu_index ?? "—";
    const summaryGpu = health.summary && health.summary.physical_gpu_index != null
      ? health.summary.physical_gpu_index
      : "—";
    const summaryDevice = summaryGpu === "cpu" ? "CPU" : `GPU ${summaryGpu}`;
    const mode = health.engine === "mock"
      ? "Демо-режим готов"
      : `GPU ${ocrGpu} OCR · ${summaryDevice} ${summaryReady ? "SUMMARY" : "загрузка"}`;
    $("#system-label").textContent = mode;
    $("#summary-device-label").textContent = `PDF SUMMARY · ${summaryDevice}`;
    $("#document-summary-gpu").textContent = summaryDevice;
  } catch {
    wrapper.className = "system-state error";
    $("#system-label").textContent = "Сервис недоступен";
  }
}

function setUploading(filename) {
  const card = $("#dropzone");
  card.classList.add("drag");
  $(".drop-title").textContent = "Загружаем документ";
  $(".drop-subtitle").textContent = filename;
  $("#choose-file").disabled = true;
  $("#choose-file").innerHTML = "ПОДГОТОВКА… <span>•••</span>";
}

function setServiceMode(mode) {
  state.serviceMode = mode === "summary" ? "summary" : "ocr";
  const summaryMode = state.serviceMode === "summary";
  $("#mode-ocr").classList.toggle("active", !summaryMode);
  $("#mode-summary").classList.toggle("active", summaryMode);
  $("#mode-ocr").setAttribute("aria-selected", String(!summaryMode));
  $("#mode-summary").setAttribute("aria-selected", String(summaryMode));
  $("#file-input").accept = summaryMode
    ? ".pdf,.docx,.xlsx,.pptx,.odt,.rtf,.txt,.md,.csv,.tsv,.json,.xml,.html,.htm,.log,.eml"
    : "application/pdf,.pdf";
  $("#dropzone").setAttribute("aria-label", summaryMode ? "Загрузить документ для саммари" : "Загрузить PDF для OCR");
  $("#settings-toggle").hidden = summaryMode;
  $("#settings-panel").hidden = true;
  $("#landing").classList.toggle("summary-mode", summaryMode);
  $("#hero-title").innerHTML = summaryMode
    ? "Документ,<br /><em>коротко.</em>"
    : "PDF, который<br /><em>можно найти.</em>";
  $("#hero-lede").textContent = summaryMode
    ? "Загрузите документ с текстом — Qwen подготовит структурированное саммари без запуска OCR. Всё остаётся внутри контура."
    : "Распознавание сложных документов на вашей видеокарте. Ни одного байта за пределами закрытого контура.";
  resetUploader();
}

function resetUploader() {
  const card = $("#dropzone");
  card.classList.remove("drag");
  const summaryMode = state.serviceMode === "summary";
  $(".drop-title").textContent = summaryMode ? "Перетащите документ сюда" : "Перетащите PDF сюда";
  $(".drop-subtitle").textContent = summaryMode
    ? "PDF · DOCX · XLSX · PPTX · ODT · RTF · TXT и другие"
    : "или выберите файл с компьютера";
  $("#choose-file").disabled = false;
  $("#choose-file").innerHTML = "ВЫБРАТЬ ДОКУМЕНТ <span>↗</span>";
  $("#file-input").value = "";
}

async function uploadOcr(file) {
  if (!file || (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf")) {
    toast("Выберите PDF-файл");
    return;
  }
  setUploading(file.name);
  const form = new FormData();
  form.append("file", file);
  form.append("dpi", $("#dpi").value);
  form.append("orientation", "false");
  form.append("unwarping", "false");
  form.append("summary", String($("#make-summary").checked));
  try {
    const response = await fetch("/api/jobs", { method: "POST", body: form });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || `Ошибка ${response.status}`);
    }
    const job = await response.json();
    openJob(job);
  } catch (error) {
    toast(error.message || "Не удалось загрузить документ");
    resetUploader();
  }
}

async function uploadDocumentSummary(file) {
  const extension = file && file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
  if (!file || !documentSummaryExtensions.has(extension)) {
    toast("Поддерживаются PDF, DOCX, XLSX, PPTX, ODT, RTF и текстовые файлы");
    return;
  }
  setUploading(file.name);
  const form = new FormData();
  form.append("file", file);
  try {
    const response = await fetch("/api/document-summaries", { method: "POST", body: form });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || `Ошибка ${response.status}`);
    }
    openDocumentSummary(await response.json());
  } catch (error) {
    toast(error.message || "Не удалось запустить саммари");
    resetUploader();
  }
}

function upload(file) {
  return state.serviceMode === "summary" ? uploadDocumentSummary(file) : uploadOcr(file);
}

function openJob(job) {
  state.job = job;
  state.selectedPage = 1;
  state.renderedRevision = -1;
  state.summary = null;
  state.summaryLoadedFor = null;
  $("#landing").hidden = true;
  $("#workspace").hidden = false;
  window.history.replaceState({}, "", `/?job=${job.id}`);
  renderJob(job, true);
  subscribe(job.id);
}

const summaryTerminal = new Set(["done", "failed", "cancelled", "interrupted"]);

async function restoreOrStartSummary(jobId, autoStart) {
  if (state.summaryLoadedFor === jobId) return;
  state.summaryLoadedFor = jobId;
  try {
    const response = await fetch(`/api/jobs/${jobId}/summary`);
    if (response.ok) {
      const summary = await response.json();
      state.summary = summary;
      renderSummary(summary);
      if (!summaryTerminal.has(summary.status)) subscribeSummary(jobId);
      return;
    }
    if (response.status !== 404) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || "Сервис саммари недоступен");
    }
    if (autoStart) await startSummary();
  } catch (error) {
    toast(error.message || "Не удалось проверить саммари");
    state.summaryLoadedFor = null;
  }
}

async function startSummary() {
  if (!state.job || state.summaryStarting) return;
  state.summaryStarting = true;
  $("#summary-card").hidden = false;
  $("#summary-stage").textContent = "Запускаем локальную модель…";
  try {
    const response = await fetch(`/api/jobs/${state.job.id}/summary`, { method: "POST" });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || `Ошибка ${response.status}`);
    }
    state.summary = await response.json();
    state.summaryLoadedFor = state.job.id;
    renderSummary(state.summary);
    subscribeSummary(state.job.id);
  } catch (error) {
    toast(error.message || "Не удалось запустить саммари");
    $("#summary-card").hidden = true;
  } finally {
    state.summaryStarting = false;
  }
}

function subscribeSummary(jobId) {
  if (state.summaryEvents) state.summaryEvents.close();
  const events = new EventSource(`/api/jobs/${jobId}/summary/events`);
  state.summaryEvents = events;
  events.addEventListener("summary", (event) => {
    const summary = JSON.parse(event.data);
    state.summary = summary;
    renderSummary(summary);
    if (summaryTerminal.has(summary.status)) events.close();
  });
}

function renderSummary(summary) {
  const card = $("#summary-card");
  card.hidden = false;
  const progress = Number(summary.progress || 0);
  $("#summary-progress").textContent = Math.round(progress);
  $("#summary-bar").style.width = `${progress}%`;
  $("#summary-stage").textContent = summary.stage || "Обработка";
  const chunkInfo = summary.chunks_total ? ` · фрагменты ${summary.chunks_done}/${summary.chunks_total}` : "";
  $("#summary-detail").textContent = summary.error || `Qwen3.5-4B Q5_K_M · T4 vGPU${chunkInfo}`;
  const done = summary.status === "done";
  $("#summary-actions").hidden = !done;
  $("#cancel-summary").hidden = summaryTerminal.has(summary.status);
  if (done) {
    $("#download-summary-pdf").href = summary.output.pdf;
    $("#download-summary-md").href = summary.output.markdown;
    $("#download-summary-json").href = summary.output.json;
    $("#summary-detail").textContent = `${summary.processing_seconds} сек. · полностью локально`;
  }
  card.classList.toggle("failed", ["failed", "cancelled", "interrupted"].includes(summary.status));
}

function openDocumentSummary(summary) {
  state.documentSummary = summary;
  $("#landing").hidden = true;
  $("#workspace").hidden = true;
  $("#document-summary-workspace").hidden = false;
  $("#document-summary-name").textContent = summary.filename || "Документ";
  window.history.replaceState({}, "", `/?summary=${summary.ocr_job_id}`);
  renderDocumentSummary(summary);
  if (!summaryTerminal.has(summary.status)) subscribeDocumentSummary(summary.ocr_job_id);
}

function renderDocumentSummary(summary) {
  state.documentSummary = summary;
  const progress = Number(summary.progress || 0);
  $("#document-summary-progress").textContent = Math.round(progress);
  $("#document-summary-bar").style.width = `${progress}%`;
  $("#document-summary-stage").textContent = summary.stage || "Обработка документа";
  const chunkInfo = summary.chunks_total ? ` · фрагменты ${summary.chunks_done}/${summary.chunks_total}` : "";
  $("#document-summary-detail").textContent = summary.error || `Qwen3.5-4B Q5_K_M · T4 vGPU${chunkInfo}`;
  $("#document-summary-name").textContent = summary.filename || "Документ";
  const done = summary.status === "done";
  $("#document-summary-actions").hidden = !done;
  $("#cancel-document-summary").hidden = summaryTerminal.has(summary.status);
  $("#document-summary-card").classList.toggle("failed", ["failed", "cancelled", "interrupted"].includes(summary.status));
  if (done) {
    $("#download-document-summary-pdf").href = summary.output.pdf;
    $("#download-document-summary-md").href = summary.output.markdown;
    $("#download-document-summary-json").href = summary.output.json;
    $("#document-summary-detail").textContent = `${summary.processing_seconds} сек. · полностью локально`;
  }
}

function subscribeDocumentSummary(jobId) {
  if (state.documentSummaryEvents) state.documentSummaryEvents.close();
  const events = new EventSource(`/api/document-summaries/${jobId}/events`);
  state.documentSummaryEvents = events;
  events.addEventListener("summary", (event) => {
    const summary = JSON.parse(event.data);
    renderDocumentSummary(summary);
    if (summaryTerminal.has(summary.status)) events.close();
  });
}

function subscribe(jobId) {
  if (state.events) state.events.close();
  const events = new EventSource(`/api/jobs/${jobId}/events`);
  state.events = events;
  events.addEventListener("job", (event) => {
    const job = JSON.parse(event.data);
    state.job = job;
    renderJob(job);
    if (terminal.has(job.status)) events.close();
  });
  events.onerror = () => {
    if (state.job && !terminal.has(state.job.status)) {
      setTimeout(() => refreshJob(jobId), 1200);
    }
  };
}

async function refreshJob(jobId) {
  try {
    const response = await fetch(`/api/jobs/${jobId}`);
    if (!response.ok) return;
    const job = await response.json();
    state.job = job;
    renderJob(job);
    if (!terminal.has(job.status)) subscribe(jobId);
  } catch { /* retry happens after a future user refresh */ }
}

function renderPages(job) {
  const list = $("#page-list");
  list.innerHTML = job.pages.map((page) => `
    <button class="page-thumb ${page.page === state.selectedPage ? "active" : ""} ${page.status === "done" ? "done" : ""}"
      data-page="${page.page}" type="button" aria-label="Страница ${page.page}">
      <b>${String(page.page).padStart(2, "0")}</b>
    </button>
  `).join("");
  list.querySelectorAll("button").forEach((button) => button.addEventListener("click", () => {
    state.selectedPage = Number(button.dataset.page);
    renderJob(state.job, true);
  }));
}

function renderSelectedPage(job) {
  const page = job.pages[state.selectedPage - 1] || job.pages[0];
  if (!page) return;
  $("#page-label").textContent = `СТРАНИЦА ${String(page.page).padStart(2, "0")} / ${String(job.page_count).padStart(2, "0")}`;
  const image = $("#page-image");
  const placeholder = $("#page-placeholder");
  const stage = $("#paper-stage");
  const url = page.overlay || page.preview;
  if (url) {
    const versioned = `${url}?v=${job.revision}`;
    if (image.dataset.source !== versioned) {
      image.src = versioned;
      image.dataset.source = versioned;
    }
    image.hidden = false;
    placeholder.hidden = true;
  } else {
    image.hidden = true;
    placeholder.hidden = false;
  }
  stage.classList.toggle("scanning", ["rendering", "recognizing"].includes(page.status));
  const blocks = Number(page.blocks || 0);
  $("#block-count").textContent = pluralBlocks(blocks);
  const textArea = $("#recognized-text");
  if (page.text) {
    textArea.innerHTML = page.text.split(/\n{2,}/).filter(Boolean).map((part, index) => {
      const label = part.includes("|") ? "table" : (index === 0 ? "doc_title" : "text");
      return `<div class="content-block" data-label="${label}">${escapeHtml(part)}</div>`;
    }).join("");
  } else {
    textArea.innerHTML = '<div class="text-skeleton"><i></i><i></i><i></i><i></i><i></i></div>';
  }
}

function setViewMode(mode) {
  state.viewMode = mode === "width" ? "width" : "fit";
  const stage = $("#paper-stage");
  stage.classList.toggle("view-width", state.viewMode === "width");
  $("#view-fit").classList.toggle("active", state.viewMode === "fit");
  $("#view-width").classList.toggle("active", state.viewMode === "width");
  stage.scrollTop = 0;
  stage.scrollLeft = 0;
}

function renderJob(job, force = false) {
  if (!force && job.revision === state.renderedRevision) return;
  state.renderedRevision = job.revision;
  $("#job-name").textContent = job.filename;
  $("#job-index").textContent = `${job.page_count} СТР.`;
  $("#stage").textContent = job.stage;
  const progress = Number(job.progress || 0);
  $("#progress-value").textContent = Math.round(progress);
  $("#progress-bar").style.width = `${progress}%`;

  const activePage = Math.max(1, Number(job.current_page || 1));
  const selected = job.pages[state.selectedPage - 1];
  if (!force && (!selected || (!selected.preview && activePage !== state.selectedPage))) {
    state.selectedPage = activePage;
  }
  renderPages(job);
  renderSelectedPage(job);

  const done = job.status === "done";
  $("#result-card").hidden = !done;
  $("#error-card").hidden = !["failed", "cancelled", "interrupted"].includes(job.status);
  $("#cancel-job").hidden = terminal.has(job.status);
  if (done) {
    $("#download-pdf").href = job.output.pdf;
    $("#download-md").href = job.output.markdown;
    $("#download-json").href = job.output.json;
    $("#download-docx").href = job.output.docx || `/api/jobs/${job.id}/download/docx`;
    $("#result-stats").textContent = `${job.page_count} стр. · ${formatBytes(job.size)} · ${job.processing_seconds} сек. · текстовый слой ${job.font_embedded ? "с Unicode-шрифтом" : "добавлен"}`;
    restoreOrStartSummary(job.id, Boolean(job.settings && job.settings.summary));
  }
  if (["failed", "cancelled", "interrupted"].includes(job.status)) {
    $("#error-text").textContent = job.error || (job.status === "cancelled" ? "Задание отменено пользователем." : job.stage);
  }
}

function newJob() {
  if (state.events) state.events.close();
  if (state.summaryEvents) state.summaryEvents.close();
  state.job = null;
  state.renderedRevision = -1;
  state.summary = null;
  state.summaryLoadedFor = null;
  $("#workspace").hidden = true;
  $("#landing").hidden = false;
  $("#result-card").hidden = true;
  $("#error-card").hidden = true;
  window.history.replaceState({}, "", "/");
  resetUploader();
}

function newDocumentSummary() {
  if (state.documentSummaryEvents) state.documentSummaryEvents.close();
  state.documentSummary = null;
  $("#document-summary-workspace").hidden = true;
  $("#document-summary-actions").hidden = true;
  $("#landing").hidden = false;
  window.history.replaceState({}, "", "/");
  setServiceMode("summary");
}

async function restoreFromUrl() {
  const summaryId = new URLSearchParams(location.search).get("summary");
  if (summaryId) {
    try {
      const response = await fetch(`/api/document-summaries/${summaryId}`);
      if (response.ok) openDocumentSummary(await response.json());
    } catch { /* landing remains usable */ }
    return;
  }
  const jobId = new URLSearchParams(location.search).get("job");
  if (!jobId) return;
  try {
    const response = await fetch(`/api/jobs/${jobId}`);
    if (!response.ok) return;
    openJob(await response.json());
  } catch { /* landing remains usable */ }
}

$("#choose-file").addEventListener("click", (event) => { event.stopPropagation(); $("#file-input").click(); });
$("#dropzone").addEventListener("click", () => $("#file-input").click());
$("#dropzone").addEventListener("keydown", (event) => {
  if (["Enter", " "].includes(event.key)) { event.preventDefault(); $("#file-input").click(); }
});
$("#file-input").addEventListener("change", (event) => upload(event.target.files[0]));
for (const eventName of ["dragenter", "dragover"]) {
  $("#dropzone").addEventListener(eventName, (event) => { event.preventDefault(); $("#dropzone").classList.add("drag"); });
}
for (const eventName of ["dragleave", "drop"]) {
  $("#dropzone").addEventListener(eventName, (event) => { event.preventDefault(); $("#dropzone").classList.remove("drag"); });
}
$("#dropzone").addEventListener("drop", (event) => upload(event.dataTransfer.files[0]));
$("#settings-toggle").addEventListener("click", () => {
  const panel = $("#settings-panel");
  panel.hidden = !panel.hidden;
  $("#settings-toggle").setAttribute("aria-expanded", String(!panel.hidden));
  $("#settings-toggle span").textContent = panel.hidden ? "＋" : "−";
});
$("#new-job").addEventListener("click", newJob);
$("#new-document-summary").addEventListener("click", newDocumentSummary);
$("#mode-ocr").addEventListener("click", () => setServiceMode("ocr"));
$("#mode-summary").addEventListener("click", () => setServiceMode("summary"));
$("#view-fit").addEventListener("click", () => setViewMode("fit"));
$("#view-width").addEventListener("click", () => setViewMode("width"));
$("#cancel-job").addEventListener("click", async () => {
  if (!state.job) return;
  await fetch(`/api/jobs/${state.job.id}/cancel`, { method: "POST" });
});
$("#start-summary").addEventListener("click", startSummary);
$("#cancel-summary").addEventListener("click", async () => {
  if (!state.job) return;
  await fetch(`/api/jobs/${state.job.id}/summary/cancel`, { method: "POST" });
});
$("#cancel-document-summary").addEventListener("click", async () => {
  if (!state.documentSummary) return;
  await fetch(`/api/document-summaries/${state.documentSummary.ocr_job_id}/cancel`, { method: "POST" });
});

checkSystem();
setViewMode("fit");
setServiceMode("ocr");
restoreFromUrl();
