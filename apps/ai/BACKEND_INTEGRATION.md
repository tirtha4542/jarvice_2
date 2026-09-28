# JARVIS AI — Backend Integration Contract & Team Message

---

## 📬 Message to the Backend Development Team

**Subject: AI ↔ Backend Integration Requirements — JARVIS Autonomous Restaurant System**

Hi Team,

I am the AI developer on the JARVIS project. I have completed and hardened the full AI service (`apps/ai`). The AI is working, tested, and production-ready on our side.

To connect the AI to your backend, your team needs to implement **5 HTTP routes** under the `/internal` prefix. These routes are the only communication channel between the AI and the backend — the AI never touches your database directly.

Please read this document carefully and implement all 5 routes before we begin integration testing.

---

## 🔐 Authentication Between AI and Backend

Every request the AI makes to your backend will include this header:

```
Authorization: Bearer <INTERNAL_API_SERVICE_TOKEN>
```

You and I need to agree on one shared secret string and each put it in our own `.env`:

| Service | Variable Name | Value |
|---------|--------------|-------|
| `apps/ai` (.env) | `INTERNAL_API_SERVICE_TOKEN` | `<shared_secret>` |
| `apps/api` (.env) | `INTERNAL_API_SERVICE_TOKEN` | `<same shared_secret>` |

**Generate a strong secret** (run once and share securely — NOT via chat or email):
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

> ⚠️ This secret gives full system-level access. Share it only via a secure channel (1Password, AWS Secrets Manager, etc.)

---

## 🛣️ The 5 Routes You Must Implement

All routes are under: `POST/GET http://<your-backend>/internal/...`

---

### Route 1 — `POST /internal/auth/resolve-actor`

**Purpose**: Convert a user's JWT (or the AI's service token) into a structured `ActorContext`.  
The AI never decodes JWTs itself — it sends the raw token to you and you return the resolved actor.

**Request body:**
```json
{ "token": "<raw bearer token from the user>" }
```

**Response (200 OK):**
```json
{
  "actor_type": "USER",
  "acting_user_id": "42",
  "ai_agent_id": null,
  "organization_id": "8",
  "restaurant_id": "8",
  "branch_id": "8",
  "permissions": ["menu.read", "orders.read", "orders.write", "tables.read"],
  "resource_scope": {
    "table_id": "15",
    "table_code": "T3",
    "table_session_id": "101",
    "guest_session_id": "55",
    "tables": ["T3"]
  }
}
```

**Error responses:** `401` if token is invalid/expired, `403` if token is valid but not authorized.

**Notes:**
- If the token equals your `INTERNAL_API_SERVICE_TOKEN`, return a SYSTEM actor with `permissions: ["*"]`
- The AI relies entirely on the `permissions[]` and `resource_scope{}` you return — these control everything JARVIS can see and do

---

### Route 2 — `GET /internal/context/bootstrap`

**Purpose**: Provide a minimal operational snapshot for the AI's system prompt at session start.

**Query parameters:**
```
?actor_id=<acting_user_id>&branch_id=<branch_id>
```

**Response (200 OK):**
```json
{
  "assigned_tables": ["T1", "T2", "T5"],
  "active_sessions": [
    { "id": 101, "status": "active", "table_id": 15 },
    { "id": 102, "status": "active", "table_id": 16 }
  ]
}
```

**Performance requirement**: This endpoint should be served from **Redis cache**, not a live DB join. The AI calls this once per conversation turn.

---

### Route 3 — `POST /internal/tools/execute`

**Purpose**: Execute a tool the AI has decided to call (e.g., `get_menu`, `get_order_status`).  
Your backend applies authorization, fetches data, and returns it.

**Request body:**
```json
{
  "tool": "get_menu",
  "args": { "low_stock_only": false },
  "scope": {
    "organization_id": "8",
    "branch_id": "8"
  },
  "actor": { <full ActorContext object> }
}
```

**Response (200 OK — success):**
```json
{
  "ok": true,
  "data": {
    "items": [
      { "name": "Wagyu Burger", "price": 18.50, "category": "Mains" }
    ]
  }
}
```

**Response (200 OK — requires human confirmation, for high-risk write tools):**
```json
{
  "ok": false,
  "pending_confirmation_id": "conf_abc123",
  "data": { "summary": "Cancel order #99 for Table T1?" }
}
```

**The full list of tools the AI will call:**

