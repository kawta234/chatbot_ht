const state = {
  faqs: [],
  categories: [],
  userQuestions: [],
  editingId: null,
  pendingUserQuestionId: null,
};

const elements = {
  loginView: document.querySelector("#loginView"),
  loginForm: document.querySelector("#loginForm"),
  loginMessage: document.querySelector("#loginMessage"),
  usernameInput: document.querySelector("#usernameInput"),
  passwordInput: document.querySelector("#passwordInput"),
  loginButton: document.querySelector("#loginButton"),
  adminView: document.querySelector("#adminView"),
  adminStatus: document.querySelector("#adminStatus"),
  logoutButton: document.querySelector("#logoutButton"),
  userQuestionCount: document.querySelector("#userQuestionCount"),
  userQuestionList: document.querySelector("#userQuestionList"),
  refreshQuestionsButton: document.querySelector("#refreshQuestionsButton"),
  faqCount: document.querySelector("#faqCount"),
  faqList: document.querySelector("#faqList"),
  adminSearch: document.querySelector("#adminSearch"),
  categoryFilter: document.querySelector("#categoryFilter"),
  categoryList: document.querySelector("#categoryList"),
  faqForm: document.querySelector("#faqForm"),
  faqId: document.querySelector("#faqId"),
  categoryInput: document.querySelector("#categoryInput"),
  newQuestionInput: document.querySelector("#newQuestionInput"),
  answerInput: document.querySelector("#answerInput"),
  tagsInput: document.querySelector("#tagsInput"),
  sourceInput: document.querySelector("#sourceInput"),
  formTitle: document.querySelector("#formTitle"),
  formMode: document.querySelector("#formMode"),
  saveFaqButton: document.querySelector("#saveFaqButton"),
  resetFormButton: document.querySelector("#resetFormButton"),
};

async function request(path, options = {}) {
  const headers = options.body
    ? { "Content-Type": "application/json", ...(options.headers || {}) }
    : options.headers || {};

  const response = await fetch(path, { ...options, headers });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || payload.errors?.join(" ") || "Erreur serveur.");
  }
  return payload;
}

function showAdmin() {
  elements.loginView.classList.add("hidden");
  elements.adminView.classList.remove("hidden");
  elements.adminStatus.classList.remove("hidden");
}

function showLogin(message = "Identifiez-vous pour accéder au back office.") {
  elements.adminView.classList.add("hidden");
  elements.adminStatus.classList.add("hidden");
  elements.loginView.classList.remove("hidden");
  elements.loginMessage.textContent = message;
}

function renderCategories() {
  const currentValue = elements.categoryFilter.value;
  elements.categoryFilter.innerHTML = '<option value="">Toutes les catégories</option>';
  elements.categoryList.innerHTML = "";

  state.categories.forEach((category) => {
    const option = document.createElement("option");
    option.value = category;
    option.textContent = category;
    elements.categoryFilter.append(option);

    const dataOption = document.createElement("option");
    dataOption.value = category;
    elements.categoryList.append(dataOption);
  });

  elements.categoryFilter.value = currentValue;
}

function filteredFaqs() {
  const query = elements.adminSearch.value.trim().toLowerCase();
  const category = elements.categoryFilter.value;

  return state.faqs.filter((faq) => {
    const haystack = `${faq.question || ""} ${faq.answer || ""} ${faq.tags || ""}`.toLowerCase();
    const matchesQuery = !query || haystack.includes(query);
    const matchesCategory = !category || faq.category === category;
    return matchesQuery && matchesCategory;
  });
}

function renderFaqList() {
  const faqs = filteredFaqs();
  elements.faqCount.textContent = `${faqs.length} question${faqs.length > 1 ? "s" : ""}`;
  elements.faqList.innerHTML = "";

  if (!faqs.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "Aucune question trouvée.";
    elements.faqList.append(empty);
    return;
  }

  faqs.forEach((faq) => {
    const item = document.createElement("article");
    item.className = "faq-item";

    const content = document.createElement("div");
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = faq.category || "Sans catégorie";

    const title = document.createElement("h3");
    title.textContent = faq.question;

    const answer = document.createElement("p");
    answer.textContent = faq.answer;

    content.append(badge, title, answer);

    const actions = document.createElement("div");
    actions.className = "faq-actions";

    const edit = document.createElement("button");
    edit.className = "secondary";
    edit.type = "button";
    edit.textContent = "Modifier";
    edit.addEventListener("click", () => fillForm(faq));

    const del = document.createElement("button");
    del.className = "delete";
    del.type = "button";
    del.textContent = "Supprimer";
    del.addEventListener("click", () => deleteFaq(faq.faq_id));

    actions.append(edit, del);
    item.append(content, actions);
    elements.faqList.append(item);
  });
}

