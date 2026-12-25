/* 5-Room Spatial Institute SVG avatar positioning and floorplan preview tile. */

import { ROOM_SLOTS, escapeHtml, formatZoneName, state } from "./state.js";

export function renderSpatialAvatars() {
  const layer = document.getElementById("avatar-layer");
  const statusList = document.getElementById("map-agent-status-list");
  const zoneCounts = { library: 0, chalkboard: 0, scholars_commons: 0, compute_lab: 0, podium: 0 };

  if (layer) {
    const liveIds = new Set(Object.values(state.agents).map((ag) => `avatar-${ag.profile.agent_id}`));
    layer.querySelectorAll(".avatar-group").forEach((node) => {
      if (!liveIds.has(node.id)) node.remove();
    });

    Object.values(state.agents).forEach((ag) => {
      const prof = ag.profile;
      const zone = ag.current_zone || prof.home_zone;
      const idx = zoneCounts[zone] || 0;
      zoneCounts[zone] = idx + 1;
      const slots = ROOM_SLOTS[zone] || ROOM_SLOTS.scholars_commons;
      const pos = slots[idx % slots.length];

      const look = `${prof.avatar_color}|${prof.initials}|${prof.is_scholar}|${prof.name}|${prof.role_title}`;
      let g = document.getElementById(`avatar-${prof.agent_id}`);
      if (g && g.dataset.look !== look) {
        g.remove();
        g = null;
      }
      if (!g) {
        g = document.createElementNS("http://www.w3.org/2000/svg", "g");
        g.setAttribute("id", `avatar-${prof.agent_id}`);
        g.setAttribute("class", "avatar-group");
        g.dataset.look = look;

        const pillW = prof.is_scholar ? 36 : 32;
        const pillH = 19;
        const pill = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        pill.setAttribute("x", String(-pillW / 2));
        pill.setAttribute("y", String(-pillH / 2));
        pill.setAttribute("width", String(pillW));
        pill.setAttribute("height", String(pillH));
        pill.setAttribute("rx", String(pillH / 2));
        pill.setAttribute("fill", prof.avatar_color);

        const text = document.createElementNS("http://www.w3.org/2000/svg", "text");
        text.setAttribute("class", "avatar-label");
        text.textContent = prof.is_scholar ? `${prof.initials}★` : prof.initials;

        const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
        title.textContent = `${prof.name} (${prof.role_title})`;

        g.appendChild(pill);
        g.appendChild(text);
        g.appendChild(title);
        layer.appendChild(g);
      }
      g.setAttribute("transform", `translate(${pos.x}, ${pos.y})`);
    });
  }

  if (statusList) {
    statusList.innerHTML = Object.values(state.agents)
      .map(
        (ag) => `
        <div class="agent-card ${ag.profile.is_scholar ? "is-scholar" : ""}">
          <div class="agent-top">
            <span class="agent-name">
              <span class="dot" style="background:${escapeHtml(ag.profile.avatar_color)}"></span>
              ${escapeHtml(ag.profile.name)}
            </span>
            <span class="badge">📍 ${escapeHtml(formatZoneName(ag.current_zone))}</span>
          </div>
          <div class="subtitle" style="margin-top:3px;">${escapeHtml(ag.status_text || "Standing by")}</div>
        </div>`
      )
      .join("");
  }
}

export function renderMapPreview() {
  const el = document.getElementById("preview-map");
  if (!el) return;
  const agents = Object.values(state.agents);
  const byRoom = { library: [], chalkboard: [], scholars_commons: [], compute_lab: [], podium: [] };
  agents.forEach((ag) => {
    const z = ag.current_zone || ag.profile.home_zone;
    if (byRoom[z]) byRoom[z].push(ag.profile);
  });

  const roomBox = (zone, label, isCommons = false) => {
    const chips = (byRoom[zone] || [])
      .map(
        (p) =>
          `<span class="mini-avatar-chip" style="background:${escapeHtml(p.avatar_color)}" title="${escapeHtml(p.name)}">${escapeHtml(
            p.initials
          )}${p.is_scholar ? "★" : ""}</span>`
      )
      .join("");
    return `
      <div class="mini-room ${isCommons ? "is-commons" : ""}">
        <div class="mini-room-title">${label}</div>
        <div class="mini-room-avatars">${chips || '<span style="font-size:12px;color:var(--text-muted);">—</span>'}</div>
      </div>
    `;
  };

  el.innerHTML = `
    <div class="mini-map-grid">
      ${roomBox("library", "📚 Library")}
      <div></div>
      ${roomBox("chalkboard", "∑ Chalkboard")}
      <div></div>
      ${roomBox("scholars_commons", "★ Commons", true)}
      <div></div>
      ${roomBox("compute_lab", "⚙️ Compute Lab")}
      <div></div>
      ${roomBox("podium", "⚖️ Podium")}
    </div>
    <div style="font-size:13px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
      <strong>${escapeHtml(state.lastSpeech.speaker)}:</strong> ${escapeHtml(state.lastSpeech.text)}
    </div>
  `;
}
