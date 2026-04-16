# Architecture Document — FirstCry E-Commerce Voice Assistant

## Table of Contents

1. [System Overview](#system-overview)
2. [Component Architecture](#component-architecture)
3. [Customer Profile & Authentication](#customer-profile--authentication)
4. [Voice Pipeline (Gemini Live)](#voice-pipeline-gemini-live)
5. [SOP Engine](#sop-engine)
6. [Database Layer](#database-layer)
7. [Cache Layer](#cache-layer)
8. [Latency Optimization](#latency-optimization)
9. [Preventing Choppy Audio](#preventing-choppy-audio)
10. [Infrastructure and Deployment](#infrastructure-and-deployment)
11. [Client Architecture](#client-architecture)
12. [Configuration Reference](#configuration-reference)

---

## System Overview

This is a real-time voice-to-voice e-commerce assistant for FirstCry — India's leading online store for baby care, kids products, and fashion. Customers interact through natural speech in 9 Indian languages. The system captures audio from a browser microphone, streams it over WebSocket to a Pipecat pipeline server, processes it through Google's Gemini Live model (via AI Studio), queries a Cloud SQL PostgreSQL database, and streams synthesized speech back — all with sub-second latency.

### High-Level Data Flow

```
                                                       Gemini Live
Browser ◄───WebSocket───► FastAPI + Pipecat ◄─────────► (AI Studio)
(RTVI)      Protobuf      Pipeline Runner                API Key auth
                                │
                                ├──► Cloud SQL (PostgreSQL)
                                │    asyncpg + Cloud SQL Connector
                                │
                                └──► Valkey / In-Memory Cache
                                     Sessions, rate limiting, query cache
```

### Why Each Technology Was Chosen

| Technology | Why |
|-----------|-----|
| **Pipecat** | Purpose-built framework for real-time AI voice pipelines. Handles audio chunking, VAD, interruption, frame-based processing, and service orchestration. |
| **Gemini Live (AI Studio)** | Native audio-in/audio-out with function calling. Single round-trip = lowest latency (~200-400ms). AI Studio provides simple API key auth. |
| **FastAPI + Uvicorn** | Async Python web framework with native WebSocket support. Multi-worker mode (4 workers) for production. |
| **Protobuf serialization** | Binary serialization for WebSocket frames. ~10x smaller than JSON for audio data. |
| **Cloud SQL + asyncpg** | Managed PostgreSQL. asyncpg is the fastest Python PostgreSQL driver (C extension, binary protocol). |
| **GKE** | Kubernetes with autoscaling. Voice workloads need persistent WebSocket connections that Cloud Run handles less well. |

---

## Component Architecture

### Server Components

#### `server.py` — Application Entry Point
- **Role**: FastAPI application with authentication, customer selection, and WebSocket voice endpoint.
- **Key endpoints**:
  - `POST /login` — HMAC-signed session token authentication with rate limiting (10 attempts / 5 minutes).
  - `GET /api/v1/customers` — Search customers for the profile selection UI. Server-side search with LIMIT 30.
  - `GET /api/v1/customers/{email}/profile` — Full customer profile with order history and stats.
  - `POST /connect` — Returns the WebSocket URL for the RTVI client.
  - `GET /ws` — WebSocket endpoint. Accepts query parameters for model, voice, language, and `customer_email`. Routes to `run_agent_live()`.
  - `GET /health` — Health check with DB status and active session count.
- **Auth**: HMAC-signed session tokens stored in Valkey (shared across pods) or in-memory (local dev). Cookie-based for HTTP, query param for WebSocket.
- **Input validation**: Allowlists for model, voice, and language parameters.
- **Production mode**: `K_SERVICE` or `PRODUCTION` env var triggers HTTPS with self-signed TLS.

#### `agent_live.py` — Gemini Live Native Audio Pipeline
- **Role**: Builds and runs the Pipecat pipeline for Gemini Live (single-model audio-in/audio-out).
- **Key classes**:
  - `CustomGeminiLiveLLMService` — Extends `GeminiLiveLLMService` with session ID logging, token usage tracking, and user/bot transcription forwarding as RTVI messages.
  - `GeminiSessionLoggerMixin` — Captures session IDs, logs per-turn token usage, and pushes transcription frames.
- **Pipeline structure**:
  ```
  Transport Input → UserIdleProcessor → Context Aggregator (user) → Gemini Live LLM → [Optional TTS] → Transport Output → Context Aggregator (assistant)
  ```
- **Customer context injection**: When `customer_email` is provided, fetches the user profile from DB and injects it into the system prompt. The bot greets by name and uses the known email for all tools (place_order, get_customer_orders, process_return) — never asks the customer for email/phone.
- **Gender-aware prompting**: Detects voice gender from voice name (e.g., "Puck" = male) and injects Hindi grammar instructions (masculine/feminine verb endings).
- **Voice cloning**: Supports custom male/female cloned voices via Chirp 3 HD (env vars `CLONE_TTS_VOICE_KEY_MALE`, `CLONE_TTS_VOICE_KEY_FEMALE`). When enabled, switches to `GeminiModalities.TEXT` output with external Google TTS.

#### `tools.py` — Tool Definitions (Single Source of Truth)
- **Role**: Defines all 13 tool schemas in one place. Converted to Pipecat `ToolsSchema` format via `get_pipecat_tools()`.
- **Tools**: search_products, get_product_details, check_stock, get_order_status, get_customer_orders, get_categories, get_recommendations, place_order, process_return, get_order_sop_response, request_transfer, end_session, get_current_time.

#### `handlers.py` — Tool Handler Functions
- **Role**: 13 handler functions called by the Pipecat pipeline when the LLM invokes a tool.
- **Design pattern**: Each handler receives `FunctionCallParams`, extracts arguments, calls `db.py`, formats with `_fmt_product()` or `_fmt_order()`, and returns via `params.result_callback()`.
- **`clean_email()`**: Cleans voice-transcribed emails — replaces " at " with "@" and " dot " with "." (using `\s+` to avoid corrupting names like "natasha" or "patel"), maps non-example.com domains to example.com for demo stability.
- **`place_order_handler()`**: Calls `get_or_create_user()` then `place_order()`. New orders get proper SOP columns (payment_mode=PREPAID, payment_status=Confirmed, product_status=CONFIRMED).
- **SOP handler**: `get_order_sop_response_handler()` orchestrates: fetch order → fetch items → check complaints → run SOP engine → format response with connect-to-CC flag.
- **Transfer handler**: `make_transfer_handler()` — session-scoped closure tracking non-eligible transfer attempts. If eligible (`connect_to_cc=true`), transfers immediately. If not eligible, deflects with "I can handle your calls" up to 3 times, then forces transfer on the 4th attempt.

#### `sop_engine.py` — Deterministic SOP Rules Engine
- **Role**: Maps order attributes to exact prescribed customer service responses. Pure-function lookup — no LLM involved.
- **Input**: (order_status, payment_mode, payment_status, product_type, product_status, cancel_reason, complaint)
- **Output**: `SOPResponse` with exact text, scenario tag, and connect-to-CC flag.
- **12 scenarios covered** — see [SOP Engine](#sop-engine) section.

#### `db.py` — Database Layer
- **Role**: Cloud SQL PostgreSQL queries for e-commerce data (products, orders, inventory, SOP details, complaints, customer profiles).
- **Connection**: `cloud-sql-python-connector` creates an authenticated tunnel. Connections pooled in `asyncio.Queue` (max 5).
- **Points to**: `voicebot-db-replica-us` in `us-central1` (co-located with GKE cluster).
- **Key functions**: search_products, get_order_status, get_customer_orders, place_order (transactional with inventory reservation), process_return (case-insensitive status check), get_order_full_details, get_order_items_details, get_complaint_for_order, get_customers_list, get_customer_profile.

#### `cache.py` — Unified Cache Layer
- **Role**: Provides cache and session storage with Valkey (Memorystore) and in-memory backends.
- **ValkeyCache**: Backed by GCP Memorystore (Redis 7.2). Shared across pods. JSON serialization, TTL auto-expiry, `fc:` key prefix.
- **BoundedTTLCache**: In-memory LRU fallback (max 500 entries, 5-minute TTL). For local dev or when Valkey is unavailable.
- **ValkeySessionStore**: HMAC-signed session tokens stored in Valkey (24h TTL). Enables multi-pod auth.
- **InMemorySessionStore**: Fallback for single-pod deployments. Periodic sweep of expired sessions.

#### `system_prompt.py` — System Instructions
- **Role**: Defines the LLM's personality, language, tool routing, and SOP protocol.
- **Key design decisions**:
  - **Automatic language detection**: Detects the customer's spoken language and responds in the same language. No explicit switch needed.
  - **Tool routing**: Conditional email handling — if customer profile is provided (CUSTOMER ON THIS CALL section), use it directly for all tools. If not, ask for email.
  - **SOP protocol**: Always call `get_order_sop_response` after fetching order details. Deliver the response exactly without modification.
  - **Call transfer protocol**: When a customer asks for an agent, the LLM calls `request_transfer` with an eligibility flag (from SOP's `connect_to_cc`). The tool handler decides to transfer or deflect, enforcing a 3-attempt limit before forced transfer.
  - **Voice-optimized**: 1-2 sentences max, no emojis/markdown, natural number pronunciation.
  - **9 languages**: English, Hindi, Bengali, Gujarati, Kannada, Malayalam, Marathi, Tamil, Telugu.

#### `null_mixer.py` — Continuous Audio Streaming
- **Role**: Pass-through `BaseAudioMixer` that activates pipecat's `with_mixer` code path, filling audio gaps with silence frames instead of blocking.
- **Why**: Without a mixer, pipecat's output transport blocks during LLM pauses, causing the browser's MediaStream buffer to drain → audible drops.

---

## Customer Profile & Authentication

### Login Flow

```
Browser                          Server                           Valkey
  │                                │                                │
  ├── POST /login ────────────────►│                                │
  │   {username, password}         │── rate limit check ───────────►│
  │                                │◄── count < 10? ───────────────│
  │                                │── HMAC compare ──►             │
  │                                │── create session token ──────►│
  │◄── Set-Cookie: session=... ───│                                │
  │                                │                                │
  ├── GET /api/v1/customers ──────►│── DB query (search) ─────────►│
  │◄── [{name, email, orders}] ───│                                │
  │                                │                                │
  ├── User selects customer        │                                │
  │                                │                                │
  ├── WS /ws?customer_email=X ────►│                                │
  │                                │── verify session token ──────►│
  │                                │── fetch user profile from DB   │
  │                                │── inject into system prompt    │
  │                                │── start Pipecat pipeline       │
  │◄── Audio streaming begins ────│                                │
```

### Why Customer Profiles Matter

When a customer profile is selected at login:
1. **No email/phone prompts** — the bot already knows the customer's identity
2. **Personalized greeting** — "Hello [name]! How can I help you today?"
3. **Instant tool calls** — `place_order`, `get_customer_orders`, `process_return` use the known email directly
4. **Faster order flow** — search → confirm → check stock → place_order (no email step)

Without a profile, the bot falls back to asking for email when needed (original behavior).

---

## Voice Pipeline (Gemini Live)

### How It Works

Gemini Live is Google's native audio-to-audio model. No separate STT or TTS — the model accepts audio input and produces audio output directly.

```
Browser Mic ──► WebSocket ──► Transport Input
                                    │
                                    ▼
                              UserIdleProcessor (8s timeout)
                                    │
                                    ▼
                              Context Aggregator (user)
                                    │
                                    ▼
                              Gemini Live LLM ────────► AI Studio API
                              - Native audio I/O          (WebSocket)
                              - Function calling           API key auth
                              - Transcription output
                                    │
                                    ▼
                              [Optional: Google TTS]
                                    │
                                    ▼
                              Transport Output ──► WebSocket ──► Browser Speaker
```

### Key Parameters

| Parameter | Value | Why |
|-----------|-------|-----|
| `audio_out_sample_rate` | `24000` | 24kHz is Gemini Live's native output rate. No resampling needed. |
| `audio_out_10ms_chunks` | `3` | 30ms chunks. Smooth playback without excessive WebSocket overhead. |
| `add_wav_header` | `False` | Raw PCM audio. No WAV header overhead per chunk. |
| `vad_analyzer` | `SileroVADAnalyzer(stop_secs=0.5)` | Neural VAD with 0.5s silence detection. |
| `audio_out_mixer` | `NullAudioMixer()` | Activates continuous audio streaming with silence gap-fill. |
| `serializer` | `ProtobufFrameSerializer()` | Binary serialization. ~10x smaller than JSON for audio. |
| `transcribe_model_audio` | `True` | Returns text transcriptions alongside audio for the UI. |
| `context_window_compression` | `enabled: True` | Gemini compresses context when approaching limits. |
| `UserIdleProcessor` | `8s timeout` | After 8s silence: "No input from your end." Repeats up to 3 times then disconnects. |

### Models

| Model | Purpose |
|-------|---------|
| `gemini-3.1-flash-live-preview` | Latest flash model with native audio (default) |
| `gemini-2.5-flash-native-audio-latest` | Stable 2.5 flash with native audio |

---

## SOP Engine

### Design

The SOP engine (`sop_engine.py`) is a **deterministic rules engine** — not LLM-based. It maps order attributes to exact prescribed customer service responses. The LLM's only job is to deliver the response naturally in the customer's language.

### 12 Scenarios

| # | Scenario | Trigger Conditions | Connect to CC? |
|---|----------|-------------------|----------------|
| 1 | Confirmation Awaited (Prepaid) | payment_status = "Confirmation Awaited", payment_mode = PREPAID | No |
| 2 | Confirmation Awaited (Mixed) | payment_status = "Confirmation Awaited", payment_mode != PREPAID/COD | No |
| 3 | Confirmed within dispatch TAT | Processing + CONFIRMED/WAITING + dispatch_tat >= now | No |
| 4 | Not dispatched within TAT (existing complaint) | Processing + CONFIRMED/WAITING + dispatch_tat < now + complaint exists | Yes |
| 5 | Not dispatched within TAT (new complaint) | Processing + CONFIRMED/WAITING + dispatch_tat < now + no complaint | Yes |
| 6 | COD Cancelled — Customer OCR | CANCELLED + COD + "CUSTOMER REQUEST -OCR" | No |
| 7 | COD Cancelled — Not Found | CANCELLED + COD + "NOT FOUND" | Yes |
| 8 | COD Cancelled — Delay | CANCELLED + COD + "DELAY" | Yes |
| 9 | Prepaid Cancelled — Customer OCR | CANCELLED + PREPAID + "CUSTOMER REQUEST -OCR" (with refund) | No |
| 10 | Prepaid Cancelled — Not Found | CANCELLED + PREPAID + "NOT FOUND" (with refund) | Yes |
| 11 | Fallback | No match → generic status + offer CC transfer | Yes |

### Data Flow

```
Customer asks about order
         │
         ▼
LLM calls get_order_status or get_customer_orders
         │
         ▼
LLM calls get_order_sop_response(order_id)
         │
         ▼
Handler: get_order_full_details → get_order_items_details → get_complaint_for_order
         │
         ▼
sop_engine.resolve_order_sop(order, items, complaint)
         │
         ▼
Returns: { sop_response, scenario, connect_to_cc, instruction }
         │
         ▼
LLM delivers response EXACTLY in customer's language
```

---

## Database Layer

### Connection Architecture

```
Pipecat Pipeline ──► cloud-sql-python-connector ──► Cloud SQL (us-central1)
(tool call)           (in-process tunnel)              voicebot-db-replica-us
                      asyncpg (binary protocol)
```

### Connection Pooling

Manual `asyncio.Queue` with max 5 connections:
1. **On tool call**: Try `get_nowait()` from pool
2. **If pool empty**: Create new connection via Cloud SQL Connector (retry up to 2x)
3. **Health check**: Verify connection is not closed before use
4. **After use**: Return to pool. If full, close the connection.

### Schema

| Table | Key Columns | Notes |
|-------|-------------|-------|
| `products` | id, name, retail_price, category, brand, department, sku, has_assembly | 100K products |
| `orders` | order_id, user_id, status, payment_mode, payment_status, dispatch_tat, estimated_delivery, created_at, shipped_at, delivered_at, num_of_item | 1M orders. SOP columns: payment_mode (COD/PREPAID/MIXED/CHEQUE), payment_status, dispatch_tat |
| `order_items` | id, order_id, user_id, product_id, sale_price, status, product_status, cancel_reason, product_type, refund_amount, refund_mode | ~1.75M items. Per-item SOP columns |
| `users` | id, first_name, last_name, email, age, gender, city, country, is_club_user | 200K users |
| `inventory` | id, product_id, quantity, reserved, warehouse, last_restocked | ~130K rows across 5 warehouses |
| `complaints` | id, order_id, user_id, complaint_type, created_at, resolved_at, worked_upon_count, contact_count_7d | 5K NDWT tickets |

### Key Design Decisions

- **IDs are plain int8, not SERIAL**: `place_order` and `get_or_create_user` generate IDs via `MAX(id) + 1` within transactions.
- **New orders get SOP defaults**: `payment_mode='PREPAID'`, `payment_status='Confirmed'`, `product_status='CONFIRMED'`, `dispatch_tat=NOW()+3 days`, `estimated_delivery=NOW()+7 days`.
- **Case-insensitive status checks**: `process_return` uses `.lower()` for status comparison. DB has mixed casing (Processing, Complete, Returned).
- **`clean_email` safety**: Regex uses `\s+at\s+` (not `\s*`) to avoid corrupting names containing "at" (natasha, patel, prateek, etc.).

---

## Cache Layer

### Architecture

```
Request ──► get_cache() ──► ValkeyCache (if VALKEY_HOST set)
                           └► BoundedTTLCache (in-memory fallback)

Auth ──► get_session_store() ──► ValkeySessionStore (shared across pods)
                                └► InMemorySessionStore (single pod)
```

### When Valkey is Used

| Feature | Valkey | In-Memory Fallback |
|---------|--------|-------------------|
| Query cache (categories, recommendations) | Shared across pods | Per-process only |
| Session tokens | Shared across pods | Single pod only |
| Rate limiting | Shared via INCR+TTL | Per-process dict |
| TTL | Server-side auto-expiry | Checked on access |
| Max size | Unbounded (Valkey manages) | 500 entries LRU |

---

## Latency Optimization

### 1. Native Audio Model (Gemini Live)
Traditional: STT (~300ms) + LLM (~500ms) + TTS (~200ms) = ~1000ms.
Gemini Live: Audio-in → processing → Audio-out = ~200-400ms. Single round-trip.

### 2. DB Co-location
GKE cluster and Cloud SQL both in `us-central1`. Network latency <5ms.

### 3. Streaming
All services stream: Gemini Live streams audio as generated, browser plays first word while model generates the rest.

### 4. Connection Reuse
Cloud SQL Connector caches the tunnel. LIFO pool keeps warm connections. Gemini Live uses a single WebSocket for the entire session.

### 5. Protobuf Serialization
~10x smaller than JSON. Critical for 24kHz audio (48KB/s raw data).

---

## Preventing Choppy Audio

### 1. Small Audio Chunks (30ms)
`audio_out_10ms_chunks=3`. Browser's audio buffer stays continuously filled. Below human perception threshold (~25ms).

### 2. Continuous Audio Streaming (NullAudioMixer)
`NullAudioMixer` activates pipecat's `with_mixer` code path which yields silence frames when queue is empty, keeping the audio stream continuous during LLM pauses. Without it, the browser's MediaStream buffer drains → audible drops.

### 3. No WAV Headers
`add_wav_header=False`. Raw PCM avoids confusing the browser's audio decoder with per-chunk headers.

### 4. Consistent Sample Rate
Output is always 24kHz (Gemini Live's native rate). No resampling = no artifacts.

### 5. Proper Message Dispatch
`GeminiSessionLoggerMixin._process_message` always calls `super()._process_message()` to ensure no messages (like `turn_complete`) are silently dropped.

---

## Infrastructure and Deployment

### GCP Services

| Service | Instance | Purpose |
|---------|----------|---------|
| GKE | `voicebot-cluster` (us-central1-a, n4-standard-4, 1-5 nodes) | Kubernetes cluster |
| Cloud SQL | `voicebot-db-replica-us` (us-central1) | PostgreSQL database |
| Artifact Registry | `us-central1-docker.pkg.dev/voicebot-pipecat-007/voicebot-repo/voicebot` | Docker images |
| Workload Identity | KSA `voicebot-ksa` → GSA `voicebot-sa` | Keyless GCP auth |

### Kubernetes Resources

- **Deployment**: 4 uvicorn workers, 4Gi memory, 4 CPU limit. Unique image tags (not `:latest`) to force GKE image pull.
- **Service**: LoadBalancer, port 443 → 7860.
- **HPA**: 1-5 replicas, 60% CPU target.
- **ConfigMap**: GCP_PROJECT_ID, GCP_LOCATION, DB config, PRODUCTION=true.

### Docker Build (Multi-stage)

```
Stage 1: node:18-slim → npm install → npm run build (client)
Stage 2: python:3.12-slim → apt deps → self-signed TLS → pip install → copy server + client/dist
```

### Deploy Sequence

```bash
# 1. Build with unique tag
gcloud builds submit --tag us-central1-docker.pkg.dev/voicebot-pipecat-007/voicebot-repo/voicebot:TAG .

# 2. Update deployment image tag
kubectl set image deployment/voicebot-deployment voicebot=...voicebot:TAG

# 3. Verify
kubectl get pods -w
```

---

## Client Architecture

### Technology Stack
- **RTVI Client** (`@pipecat-ai/client-js`): Pipecat's client SDK
- **WebSocket Transport** (`@pipecat-ai/websocket-transport`)
- **Vite + Vanilla TypeScript**: Lightweight, no framework

### Connection Flow

1. User logs in with username/password
2. User selects a customer profile from the list
3. User clicks **Start Call** — client sends `POST /connect?model=...&voice=...&customer_email=X`
4. Server returns `{"ws_url": "wss://host/ws?..."}`
5. RTVI client opens WebSocket, server starts Pipecat pipeline
6. Bot greets customer by name and begins conversation

### Audio Handling
- **Input**: Browser mic via `getUserMedia()`, raw PCM over WebSocket
- **Output**: Raw PCM at 24kHz played through `<audio>` element using `MediaStream`
- **Microphone defaults to muted** — user clicks mic button to start

---

## Configuration Reference

### Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GEMINI_API_KEY` | Yes | — | Google AI Studio API key |
| `AUTH_USERNAME` | Prod | `bees` (dev) | Login username |
| `AUTH_PASSWORD` | Prod | `brain` (dev) | Login password |
| `SESSION_SECRET` | No | random | HMAC signing key for session tokens |
| `DB_INSTANCE_CONNECTION_NAME` | No | `voicebot-pipecat-007:us-central1:voicebot-db-replica-us` | Cloud SQL instance |
| `DB_NAME` | No | `ecommerce` | Database name |
| `DB_USER` | No | `postgres` | Database user |
| `DB_PASSWORD` | No | — | Database password (if not IAM auth) |
| `VALKEY_HOST` | No | — | Memorystore host (enables shared cache/sessions) |
| `VALKEY_PORT` | No | `6379` | Memorystore port |
| `PRODUCTION` | No | — | Set to enable HTTPS mode |
| `K_SERVICE` | No | — | Auto-set by Cloud Run; also triggers HTTPS |
| `PORT` | No | `7860` | Server port |
| `CORS_ORIGINS` | No | — | Comma-separated allowed origins |
| `CLONE_TTS_VOICE_KEY_MALE` | No | — | Path to male voice cloning key |
| `CLONE_TTS_VOICE_KEY_FEMALE` | No | — | Path to female voice cloning key |

### WebSocket Query Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `model` | `gemini-3.1-flash-live-preview` | Gemini Live model name |
| `voice` | `Puck` | Voice name (30+ options + Custom-Male/Custom-Female) |
| `language` | `en-IN` | BCP-47 language code |
| `customer_email` | — | Pre-selected customer email for personalized session |
