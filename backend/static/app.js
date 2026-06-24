let socket = null;
let activeRoomCode = null;
let currentUserId = null;
let currentTelegramHandleId = null;
let historyPoller = null;
const seenMessageIds = new Set();

const $ = (id) => document.getElementById(id);
const messagesEl = $("messages");
const statusEl = $("status");
const activeRoomEl = $("activeRoom");

function setStatus(text, connected = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle("connected", connected);
}

function addMessage(message) {
  if (message.message_id && seenMessageIds.has(message.message_id)) return;
  if (message.message_id) seenMessageIds.add(message.message_id);

  const row = document.createElement("div");
  row.className = `message ${message.source_platform || "loopin"}`;

  const meta = document.createElement("div");
  meta.className = "meta";
  const time = message.created_at ? new Date(message.created_at).toLocaleTimeString() : "";
  const sourceLabel = (message.metadata && (message.metadata.source_group_label || message.metadata.telegram_chat_title || message.metadata.whatsapp_label)) || String(message.source_platform || "loopin").replace("Platform.", "");
  meta.textContent = `[${sourceLabel}] ${message.sender_name} · ${time}`;

  const body = document.createElement("div");
  body.textContent = message.content;

  row.appendChild(meta);
  row.appendChild(body);

  const media = message.metadata && (message.metadata.media || message.metadata);
  const mediaUrl = media && media.media_public_url;
  const contentType = media && media.content_type ? String(media.content_type) : "";
  if (mediaUrl) {
    const mediaBox = document.createElement("div");
    mediaBox.className = "mediaBox";
    if (contentType.startsWith("image/")) {
      const img = document.createElement("img");
      img.src = mediaUrl;
      img.alt = message.content || "LoopIn media";
      mediaBox.appendChild(img);
    } else if (contentType.startsWith("video/")) {
      const video = document.createElement("video");
      video.src = mediaUrl;
      video.controls = true;
      mediaBox.appendChild(video);
    } else if (contentType.startsWith("audio/")) {
      const audio = document.createElement("audio");
      audio.src = mediaUrl;
      audio.controls = true;
      mediaBox.appendChild(audio);
    }
    const link = document.createElement("a");
    link.href = mediaUrl;
    link.target = "_blank";
    link.rel = "noreferrer";
    link.textContent = `Open media${contentType ? ` (${contentType})` : ""}`;
    mediaBox.appendChild(link);
    row.appendChild(mediaBox);
  }
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function clearMessages() {
  messagesEl.innerHTML = "";
  seenMessageIds.clear();
}

async function loadHistory(roomCode = activeRoomCode) {
  if (!roomCode) return;
  try {
    const response = await fetch(`/api/rooms/${roomCode}/messages?limit=100`);
    if (!response.ok) return;
    const data = await response.json();
    data.forEach(addMessage);
  } catch (error) {
    console.warn("Could not refresh message history", error);
  }
}

function startHistoryPolling(roomCode) {
  if (historyPoller) clearInterval(historyPoller);
  historyPoller = setInterval(() => loadHistory(roomCode), 2000);
}

function showBridge(bridge, telegramCommand) {
  activeRoomCode = bridge.room_code;
  activeRoomEl.textContent = bridge.room_code;
  $("telegramCommand").textContent = telegramCommand || `/loopin connect ${bridge.room_code}`;
  $("whatsappJoinCommand").textContent = `/loopin join ${bridge.room_code}`;
  const whatsappUrl = $("whatsappWebhook").textContent.includes("/whatsapp/") ? $("whatsappWebhook").textContent : `${window.location.origin}/whatsapp/twilio-webhook`;
  const whatsappStatusUrl = $("whatsappStatusCallback").textContent.includes("/whatsapp/") ? $("whatsappStatusCallback").textContent : `${window.location.origin}/whatsapp/status-callback`;
  $("whatsappWebhook").textContent = whatsappUrl;
  const statusNode = $("whatsappStatusCallback");
  if (statusNode) statusNode.textContent = whatsappStatusUrl;
  setWhatsAppDefaultBridge(bridge.room_code);
  $("bridgeInfo").innerHTML = `
    <strong>${bridge.name}</strong><br>
    Bridge code: <code>${bridge.room_code}</code><br>
    Telegram command: <code>${telegramCommand || `/loopin connect ${bridge.room_code}`}</code><br>
    WhatsApp join command: <code>/loopin join ${bridge.room_code}</code><br>
    WhatsApp incoming webhook: <code>${whatsappUrl}</code><br>
    WhatsApp status callback: <code>${whatsappStatusUrl}</code><br>
    Active WhatsApp bridge: <code>${bridge.room_code}</code>
  `;
  joinRoom(bridge.room_code);
}

async function refreshStatus() {
  const response = await fetch("/api/demo/status");
  const data = await response.json();
  setStatus(data.backend === "running" ? "Backend running" : "Backend issue", data.backend === "running");

  // WhatsApp Sandbox URLs are stable now. They do NOT depend on bridge code.
  // So show them immediately, even before Start clean demo is clicked.
  const base = (data.public_base_url && data.public_base_url !== "not-set") ? data.public_base_url.replace(/\/$/, "") : window.location.origin;
  const whatsappUrl = data.stable_whatsapp_webhook_url || `${base}/whatsapp/twilio-webhook`;
  const whatsappStatusUrl = data.stable_whatsapp_status_callback_url || `${base}/whatsapp/status-callback`;
  $("whatsappWebhook").textContent = whatsappUrl;
  const statusNode = $("whatsappStatusCallback");
  if (statusNode) statusNode.textContent = whatsappStatusUrl;

  const activeWhatsAppParticipants = data.default_whatsapp_bridge_code && data.whatsapp_participants
    ? Object.keys(data.whatsapp_participants[data.default_whatsapp_bridge_code] || {}).length
    : 0;

  $("backendStatus").innerHTML = `
    Backend: <strong>${data.backend}</strong><br>
    Public URL: <code>${data.public_base_url}</code><br>
    Telegram token: <strong>${data.telegram_token_loaded ? "loaded" : "missing"}</strong><br>
    WhatsApp adapter: <strong>${data.whatsapp_enabled ? "enabled" : "not configured"}</strong><br>
    Active WhatsApp bridge: <strong>${data.default_whatsapp_bridge_code || "not set yet"}</strong><br>
    WhatsApp relay participants: <strong>${activeWhatsAppParticipants}</strong><br>
    AI assistant: <strong>${data.ai_enabled ? "enabled" : "not configured"}</strong> (${data.ai_provider || "unknown"})<br>
    Smooth mode: <strong>${data.smooth_mode || "enabled"}</strong><br>
    Saved bridges: <strong>${data.bridge_count}</strong>
  `;

  const relayEvents = data.recent_relay_events || [];
  if ($("relayHealth")) {
    $("relayHealth").textContent = relayEvents.length
      ? relayEvents.slice(-8).map(e => {
          const wa = e.whatsapp_result ? ` | wa:${JSON.stringify(e.whatsapp_result)}` : "";
          return `${e.phase || "event"} · ${e.source || ""} · ${e.telegram_ok === undefined ? "" : `telegram:${e.telegram_ok}`} ${e.whatsapp_ok === undefined ? "" : `whatsapp:${e.whatsapp_ok}`} ${e.elapsed_ms === undefined ? "" : `${e.elapsed_ms}ms`} ${e.preview || ""}${wa}`;
        }).join("\n")
      : "No relay events yet.";
  }

  // If there is a default WhatsApp bridge or only one bridge, open it automatically.
  if (!activeRoomCode && data.bridges && data.bridges.length) {
    const defaultBridge = data.bridges.find(b => b.room_code === data.default_whatsapp_bridge_code) || (data.bridges.length === 1 ? data.bridges[0] : null);
    if (defaultBridge) showBridge(defaultBridge, `/loopin connect ${defaultBridge.room_code}`);
  }
}

async function startDemo() {
  const response = await fetch("/api/demo/setup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ display_name: "Teja", bridge_name: "PyCon Hackathon Bridge" }),
  });
  const data = await response.json();
  if (!response.ok) {
    alert(data.detail || "Could not start demo");
    return;
  }
  currentUserId = data.user.user_id;
  currentTelegramHandleId = data.telegram_handle.handle_id;
  showBridge(data.bridge, data.telegram_command);
  await refreshStatus();
}

