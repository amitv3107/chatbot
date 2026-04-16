import {
  RTVIClient,
  RTVIClientOptions,
  RTVIEvent,
} from "@pipecat-ai/client-js";
import { WebSocketTransport } from "@pipecat-ai/websocket-transport";

type LogLevel = "info" | "warning" | "error";

function escapeHtml(str: string): string {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

function showErrorToast(message: string): void {
  const existing = document.querySelector(".error-toast");
  if (existing) existing.remove();

  const toast = document.createElement("div");
  toast.className = "error-toast";
  toast.setAttribute("role", "alert");
  toast.innerHTML = `<i class="fas fa-exclamation-circle"></i> ${escapeHtml(message)}`;
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 5000);
}

const getApiBaseUrl = () => {
  const host = window.location.hostname;
  const port = window.location.port;
  const protocol = window.location.protocol;
  return `${protocol}//${host}${port ? `:${port}` : ""}`;
};

// ── Dark mode ──────────────────────────────────────────────────────────────
function initTheme(): void {
  const saved = localStorage.getItem("theme");
  if (saved === "dark" || (!saved && window.matchMedia("(prefers-color-scheme: dark)").matches)) {
    document.documentElement.setAttribute("data-theme", "dark");
  }
  updateThemeIcon();
}

function toggleTheme(): void {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  if (isDark) {
    document.documentElement.removeAttribute("data-theme");
    localStorage.setItem("theme", "light");
  } else {
    document.documentElement.setAttribute("data-theme", "dark");
    localStorage.setItem("theme", "dark");
  }
  updateThemeIcon();
}

function updateThemeIcon(): void {
  const btn = document.getElementById("theme-toggle");
  if (!btn) return;
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  btn.innerHTML = isDark ? '<i class="fas fa-sun"></i>' : '<i class="fas fa-moon"></i>';
}


class WebsocketClientApp {
  private rtviClient: RTVIClient | null = null;
  private connectBtn: HTMLButtonElement | null = null;
  private micToggleBtn: HTMLButtonElement | null = null;
  private isMuted: boolean = true;
  private transcriptLog: HTMLElement | null = null;
  private statusSpan: HTMLElement | null = null;
  private statusIndicator: HTMLElement | null = null;
  private debugLog: HTMLElement | null = null;
  private connectionLight: HTMLElement | null = null;
  private micLight: HTMLElement | null = null;
  private speakerLight: HTMLElement | null = null;
  private voiceStatus: HTMLElement | null = null;
  private listeningIndicator: HTMLElement | null = null;
  private speakingIndicator: HTMLElement | null = null;
  private dotsContainer: HTMLElement | null = null;

  private lastTranscriptSpeaker: "user" | "bot" | null = null;
  private lastTranscriptEntry: HTMLElement | null = null;
  private lastTranscriptText: string = "";

  private reconnectAttempts: number = 0;
  private readonly MAX_RECONNECT_ATTEMPTS = 3;
  private userDisconnected: boolean = false;

  public customerEmail: string = "";
  public customerName: string = "";

  constructor() {
    this.setupDOMElements();
    this.setupEventListeners();
    this.setupKeyboardShortcuts();
  }

  private setupDOMElements(): void {
    this.connectBtn = document.getElementById("connect-btn") as HTMLButtonElement;
    this.micToggleBtn = document.getElementById("mic-toggle-btn") as HTMLButtonElement;
    this.statusSpan = document.getElementById("connection-status");
    this.statusIndicator = document.getElementById("status-indicator");
    this.debugLog = document.getElementById("debug-log");
    this.connectionLight = document.getElementById("connection-light");
    this.micLight = document.getElementById("mic-light");
    this.speakerLight = document.getElementById("speaker-light");
    this.voiceStatus = document.querySelector(".voice-status");
    this.listeningIndicator = document.getElementById("listening-indicator");
    this.speakingIndicator = document.getElementById("speaking-indicator");
    this.dotsContainer = document.getElementById("dots-container");
    this.transcriptLog = document.getElementById("transcript-log");
  }

  private setupEventListeners(): void {
    this.connectBtn?.addEventListener("click", () => this.toggleConnection());
    this.micToggleBtn?.addEventListener("click", () => this.toggleMic());
    document.getElementById("clear-transcript-btn")?.addEventListener("click", () => this.clearTranscript());
    document.getElementById("theme-toggle")?.addEventListener("click", toggleTheme);
  }

