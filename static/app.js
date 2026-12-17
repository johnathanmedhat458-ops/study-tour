const STORAGE_KEY = "study_tour_sessions_v1";
const THEME_KEY = "study_tour_theme_v1";
const GOOGLE_USER_KEY = "study_tour_google_user_v1";
const MAX_PDF_MB = 200;
const QUESTION_COUNTS = [6, 10, 15, 20, 25, 30];
const DIFFICULTY_LEVELS = [
  { id: "easy", label: "سهل" },
  { id: "medium", label: "متوسط" },
  { id: "hard", label: "صعب" },
];

const GOOGLE_CLIENT_ID = (
  document.body.getAttribute("data-google-client-id") || ""
).trim();

const BASE_PATH = (() => {
  const attr = (document.body.getAttribute("data-base-path") || "").trim();
  if (attr) return attr.replace(/\/+$/, "");
  return window.location.pathname.startsWith("/app") ? "/app" : "";
})();

function apiUrl(path) {
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  return `${BASE_PATH}${cleanPath}`;
}

const navDrawer = document.getElementById("nav-drawer");
const drawerBackdrop = document.getElementById("drawer-backdrop");
const menuToggleBtn = document.getElementById("menu-toggle-btn");
const closeDrawerBtn = document.getElementById("close-drawer-btn");

const drawerTabs = document.querySelectorAll(".drawer-tab");
const tabHistory = document.getElementById("tab-history");
const tabSettings = document.getElementById("tab-settings");
const syncStatusEl = document.getElementById("sync-status");

const themeDarkBtn = document.getElementById("theme-dark-btn");
const themeLightBtn = document.getElementById("theme-light-btn");

const googleAccountCard = document.getElementById("google-account-card");
const googleAvatar = document.getElementById("google-avatar");
const googleUserName = document.getElementById("google-user-name");
const googleUserEmail = document.getElementById("google-user-email");
const googleSignoutBtn = document.getElementById("google-signout-btn");
const googleSigninContainer = document.getElementById(
  "google-signin-container",
);
const googleConfigNote = document.getElementById("google-config-note");

const headerGoogleSignin = document.getElementById("header-google-signin");
const headerGoogleUser = document.getElementById("header-google-user");
const headerGoogleAvatar = document.getElementById("header-google-avatar");
const headerGoogleName = document.getElementById("header-google-name");
const headerGoogleSignoutBtn = document.getElementById(
  "header-google-signout-btn",
);

const chatForm = document.getElementById("chat-form");
const messageInput = document.getElementById("message-input");
const sendBtn = document.getElementById("send-btn");
const messagesEl = document.getElementById("messages");
const typingIndicator = document.getElementById("typing-indicator");
const topicInput = document.getElementById("topic-input");
const chatTitle = document.getElementById("chat-title");
const newChatBtn = document.getElementById("new-chat-btn");
const historyList = document.getElementById("history-list");
const pdfInput = document.getElementById("pdf-input");
const pdfStatus = document.getElementById("pdf-status");
const imagesInput = document.getElementById("images-input");
const imagesStatus = document.getElementById("images-status");
const quizChip = document.getElementById("quiz-chip");

let sessions = [];
let activeSessionId = null;
let currentTheme = "dark";
let googleUser = null;
let syncTimer = null;
let lastQuizSettings = {
  numQuestions: 6,
  difficulty: "medium",
};

function openDrawer() {
  if (navDrawer) navDrawer.classList.add("open");
  if (drawerBackdrop) drawerBackdrop.classList.remove("hidden");
}

function closeDrawer() {
  if (navDrawer) navDrawer.classList.remove("open");
  if (drawerBackdrop) drawerBackdrop.classList.add("hidden");
}

function switchDrawerTab(tabName) {
  drawerTabs.forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-tab") === tabName);
  });
  if (tabHistory) tabHistory.classList.toggle("hidden", tabName !== "history");
  if (tabSettings)
    tabSettings.classList.toggle("hidden", tabName !== "settings");
}

function applyTheme(theme) {
  currentTheme = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", currentTheme);
  if (themeDarkBtn)
    themeDarkBtn.classList.toggle("active", currentTheme === "dark");
  if (themeLightBtn)
    themeLightBtn.classList.toggle("active", currentTheme === "light");
  try {
    localStorage.setItem(THEME_KEY, currentTheme);
  } catch (e) {}
  scheduleCloudSync();
}

function loadSavedTheme() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "light" || saved === "dark") {
      currentTheme = saved;
    }
  } catch (e) {}
  document.documentElement.setAttribute("data-theme", currentTheme);
  if (themeDarkBtn)
    themeDarkBtn.classList.toggle("active", currentTheme === "dark");
  if (themeLightBtn)
    themeLightBtn.classList.toggle("active", currentTheme === "light");
}