async function setWhatsAppDefaultBridge(roomCode = activeRoomCode) {
  if (!roomCode) return;
  try {
    await fetch(`/whatsapp/default-bridge/${roomCode}`, { method: "POST" });
  } catch (error) {
    console.warn("Could not set WhatsApp default bridge", error);
  }
}

async function setWebhook() {
  $("webhookResult").textContent = "Setting webhook...";
  const response = await fetch("/telegram/set-webhook", { method: "POST" });
  const data = await response.json();
  $("webhookResult").textContent = JSON.stringify(data, null, 2);
  if (!data.ok) {
    alert("Telegram webhook failed. Check TELEGRAM_BOT_TOKEN and PUBLIC_BASE_URL in .env, then restart FastAPI.");
  }
}

function joinRoom(codeFromCreate = null) {
  const roomCode = (codeFromCreate || $("roomCode").value || "").trim().toUpperCase();
  if (!roomCode) return alert("Enter a bridge code first");

  if (socket) socket.close();
  clearMessages();
  activeRoomCode = roomCode;
  activeRoomEl.textContent = roomCode;

  const protocol = window.location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${protocol}://${window.location.host}/ws/${roomCode}?name=LoopIn Console`);

  loadHistory(roomCode);
  startHistoryPolling(roomCode);

  socket.onopen = () => setStatus(`Monitoring ${roomCode} live`, true);
  socket.onclose = () => setStatus("Live monitor disconnected; polling history", false);
  socket.onerror = () => setStatus("Connection error", false);
  socket.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.type === "history") data.messages.forEach(addMessage);
    else addMessage(data);
  };
}

