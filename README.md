# FirstCry E-Commerce Voice Assistant

**Real-time voice-to-voice e-commerce bot using Google Gemini Live, Pipecat orchestration, and Cloud SQL**

## Overview

A production-grade, real-time voice assistant for FirstCry — India's leading online store for baby care, kids products, and fashion. Customers can search products, track orders, check stock, place orders, process returns, and get SOP-driven order inquiry responses — all through natural voice conversation in 9 Indian languages.

Built with:
- **Pipecat** — real-time AI pipeline orchestration framework
- **Gemini Live (AI Studio)** — native audio LLM for low-latency voice (~200-400ms)
- **Cloud SQL (PostgreSQL)** — e-commerce database (200K users, 100K products, 1M orders)
- **SOP Engine** — deterministic rules engine for order inquiry responses (12 scenarios)
- **GKE** — Kubernetes deployment with autoscaling

### Key Features
- **Customer profile selection** — operator selects customer at login; bot greets by name and never asks for email/phone
- **SOP-driven order responses** — deterministic engine (not LLM) generates exact prescribed responses for order inquiries
- **9 languages** — English, Hindi, Bengali, Gujarati, Kannada, Malayalam, Marathi, Tamil, Telugu
- **30+ voices** — including custom voice cloning via Chirp 3 HD
- **Gender-aware Hindi** — masculine/feminine verb conjugation based on voice gender

## Architecture

```
Browser ◄──WebSocket──► FastAPI + Pipecat ◄──► Gemini Live (AI Studio)
(RTVI)     Protobuf     Pipeline Runner         Native audio I/O
                              │
                              ├──► Cloud SQL PostgreSQL (asyncpg)
                              └──► Valkey / In-Memory Cache
```

Single pipeline: Mic → WebSocket → Pipecat → Gemini Live (audio-in → audio-out + function calling) → WebSocket → Speaker

## Project Structure

```
├── server/
│   ├── server.py              # FastAPI app, auth, customer APIs, WebSocket endpoint
│   ├── agent_live.py          # Gemini Live native audio pipeline
│   ├── tools.py               # 11 tool definitions (single source of truth)
│   ├── handlers.py            # Tool handler functions
│   ├── sop_engine.py          # Deterministic SOP rules engine (12 scenarios)
│   ├── db.py                  # Cloud SQL asyncpg database layer
│   ├── cache.py               # Valkey + in-memory cache/session layer
│   ├── system_prompt.py       # Multilingual e-commerce system prompt
│   ├── null_mixer.py          # Pass-through audio mixer for continuous streaming
│   ├── requirements.in        # Direct dependencies
│   └── requirements.txt       # Full lockfile (pip-compile output)
├── client/
│   ├── index.html             # Voice assistant UI
│   └── src/app.ts             # RTVI WebSocket client with customer selection
├── k8s/
│   ├── deployment.yaml        # GKE Deployment (4 workers, 4Gi memory)
│   ├── service.yaml           # LoadBalancer (port 443 → 7860)
│   ├── hpa.yaml               # HPA: 1-5 replicas, 60% CPU target
│   └── configmap.yaml         # Environment configuration
├── infra/
│   ├── setup.sh               # One-shot GCP infrastructure provisioning
│   ├── generate_synthetic_data.py  # Generate 200K users, 100K products, 1M orders
│   └── migrate_sop_bulk.py    # SOP columns + test data for all 12 scenarios
├── create_slides.py           # Generate presentation PPTX
├── generate_pricing.py        # Generate pricing calculator XLSX
├── Dockerfile                 # Multi-stage build (Node + Python)
└── ARCHITECTURE.md            # Detailed architecture document
```

## Prerequisites

- Python 3.12+
- Node.js 18+ and npm
- Google AI Studio API key (`GEMINI_API_KEY`)
- GCP project with Cloud SQL

## Local Development

### 1. Setup Backend

```bash
cd server
python3 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure Environment

Create a `.env` file in the `server/` directory:

```env
# Required
GEMINI_API_KEY="your-ai-studio-api-key"

# Auth (defaults for dev: bees/brain)
AUTH_USERNAME="bees"
AUTH_PASSWORD="brain"

# Database (Cloud SQL)
DB_INSTANCE_CONNECTION_NAME="project:region:instance"
DB_NAME="ecommerce"
DB_USER="postgres"
DB_PASSWORD="your-password"

# Optional — Valkey (for multi-pod sessions/cache)
VALKEY_HOST=""
VALKEY_PORT="6379"

# Optional — Voice Cloning
CLONE_TTS_VOICE_KEY_MALE="/path/to/male_voice_key.txt"
CLONE_TTS_VOICE_KEY_FEMALE="/path/to/female_voice_key.txt"
```

### 3. Run

```bash
# Terminal 1 — Backend
cd server && python server.py
# Starts on http://localhost:7860

# Terminal 2 — Frontend (dev mode with hot reload)
cd client && npm install && npm run dev
# Opens at http://localhost:5173
```

For production-like local testing:
```bash
cd client && npm run build
cd ../server && python server.py
# Open http://localhost:7860
```

## GKE Deployment

### 1. Provision Infrastructure
```bash
bash infra/setup.sh
```

### 2. Build and Push
```bash
gcloud builds submit \
  --tag us-central1-docker.pkg.dev/voicebot-pipecat-007/voicebot-repo/voicebot:TAG .
```
Use unique tags (e.g., `ai-studio-v15`) to force GKE image pull.

### 3. Deploy
```bash
kubectl create secret generic voicebot-db-secret \
  --from-literal=password=YOUR_DB_PASSWORD
kubectl apply -f k8s/
kubectl get service voicebot-service  # Get external IP
```

## E-Commerce Tools

11 tools for real-time database queries:

| Tool | Description |
|------|-------------|
| `search_products` | Search by name, category, or price range |
| `get_product_details` | Full details for a product by ID |
| `check_stock` | Check product availability (in stock / out of stock only) |
| `get_order_status` | Track order by order ID |
| `get_customer_orders` | Look up orders by customer email |
| `get_order_sop_response` | Get SOP-prescribed response for order inquiries |
| `get_categories` | List all product categories |
| `get_recommendations` | Top products by category or budget |
| `place_order` | Place a new order (with SOP defaults) |
| `process_return` | Process a return for a delivered order |
| `end_session` | End the call (with 8s guard against premature triggers) |

### SOP-Driven Order Responses

Order inquiry responses are generated by a **deterministic SOP engine** (`sop_engine.py`), not by the LLM. The engine maps order attributes to exact prescribed responses:

- **Confirmation Awaited** — Payment gateway issues (prepaid / mixed payment)
- **Confirmed within TAT** — Dispatch timeline and EDD information
- **Not dispatched within TAT** — Complaint follow-up or new complaint creation
- **Cancelled (COD)** — Customer request, unavailability, or delay (no refund)
- **Cancelled (Prepaid)** — Customer request or unavailability (with refund details)
- **Fallback** — Generic status + offer CC transfer

## Architecture

See [ARCHITECTURE.md](./ARCHITECTURE.md) for detailed breakdown of components, latency optimizations, audio quality measures, and deployment configuration.

## License

This project is licensed under the MIT License.