function createDefaultSession() {
  return {
    id: "sess_" + Date.now() + "_" + Math.random().toString(36).slice(2, 6),
    title: "جلسة مذاكرة جديدة",
    topic: "",
    pdfName: "",
    messages: [
      {
        role: "ai",
        text: "أهلًا بك! ارفع ملف PDF أو صور ملخصاتك ثم اكتب سؤالك أو اضغط على (كويز تفاعلي) لبدء الجولة.",
      },
    ],
  };
}

function saveLocalSessions() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(sessions));
  } catch (e) {
    console.warn("تعذر حفظ الجلسات محلياً:", e);
  }
}

async function syncHistoryToCloud() {
  if (!googleUser || !googleUser.id) {
    if (syncStatusEl) {
      syncStatusEl.textContent = "غير متصل بحساب جوجل (حفظ محلي)";
    }
    return;
  }
  if (syncStatusEl) {
    syncStatusEl.textContent = "جاري مزامنة الهيستوري مع حساب جوجل...";
  }
  try {
    const res = await fetch(apiUrl("/api/sync/history"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_id: googleUser.id,
        sessions,
        theme: currentTheme,
      }),
    });
    const data = await res.json();
    if (res.ok && data.ok) {
      if (syncStatusEl) {
        syncStatusEl.textContent = `تمت المزامنة مع حساب ${googleUser.email || googleUser.name}`;
      }
    } else if (syncStatusEl) {
      syncStatusEl.textContent = "تعذر المزامنة السحابية، تم الحفظ محلياً";
    }
  } catch (e) {
    if (syncStatusEl) {
      syncStatusEl.textContent = "تعذر الاتصال للمزامنة، تم الحفظ محلياً";
    }
  }
}

function scheduleCloudSync() {
  saveLocalSessions();
  if (!googleUser || !googleUser.id) return;
  if (syncTimer) clearTimeout(syncTimer);
  syncTimer = setTimeout(syncHistoryToCloud, 450);
}

function persistSessions() {
  saveLocalSessions();
  scheduleCloudSync();
}

function loadLocalSessions() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) {
        sessions = parsed;
        activeSessionId = sessions[0].id;
        return;
      }
    }
  } catch (e) {}
  const initial = createDefaultSession();
  sessions = [initial];
  activeSessionId = initial.id;
  saveLocalSessions();
}

function renderGoogleAccountUI() {
  if (googleUser && googleUser.id) {
    if (googleAccountCard) googleAccountCard.classList.remove("hidden");
    if (googleUserName)
      googleUserName.textContent = googleUser.name || "حساب جوجل";
    if (googleUserEmail) googleUserEmail.textContent = googleUser.email || "";
    if (googleAvatar) {
      if (googleUser.picture) {
        googleAvatar.src = googleUser.picture;
        googleAvatar.classList.remove("hidden");
      } else {
        googleAvatar.classList.add("hidden");
      }
    }
    if (googleSigninContainer) googleSigninContainer.classList.add("hidden");

    if (headerGoogleUser) headerGoogleUser.classList.remove("hidden");
    if (headerGoogleName) {
      headerGoogleName.textContent =
        googleUser.name || googleUser.email || "حساب جوجل";
    }
    if (headerGoogleAvatar) {
      if (googleUser.picture) {
        headerGoogleAvatar.src = googleUser.picture;
        headerGoogleAvatar.classList.remove("hidden");
      } else {
        headerGoogleAvatar.classList.add("hidden");
      }
    }
    if (headerGoogleSignin) headerGoogleSignin.classList.add("hidden");

    if (syncStatusEl) {
      syncStatusEl.textContent = `متصل بحساب ${googleUser.email || googleUser.name} (مزامنة مفعّلة)`;
    }
  } else {
    if (googleAccountCard) googleAccountCard.classList.add("hidden");
    if (googleSigninContainer) googleSigninContainer.classList.remove("hidden");

    if (headerGoogleUser) headerGoogleUser.classList.add("hidden");
    if (headerGoogleSignin) headerGoogleSignin.classList.remove("hidden");

    if (syncStatusEl) {
      syncStatusEl.textContent = "غير متصل بحساب جوجل (حفظ محلي)";
    }
  }
}