  private setupKeyboardShortcuts(): void {
    document.addEventListener("keydown", (e) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;

      if (e.code === "Space" && this.rtviClient) {
        e.preventDefault();
        this.toggleMic();
      } else if (e.code === "Escape" && this.rtviClient) {
        e.preventDefault();
        this.userDisconnected = true;
        this.reconnectAttempts = 0;
        this.disconnect();
      }
    });
  }

  private log(message: string, level: LogLevel = "info"): void {
    if (!this.debugLog) return;

    const entry = document.createElement("div");
    entry.classList.add("log-entry");

    const time = new Date().toLocaleTimeString();
    const timeEl = document.createElement("span");
    timeEl.classList.add("log-time");
    timeEl.textContent = time;

    const levelEl = document.createElement("span");
    levelEl.classList.add("log-level", level);
    levelEl.textContent = level;

    const messageEl = document.createElement("span");
    messageEl.textContent = message;

    entry.appendChild(timeEl);
    entry.appendChild(levelEl);
    entry.appendChild(messageEl);

    this.debugLog.appendChild(entry);
    this.debugLog.scrollTop = this.debugLog.scrollHeight;
    console.log(`[${level.toUpperCase()}] ${message}`);
  }

  private updateStatus(status: string): void {
    if (this.statusSpan) this.statusSpan.textContent = status;
    if (this.statusIndicator) this.statusIndicator.className = status.toLowerCase();
    if (this.connectionLight) {
      this.connectionLight.textContent = status === "Connected" ? "Active" : "Inactive";
      this.connectionLight.className = `light ${status === "Connected" ? "active" : "inactive"}`;
    }
    this.log(`Status: ${status}`);
  }

  private updateMicStatus(status: "idle" | "active"): void {
    if (this.micLight) {
      this.micLight.textContent = status === "active" ? "Active" : "Idle";
      this.micLight.className = `light ${status}`;
    }
    if (this.listeningIndicator) this.listeningIndicator.classList.toggle("active", status === "active");
    if (this.dotsContainer) this.dotsContainer.classList.toggle("active", status === "active");
    if (this.voiceStatus) {
      this.voiceStatus.textContent = status === "active" ? "Listening..." : "Click to start conversation";
    }
  }

  private updateSpeakerStatus(status: "silent" | "active"): void {
    if (this.speakerLight) {
      this.speakerLight.textContent = status === "active" ? "Active" : "Silent";
      this.speakerLight.className = `light ${status}`;
    }
    if (this.speakingIndicator) this.speakingIndicator.classList.toggle("active", status === "active");
    if (this.dotsContainer) this.dotsContainer.classList.toggle("active", status === "active");
  }

  private toggleConnection(): void {
    if (this.rtviClient) {
      this.userDisconnected = true;
      this.reconnectAttempts = 0;
      this.disconnect();
    } else {
      this.userDisconnected = false;
      this.reconnectAttempts = 0;
      this.connect();
    }
  }

  private toggleMic(): void {
    if (!this.rtviClient) return;
    this.isMuted = !this.isMuted;
    const tracks = this.rtviClient.tracks();
    if (tracks.local?.audio) {
      tracks.local.audio.enabled = !this.isMuted;
      this.log(this.isMuted ? "Microphone muted" : "Microphone unmuted");
    }
    this.updateMicToggleUI();
    this.updateMicStatus(this.isMuted ? "idle" : "active");
  }

  private updateMicToggleUI(): void {
    if (!this.micToggleBtn) return;
    if (this.isMuted) {
      this.micToggleBtn.className = "stop-btn";
      this.micToggleBtn.innerHTML = '<i class="fas fa-microphone-slash"></i>';
    } else {
      this.micToggleBtn.className = "listen-btn";
      this.micToggleBtn.innerHTML = '<i class="fas fa-microphone"></i>';
    }
  }

  private setupMediaTracks() {
    if (!this.rtviClient) return;
    const tracks = this.rtviClient.tracks();
    if (tracks.bot?.audio) {
      this.setupAudioTrack(tracks.bot.audio);
    }
  }

  private addTranscriptEntry(speaker: "user" | "bot", text: string): void {
    if (!this.transcriptLog || !text.trim()) return;
    const empty = this.transcriptLog.querySelector(".transcript-empty");
    if (empty) empty.remove();

    if (speaker === this.lastTranscriptSpeaker && this.lastTranscriptEntry) {
      this.lastTranscriptText += " " + text.trim();
      const textEl = this.lastTranscriptEntry.querySelector(".text");
      if (textEl) textEl.textContent = this.lastTranscriptText;
      this.transcriptLog.scrollTop = this.transcriptLog.scrollHeight;
      return;
    }

    this.lastTranscriptText = text.trim();
    const entry = document.createElement("div");
    entry.className = `transcript-entry ${speaker}`;
    const speakerSpan = document.createElement("span");
    speakerSpan.className = "speaker";
    speakerSpan.textContent = speaker === "user" ? "You" : "Bot";
    const textSpan = document.createElement("span");
    textSpan.className = "text";
    textSpan.textContent = this.lastTranscriptText;
    entry.appendChild(speakerSpan);
    entry.appendChild(textSpan);
    this.transcriptLog.appendChild(entry);
    this.transcriptLog.scrollTop = this.transcriptLog.scrollHeight;

    this.lastTranscriptSpeaker = speaker;
    this.lastTranscriptEntry = entry;
  }

  private clearTranscript(): void {
    if (!this.transcriptLog) return;
    this.transcriptLog.innerHTML = '<p class="transcript-empty">Conversation will appear here...</p>';
    this.lastTranscriptSpeaker = null;
    this.lastTranscriptEntry = null;
    this.lastTranscriptText = "";
  }

  private setupTrackListeners() {
    if (!this.rtviClient) return;

    this.rtviClient.on(RTVIEvent.UserTranscript, (data: any) => {
      if (data?.text) this.addTranscriptEntry("user", data.text);
    });

    this.rtviClient.on(RTVIEvent.BotTranscript, (data: any) => {
      if (data?.text) this.addTranscriptEntry("bot", data.text);
    });

    this.rtviClient.on(RTVIEvent.TrackStarted, (track: MediaStreamTrack, participant: any) => {
      if (!participant?.local && track.kind === "audio") {
        this.setupAudioTrack(track);
        this.updateSpeakerStatus("active");
      }
    });

    this.rtviClient.on(RTVIEvent.TrackStopped, (track: MediaStreamTrack, participant: any) => {
      if (!participant?.local && track.kind === "audio") {
        this.updateSpeakerStatus("silent");
      }
    });
  }

  private setupAudioTrack(track: MediaStreamTrack): void {
    this.log("Setting up audio track");
    const audioEl = document.getElementById("bot-audio") as HTMLAudioElement;
    if (audioEl) {
      const stream = new MediaStream([track]);
      audioEl.srcObject = stream;
      audioEl.play().catch(e => this.log(`Audio play failed: ${e}`, "error"));
    }
  }

  public async connect(): Promise<void> {
    try {
      this.updateStatus("Connecting");

      const transport = new WebSocketTransport();

      const geminiModelSelect = document.getElementById("gemini-model-select") as HTMLSelectElement;
      const geminiVoiceSelect = document.getElementById("gemini-voice-select") as HTMLSelectElement;
      const geminiLanguageSelect = document.getElementById("gemini-language-select") as HTMLSelectElement;

      let connectUrl = `/connect?model=${geminiModelSelect.value}`;
      connectUrl += `&voice=${geminiVoiceSelect.value}`;
      connectUrl += `&language=${geminiLanguageSelect.value}`;
      if (this.customerEmail) {
        connectUrl += `&customer_email=${encodeURIComponent(this.customerEmail)}`;
      }

      const RTVIConfig: RTVIClientOptions = {
        transport,
        params: {
          baseUrl: import.meta.env.VITE_WSS_URL || getApiBaseUrl(),
          endpoints: {
            connect: connectUrl,
          },
        },
        enableMic: true,
        enableCam: false,
        callbacks: {
          onConnected: () => {
            this.updateStatus("Connected");
            this.reconnectAttempts = 0;
            if (this.connectBtn) this.connectBtn.textContent = "Disconnect";
            if (this.micToggleBtn) this.micToggleBtn.disabled = false;
          },
          onDisconnected: () => {
            this.updateStatus("Disconnected");
            if (this.connectBtn) this.connectBtn.textContent = "Connect";
            if (this.micToggleBtn) {
              this.micToggleBtn.disabled = true;
              this.isMuted = true;
              this.updateMicToggleUI();
            }
            this.updateMicStatus("idle");
            this.updateSpeakerStatus("silent");
            this.lastTranscriptSpeaker = null;
            this.lastTranscriptEntry = null;
            this.lastTranscriptText = "";
            this.log("Client disconnected");

            // Auto-reconnect on unexpected disconnects
            if (!this.userDisconnected && this.reconnectAttempts < this.MAX_RECONNECT_ATTEMPTS) {
              this.reconnectAttempts++;
              const delay = Math.min(1000 * Math.pow(2, this.reconnectAttempts - 1), 8000);
              this.log(`Reconnecting in ${delay / 1000}s (attempt ${this.reconnectAttempts}/${this.MAX_RECONNECT_ATTEMPTS})...`);
              this.updateStatus("Reconnecting");
              this.rtviClient = null;
              setTimeout(() => this.connect(), delay);
            } else if (!this.userDisconnected) {
              showErrorToast("Connection lost. Please click Connect to try again.");
              this.rtviClient = null;
            } else {
              this.rtviClient = null;
            }
          },
          onBotReady: (data) => {
            this.log(`Bot ready: ${JSON.stringify(data)}`);
            this.setupMediaTracks();
          },
          onGenericMessage: (message: any) => {
            this.log(`Server message: ${JSON.stringify(message)}`);
            if (message.type === "session-end") {
              this.userDisconnected = true;
              this.log("Session ended by server");
            }
          },
          onMessageError: (error) => {
            if (!this.userDisconnected) {
              this.log(`Message error: ${error}`, "error");
              showErrorToast(`Message error: ${error}`);
            }
          },
          onError: (error) => {
            if (!this.userDisconnected) {
              this.log(`Error: ${error}`, "error");
              showErrorToast(`Connection error: ${error}`);
            }
          },
        },
      };

      this.rtviClient = new RTVIClient(RTVIConfig);
      this.setupTrackListeners();

      this.log("Initializing devices...");
      await this.rtviClient.initDevices();

      const localTracks = this.rtviClient.tracks().local;
      if (localTracks?.audio) {
        localTracks.audio.enabled = false;
        this.log("Microphone muted by default");
      }

      this.log("Connecting to bot...");
      await this.rtviClient.connect();
    } catch (error) {
      const msg = (error as Error).message;
      this.log(`Error connecting: ${msg}`, "error");
      this.updateStatus("Error");
      showErrorToast(`Connection failed: ${msg}`);
      const client = this.rtviClient;
      this.rtviClient = null;
      if (client) {
        try { await client.disconnect(); } catch (_) {}
      }
    }
  }

  public async disconnect(): Promise<void> {
    if (this.rtviClient) {
      const client = this.rtviClient;
      this.rtviClient = null;
      try {
        await client.disconnect();
      } catch (error) {
        this.log(`Disconnect cleanup: ${(error as Error).message}`, "info");
      }
    }
  }
}