function formatAskedAt(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("fr-FR", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

function renderUserQuestions() {
  const questions = state.userQuestions;
  elements.userQuestionCount.textContent = `${questions.length} question${questions.length > 1 ? "s" : ""} posée${
    questions.length > 1 ? "s" : ""
  }`;
  elements.userQuestionList.innerHTML = "";

  if (!questions.length) {
    const empty = document.createElement("p");
    empty.className = "muted empty-state";
    empty.textContent = "Aucune question utilisateur pour le moment.";
    elements.userQuestionList.append(empty);
    return;
  }

  questions.forEach((item) => {
    const needsReview = Boolean(item.needs_review || !item.found || item.translation_missing);
    const statusKind = item.translation_missing ? "translation" : item.found ? "answered" : "pending";
    const statusLabel = item.translation_missing ? "Traduction manquante" : item.found ? "Reponse trouvee" : "A ajouter";
    const card = document.createElement("article");
    card.className = `user-question-card${needsReview ? " needs-answer" : ""}`;

    const content = document.createElement("div");
    const status = document.createElement("span");
    status.className = `badge ${statusKind}`;
    status.textContent = statusLabel;

    const question = document.createElement("h3");
    question.textContent = item.question;

    const meta = document.createElement("p");
    meta.className = "question-meta";
    const score = item.score !== undefined ? `${Math.round(Number(item.score || 0) * 100)}%` : "-";
    const metaParts = [formatAskedAt(item.asked_at), `score ${score}`];
    if (item.detected_language) metaParts.push(`langue ${item.detected_language}`);
    if (item.translation_missing && item.answer_language) metaParts.push(`reponse ${item.answer_language}`);
    meta.textContent = metaParts.filter(Boolean).join(" · ");

    if (item.matched_question) {
      const match = document.createElement("p");
      match.className = "question-match";
      match.textContent = `FAQ proche: ${item.matched_question}`;
      content.append(status, question, meta, match);
    } else {
      content.append(status, question, meta);
    }

    if (Array.isArray(item.suggestions) && item.suggestions.length) {
      const suggestionLine = document.createElement("p");
      suggestionLine.className = "question-match";
      const labels = item.suggestions
        .map((suggestion) => suggestion.question)
        .filter(Boolean)
        .slice(0, 3);
      suggestionLine.textContent = `Top FAQ: ${labels.join(" | ")}`;
      content.append(suggestionLine);
    }

    const actions = document.createElement("div");
    actions.className = "question-actions";

    const create = document.createElement("button");
    create.className = "secondary";
    create.type = "button";
    create.textContent = "Créer FAQ";
    create.addEventListener("click", () => fillFormFromUserQuestion(item));

    const remove = document.createElement("button");
    remove.className = "delete";
    remove.type = "button";
    remove.textContent = "Retirer";
    remove.addEventListener("click", () => deleteUserQuestion(item.id));

    actions.append(create, remove);
    card.append(content, actions);
    elements.userQuestionList.append(card);
  });
}

function resetForm() {
  state.editingId = null;
  state.pendingUserQuestionId = null;
  elements.faqForm.reset();
  elements.faqId.value = "";
  elements.formTitle.textContent = "Nouvelle question";
  elements.formMode.textContent = "Ajout dans le fichier Excel";
  elements.saveFaqButton.textContent = "Enregistrer";
}

function fillForm(faq) {
  state.editingId = faq.faq_id;
  state.pendingUserQuestionId = null;
  elements.faqId.value = faq.faq_id || "";
  elements.categoryInput.value = faq.category || "";
  elements.newQuestionInput.value = faq.question || "";
  elements.answerInput.value = faq.answer || "";
  elements.tagsInput.value = faq.tags || "";
  elements.sourceInput.value = faq.source || "";
  elements.formTitle.textContent = "Modifier la question";
  elements.formMode.textContent = `FAQ #${faq.faq_id}`;
  elements.saveFaqButton.textContent = "Mettre à jour";
  elements.categoryInput.focus();
}

function fillFormFromUserQuestion(item) {
  state.editingId = null;
  state.pendingUserQuestionId = item.id;
  elements.faqId.value = "";
  elements.categoryInput.value = item.category || "";
  elements.newQuestionInput.value = item.question || "";
  elements.answerInput.value = "";
  elements.tagsInput.value = item.category || "";
  elements.sourceInput.value = "";
  elements.formTitle.textContent = "Ajouter depuis une question utilisateur";
  if (item.translation_missing) {
    elements.formMode.textContent = "Traduction manquante a completer";
  } else {
    elements.formMode.textContent = item.found ? "Question deja rapprochee d'une FAQ" : "Question sans reponse FAQ";
  }
  elements.saveFaqButton.textContent = "Ajouter à la FAQ";
  elements.answerInput.focus();
}

function formPayload() {
  return {
    category: elements.categoryInput.value,
    question: elements.newQuestionInput.value,
    answer: elements.answerInput.value,
    tags: elements.tagsInput.value,
    source: elements.sourceInput.value,
    language: "fr",
    document_type: "faq",
  };
}

async function loadFaqs() {
  const [faqs, categories] = await Promise.all([request("/api/faqs"), request("/api/categories")]);
  state.faqs = faqs.items;
  state.categories = categories.items;
  renderCategories();
  renderFaqList();
}

async function loadUserQuestions() {
  const payload = await request("/api/user-questions");
  state.userQuestions = payload.items;
  renderUserQuestions();
}

async function loadAdminData() {
  await Promise.all([loadFaqs(), loadUserQuestions()]);
}

async function login(event) {
  event.preventDefault();
  elements.loginButton.disabled = true;
  try {
    await request("/api/admin/login", {
      method: "POST",
      body: JSON.stringify({
        username: elements.usernameInput.value,
        password: elements.passwordInput.value,
      }),
    });
    elements.loginForm.reset();
    showAdmin();
    await loadAdminData();
  } catch (error) {
    showLogin(error.message);
    elements.passwordInput.value = "";
  } finally {
    elements.loginButton.disabled = false;
  }
}

async function logout() {
  await request("/api/admin/logout", { method: "POST", body: JSON.stringify({}) }).catch(() => {});
  state.faqs = [];
  state.categories = [];
  state.userQuestions = [];
  state.pendingUserQuestionId = null;
  resetForm();
  showLogin();
}

async function saveFaq(event) {
  event.preventDefault();
  const payload = formPayload();
  const isEdit = Boolean(state.editingId);
  const path = isEdit ? `/api/faqs/${encodeURIComponent(state.editingId)}` : "/api/faqs";
  const method = isEdit ? "PUT" : "POST";

  elements.saveFaqButton.disabled = true;
  try {
    await request(path, { method, body: JSON.stringify(payload) });
    if (state.pendingUserQuestionId) {
      await request(`/api/user-questions/${encodeURIComponent(state.pendingUserQuestionId)}`, { method: "DELETE" }).catch(() => {});
    }
    await loadAdminData();
    resetForm();
  } catch (error) {
    alert(error.message);
    if (error.message.includes("Connexion admin")) showLogin();
  } finally {
    elements.saveFaqButton.disabled = false;
  }
}

async function deleteFaq(faqId) {
  if (!confirm("Supprimer cette question de la FAQ ?")) return;
  try {
    await request(`/api/faqs/${encodeURIComponent(faqId)}`, { method: "DELETE" });
    await loadFaqs();
    if (state.editingId === faqId) resetForm();
  } catch (error) {
    alert(error.message);
    if (error.message.includes("Connexion admin")) showLogin();
  }
}

async function deleteUserQuestion(questionId) {
  try {
    await request(`/api/user-questions/${encodeURIComponent(questionId)}`, { method: "DELETE" });
    await loadUserQuestions();
    if (state.pendingUserQuestionId === questionId) resetForm();
  } catch (error) {
    alert(error.message);
    if (error.message.includes("Connexion admin")) showLogin();
  }
}

function bindEvents() {
  elements.loginForm.addEventListener("submit", login);
  elements.logoutButton.addEventListener("click", logout);
  elements.refreshQuestionsButton.addEventListener("click", loadUserQuestions);
  elements.faqForm.addEventListener("submit", saveFaq);
  elements.resetFormButton.addEventListener("click", resetForm);
  elements.adminSearch.addEventListener("input", renderFaqList);
  elements.categoryFilter.addEventListener("change", renderFaqList);
}

async function init() {
  bindEvents();
  try {
    await request("/api/admin/me");
    showAdmin();
    await loadAdminData();
  } catch {
    showLogin();
  }
}

init();
