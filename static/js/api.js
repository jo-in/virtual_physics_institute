/* API access: SSO (OIDC) sign-in overlay, token->session exchange for service-token deployments, sign-out. */

import { renderSavedSessionsList, renderSessionsPreview, state } from "./state.js";

const _nativeFetch = window.fetch.bind(window);
let _loginPromise = null;
let _authInstalled = false;

const SSO_MESSAGES = {
  denied: "Your account is not authorised for this application. Ask an administrator for access.",
  failed: "Sign-in did not complete. Please try again.",
};

function makeEl(tag, props = {}, text = "") {
  const el = document.createElement(tag);
  Object.assign(el, props);
  if (text) el.textContent = text;
  return el;
}

export async function fetchAuthStatus() {
  try {
    const r = await _nativeFetch("/api/auth/status");
    return r.ok ? await r.json() : null;
  } catch (_) {
    return null;
  }
}

/** SSO sign-in card. Never redirects automatically (a failing IdP round-trip must not loop). */
export function promptForSsoLogin(loginUrl) {
  return new Promise((resolve) => {
    const overlay = makeEl("div", { className: "auth-overlay" });
    const card = makeEl("div", { className: "auth-card" });
    card.append(makeEl("h3", {}, "Sign in required"));
    const reason = new URLSearchParams(window.location.search).get("login_error");
    const note = makeEl(
      "p",
      { className: reason ? "auth-note-error" : "auth-note" },
      SSO_MESSAGES[reason] || "Your session has ended or you are not signed in."
    );
    const next = encodeURIComponent(window.location.pathname + window.location.hash);
    const link = makeEl("a", { href: `${loginUrl}?next=${next}`, className: "btn btn-primary" }, "Sign in with SSO");
    const cancel = makeEl("button", { type: "button", className: "btn btn-secondary" }, "Cancel");
    cancel.addEventListener("click", () => {
      overlay.remove();
      resolve(false);
    });
    const row = makeEl("div", { className: "auth-actions" });
    row.append(link, cancel);
    card.append(note, row);
    overlay.append(card);
    document.body.appendChild(overlay);
    link.focus();
  });
}

/** Token form for deployments that use service tokens instead of SSO (exchanged for an opaque session). */
export function promptForApiToken() {
  return new Promise((resolve) => {
    const overlay = makeEl("div", { className: "auth-overlay" });
    const form = makeEl("form", { className: "auth-card" });
    form.append(makeEl("h3", {}, "API access token required"));
    const input = makeEl("input", {
      id: "vpi-token-input",
      type: "password",
      autocomplete: "off",
      className: "auth-input",
    });
    const err = makeEl("div", { id: "vpi-token-error", className: "auth-note-error" });
    const submit = makeEl("button", { type: "submit", className: "btn btn-primary" }, "Sign in");
    const cancel = makeEl("button", { type: "button", className: "btn btn-secondary", id: "vpi-token-cancel" }, "Cancel");
    const row = makeEl("div", { className: "auth-actions" });
    row.append(submit, cancel);
    form.append(input, err, row);
    overlay.append(form);
    document.body.appendChild(overlay);
    input.focus();
    cancel.addEventListener("click", () => {
      overlay.remove();
      resolve(false);
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const r = await _nativeFetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: input.value }),
      });
      if (r.ok) {
        overlay.remove();
        resolve(true);
      } else {
        err.textContent = r.status === 429 ? "Too many attempts; wait a minute." : "Invalid token.";
      }
    });
  });
}

async function promptForLogin() {
  const status = await fetchAuthStatus();
  if (status && status.oidc_login_url) return promptForSsoLogin(status.oidc_login_url);
  return promptForApiToken();
}

export async function apiFetch(input, init) {
  const resp = await _nativeFetch(input, init);
  const url = typeof input === "string" ? input : input.url;
  if (resp.status === 401 && url.startsWith("/api/") && !url.startsWith("/api/auth/")) {
    _loginPromise =
      _loginPromise ||
      promptForLogin()
        .then(async (ok) => {
          if (ok) await initAuthControls();
          return ok;
        })
        .finally(() => (_loginPromise = null));
    if (await _loginPromise) {
      return _nativeFetch(input, init);
    }
  }
  return resp;
}

export async function downloadAuthenticatedFile(url, filename) {
  const resp = await apiFetch(url);
  if (!resp.ok) {
    throw new Error(`Download failed (HTTP ${resp.status})`);
  }
  const blob = await resp.blob();
  const objUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = filename || "report.md";
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    URL.revokeObjectURL(objUrl);
  }
}

export function installAuthFetch() {
  if (_authInstalled) return;
  _authInstalled = true;
  window.fetch = (input, init) => apiFetch(input, init);
}

/** Show a "Sign out" button and gate admin-only UI controls based on auth status. */
export async function initAuthControls() {
  const status = await fetchAuthStatus();
  state.isAdmin = !(status && status.auth_required && status.role !== "admin");
  for (const id of [
    "btn-toggle-add-researcher",
    "btn-restore-roster",
    "btn-toggle-new-project",
    "library-add-toolbar",
  ]) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("hidden", !state.isAdmin);
  }
  const btn = document.getElementById("signout-btn");
  if (!btn) return;
  if (!status || !status.auth_required || !status.authenticated || !status.user_id) {
    btn.classList.add("hidden");
    return;
  }
  btn.title = `Signed in as ${status.user_id} (${status.role}). Click to sign out.`;
  btn.classList.remove("hidden");
  if (!btn.dataset.bound) {
    btn.dataset.bound = "1";
    btn.addEventListener("click", async () => {
      await _nativeFetch("/api/auth/logout", { method: "POST" });
      window.location.assign("/");
    });
  }
}

export async function refreshCompressedBlackboard() {
  const targetSessionId = state.sessionId;
  if (!targetSessionId) return;
  try {
    const resp = await apiFetch(`/api/sessions/${targetSessionId}`);
    if (!resp.ok || state.sessionId !== targetSessionId) return;
    const snap = await resp.json();
    if (state.sessionId !== targetSessionId) return;
    const el = document.getElementById("compressed-preview");
    if (el) {
      el.textContent = JSON.stringify(snap.compressed_blackboard, null, 2);
    }
  } catch (_) {}
}

export async function refreshSavedSessionsList(expectedProjectId = state.activeProjectId) {
  const targetProjectId = expectedProjectId;
  try {
    const params = new URLSearchParams({ limit: "25" });
    if (targetProjectId) params.set("project_id", targetProjectId);
    const resp = await apiFetch(`/api/sessions?${params.toString()}`);
    if (!resp.ok || state.activeProjectId !== targetProjectId) return;
    const data = await resp.json();
    if (state.activeProjectId !== targetProjectId) return;
    const list = data.sessions || [];
    state.savedSessions = list;
    renderSavedSessionsList(list);
    renderSessionsPreview();
  } catch (_) {}
}
