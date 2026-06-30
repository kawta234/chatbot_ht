const fallbackMessage =
  "Je n'ai pas trouvé cette information dans la FAQ. Merci de contacter directement l'école High-Tech.";

const elements = {
  healthLine: document.querySelector("#healthLine"),
  messages: document.querySelector("#messages"),
  chatForm: document.querySelector("#chatForm"),
  questionInput: document.querySelector("#questionInput"),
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

function addMessage(role, text, missed = false) {
  const bubble = document.createElement("div");
  bubble.className = `message ${role}${missed ? " miss" : ""}`;
  bubble.textContent = text;
  elements.messages.append(bubble);
  elements.messages.scrollTop = elements.messages.scrollHeight;
}

function addSuggestions(suggestions = []) {
  if (!suggestions.length) return;

  const bubble = document.createElement("div");
  bubble.className = "message bot suggestion-message";

  const title = document.createElement("h3");
  title.textContent = "FAQ proches";

  const list = document.createElement("div");
  list.className = "suggestions-list";

  suggestions.forEach((suggestion, index) => {
    const item = document.createElement("details");
    item.className = "suggestion-card";

    const question = document.createElement("summary");
    question.textContent = `${index + 1}. ${suggestion.question}`;

    const answer = document.createElement("p");
    answer.textContent = suggestion.answer || fallbackMessage;

    item.append(question, answer);
    list.append(item);
  });

  bubble.append(title, list);
  elements.messages.append(bubble);
  elements.messages.scrollTop = elements.messages.scrollHeight;
}

async function loadHealth() {
  const health = await request("/api/health");
  elements.healthLine.textContent = `${health.faq_count} questions chargées`;
}

async function submitQuestion(event) {
  event.preventDefault();
  const question = elements.questionInput.value.trim();
  if (!question) return;

  addMessage("user", question);
  elements.questionInput.value = "";

  try {
    const result = await request("/api/chat", {
      method: "POST",
      body: JSON.stringify({ question }),
    });
    const suggestions = result.suggestions || [];
    const answerText = result.answer || (!result.found && !suggestions.length ? fallbackMessage : "");
    if (answerText) {
      addMessage("bot", answerText, !result.found);
    }
    addSuggestions(suggestions);
  } catch (error) {
    addMessage("bot", error.message, true);
  }
}

async function init() {
  elements.chatForm.addEventListener("submit", submitQuestion);
  addMessage("bot", "Bonjour, posez votre question sur l'école High-Tech.");
  try {
    await loadHealth();
  } catch (error) {
    elements.healthLine.textContent = "FAQ indisponible";
    addMessage("bot", error.message, true);
  }
}

init();
