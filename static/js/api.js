/* API access: SSO (OIDC) sign-in overlay, token->session exchange for service-token deployments, sign-out. */

import { renderSavedSessionsList, renderSessionsPreview, state } from "./state.js";

const _nativeFetch = window.fetch.bind(window);
let _loginPromise = null;
let _authInstalled = false;

const OVERLAY_STYLE =
  "position:fixed;inset:0;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center;z-index:9999;";
const CARD_STYLE =
  "background:var(--bg-card,#1b1f27);color:var(--text,#e6e6e6);padding:20px;border-radius:8px;min-width:320px;max-width:420px;";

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
    const overlay = makeEl("div");
    overlay.style.cssText = OVERLAY_STYLE;
    const card = makeEl("div");
    card.style.cssText = CARD_STYLE;
    card.append(makeEl("h3", {}, "Sign in required"));
    const reason = new URLSearchParams(window.location.search).get("login_error");
    const note = makeEl("p", {}, SSO_MESSAGES[reason] || "Your session has ended or you are not signed in.");
    note.style.cssText = reason ? "color:#f87171;font-size:13px;" : "font-size:13px;";
    const next = encodeURIComponent(window.location.pathname + window.location.hash);
    const link = makeEl("a", { href: `${loginUrl}?next=${next}`, className: "btn btn-primary" }, "Sign in with SSO");
    const cancel = makeEl("button", { type: "button", className: "btn btn-secondary" }, "Cancel");
    cancel.addEventListener("click", () => {
      overlay.remove();
      resolve(false);
    });
    const row = makeEl("div");
    row.style.cssText = "display:flex;gap:8px;margin-top:12px;";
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
    const overlay = makeEl("div");
    overlay.style.cssText = OVERLAY_STYLE;
    const form = makeEl("form");
    form.style.cssText = CARD_STYLE;
    form.append(makeEl("h3", {}, "API access token required"));
    const input = makeEl("input", { id: "vpi-token-input", type: "password", autocomplete: "off" });
    input.style.cssText = "width:100%;margin-bottom:10px;";
    const err = makeEl("div", { id: "vpi-token-error" });
    err.style.cssText = "color:#f87171;font-size:12px;min-height:16px;";
    const submit = makeEl("button", { type: "submit", className: "btn btn-primary" }, "Sign in");
    const cancel = makeEl("button", { type: "button", className: "btn btn-secondary", id: "vpi-token-cancel" }, "Cancel");
    form.append(input, err, submit, cancel);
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

export function installAuthFetch() {
  if (_authInstalled) return;
  _authInstalled = true;
  window.fetch = async (input, init) => {
    const resp = await _nativeFetch(input, init);
    const url = typeof input === "string" ? input : input.url;
    if (resp.status === 401 && url.startsWith("/api/") && !url.startsWith("/api/auth/")) {
      _loginPromise = _loginPromise || promptForLogin().finally(() => (_loginPromise = null));
      if (await _loginPromise) return _nativeFetch(input, init);
    }
    return resp;
  };
}

/** Show a "Sign out" button when the deployment requires authentication and the user is signed in. */
export async function initAuthControls() {
  const btn = document.getElementById("signout-btn");
  if (!btn) return;
  const status = await fetchAuthStatus();
  if (!status || !status.auth_required || !status.authenticated || !status.user_id) return;
  btn.title = `Signed in as ${status.user_id} (${status.role}). Click to sign out.`;
  btn.classList.remove("hidden");
  btn.addEventListener("click", async () => {
    await _nativeFetch("/api/auth/logout", { method: "POST" });
    window.location.assign("/");
  });
}

export async function refreshCompressedBlackboard() {
  if (!state.sessionId) return;
  try {
    const resp = await fetch(`/api/sessions/${state.sessionId}`);
    const snap = await resp.json();
    const el = document.getElementById("compressed-preview");
    if (el) {
      el.textContent = JSON.stringify(snap.compressed_blackboard, null, 2);
    }
  } catch (_) {}
}

export async function refreshSavedSessionsList() {
  try {
    const params = new URLSearchParams({ limit: "25" });
    if (state.activeProjectId) params.set("project_id", state.activeProjectId);
    const resp = await fetch(`/api/sessions?${params.toString()}`);
    const data = await resp.json();
    const list = data.sessions || [];
    state.savedSessions = list;
    renderSavedSessionsList(list);
    renderSessionsPreview();
  } catch (_) {}
}
