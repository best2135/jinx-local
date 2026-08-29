const themeToggle = document.querySelector("#theme-toggle");
const themeLabel = document.querySelector(".theme-toggle-label");
const root = document.documentElement;

function getPreferredTheme() {
  let stored = null;
  try {
    stored = window.localStorage.getItem("jinx-site-theme");
  } catch {}
  if (stored === "light" || stored === "dark") return stored;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function setTheme(theme) {
  const isDark = theme === "dark";
  root.dataset.theme = theme;
  root.style.colorScheme = theme;
  themeToggle?.setAttribute("aria-pressed", String(isDark));
  if (themeLabel) themeLabel.textContent = isDark ? "Light mode" : "Dark mode";
}

setTheme(getPreferredTheme());

themeToggle?.addEventListener("click", () => {
  const nextTheme = root.dataset.theme === "dark" ? "light" : "dark";
  try {
    window.localStorage.setItem("jinx-site-theme", nextTheme);
  } catch {}
  setTheme(nextTheme);
});