async function handleGoogleCredentialResponse(response) {
  try {
    const res = await fetch(apiUrl("/api/auth/google"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ credential: response.credential }),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      appendMessageEl("ai", data.error || "تعذر تسجيل الدخول بحساب جوجل.");
      return;
    }

    googleUser = data.user;
    try {
      localStorage.setItem(GOOGLE_USER_KEY, JSON.stringify(googleUser));
    } catch (e) {}

    if (Array.isArray(data.sessions) && data.sessions.length > 0) {
      sessions = data.sessions;
      activeSessionId = sessions[0].id;
      saveLocalSessions();
    } else {
      await syncHistoryToCloud();
    }

    if (data.theme === "light" || data.theme === "dark") {
      applyTheme(data.theme);
    }

    renderGoogleAccountUI();
    renderAll();
  } catch (e) {
    appendMessageEl("ai", "حدث خطأ أثناء الاتصال بخدمة تسجيل دخول جوجل.");
  }
}

function initGoogleSignIn() {
  if (!GOOGLE_CLIENT_ID) {
    if (googleConfigNote) {
      googleConfigNote.textContent =
        "أضف GOOGLE_CLIENT_ID في ملف .env لتفعيل زر الدخول بحساب جوجل.";
    }
    return;
  }

  let attempts = 0;
  const timer = setInterval(() => {
    attempts += 1;
    if (window.google && window.google.accounts && window.google.accounts.id) {
      clearInterval(timer);
      window.google.accounts.id.initialize({
        client_id: GOOGLE_CLIENT_ID,
        callback: handleGoogleCredentialResponse,
      });

      if (googleSigninContainer) {
        googleSigninContainer.innerHTML = "";
        window.google.accounts.id.renderButton(googleSigninContainer, {
          theme: currentTheme === "light" ? "outline" : "filled_black",
          size: "large",
          text: "signin_with",
          shape: "pill",
        });
      }

      if (headerGoogleSignin) {
        headerGoogleSignin.innerHTML = "";
        window.google.accounts.id.renderButton(headerGoogleSignin, {
          theme: currentTheme === "light" ? "outline" : "filled_black",
          size: "medium",
          text: "signin_with",
          shape: "pill",
        });
      }

      if (googleConfigNote) {
        googleConfigNote.textContent =
          "يتم ربط سجل الجلسات (History) بحسابك تلقائياً.";
      }
    } else if (attempts >= 40) {
      clearInterval(timer);
    }
  }, 150);
}

async function restoreGoogleSessionIfPresent() {
  try {
    const rawUser = localStorage.getItem(GOOGLE_USER_KEY);
    if (!rawUser) return;
    const parsedUser = JSON.parse(rawUser);
    if (!parsedUser || !parsedUser.id) return;
    googleUser = parsedUser;

    const res = await fetch(
      apiUrl(`/api/sync/history?user_id=${encodeURIComponent(googleUser.id)}`),
    );
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.sessions) && data.sessions.length > 0) {
        sessions = data.sessions;
        activeSessionId = sessions[0].id;
        saveLocalSessions();
      }
      if (data.theme === "light" || data.theme === "dark") {
        applyTheme(data.theme);
      }
    }
  } catch (e) {}
  renderGoogleAccountUI();
}

function signOutGoogle() {
  googleUser = null;
  try {
    localStorage.removeItem(GOOGLE_USER_KEY);
  } catch (e) {}
  if (window.google && window.google.accounts && window.google.accounts.id) {
    window.google.accounts.id.disableAutoSelect();
  }
  renderGoogleAccountUI();
  initGoogleSignIn();
}

function getActiveSession() {
  return sessions.find((s) => s.id === activeSessionId) || sessions[0];
}