// ── Customer loading ──────────────────────────────────────────────────────

interface Customer {
  id: number;
  first_name: string;
  last_name: string;
  email: string;
  city: string;
  gender: string;
  is_club_user: boolean;
  order_count: number;
}

async function searchCustomers(query: string = ""): Promise<Customer[]> {
  try {
    const url = query
      ? `${getApiBaseUrl()}/api/v1/customers?q=${encodeURIComponent(query)}`
      : `${getApiBaseUrl()}/api/v1/customers`;
    const res = await fetch(url, { credentials: "same-origin" });
    if (res.ok) {
      const data = await res.json();
      return data.customers || [];
    }
  } catch (e) {
    console.warn("Failed to load customers:", e);
  }
  return [];
}

function debounce<T extends (...args: any[]) => any>(fn: T, ms: number): (...args: Parameters<T>) => void {
  let timer: ReturnType<typeof setTimeout>;
  return (...args: Parameters<T>) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

function renderCustomers(customers: Customer[], container: HTMLElement): void {
  container.innerHTML = "";
  for (const c of customers) {
    const label = document.createElement("label");
    label.className = "customer-option";
    const name = `${c.first_name} ${c.last_name}`.trim();
    const clubBadge = c.is_club_user ? ' <span class="club-badge">Club</span>' : '';
    label.innerHTML = `
      <input type="radio" name="customer" value="${escapeHtml(c.email)}"
        data-name="${escapeHtml(name)}"
        data-gender="${c.gender || 'U'}" />
      <div class="customer-info">
        <strong>${escapeHtml(name)}${clubBadge}</strong><br/>
        <small>${escapeHtml(c.email)} | ${escapeHtml(c.city || '-')} | ${c.order_count} orders</small>
      </div>
    `;
    container.appendChild(label);
  }
}

async function showCustomerProfile(email: string): Promise<void> {
  const overlay = document.getElementById("profile-overlay");
  const title = document.getElementById("profile-title");
  const content = document.getElementById("profile-content");
  if (!overlay || !title || !content) return;

  content.innerHTML = '<p style="text-align:center; color: var(--text-muted);">Loading profile...</p>';
  overlay.style.display = "flex";

  try {
    const res = await fetch(`${getApiBaseUrl()}/api/v1/customers/${encodeURIComponent(email)}/profile`, { credentials: "same-origin" });
    if (!res.ok) {
      content.innerHTML = '<p style="color: var(--error-color);">Failed to load profile.</p>';
      return;
    }
    const { profile } = await res.json();
    const name = `${profile.first_name || ''} ${profile.last_name || ''}`.trim();
    title.textContent = name;

    const clubLabel = profile.is_club_user
      ? '<span style="background:#FFF0E0;color:#FF8C00;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:700;">Club Member</span>'
      : '';

    let html = `
      <div style="display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:16px;">
        <div class="profile-row"><span class="profile-label">Email</span><span class="profile-value">${escapeHtml(profile.email)}</span></div>
        <div class="profile-row"><span class="profile-label">City</span><span class="profile-value">${escapeHtml(profile.city || '-')}, ${escapeHtml(profile.country || '')}</span></div>
        <div class="profile-row"><span class="profile-label">Gender</span><span class="profile-value">${escapeHtml(profile.gender || '-')}</span></div>
        <div class="profile-row"><span class="profile-label">Status</span><span>${clubLabel || 'Regular'}</span></div>
      </div>`;

    const stats = profile.stats;
    if (stats) {
      html += `
        <div style="display:flex; gap:12px; margin-bottom:16px;">
          <div class="stat-card"><div class="stat-value">${stats.total_orders}</div><div class="stat-label">Total Orders</div></div>
          <div class="stat-card"><div class="stat-value">${stats.delivered}</div><div class="stat-label">Delivered</div></div>
          <div class="stat-card"><div class="stat-value">${stats.pending}</div><div class="stat-label">Pending</div></div>
          <div class="stat-card"><div class="stat-value">${stats.returned}</div><div class="stat-label">Returned</div></div>
        </div>`;
    }

    const orders = profile.orders || [];
    if (orders.length > 0) {
      html += `<h4 style="margin:0 0 8px; font-size:0.9rem; border-bottom:1px solid var(--border-color); padding-bottom:6px;">
        <i class="fas fa-history" style="color:var(--fc-orange);margin-right:6px;"></i>Order History (last ${orders.length})</h4>`;
      html += '<div style="max-height:200px; overflow-y:auto;">';
      for (const o of orders) {
        const date = o.created_at ? String(o.created_at).slice(0, 10) : '-';
        const statusColor = (o.status === 'delivered' || o.status === 'Complete') ? 'var(--success-color)'
          : o.status === 'returned' ? 'var(--error-color)' : 'var(--warning-color)';
        html += `<div class="order-row">
          <span><strong>#${o.order_id}</strong> &mdash; ${date} &mdash; ${o.num_of_item || '?'} items</span>
          <span style="color:${statusColor};font-weight:700;">${escapeHtml(o.status)}</span>
        </div>`;
      }
      html += '</div>';
    } else {
      html += '<p style="color:var(--text-muted);text-align:center;font-style:italic;">No order history</p>';
    }

    content.innerHTML = html;
  } catch (e) {
    content.innerHTML = `<p style="color: var(--error-color);">Error: ${(e as Error).message}</p>`;
  }

  const closeBtn = document.getElementById("profile-close");
  const closeHandler = () => {
    overlay.style.display = "none";
    closeBtn?.removeEventListener("click", closeHandler);
  };
  closeBtn?.addEventListener("click", closeHandler);
}


// ── Init ──────────────────────────────────────────────────────────────────

declare global {
  interface Window {
    WebsocketClientApp: typeof WebsocketClientApp;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  initTheme();

  const loginOverlay = document.getElementById("login-screen");
  const appContainer = document.getElementById("app-container");
  const loginForm = document.getElementById("login-form");
  const loginError = document.getElementById("login-error");

  const loginStep = document.getElementById("login-step");
  const customerStep = document.getElementById("customer-step");
  const customerListEl = document.getElementById("customer-list");
  const startCallBtn = document.getElementById("start-call-btn") as HTMLButtonElement;

  if (loginForm && loginOverlay) {
    // Check existing session
    fetch(`${getApiBaseUrl()}/api/v1/customers?q=`, { credentials: "same-origin" })
      .then(async res => {
        if (res.ok) {
          if (loginStep) loginStep.style.display = "none";
          if (customerStep) customerStep.style.display = "block";
          const customers = await res.json().then(d => d.customers || []);
          if (customerListEl) renderCustomers(customers, customerListEl);
          setupCustomerSelection();
        }
      })
      .catch(() => {});

    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (loginError) loginError.style.display = "none";

      const username = (document.getElementById("login-username") as HTMLInputElement).value;
      const password = (document.getElementById("login-password") as HTMLInputElement).value;

      try {
        const response = await fetch(`${getApiBaseUrl()}/login`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify({ username, password }),
        });

        if (response.ok) {
          if (loginStep) loginStep.style.display = "none";
          if (customerStep) customerStep.style.display = "block";

          if (customerListEl) {
            const customers = await searchCustomers();
            renderCustomers(customers, customerListEl);
            setupCustomerSelection();
          }
        } else if (response.status === 429) {
          if (loginError) { loginError.textContent = "Too many login attempts. Try again later."; loginError.style.display = "block"; }
        } else {
          if (loginError) { loginError.textContent = "Invalid username or password"; loginError.style.display = "block"; }
        }
      } catch {
        if (loginError) { loginError.textContent = "Connection error. Please try again."; loginError.style.display = "block"; }
      }
    });

    function setupCustomerSelection() {
      const viewProfileBtn = document.getElementById("view-profile-btn") as HTMLButtonElement;
      const searchInput = document.getElementById("customer-search") as HTMLInputElement;

      customerListEl?.addEventListener("change", () => {
        if (startCallBtn) startCallBtn.disabled = false;
        if (viewProfileBtn) viewProfileBtn.disabled = false;
      });

      if (viewProfileBtn) {
        viewProfileBtn.addEventListener("click", async () => {
          const selected = document.querySelector('input[name="customer"]:checked') as HTMLInputElement;
          if (selected) await showCustomerProfile(selected.value);
        });
      }

      // Debounced search
      if (searchInput && customerListEl) {
        const doSearch = debounce(async (query: string) => {
          customerListEl.innerHTML = '<p style="text-align:center; color: var(--text-muted);">Searching...</p>';
          const results = await searchCustomers(query);
          renderCustomers(results, customerListEl);
          if (startCallBtn) startCallBtn.disabled = true;
          if (viewProfileBtn) viewProfileBtn.disabled = true;
        }, 300);

        searchInput.addEventListener("input", () => {
          doSearch(searchInput.value.trim());
        });
      }
    }

    if (startCallBtn) {
      startCallBtn.addEventListener("click", async () => {
        const selected = document.querySelector('input[name="customer"]:checked') as HTMLInputElement;
        if (!selected) return;

        if (loginOverlay) loginOverlay.style.display = "none";
        if (appContainer) appContainer.style.display = "";

        window.WebsocketClientApp = WebsocketClientApp;
        const app = new WebsocketClientApp();
        app.customerEmail = selected.value;
        app.customerName = selected.dataset.name || "";

        await app.connect();
      });
    }
  } else {
    window.WebsocketClientApp = WebsocketClientApp;
    new WebsocketClientApp();
  }
});
