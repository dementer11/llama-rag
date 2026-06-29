const state = {
  selectedFiles: [],
};

const fileInput = document.querySelector("#fileInput");
const uploadButton = document.querySelector("#uploadButton");
const uploadStatus = document.querySelector("#uploadStatus");
const documentsList = document.querySelector("#documentsList");
const refreshButton = document.querySelector("#refreshButton");
const questionInput = document.querySelector("#questionInput");
const askButton = document.querySelector("#askButton");
const searchButton = document.querySelector("#searchButton");
const answerBox = document.querySelector("#answerBox");
const sourcesList = document.querySelector("#sourcesList");
const healthLine = document.querySelector("#healthLine");
const llmToggle = document.querySelector("#llmToggle");

fileInput.addEventListener("change", () => {
  state.selectedFiles = Array.from(fileInput.files || []);
  uploadStatus.textContent = state.selectedFiles.length
    ? `${state.selectedFiles.length} файл(ов) выбрано`
    : "";
});

uploadButton.addEventListener("click", uploadDocuments);
refreshButton.addEventListener("click", loadDocuments);
askButton.addEventListener("click", ask);
searchButton.addEventListener("click", searchOnly);

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return response.json();
}

async function loadHealth() {
  try {
    const health = await api("/api/health");
    healthLine.textContent = `Индекс: ${health.vector_backend}; embeddings: ${health.embedding_model}; LLM: ${
      health.llm_enabled ? "включена" : "выключена"
    }`;
  } catch (error) {
    healthLine.textContent = "Сервис недоступен";
  }
}

async function loadDocuments() {
  documentsList.innerHTML = `<div class="empty">Загрузка...</div>`;
  try {
    const data = await api("/api/documents");
    if (!data.documents.length) {
      documentsList.innerHTML = `<div class="empty">Документов пока нет.</div>`;
      return;
    }
    documentsList.innerHTML = data.documents.map(renderDocument).join("");
  } catch (error) {
    documentsList.innerHTML = `<div class="empty">Не удалось загрузить список.</div>`;
  }
}

function renderDocument(doc) {
  const sizeMb = (doc.size_bytes / 1024 / 1024).toFixed(2);
  const statusClass = doc.status === "error" ? "status error" : "status";
  const title = escapeHtml(doc.filename);
  return `
    <div class="document-item">
      <div>
        <div class="document-name">${title}</div>
        <div class="document-meta">${sizeMb} MB · ${doc.chunk_count} фрагм.</div>
      </div>
      <span class="${statusClass}">${escapeHtml(doc.status)}</span>
    </div>
  `;
}

async function uploadDocuments() {
  if (!state.selectedFiles.length) {
    uploadStatus.textContent = "Сначала выберите файлы.";
    return;
  }
  const form = new FormData();
  for (const file of state.selectedFiles) {
    form.append("files", file);
  }
  uploadButton.disabled = true;
  uploadStatus.textContent = "Индексация...";
  try {
    await api("/api/documents", { method: "POST", body: form });
    uploadStatus.textContent = "Готово.";
    fileInput.value = "";
    state.selectedFiles = [];
    await loadDocuments();
  } catch (error) {
    uploadStatus.textContent = "Ошибка индексации.";
  } finally {
    uploadButton.disabled = false;
  }
}

async function ask() {
  const question = questionInput.value.trim();
  if (!question) return;
  answerBox.textContent = "Думаю...";
  sourcesList.innerHTML = "";
  try {
    const data = await api("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, top_k: 6, use_llm: llmToggle.checked }),
    });
    answerBox.textContent = data.answer;
    renderSources(data.chunks);
  } catch (error) {
    answerBox.textContent = "Не удалось получить ответ.";
  }
}

async function searchOnly() {
  const query = questionInput.value.trim();
  if (!query) return;
  answerBox.textContent = "Показываю найденные фрагменты без генерации ответа.";
  try {
    const data = await api("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, top_k: 10 }),
    });
    renderSources(data.chunks);
  } catch (error) {
    answerBox.textContent = "Поиск не сработал.";
  }
}

function renderSources(chunks) {
  if (!chunks.length) {
    sourcesList.innerHTML = `<div class="empty">Фрагменты не найдены.</div>`;
    return;
  }
  sourcesList.innerHTML = chunks.map((chunk, index) => {
    const meta = sourceMeta(chunk);
    const score = typeof chunk.score === "number" ? chunk.score.toFixed(3) : "";
    return `
      <div class="source-item">
        <div class="source-head">
          <span>[${index + 1}] ${escapeHtml(meta)}</span>
          <span>${score}</span>
        </div>
        <div class="source-text">${escapeHtml(chunk.text)}</div>
      </div>
    `;
  }).join("");
}

function sourceMeta(chunk) {
  const parts = [chunk.filename || "document"];
  if (chunk.metadata?.page) parts.push(`стр. ${chunk.metadata.page}`);
  if (chunk.metadata?.slide) parts.push(`слайд ${chunk.metadata.slide}`);
  return parts.join(", ");
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

loadHealth();
loadDocuments();