function appendMessageEl(role, text) {
  if (!messagesEl) return;
  const div = document.createElement("div");
  div.className = `msg ${role === "user" ? "user" : "ai"}`;
  div.textContent = text;
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function updatePdfStatus() {
  if (!pdfStatus) return;
  const sess = getActiveSession();
  const file = pdfInput && pdfInput.files && pdfInput.files[0];

  if (file) {
    const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
    pdfStatus.textContent = `الملف المحدد: ${file.name} (${sizeMb} MB)`;
  } else if (sess && sess.pdfName) {
    pdfStatus.textContent = `ملف سابق: ${sess.pdfName} (أعد رفعه لإرساله للسيرفر)`;
  } else {
    pdfStatus.textContent = "لم يتم اختيار ملف PDF بعد";
  }
}

function updateImagesStatus() {
  if (!imagesStatus) return;
  const files =
    imagesInput && imagesInput.files ? Array.from(imagesInput.files) : [];
  if (files.length === 0) {
    imagesStatus.textContent = "لم يتم اختيار صور بعد";
    return;
  }
  const names = files
    .slice(0, 2)
    .map((f) => f.name)
    .join("، ");
  const extra = files.length > 2 ? ` (+${files.length - 2})` : "";
  imagesStatus.textContent = `الصور المحددة (${files.length}): ${names}${extra}`;
}

function renderHistory() {
  if (!historyList) return;
  historyList.innerHTML = "";
  sessions.forEach((sess) => {
    const item = document.createElement("div");
    item.className = `history-item ${sess.id === activeSessionId ? "active" : ""}`;

    const meta = document.createElement("div");
    meta.className = "history-meta";

    const title = document.createElement("div");
    title.className = "history-title";
    title.textContent = sess.title || "جلسة مذاكرة";

    const sub = document.createElement("div");
    sub.className = "history-sub";
    sub.textContent = sess.pdfName ? `PDF: ${sess.pdfName}` : "بدون ملف PDF";

    meta.appendChild(title);
    meta.appendChild(sub);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "delete-btn";
    delBtn.title = "حذف الجلسة";
    delBtn.textContent = "×";

    delBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      sessions = sessions.filter((s) => s.id !== sess.id);
      if (sessions.length === 0) {
        const fresh = createDefaultSession();
        sessions = [fresh];
      }
      if (activeSessionId === sess.id) {
        activeSessionId = sessions[0].id;
      }
      persistSessions();
      renderAll();
    });

    item.addEventListener("click", () => {
      activeSessionId = sess.id;
      renderAll();
      closeDrawer();
    });

    item.appendChild(meta);
    item.appendChild(delBtn);
    historyList.appendChild(item);
  });
}