async function simulateWhatsApp() {
  if (!activeRoomCode) return alert("Start demo first");
  const response = await fetch(`/api/demo/${activeRoomCode}/simulate-whatsapp`, { method: "POST" });
  const data = await response.json();
  if (!response.ok) alert(data.detail || "Could not simulate WhatsApp");
}

async function copyCommand() {
  const command = $("telegramCommand").textContent.trim();
  if (!command || command === "Start demo first") return;
  await navigator.clipboard.writeText(command);
  $("copyCommand").textContent = "Copied";
  setTimeout(() => ($("copyCommand").textContent = "Copy command"), 1200);
}

async function copyWhatsAppJoin() {
  const command = $("whatsappJoinCommand").textContent.trim();
  if (!command || command === "Start demo first") return;
  await navigator.clipboard.writeText(command);
  $("copyWhatsAppJoin").textContent = "Copied";
  setTimeout(() => ($("copyWhatsAppJoin").textContent = "Copy join command"), 1200);
}

async function copyWhatsAppWebhook() {
  const webhook = $("whatsappWebhook").textContent.trim();
  if (!webhook || webhook === "Start demo first") return;
  await navigator.clipboard.writeText(webhook);
  $("copyWhatsAppWebhook").textContent = "Copied";
  setTimeout(() => ($("copyWhatsAppWebhook").textContent = "Copy incoming URL"), 1200);
}

async function copyWhatsAppStatusCallback() {
  const webhook = $("whatsappStatusCallback").textContent.trim();
  if (!webhook || webhook === "Start demo first") return;
  await navigator.clipboard.writeText(webhook);
  $("copyWhatsAppStatusCallback").textContent = "Copied";
  setTimeout(() => ($("copyWhatsAppStatusCallback").textContent = "Copy status URL"), 1200);
}


async function testWhatsAppOutbound() {
  if (!activeRoomCode) return alert("Start or open a bridge first");
  const response = await fetch(`/whatsapp/test-send/${activeRoomCode}`, { method: "POST" });
  const data = await response.json();
  alert(JSON.stringify(data, null, 2));
  await refreshStatus();
}

async function runAi(mode, extra = {}) {
  if (!activeRoomCode) return alert("Start or open a bridge first");
  const response = await fetch(`/api/bridges/${activeRoomCode}/ai/${mode}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(extra),
  });
  const data = await response.json();
  if (!response.ok) alert(data.detail || "AI command failed");
}

$("startDemo").addEventListener("click", startDemo);
$("setWebhook").addEventListener("click", setWebhook);
$("copyCommand").addEventListener("click", copyCommand);
$("copyWhatsAppJoin").addEventListener("click", copyWhatsAppJoin);
$("copyWhatsAppWebhook").addEventListener("click", copyWhatsAppWebhook);
$("copyWhatsAppStatusCallback").addEventListener("click", copyWhatsAppStatusCallback);
$("simulateWhatsApp").addEventListener("click", simulateWhatsApp);
$("refreshStatus").addEventListener("click", refreshStatus);
$("testWhatsApp").addEventListener("click", testWhatsAppOutbound);
$("joinRoom").addEventListener("click", () => joinRoom());
$("aiSummary").addEventListener("click", () => runAi("summarize"));
$("aiActions").addEventListener("click", () => runAi("actionitems"));
$("aiCatchup").addEventListener("click", () => runAi("catchup"));
$("aiTranslate").addEventListener("click", () => {
  const language = $("translateLanguage").value.trim() || "English";
  runAi("translate", { language });
});

$("sendForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("messageInput");
  const content = input.value.trim();
  if (!content || !activeRoomCode) return;

  await fetch("/api/protocol/relay", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      bridge_code: activeRoomCode,
      source_platform: "web",
      source_group_id: "developer-console",
      source_user_handle: currentTelegramHandleId,
      sender_name: "LoopIn Console",
      content,
      metadata: { simulated_platform: true },
    }),
  });
  input.value = "";
});

refreshStatus();
setInterval(refreshStatus, 5000);
