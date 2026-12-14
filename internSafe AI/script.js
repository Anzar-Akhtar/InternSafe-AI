document
  .querySelectorAll(".year")
  .forEach((el) => (el.textContent = new Date().getFullYear()));

const menuButton = document.getElementById("menuToggle");
const nav = document.getElementById("nav");
if (menuButton && nav) {
  menuButton.addEventListener("click", () => {
    const open = nav.classList.toggle("open");
    menuButton.setAttribute("aria-expanded", String(open));
    menuButton.textContent = open ? "×" : "☰";
  });
  nav.querySelectorAll("a").forEach((link) =>
    link.addEventListener("click", () => {
      nav.classList.remove("open");
      menuButton.textContent = "☰";
      menuButton.setAttribute("aria-expanded", "false");
    }),
  );
}

const toast = document.getElementById("toast");
let toastTimer;
function notify(message) {
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 4000);
}

async function requestApi(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Request failed (${response.status}).`);
  }
  return payload;
}

const protectedPages = new Set([
  "check-job.html",
  "url-check.html",
  "text-check.html",
  "screenshot-check.html",
  "dashboard.html",
]);
const pageName = location.pathname.split("/").pop() || "index.html";
const authRequired = document.body.dataset.authRequired === "true";
if (authRequired) document.body.hidden = true;
let activeAccount = null;

function updateAccountMenus() {
  document.querySelectorAll("[data-account-menu]").forEach((menu) => {
    const avatar = menu.querySelector(".account-avatar");
    const initials = menu.querySelector(".account-initials");
    const icon = menu.querySelector(".account-avatar-icon");
    if (activeAccount) {
      icon.hidden = true;
      initials.hidden = false;
      initials.textContent = activeAccount.name
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((part) => part[0])
        .join("")
        .toUpperCase();
      avatar.setAttribute("aria-label", `Account menu for ${activeAccount.name}`);
    } else {
      icon.hidden = false;
      initials.hidden = true;
      avatar.setAttribute("aria-label", "Open account menu");
    }

    menu.querySelector("[data-account-count]").textContent =
      activeAccount?.checkCount || 0;
    menu.querySelector("[data-account-name]").textContent =
      activeAccount?.name || "Your account";
    menu.querySelector(".account-dropdown small").textContent = activeAccount
      ? "Saved to project database"
      : "Accounts stored by project";
    menu.querySelectorAll("[data-account-signed-in]").forEach((element) => {
      element.hidden = !activeAccount;
    });
    menu.querySelectorAll("[data-account-signed-out]").forEach((element) => {
      element.hidden = Boolean(activeAccount);
    });
  });
}

async function loadAccount() {
  try {
    const { user } = await requestApi("/api/me");
    activeAccount = user;
    updateAccountMenus();
    if (authRequired && !activeAccount) {
      const next = protectedPages.has(pageName) ? pageName : "check-job.html";
      location.replace(`sign-in.html?next=${encodeURIComponent(next)}`);
      return;
    }
    if (authRequired) document.body.hidden = false;
    await renderDashboard();
  } catch (error) {
    console.error(error);
    notify(`Unable to connect to the backend. Start it with: python server.py (${error.message})`);
    if (authRequired) document.body.hidden = false;
  }
}
loadAccount();

document.querySelectorAll("[data-account-logout]").forEach((button) => {
  button.addEventListener("click", async () => {
    try {
      await requestApi("/api/auth/logout", { method: "POST" });
      location.href = "index.html";
    } catch (error) {
      notify(error.message);
    }
  });
});

document.addEventListener("click", (event) => {
  document.querySelectorAll("[data-account-menu][open]").forEach((menu) => {
    if (!menu.contains(event.target)) menu.open = false;
  });
});

document.querySelectorAll("[data-password-toggle]").forEach((button) => {
  button.addEventListener("click", () => {
    const input = document.getElementById(button.dataset.passwordToggle);
    if (!input) return;
    const showPassword = input.type === "password";
    input.type = showPassword ? "text" : "password";
    button.setAttribute("aria-pressed", String(showPassword));
    button.setAttribute("aria-label", showPassword ? "Hide password" : "Show password");
  });
});

document.querySelectorAll(".auth-form").forEach((form) => {
  const passwordInput = form.querySelector("#password");
  const confirmInput = form.querySelector("#confirmPassword");
  if (confirmInput) {
    const validateMatch = () => {
      confirmInput.setCustomValidity(
        confirmInput.value && confirmInput.value !== passwordInput.value
          ? "Passwords do not match."
          : "",
      );
    };
    passwordInput.addEventListener("input", validateMatch);
    confirmInput.addEventListener("input", validateMatch);
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    const kind = form.dataset.kind;
    const payload = {
      email: form.querySelector("#email").value.trim().toLowerCase(),
      password: passwordInput.value,
    };
    if (kind === "sign-up") {
      payload.name = form.querySelector("#name").value.trim();
    }
    try {
      const endpoint =
        kind === "sign-up" ? "/api/auth/signup" : "/api/auth/login";
      const { user } = await requestApi(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      activeAccount = user;
      const next = new URLSearchParams(location.search).get("next");
      location.href = protectedPages.has(next) ? next : "dashboard.html";
    } catch (error) {
      notify(error.message);
    } finally {
      submit.disabled = false;
    }
  });
});

async function renderDashboard() {
  const list = document.getElementById("historyList");
  if (!activeAccount || !list) return;

  const { checks } = await requestApi("/api/checks");
  document.getElementById("dashboardName").textContent = activeAccount.name;
  startTypingAnimation(document.getElementById("dashboardName"));
  document.getElementById("dashboardEmail").textContent = activeAccount.email;
  document.getElementById("historyCount").textContent = checks.length;
  list.replaceChildren();
  document.getElementById("historyEmpty").hidden = checks.length !== 0;
  checks.forEach((check) => {
    const item = document.createElement("article");
    item.className = "history-item";
    const details = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = {
      url: "Job link",
      text: "Job description",
      image: "Screenshot",
    }[check.kind];
    const preview = document.createElement("p");
    preview.textContent = check.preview;
    details.append(title, preview);
    const result = document.createElement("div");
    result.className = "history-result";
    const status = document.createElement("strong");
    status.textContent =
      check.riskLevel === "inconclusive"
        ? "Inconclusive"
        : `${check.riskLevel[0].toUpperCase()}${check.riskLevel.slice(1)} signal · ${check.riskScore}/100`;
    const date = document.createElement("time");
    date.dateTime = check.createdAt;
    date.textContent = new Date(check.createdAt).toLocaleString();
    result.append(status, date);
    item.append(details, result);
    list.append(item);
  });
  activeAccount.checkCount = checks.length;
  updateAccountMenus();
}

document.querySelector("[data-clear-history]")?.addEventListener("click", async () => {
  try {
    await requestApi("/api/checks", { method: "DELETE" });
    activeAccount.checkCount = 0;
    await renderDashboard();
  } catch (error) {
    notify(error.message);
  }
});

const imageInput = document.getElementById("jobImage");
if (imageInput) {
  imageInput.addEventListener("change", () => {
    const file = imageInput.files[0];
    const label = document.getElementById("fileName");
    if (label) label.textContent = file ? file.name : "No file selected";
    if (
      file &&
      (!["image/png", "image/jpeg", "image/webp"].includes(file.type) ||
        file.size > 2 * 1024 * 1024)
    ) {
      imageInput.value = "";
      if (label) label.textContent = "No file selected";
      notify("Choose a PNG, JPG, or WEBP image under 2 MB.");
    }
  });
}

function showCheckResult(container, check) {
  const title = container.querySelector(".result-title");
  const copy = container.querySelector(".result-copy");
  const note = container.querySelector(".result-note");
  const level =
    check.riskLevel === "inconclusive"
      ? "Inconclusive"
      : `${check.riskLevel[0].toUpperCase()}${check.riskLevel.slice(1)} risk signals`;
  title.textContent =
    check.riskScore === null ? level : `${level} · ${check.riskScore}/100`;
  copy.textContent = check.recommendation;
  note.textContent =
    check.analysisType === "upload-only"
      ? "Screenshot filename recorded, but no OCR engine is configured, so its contents were not analyzed."
      : "Rule-based guidance only. No company, domain reputation, or job listing was independently verified; this is not a definitive fraud verdict.";

  let list = container.querySelector(".result-signals");
  if (!list) {
    list = document.createElement("ul");
    list.className = "result-signals";
    container.insertBefore(list, note);
  }
  list.replaceChildren();
  check.signals.forEach((signal) => {
    const item = document.createElement("li");
    item.textContent = signal.label;
    list.append(item);
  });
  container.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

document.querySelectorAll(".demo-form").forEach((form) => {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      if (form.dataset.kind === "contact") {
        await requestApi("/api/contact", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name: form.querySelector("#name").value.trim(),
            email: form.querySelector("#email").value.trim(),
            message: form.querySelector("#message").value.trim(),
          }),
        });
        form.reset();
        notify("Thanks — your feedback was saved.");
        return;
      }

      if (!activeAccount) {
        location.href = `sign-in.html?next=${encodeURIComponent(pageName)}`;
        return;
      }
      let payload;
      if (form.dataset.kind === "image") {
        if (!imageInput.files.length) throw new Error("Choose a screenshot first.");
        payload = new FormData();
        payload.append("jobImage", imageInput.files[0], imageInput.files[0].name);
      } else {
        payload = {
          kind: form.dataset.kind,
          value:
            form.dataset.kind === "url"
              ? document.getElementById("jobUrl").value.trim()
              : document.getElementById("jobText").value.trim(),
        };
        if (form.dataset.kind === "text" && payload.value.length < 20) {
          throw new Error("Please paste at least 20 characters of job text.");
        }
      }
      const options = { method: "POST", body: payload };
      if (!(payload instanceof FormData)) {
        options.headers = { "Content-Type": "application/json" };
        options.body = JSON.stringify(payload);
      }
      const { check } = await requestApi("/api/checks", options);
      activeAccount.checkCount = (activeAccount.checkCount || 0) + 1;
      updateAccountMenus();
      showCheckResult(form.parentElement.querySelector(".result-empty"), check);
    } catch (error) {
      notify(error.message);
    } finally {
      submit.disabled = false;
    }
  });
});

const reducedMotion = window.matchMedia(
  "(prefers-reduced-motion: reduce)",
).matches;
function startTypingAnimation(typingText) {
  if (typingText.dataset.typingInitialized || !typingText.textContent.trim()) {
    return;
  }

  const text = typingText.textContent.trim();
  const heading = typingText.closest("h1");
  if (heading) {
    heading.setAttribute(
      "aria-label",
      heading.innerText.replace(/\s+/g, " ").trim(),
    );
    typingText.setAttribute("aria-hidden", "true");
  }
  typingText.dataset.typingInitialized = "true";
  if (reducedMotion) return;

  let index = 0;
  typingText.textContent = "";
  typingText.classList.add("typing-active");

  const typeNextCharacter = () => {
    typingText.textContent = text.slice(0, ++index);
    if (index < text.length) {
      window.setTimeout(typeNextCharacter, 75);
    } else {
      window.setTimeout(() => typingText.classList.remove("typing-active"), 600);
    }
  };

  window.setTimeout(typeNextCharacter, 250);
}
document.querySelectorAll("[data-typing-text]").forEach(startTypingAnimation);
if (!reducedMotion && "IntersectionObserver" in window) {
  const revealTargets = document.querySelectorAll(
    "main > section, .card, .step, .faq article, .checker-layout > *, .contact-grid > *, footer",
  );
  const textTargets = document.querySelectorAll(
    "main h1, main h2, main h3, main p, main .eyebrow, main .breadcrumbs, main li, footer p, footer small",
  );
  const revealObserver = new IntersectionObserver(
    (entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.12, rootMargin: "0px 0px -30px 0px" },
  );

  revealTargets.forEach((element) => {
    const siblings = Array.from(element.parentElement.children);
    const staggerIndex = siblings.indexOf(element) % 4;
    element.style.setProperty("--reveal-delay", `${staggerIndex * 75}ms`);
    element.classList.add("reveal");
    revealObserver.observe(element);
  });

  textTargets.forEach((element) => {
    const siblings = Array.from(element.parentElement.children).filter((sibling) =>
      sibling.matches("h1, h2, h3, p, .eyebrow, .breadcrumbs, li, small"),
    );
    const staggerIndex = siblings.indexOf(element) % 4;
    element.style.setProperty("--reveal-delay", `${staggerIndex * 60}ms`);
    element.classList.add("text-reveal");
    revealObserver.observe(element);
  });
}