function renderMessages() {
  if (!messagesEl) return;
  const sess = getActiveSession();
  messagesEl.innerHTML = "";
  (sess.messages || []).forEach((m) => appendMessageEl(m.role, m.text));
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function renderAll() {
  const sess = getActiveSession();
  if (chatTitle) chatTitle.textContent = sess.title || "جلسة مذاكرة جديدة";
  if (topicInput) topicInput.value = sess.topic || "";
  if (pdfInput) pdfInput.value = "";
  if (imagesInput) imagesInput.value = "";
  updatePdfStatus();
  updateImagesStatus();
  renderHistory();
  renderMessages();
}

function getAvailableSources() {
  const sess = getActiveSession();
  const sources = [];
  const file = pdfInput && pdfInput.files && pdfInput.files[0];
  const imgFiles =
    imagesInput && imagesInput.files ? Array.from(imagesInput.files) : [];

  if (file) {
    sources.push({
      id: `pdf:${file.name}`,
      name: file.name,
      type: "PDF",
      selectable: true,
    });
  } else if (sess && sess.pdfName) {
    sources.push({
      id: `cached_pdf:${sess.pdfName}`,
      name: `${sess.pdfName} (أعد رفعه من شريط PDF لتضمينه)`,
      type: "PDF سابق",
      selectable: false,
    });
  }

  imgFiles.forEach((img, idx) => {
    sources.push({
      id: `img:${idx}:${img.name}`,
      name: img.name,
      type: "صورة ملخص",
      selectable: true,
    });
  });

  return sources;
}

async function requestQuizWithConfig({
  numQuestions,
  difficulty,
  selectedSourceIds,
}) {
  const file = pdfInput && pdfInput.files && pdfInput.files[0];
  const imgFiles =
    imagesInput && imagesInput.files ? Array.from(imagesInput.files) : [];

  if (file && file.size > MAX_PDF_MB * 1024 * 1024) {
    return { error: `حجم الملف يتجاوز ${MAX_PDF_MB} MB.` };
  }

  const formData = new FormData();
  formData.append("topic", topicInput ? topicInput.value.trim() : "");
  formData.append("num_questions", String(numQuestions || 6));
  formData.append("difficulty", difficulty || "medium");
  formData.append("selected_sources", (selectedSourceIds || []).join("||"));
  formData.append(
    "nonce",
    `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
  );

  if (file) {
    formData.append("pdf", file);
  }
  imgFiles.forEach((imgFile) => {
    formData.append("images", imgFile);
  });

  try {
    const res = await fetch(apiUrl("/api/quiz"), {
      method: "POST",
      body: formData,
    });
    const data = await res.json();

    if (!res.ok || data.error) {
      return { error: data.error || "تعذر إنشاء الكويز التفاعلي." };
    }

    return {
      questions: data.questions || [],
      language: data.language || "ar",
    };
  } catch (err) {
    return { error: "حدث خطأ في الاتصال أثناء إنشاء الكويز." };
  }
}

function openQuizSetupModal() {
  const existingOverlay = document.getElementById("quiz-overlay");
  if (existingOverlay) {
    existingOverlay.remove();
  }

  let selectedCount = lastQuizSettings.numQuestions;
  let selectedDifficulty = lastQuizSettings.difficulty;
  const availableSources = getAvailableSources();
  const selectableIds = availableSources
    .filter((s) => s.selectable)
    .map((s) => s.id);
  const checkedIds = new Set(selectableIds);

  const overlay = document.createElement("div");
  overlay.id = "quiz-overlay";
  overlay.className = "quiz-overlay";

  const card = document.createElement("div");
  card.className = "quiz-card";
  card.dir = "rtl";
  card.style.textAlign = "right";
  overlay.appendChild(card);
  document.body.appendChild(overlay);

  function closeSetup() {
    document.removeEventListener("keydown", handleEsc);
    overlay.remove();
  }

  function handleEsc(e) {
    if (e.key === "Escape") {
      closeSetup();
    }
  }

  document.addEventListener("keydown", handleEsc);
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) {
      closeSetup();
    }
  });

  const sourcesHtml =
    availableSources.length > 0
      ? availableSources
          .map((src) => {
            const isChecked = checkedIds.has(src.id);
            return `
            <label class="quiz-source-item">
              <input
                type="checkbox"
                class="quiz-src-checkbox"
                value="${src.id}"
                ${isChecked ? "checked" : ""}
                ${src.selectable ? "" : "disabled"}
              />
              <span>${src.name}</span>
              <span class="quiz-source-badge">${src.type}</span>
            </label>
          `;
          })
          .join("")
      : `<div class="quiz-settings-hint">لا توجد ملفات أو صور مرفوعة حالياً؛ سيتم الاعتماد على تركيز الجلسة إن وُجد.</div>`;

  card.innerHTML = `
    <div class="quiz-header">
      <span>إعدادات الكويز التفاعلي</span>
      <div class="quiz-header-right">
        <button type="button" class="quiz-exit-btn" id="quiz-setup-exit-btn">Exit ✕</button>
      </div>
    </div>

    <div class="quiz-settings-section">
      <div class="quiz-settings-label">عدد الأسئلة</div>
      <div class="quiz-pills-grid" id="quiz-count-pills">
        ${QUESTION_COUNTS.map(
          (cnt) =>
            `<button type="button" class="quiz-pill-btn ${cnt === selectedCount ? "active" : ""}" data-count="${cnt}">${cnt}</button>`,
        ).join("")}
      </div>
    </div>

    <div class="quiz-settings-section">
      <div class="quiz-settings-label">صعوبة الكويز</div>
      <div class="quiz-pills-grid" id="quiz-diff-pills">
        ${DIFFICULTY_LEVELS.map(
          (lvl) =>
            `<button type="button" class="quiz-pill-btn ${lvl.id === selectedDifficulty ? "active" : ""}" data-diff="${lvl.id}">${lvl.label}</button>`,
        ).join("")}
      </div>
    </div>

    <div class="quiz-settings-section">
      <div class="quiz-settings-label">اختر المصدر (الملفات والصور المرفوعة)</div>
      <div class="quiz-sources-list">${sourcesHtml}</div>
    </div>

    <div class="quiz-actions">
      <button type="button" class="quiz-next-btn" id="start-configured-quiz-btn">بدء الكويز</button>
    </div>
  `;

  card
    .querySelector("#quiz-setup-exit-btn")
    .addEventListener("click", closeSetup);

  card.querySelectorAll("#quiz-count-pills .quiz-pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      selectedCount = Number(btn.getAttribute("data-count"));
      card
        .querySelectorAll("#quiz-count-pills .quiz-pill-btn")
        .forEach((el) => {
          el.classList.toggle("active", el === btn);
        });
    });
  });

  card.querySelectorAll("#quiz-diff-pills .quiz-pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      selectedDifficulty = btn.getAttribute("data-diff");
      card.querySelectorAll("#quiz-diff-pills .quiz-pill-btn").forEach((el) => {
        el.classList.toggle("active", el === btn);
      });
    });
  });

  const startBtn = card.querySelector("#start-configured-quiz-btn");
  startBtn.addEventListener("click", async () => {
    const chosenSources = Array.from(
      card.querySelectorAll(".quiz-src-checkbox:checked"),
    ).map((cb) => cb.value);

    lastQuizSettings = {
      numQuestions: selectedCount,
      difficulty: selectedDifficulty,
    };

    startBtn.disabled = true;
    startBtn.textContent = "جاري تجهيز الأسئلة...";

    const result = await requestQuizWithConfig({
      numQuestions: selectedCount,
      difficulty: selectedDifficulty,
      selectedSourceIds: chosenSources,
    });

    if (result.error) {
      closeSetup();
      const sess = getActiveSession();
      sess.messages.push({ role: "ai", text: result.error });
      appendMessageEl("ai", result.error);
      persistSessions();
      return;
    }

    closeSetup();
    renderInteractiveQuiz(result.questions, result.language, {
      numQuestions: selectedCount,
      difficulty: selectedDifficulty,
      selectedSourceIds: chosenSources,
    });
  });
}

function renderInteractiveQuiz(questions, lang = "ar", activeConfig = null) {
  if (!Array.isArray(questions) || questions.length === 0) {
    appendMessageEl("ai", "لم يتم استلام أسئلة صالحة للكويز.");
    return;
  }

  const configToReuse = activeConfig || {
    numQuestions: questions.length,
    difficulty: lastQuizSettings.difficulty,
    selectedSourceIds: getAvailableSources()
      .filter((s) => s.selectable)
      .map((s) => s.id),
  };

  const existingOverlay = document.getElementById("quiz-overlay");
  if (existingOverlay) {
    existingOverlay.remove();
  }

  const isEn = lang === "en";
  let currentIndex = 0;
  let selectedIndex = null;
  let score = 0;

  const overlay = document.createElement("div");
  overlay.id = "quiz-overlay";
  overlay.className = "quiz-overlay";

  const card = document.createElement("div");
  card.className = "quiz-card";
  card.dir = isEn ? "ltr" : "rtl";
  card.style.textAlign = isEn ? "left" : "right";
  overlay.appendChild(card);
  document.body.appendChild(overlay);

  function closeQuiz() {
    document.removeEventListener("keydown", handleEsc);
    overlay.remove();
  }

  function handleEsc(e) {
    if (e.key === "Escape") {
      closeQuiz();
    }
  }

  document.addEventListener("keydown", handleEsc);

  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) {
      closeQuiz();
    }
  });

  function drawQuestion() {
    selectedIndex = null;
    const q = questions[currentIndex];

    const stepLabel = isEn
      ? `Question ${currentIndex + 1} of ${questions.length}`
      : `السؤال ${currentIndex + 1} من ${questions.length}`;
    const scoreLabel = isEn ? `Score: ${score}` : `الدرجة: ${score}`;
    const submitLabel = "Submit";

    card.innerHTML = `
      <div class="quiz-header">
        <span>${stepLabel}</span>
        <div class="quiz-header-right">
          <span>${scoreLabel}</span>
          <button type="button" class="quiz-exit-btn" id="quiz-exit-btn">Exit ✕</button>
        </div>
      </div>
      <div class="quiz-question">${q.question || ""}</div>
      <div class="quiz-options"></div>
      <div class="quiz-actions">
        <button type="button" class="quiz-submit-btn" disabled>${submitLabel}</button>
      </div>
      <div class="quiz-feedback hidden"></div>
    `;

    card.querySelector("#quiz-exit-btn").addEventListener("click", closeQuiz);

    const optionsBox = card.querySelector(".quiz-options");
    const submitBtn = card.querySelector(".quiz-submit-btn");
    const actionsBox = card.querySelector(".quiz-actions");
    const feedbackBox = card.querySelector(".quiz-feedback");

    (q.options || []).forEach((optText, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quiz-option";
      btn.style.textAlign = isEn ? "left" : "right";
      btn.textContent = optText;
      btn.addEventListener("click", () => {
        selectedIndex = idx;
        optionsBox.querySelectorAll(".quiz-option").forEach((el, i) => {
          el.classList.toggle("selected", i === idx);
        });
        submitBtn.disabled = false;
      });
      optionsBox.appendChild(btn);
    });

    submitBtn.addEventListener("click", () => {
      if (selectedIndex === null) return;
      submitBtn.disabled = true;

      const optionButtons = optionsBox.querySelectorAll(".quiz-option");
      optionButtons.forEach((el) => (el.disabled = true));

      const correctIdx = Number(q.answer_index);
      const isCorrect = selectedIndex === correctIdx;
      if (isCorrect) score += 1;

      if (optionButtons[correctIdx]) {
        optionButtons[correctIdx].classList.add("correct");
      }
      if (!isCorrect && optionButtons[selectedIndex]) {
        optionButtons[selectedIndex].classList.add("wrong");
      }

      const verdictText = isEn
        ? isCorrect
          ? "Correct answer!"
          : "Incorrect answer."
        : isCorrect
          ? "إجابة صحيحة!"
          : "إجابة غير صحيحة.";

      feedbackBox.classList.remove("hidden");
      feedbackBox.innerHTML = `
        <strong>${verdictText}</strong><br>
        ${q.explanation || ""}
      `;

      const nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.className = "quiz-next-btn";
      nextBtn.textContent =
        currentIndex + 1 < questions.length
          ? isEn
            ? "Next Question"
            : "السؤال التالي"
          : isEn
            ? "Show Final Score"
            : "عرض النتيجة النهائية";

      nextBtn.addEventListener("click", () => {
        currentIndex += 1;
        if (currentIndex < questions.length) {
          drawQuestion();
        } else {
          const pct = Math.round((score / questions.length) * 100);
          const clampedPct = Math.max(0, Math.min(100, pct));

          const hue = Math.round((clampedPct / 100) * 120);
          const lightness = hue >= 50 && hue <= 70 ? 50 : 48;
          const tierColor = `hsl(${hue}, 85%, ${lightness}%)`;

          let statusLabel = isEn ? "Needs Practice" : "يحتاج مراجعة";
          if (pct >= 80) {
            statusLabel = isEn ? "Excellent!" : "ممتاز!";
          } else if (pct >= 50) {
            statusLabel = isEn ? "Good Job" : "جيد جداً";
          }

          const radius = 64;
          const circumference = 2 * Math.PI * radius;
          const targetOffset =
            circumference - (clampedPct / 100) * circumference;

          const doneTitle = isEn ? "Quiz Finished" : "انتهى الكويز";
          const fractionText = isEn
            ? `${score} out of ${questions.length}`
            : `${score} من ${questions.length}`;
          const newQuizText = isEn ? "New Quiz" : "كويز جديد";

          card.innerHTML = `
            <div class="quiz-header">
              <span>${doneTitle}</span>
              <div class="quiz-header-right">
                <button type="button" class="quiz-exit-btn" id="quiz-exit-end-btn">Exit ✕</button>
              </div>
            </div>
            <div class="quiz-result-box">
              <div class="score-ring-wrap">
                <svg class="score-ring-svg" viewBox="0 0 156 156">
                  <circle class="score-ring-bg" cx="78" cy="78" r="${radius}"></circle>
                  <circle
                    class="score-ring-fill"
                    id="score-ring-circle"
                    cx="78"
                    cy="78"
                    r="${radius}"
                    style="stroke: ${tierColor}; stroke-dasharray: ${circumference.toFixed(2)}; stroke-dashoffset: ${circumference.toFixed(2)};"
                  ></circle>
                </svg>
                <div class="score-ring-center">
                  <span class="score-percent" style="color: ${tierColor};">${pct}%</span>
                  <span class="score-fraction">${fractionText}</span>
                </div>
              </div>
              <div class="score-badge" style="color: ${tierColor}; border-color: ${tierColor};">
                ${statusLabel}
              </div>
            </div>
            <div class="quiz-actions">
              <button type="button" class="quiz-next-btn" id="new-quiz-btn">${newQuizText}</button>
            </div>
          `;

          requestAnimationFrame(() => {
            requestAnimationFrame(() => {
              const circleEl = card.querySelector("#score-ring-circle");
              if (circleEl) {
                circleEl.style.strokeDashoffset = targetOffset.toFixed(2);
              }
            });
          });

          card
            .querySelector("#quiz-exit-end-btn")
            .addEventListener("click", closeQuiz);

          const newQuizBtn = card.querySelector("#new-quiz-btn");
          newQuizBtn.addEventListener("click", async () => {
            newQuizBtn.disabled = true;
            newQuizBtn.textContent = isEn ? "Generating..." : "جاري التوليد...";

            const result = await requestQuizWithConfig(configToReuse);
            if (result.error) {
              closeQuiz();
              const sess = getActiveSession();
              sess.messages.push({ role: "ai", text: result.error });
              appendMessageEl("ai", result.error);
              persistSessions();
              return;
            }

            closeQuiz();
            renderInteractiveQuiz(
              result.questions,
              result.language,
              configToReuse,
            );
          });
        }
      });

      actionsBox.appendChild(nextBtn);
    });
  }

  drawQuestion();
}

async function sendPrompt(text) {
  const cleanText = (text || "").trim();
  if (!cleanText) return;

  const sess = getActiveSession();
  const file = pdfInput && pdfInput.files && pdfInput.files[0];
  const imgFiles =
    imagesInput && imagesInput.files ? Array.from(imagesInput.files) : [];

  if (file && file.size > MAX_PDF_MB * 1024 * 1024) {
    appendMessageEl("ai", `حجم الملف يتجاوز ${MAX_PDF_MB} MB.`);
    return;
  }

  if (file) {
    sess.pdfName = file.name;
    if (sess.title === "جلسة مذاكرة جديدة") {
      sess.title = file.name.replace(/\.pdf$/i, "");
      if (chatTitle) chatTitle.textContent = sess.title;
    }
  } else if (imgFiles.length > 0 && sess.title === "جلسة مذاكرة جديدة") {
    sess.title = imgFiles[0].name.replace(/\.[^.]+$/, "");
    if (chatTitle) chatTitle.textContent = sess.title;
  } else if (sess.title === "جلسة مذاكرة جديدة") {
    sess.title = cleanText.slice(0, 32);
    if (chatTitle) chatTitle.textContent = sess.title;
  }

  sess.topic = topicInput ? topicInput.value.trim() : "";
  sess.messages.push({ role: "user", text: cleanText });
  appendMessageEl("user", cleanText);
  persistSessions();
  renderHistory();

  if (messageInput) messageInput.value = "";
  if (sendBtn) sendBtn.disabled = true;
  if (typingIndicator) {
    typingIndicator.textContent = "جاري إعداد الإجابة...";
    typingIndicator.classList.remove("hidden");
  }

  const formData = new FormData();
  formData.append("message", cleanText);
  formData.append("topic", sess.topic);
  formData.append("history", JSON.stringify(sess.messages.slice(-10)));
  if (file) {
    formData.append("pdf", file);
  }
  imgFiles.forEach((imgFile) => {
    formData.append("images", imgFile);
  });

  try {
    const res = await fetch(apiUrl("/api/chat"), {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    const replyText =
      !res.ok || data.error
        ? data.error || "تعذر الحصول على رد من السيرفر."
        : data.reply || data.response || data.answer || "تم استلام الرد.";

    sess.messages.push({ role: "ai", text: replyText });
    appendMessageEl("ai", replyText);
    persistSessions();
  } catch (err) {
    const errText = "حدث خطأ في الاتصال بالسيرفر أثناء إرسال الرسالة.";
    sess.messages.push({ role: "ai", text: errText });
    appendMessageEl("ai", errText);
    persistSessions();
  } finally {
    if (sendBtn) sendBtn.disabled = false;
    if (typingIndicator) typingIndicator.classList.add("hidden");
  }
}

function bindAppEvents() {
  if (menuToggleBtn) menuToggleBtn.addEventListener("click", openDrawer);
  if (closeDrawerBtn) closeDrawerBtn.addEventListener("click", closeDrawer);
  if (drawerBackdrop) drawerBackdrop.addEventListener("click", closeDrawer);

  drawerTabs.forEach((btn) => {
    btn.addEventListener("click", () => {
      switchDrawerTab(btn.getAttribute("data-tab"));
    });
  });

  if (themeDarkBtn)
    themeDarkBtn.addEventListener("click", () => applyTheme("dark"));
  if (themeLightBtn)
    themeLightBtn.addEventListener("click", () => applyTheme("light"));

  if (googleSignoutBtn)
    googleSignoutBtn.addEventListener("click", signOutGoogle);
  if (headerGoogleSignoutBtn)
    headerGoogleSignoutBtn.addEventListener("click", signOutGoogle);

  if (newChatBtn) {
    newChatBtn.addEventListener("click", () => {
      const fresh = createDefaultSession();
      sessions.unshift(fresh);
      activeSessionId = fresh.id;
      persistSessions();
      renderAll();
      closeDrawer();
    });
  }

  if (topicInput) {
    topicInput.addEventListener("input", () => {
      const sess = getActiveSession();
      if (sess) {
        sess.topic = topicInput.value;
        persistSessions();
      }
    });
  }

  if (pdfInput) {
    pdfInput.addEventListener("change", () => {
      const file = pdfInput.files && pdfInput.files[0];
      const sess = getActiveSession();
      if (file && sess) {
        sess.pdfName = file.name;
        persistSessions();
        renderHistory();
      }
      updatePdfStatus();
    });
  }

  if (imagesInput) {
    imagesInput.addEventListener("change", updateImagesStatus);
  }

  if (quizChip) {
    quizChip.addEventListener("click", openQuizSetupModal);
  }

  document.querySelectorAll(".chip[data-prompt]").forEach((chipBtn) => {
    chipBtn.addEventListener("click", () => {
      const promptText = chipBtn.getAttribute("data-prompt");
      if (promptText) sendPrompt(promptText);
    });
  });

  if (chatForm) {
    chatForm.addEventListener("submit", (e) => {
      e.preventDefault();
      if (messageInput) sendPrompt(messageInput.value);
    });
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  loadSavedTheme();
  loadLocalSessions();
  bindAppEvents();
  renderAll();
  renderGoogleAccountUI();
  initGoogleSignIn();
  await restoreGoogleSessionIfPresent();
});