| Tool Name | Required Permission | What it fetches |
|-----------|-------------------|-----------------|
| `get_menu` | `menu.read` | Branch menu items, prices, categories |
| `get_table_status` | `tables.read` | Single table status (args: `table_id`) |
| `get_order_status` | `orders.read` | Order status (args: `order_id?`) |
| `get_kitchen_queue` | `orders.read` | Kitchen preparation queue (args: `station?`) |
| `get_branch_summary` | `reports.read` | Executive branch KPIs |
| `get_audit_events` | `reports.read` | Recent audit logs |
| `get_table_bill` | `payments.read` | Table bill breakdown (args: `table_id`) |
| `get_inventory` | `inventory.read` | Stock levels (args: `low_stock_only?`) |

> The AI is **read-only for now** — all 8 tools above are read operations. Write tools will be added later via a formal change request.

---

### Route 4 — `POST /internal/tools/execute/confirm`

**Purpose**: Complete a high-risk action after the human user has confirmed it in the UI.

**Request body:**
```json
{
  "pending_confirmation_id": "conf_abc123",
  "actor": { <full ActorContext object> }
}
```

**Response (200 OK):**
```json
{ "ok": true, "data": { "message": "Order #99 cancelled successfully." } }
```

---

### Route 5 — `POST /internal/audit`

**Purpose**: Receive an audit log record for every AI tool call.  
Uses the **same audit schema** as human-initiated actions — no special AI handling needed.

**Request body:**
```json
{
  "actorType": "USER",
  "actingUserId": "42",
  "aiAgentId": "waiter_ai_v1",
  "organizationId": "8",
  "branchId": "8",
  "action": "get_menu",
  "resource": {},
  "before": null,
  "after": { "action": "query_menu", "count": 12 },
  "authorizationResult": "ALLOW",
  "timestamp": "2026-09-28T09:30:00.000Z",
  "source": "apps-ai"
}
```

**Response**: `202 Accepted` — fire and forget.

---

## 🌐 Network & CORS Requirements

| Setting | Value |
|---------|-------|
| AI base URL (for your frontend to call) | `http://localhost:8000` (dev) or your prod domain |
| Backend internal base URL (for AI to call) | Set `INTERNAL_API_BASE_URL` in `apps/ai/.env` |
| CORS on AI service | Set `ALLOWED_ORIGINS` in `apps/ai/.env` to your frontend domain |

Your frontend needs to:
1. Get a JWT from your backend (`POST /auth/login`)
2. Pass that JWT as `Authorization: Bearer <token>` to the AI endpoints:
   - `POST http://<ai-url>/ai/chat` — text chat
   - `POST http://<ai-url>/ai/chat/stream` — streaming SSE chat
   - `POST http://<ai-url>/ai/voice/transcribe` — voice to text
   - `POST http://<ai-url>/ai/voice/synthesize` — text to speech

---

## ✅ Integration Checklist (Backend Team)

```
[ ] Implement POST /internal/auth/resolve-actor
[ ] Implement GET  /internal/context/bootstrap
[ ] Implement POST /internal/tools/execute  (for all 8 tools in the table above)
[ ] Implement POST /internal/tools/execute/confirm
[ ] Implement POST /internal/audit  (202 Accepted)
[ ] Add INTERNAL_API_SERVICE_TOKEN validation on all /internal/* routes
[ ] Share the INTERNAL_API_SERVICE_TOKEN with the AI developer via secure channel
[ ] Share your backend base URL so the AI dev can update INTERNAL_API_BASE_URL
[ ] Confirm the allowed frontend origin URL so AI dev can set ALLOWED_ORIGINS
```

---

## ✅ Integration Checklist (AI Side — already done)

```
[x] All 5 contract routes consumed in internal_client.py
[x] JWT never decoded by AI — delegated 100% to backend
[x] Scope (org_id, branch_id) always injected from actor, never from LLM args
[x] Permission-gated tools (LLM only sees tools it's allowed to call)
[x] Rate limiting: 30 req/min per IP on all chat endpoints
[x] Audit on every tool call (same schema as human actions)
[x] CORS restricted to configured origins
[x] Auth required on all endpoints including TTS
[x] Input length limits (message: 2000 chars, TTS text: 1000 chars)
[x] Redis-backed conversation memory with in-memory fallback
[x] Groq model fallback chain on rate limit
[x] Exception details NOT forwarded to client
```

---

## 📞 Contact

For questions about the AI contract, reach the AI developer at:
- **AI Service Repo**: https://github.com/tirtha4542/jarvice_2
- **Reference file**: `apps/ai/internal_client.py` — full contract is documented at the top of the file

Thank you, and looking forward to integration!

— JARVIS AI Developer
