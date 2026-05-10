# TrendSync Brand Factory

AI-powered fashion design platform built on a **multi-provider AI stack** — OpenAI for reasoning, conversation, voice, and real-time web search; Google Gemini for product imagery and multi-image composites; Fal (Grok / Veo3) for cinematic ad video; Foxit for professional PDF output. From "what's trending right now?" to a manufacturer-ready PDF tech pack and a 8–20-second ad video, the entire fashion design loop happens in a single dashboard.

> **About this variant** — this repo is the OpenAI-first edition of TrendSync Brand Factory. The voice agent, design companion, trend search, collection planning, tech pack generation, and storyboard authoring all run on the OpenAI Agents SDK / Responses API. Image generation and image editing remain on Gemini 3 Pro Image (Vertex AI) because nothing else matches it on multi-image composite for the "dress this model in this garment" flow. Ad video runs on Fal — defaulting to `xai/grok-imagine-video/image-to-video`, with `fal-ai/veo3/fast/image-to-video` as a drop-in alternate.

## Inspiration

The fashion industry loses billions annually to trend misalignment — brands design collections months in advance, only to find they've missed what consumers actually want. Independent designers face the same cycle: manually scrolling Instagram, guessing at trends, and hoping their collections will land. What if AI could close that gap entirely? What if a single platform could analyze real-time global fashion trends, generate brand-compliant product imagery, dress AI fashion models in those products, produce manufacturing-ready tech packs as professionally formatted PDFs, and create ad-ready video content — all from one dashboard?

The "aha" moment came when I imagined the runway video feature: a designer uploads their brand, and AI generates a video of their future collection on a runway. "This can be your future you." That emotional hook — seeing your vision materialized before you've even cut fabric — became the soul of TrendSync Brand Factory. The practical backbone became Foxit — because a fashion collection isn't real until it's a PDF you can send to a manufacturer.

## What it does

TrendSync Brand Factory is an end-to-end AI fashion design platform. Each capability is wired to the model that does it best:

- **Trend Intelligence Engine** — `OpenAI Responses API` with the hosted `web_search` tool analyzes real-time fashion trends across 6 global markets (LA, NYC, London, Tokyo, Paris, Seoul), broken down by colors, silhouettes, materials, themes, and celebrity influence — sourced from live web data, not stale datasets. Default model `gpt-5-mini` (overridable to `gpt-4.1` or `gpt-5.5` via `OPENAI_TREND_MODEL`); reasoning effort `low` because `web_search` rejects `minimal`. Results are cached in Redis with 24-hour TTL to minimize API costs.

- **AI Collection Generator** — `OpenAI gpt-5.5` (Responses API) takes trend insights + brand guidelines and orchestrates a two-phase generation: Phase A plans the collection structure, Phase B expands each product with 200–300 word image prompts. Validation + automated repair (up to 3 retries) ensures every collection is structurally complete. Truncated-JSON repair handles long-output edge cases.

- **AI Image Generation (Gemini 3 Pro Image)** — A two-step pipeline: `OpenAI gpt-5.5` builds a detailed art-direction prompt incorporating brand style, lighting, camera settings, and trend data; then `gemini-3-pro-image-preview` (Vertex AI, `location=global`) renders the actual product image. Images land in Google Cloud Storage (`trendsync-brand-factory-media` bucket) with public URLs, falling back to base64 data URLs when needed.

- **Surgical Image Editing** — `gemini-3-pro-image-preview` handles in-place edits ("change off-white to black", "swap the sole color"), gated by a **surgical-vs-global classifier** that decides whether to recolor *only the named region* or to apply a brand-wide palette shift. The classifier recognizes preservation language ("preserve", "intact", "leave the upper untouched"), AI-rephrased instructions from the design companion, and short voice phrasings — covered by a regression test suite at [`trendsync-backend/tests/test_edit_classifier.py`](trendsync-backend/tests/test_edit_classifier.py).

- **Company Models Catalog** — A new shared catalog of 12 AI-generated fashion models (`OpenAI gpt-image-1.5`) representing diverse demographics, body types, and aesthetics. Stored in a public Supabase table (`company_models`), available across all brands. Surfaces as a dedicated "Company Models" tab and the **Model Selection Modal** that appears before video generation.

- **Model + Product Composite** — One of the platform's most distinctive flows: pick a company model, pick a product, and `gemini-3-pro-image-preview` (multi-image input) dresses the model in the garment while preserving face, pose, skin tone, and proportions. Empirically only Gemini 3 Pro Image handles this composite reliably — `gemini-2.5-flash-image` returns `FinishReason.NO_IMAGE` for the same multi-image prompt regardless of phrasing. See [`trendsync-backend/shared/model_composite.py`](trendsync-backend/shared/model_composite.py).

- **Brand Guardian** — A rule-based compliance engine (no AI, pure math) that scores every generated product against the brand's color palette (Euclidean RGB distance), camera settings, lighting temperature, and negative prompts. Compliance scores are stored per product and displayed in the gallery view.

- **Lux — the OpenAI Agents SDK Design Companion** — A conversational design assistant built on the **OpenAI Agents SDK Python** (`from agents import Agent, Runner, function_tool`) backed by `gpt-5.5`. Lux owns 7 typed tools (image analysis, surgical image editing, brand-compliance adjustment, trend fetching, validation, image variation, save-design) and converses naturally about a designer's product. Lives at [`trendsync-backend/services/main-backend/design_agent.py`](trendsync-backend/services/main-backend/design_agent.py).

- **Voice Design Companion (OpenAI Realtime, Node.js)** — A standalone Node.js microservice (`services/voice-companion/`) that bridges the browser to **OpenAI Realtime** (`gpt-realtime` model, fallback `gpt-4o-realtime-preview`) over a WebSocket proxy. Bidirectional raw PCM audio streams as **binary** WS frames — no JSON+base64 overhead — for minimal latency. Whisper handles transcription with `language: 'en'` pinning to prevent drift into other languages. The voice agent shares all the design tools and adds 3 voice-only ones: ad video generation, page navigation, and one-shot collection generation. Frontend client at [`src/components/voice/VoiceCompanion.tsx`](src/components/voice/VoiceCompanion.tsx).

- **Tech Pack Generator** — `OpenAI gpt-5.5` (Responses API) produces manufacturing-ready technical specifications — fabric details, measurements, construction notes, quality control standards, packaging — from a single product description. Tech packs are persisted to Supabase as the **single source of truth**: the `techpack_json` column with a `techpack_generated` flag ensures PDFs always reflect exactly what the designer approved in the UI, never a re-hallucinated variation.

- **Foxit Professional PDF Pipeline** — Tech packs and collection lookbooks are generated as professionally styled PDFs using Foxit's cloud APIs. See dedicated section below — this section is intentionally unchanged from the original Gemini build because the document layer is provider-agnostic.

- **Ad Video Generator (Fal)** — The flagship cinematic feature. `OpenAI gpt-5.5` plans a 5-scene storyboard (hook, hero, detail, lifestyle, CTA), then each scene is rendered as an image-to-video clip on **Fal** with the product image as a reference. Default model is `xai/grok-imagine-video/image-to-video`; alternates `fal-ai/veo3/fast/image-to-video` for audio-bearing clips. Duration is configurable (8 / 15 / 20 seconds), aspect ratio is auto-detected from the source image. Videos are stored in Google Cloud Storage. Live elapsed-time indicators show generation progress.

- **Product Video** — Same Fal pipeline but for single-product Reels-style clips, surfaced in the product detail modal. Useful for social-first posts where a designer wants a 5–8s loop of a single garment in motion.

- **Miro Tech Pack Export** — Send a tech pack straight to a Miro board for collaborative review with the production team — auto-creates a structured board with sections, measurement tables, and reference images.

- **Login Monitoring** — Every sign-in is double-logged: a `login_audit` record in Supabase (user ID, browser, timestamp) plus a real-time email notification via Resend API, providing instant awareness of platform activity.

## How Foxit Powers Professional Document Output

Foxit's document automation APIs are central to TrendSync's professional output pipeline. We use **Foxit PDF Services** for document conversion, compression, and merging — creating a complete "generate, process, deliver" workflow that turns AI-generated fashion data into manufacturer-ready documents.

### The Problem Foxit Solves

AI can generate brilliant fashion collections, but the fashion industry runs on PDFs. Manufacturers need tech packs. Buyers need lookbooks. Emails need attachments. Without professional document output, an AI platform is just a demo. Foxit bridges the gap between AI intelligence and industry-standard deliverables.

### Architecture: DOCX-to-PDF Pipeline

```
Designer clicks "Download PDF"
        |
   POST /generate-techpack-pdf
        |
        v
   Backend (foxit_service.py)
        |
        +-- Step 1: python-docx builds styled DOCX (local)
        |   - Navy header bar with brand name + product name
        |   - 4-column product info table (SKU, Category, Price, Persona...)
        |   - 7 styled sections with blue heading bars
        |   - Alternating-row measurements table (XS-XL)
        |   - Foxit-branded footer
        |
        +-- Step 2: Upload DOCX to Foxit PDF Services (cloud)
        |   POST /pdf-services/api/documents/upload
        |   -> returns documentId
        |
        +-- Step 3: Convert DOCX to PDF (cloud)
        |   POST /pdf-services/api/documents/create/pdf-from-word
        |   -> returns taskId -> poll until COMPLETED -> resultDocumentId
        |
        +-- Step 4: Compress PDF (cloud)
        |   POST /pdf-services/api/documents/modify/pdf-compress
        |   -> MEDIUM compression level -> poll -> download
        |
        +-- Step 5: Download final PDF
        |   GET /pdf-services/api/documents/{id}/download
        |
        v
   Return base64 PDF -> Frontend downloads to user's device
```

### Lookbook Generation (Collection Export)

The "Export Lookbook" feature demonstrates Foxit's **PDF merge capability** — combining multiple documents into a single professional deliverable:

```
Designer clicks "Export Lookbook"
        |
   POST /generate-lookbook
        |
        v
   For each product in collection:
        +-- Build individual DOCX (python-docx)
        +-- Upload to Foxit -> Convert to PDF
        |
   Foxit PDF Services: Merge all PDFs
        POST /pdf-services/api/documents/enhance/pdf-combine
        -> poll -> resultDocumentId
        |
   Foxit PDF Services: Compress merged PDF
        POST /pdf-services/api/documents/modify/pdf-compress
        -> poll -> download
        |
        v
   Return single lookbook PDF with all products
```

### Single Source of Truth Pattern

Tech packs are **saved to the database before PDF generation is allowed**. The backend endpoint returns HTTP 400 if no saved tech pack exists. This prevents the AI from hallucinating different values between what the designer sees in the UI and what appears in the PDF. The `_merge_product_into_techpack()` function merges product data (always authoritative) on top of AI-generated specs, ensuring consistency across every output format.

### Why Foxit Was Essential

1. **Professional Styling** — `python-docx` builds richly styled documents — navy header bars, alternating table rows, branded color palette, proper typography — that look like they came from a design agency, not a code generator.
2. **Cloud Conversion** — Foxit's PDF Services API handles DOCX-to-PDF conversion server-side with no local LibreOffice or headless browser dependency. The async task pattern (submit → poll → download) is reliable and production-ready.
3. **PDF Compression** — Fashion tech packs with detailed specs can be large. Foxit's compression (MEDIUM level) reduces file sizes for email attachments and faster downloads, with graceful fallback if compression fails.
4. **PDF Merging** — The lookbook feature — combining 5–20 individual tech pack PDFs into one document — would require complex local PDF manipulation. Foxit's `pdf-combine` endpoint handles it cleanly in the cloud.
5. **No Infrastructure Overhead** — Simple auth (`client_id` + `client_secret` headers), RESTful API, and the async polling pattern integrates naturally with Python's `httpx`. Zero DevOps burden.

## Brand Guardian — How Validation Works

The Brand Guardian is a **rule-based compliance engine** (not hardcoded scores, not AI). It validates every product's design specification against the brand's style configuration in real-time.

### Validation Checks

| Check | What It Does | Severity |
|-------|-------------|----------|
| **Color Palette** | Extracts hex colors from the product's `color_scheme` and measures Euclidean RGB distance against the brand palette. If distance > 30 (perceptually different), it flags a violation. | `suggestion` |
| **Camera Settings** | Checks focal length (converted to FOV) and camera angle against brand-defined min/max ranges. | `warning` |
| **Lighting** | Compares lighting temperature (warm vs cool) against the brand's configured color temperature (e.g., 5000K). | `suggestion` |
| **Negative Prompts** | Scans product description and object descriptions for forbidden terms defined in brand style (e.g., "blurry", "low quality"). | `critical` |

### Scoring Formula

```
compliance_score = 100 - (critical x 25) - (warning x 10) - (suggestion x 3)
```

- **100%** = No violations found — product fully matches brand guidelines
- **75–99%** = Minor suggestions (e.g., trend colors differ from brand palette)
- **50–74%** = Warnings present (e.g., camera angle out of range)
- **<50%** = Critical violations (e.g., forbidden terms in description)

Brand style rules live in the **Supabase `brand_styles` table** as a JSONB column (`style_json`), configured via the Brand Style Editor page. Implementation: [`trendsync-backend/shared/brand_guardian.py`](trendsync-backend/shared/brand_guardian.py).

## How I built it

The architecture is a **multi-provider, three-tier system**: each AI capability is wired to the model that does it best, behind a unified FastAPI gateway.

### Frontend
React 18 + TypeScript + Vite with a custom neumorphic pastel design system. Every AI interaction goes through a centralized API client (`src/lib/api-client.ts`) — zero direct provider calls from the browser, keeping all API keys server-side. The Vite dev server proxies `/api/resend/*` to the Resend email API.

### Backend (FastAPI + Node.js microservices)

| Service | Port | Stack | Purpose |
|---|---|---|---|
| Main Backend | 8000 | FastAPI (Python) | API gateway: trends, collections, image gen + edit, design companion, tech packs, Foxit PDF, Miro export, ad video orchestration, voice WS proxy |
| Video Generation | 8001 | FastAPI (Python) | Fal API client for ad video + product video (Grok / Veo3 image-to-video, async polling, GCS upload) |
| Voice Companion | 8002 | **Node.js + ws + OpenAI** | OpenAI Realtime WebSocket proxy. Routes audio/text frames between browser and `gpt-realtime`, dispatches function calls back into HTTP endpoints. |

### AI provider matrix

| Capability | Provider | Model | Notes |
|---|---|---|---|
| Trend search | **OpenAI** | `gpt-5-mini` (default) / `gpt-4.1` / `gpt-5.5` | Responses API + hosted `web_search` tool, effort `low` |
| Collection planning | **OpenAI** | `gpt-5.5` | Two-phase generation + JSON repair |
| Image art-direction prompt | **OpenAI** | `gpt-5.5` | Builds a 200–300 word prompt for Gemini |
| Product image generation | **Gemini** | `gemini-3-pro-image-preview` | Vertex AI, `location=global`, PNG → GCS |
| Image editing (surgical / global) | **Gemini** | `gemini-3-pro-image-preview` | Classifier-gated edit mode |
| Model + product composite | **Gemini** | `gemini-3-pro-image-preview` | Multi-image input — only Pro Image works for this |
| Company models seeding | **OpenAI** | `gpt-image-1.5` | One-time catalog seed of 12 models |
| Tech pack generation | **OpenAI** | `gpt-5.5` | Responses API |
| Design companion (Lux) | **OpenAI** | `gpt-5.5` | OpenAI Agents SDK Python (`@function_tool`) |
| Voice companion | **OpenAI** | `gpt-realtime` (fallback `gpt-4o-realtime-preview`) | Realtime WS, raw PCM audio |
| Ad / product video storyboard | **OpenAI** | `gpt-5.5` | 5-scene structured plan |
| Ad / product video generation | **Fal** | `xai/grok-imagine-video/image-to-video` (default) or `fal-ai/veo3/fast/image-to-video` | Async queue + polling, auto aspect-ratio detection |
| Brand Guardian | **None (rules)** | — | Pure math: RGB distance, camera/lighting bounds, negative-term scan |
| PDF / DOCX / merge / compress | **Foxit** | PDF Services API | DOCX-to-PDF, compress, combine |

### Document layer
**Foxit PDF Services** handles DOCX-to-PDF conversion, compression, and multi-document merging. `python-docx` generates styled DOCX files locally; Foxit's cloud handles the rest.

### Database & Auth
Supabase (PostgreSQL + Auth) with Row-Level Security across 12 tables (now including `company_models` for the shared catalog), a Redis caching layer for trend insights, and a `login_audit` table for security monitoring.

### Cloud Storage
Google Cloud Storage bucket (`trendsync-brand-factory-media`) for product images, model composites, and ad/product videos. Service-account split: `eimis-bot` for Vertex AI auth (Gemini), `erica-bot` for GCS uploads — separating compute identity from storage identity.

### Email
Resend API for login notification emails (admin alerts on every sign-in) and tech pack email delivery with PDF attachments.

### Key endpoints

```
POST /trends                       — OpenAI web_search trend insights
GET  /trends/celebrities           — Celebrity influence list
POST /generate-collection          — OpenAI gpt-5.5 two-phase plan
POST /generate-image               — Gemini 3 Pro Image
POST /edit-image                   — Surgical/global classifier + Gemini edit
POST /generate-model-composite     — Gemini multi-image (model + product)
POST /design/chat                  — Lux (OpenAI Agents SDK)
POST /adk/design-companion         — Same agent, kept under legacy path for FE compat
POST /generate-techpack            — OpenAI gpt-5.5 tech specs
POST /generate-techpack-pdf        — Foxit DOCX → PDF
POST /generate-techpack-docx       — Foxit DOCX (no PDF conversion)
POST /generate-lookbook            — Foxit merge of N tech packs
POST /generate-ad-video            — OpenAI storyboard + Fal video
POST /generate-product-video       — Fal product clip
POST /send-techpack-to-miro        — Push to Miro board
POST /create-techpack-miro-board   — Create new Miro board
POST /save-design                  — Persist design adjustments
GET  /debug/last-edit              — Diagnostic: last image-edit input/output/prompt
WS   /ws/voice-companion/{sid}     — Proxy to OpenAI Realtime via Node.js voice service
```

## Challenges I ran into

**OpenAI `web_search` is incompatible with `reasoning.effort: minimal`.** Like Gemini's Google Search grounding banning `response_mime_type=application/json`, OpenAI rejects `web_search` calls with minimal effort. Solution: pin trend search to `effort=low` and accept the slight latency cost.

**`gpt-5.x` rejects the `temperature` parameter entirely.** They're reasoning models — temperature is a `gpt-4.x` concept. The trend engine inspects the model name and only passes `temperature` for the `gpt-4.x` family.

**OpenAI Realtime requires a Realtime-class model.** A long debugging session traced a "Voice agent stuck on Listening..." bug to an attempt to connect with `gpt-5.5` (a reasoning model, not a Realtime model). Realtime needs `gpt-realtime` or `gpt-4o-realtime-preview`. The wrong-model error mode is silent — the WS opens but audio frames never get processed.

**`ws@8.x` `Buffer.isBuffer(data)` is always true.** The single most insidious bug in the voice agent: the `ws` library always returns Node `Buffer` instances even for text frames, so a naive `if (Buffer.isBuffer(data))` branch routed every text message to the binary handler. Fixed by switching the dispatch to the `isBinary` flag. This took several debugging passes — the take-away was logged to memory and reflected in [`trendsync-backend/services/voice-companion/websocket-server.js`](trendsync-backend/services/voice-companion/websocket-server.js).

**Voice agent language drift.** The realtime model would start in English then spontaneously drift to Korean or Indonesian mid-sentence. Fix: pin language in two places — the system prompt instruction *and* `input_audio_transcription: { model: 'whisper-1', language: 'en' }`.

**Image edit classifier missed AI-rephrased instructions.** When Lux paraphrased "change off-white to black" into "change all off-white areas while preserving the red upper..." the surgical/global classifier saw no `from`, no `swap`, no `replace the` — defaulted to GLOBAL — and the whole shoe came back black. Fix: expanded the surgical-marker list to include preservation/scope language ("preserv", "intact", "leave ", "areas of", "specifically") and added a 2-color naming regex so verbatim voice phrasings ("change blue to green") classify correctly without a connector. Regression-tested at [`trendsync-backend/tests/test_edit_classifier.py`](trendsync-backend/tests/test_edit_classifier.py).

**`gemini-2.5-flash-image` returns `NO_IMAGE` for multi-image composites.** Empirically, the only Gemini model that reliably handles "dress this person in this garment" with two image inputs is `gemini-3-pro-image-preview`. Phrasing didn't matter — 2.5 Flash Image refused the composite.

**Fal model duration semantics differ.** `xai/grok-imagine-video/image-to-video` takes integer seconds (no audio). `fal-ai/veo3/fast/image-to-video` takes string `"8s"` and supports audio. The video service detects the model name and dispatches the right payload shape, with explicit duration validation per model.

**Aspect-ratio mismatch in the ad video player.** Using the source product image as a `<video poster>` caused a brief letterbox flash when the video started. Fix: drop the poster, set `preload="metadata"` so the first frame is the thumbnail.

**JPEG-as-JSON parse errors from Supabase.** Intermittent 504s from Supabase Storage returned HTML in JSON-typed responses. Hardened [`src/lib/image-storage.ts`](src/lib/image-storage.ts) with explicit retry on HTML-as-JSON detection.

**Foxit async task pattern.** Foxit operations are async — submit a task, get a `taskId`, poll until `COMPLETED`. Implementing reliable polling with 120s timeouts and graceful fallbacks (return uncompressed PDF if compression fails) required careful engineering.

**PDF data consistency.** AI-generated tech packs can hallucinate different values across calls. Solution: save the tech pack to Supabase once (`techpack_generated: true` flag) and enforce that the PDF endpoint only accepts pre-saved data.

**Supabase RLS infinite recursion.** A policy on `user_profiles` that checked admin status by querying `user_profiles` itself created an infinite loop. Replaced with JWT-based role checks.

## Accomplishments that I'm proud of

**A genuine multi-provider AI architecture.** Most apps are single-vendor. TrendSync routes each capability to the model that's empirically best at it — OpenAI for reasoning + voice + search, Gemini for imagery, Fal for video — without leaking that complexity to the user.

**Real-time trend intelligence that actually works.** OpenAI's hosted `web_search` tool produces trend reports that match what you'd see on Vogue or WGSN. This isn't hallucinated fashion advice — it's AI-synthesized current market intelligence.

**End-to-end pipeline in one platform.** From trend analysis → collection planning → image generation → brand compliance → tech packs → professional PDFs → ad videos → Miro export. A designer can go from "what's trending?" to "here's my manufacturer-ready collection with a promo video" in a single session.

**The Lux + Voice dual modality.** Same OpenAI Agents SDK tool definitions feed both the text design companion and the voice agent. Whether you're typing "make this more streetwear" or saying it out loud, you hit the same backend tools — and the surgical image-edit classifier behaves identically for both paths.

**Professional document output via Foxit.** Foxit's DOCX-to-PDF + merge + compress pipeline is the difference between a hackathon demo and a production tool. The lookbook merge feature (combining 5–20 tech pack PDFs into one) is something manufacturers actually need.

**Single source of truth architecture.** Save to DB once, generate PDF from saved data only, clear on design changes — eliminates the #1 risk of AI-generated documents: inconsistency between UI and PDF.

**Zero API keys in the browser.** Every OpenAI, Gemini, Fal, and Foxit call goes through the FastAPI backend. The frontend is a pure presentation layer — secure by architecture, not by obscurity.

**The Model + Product composite.** The "dress this AI fashion model in this garment" flow is the kind of thing that requires three model tries to discover what works (`gemini-2.5-flash-image` failed; `gemini-3-pro-image-preview` succeeded). Now any designer can pick a model from the catalog, pick a product, and get a photorealistic editorial shot — no Photoshop, no actual photoshoot.

**Observable image editing.** When the "off-white → black turned the whole shoe black" bug hit, we built five layers of observability — verbose backend logs, `/tmp/last-edit-{input.jpg,output.png,prompt.txt}` artifacts, a `/debug/last-edit` HTML preview endpoint, browser console breadcrumbs, and a regression test file — so the same class of bug can be diagnosed in minutes next time.

## What I learned

**Pick the right provider for each capability, not the right vendor for everything.** Going OpenAI-first was the correct choice for reasoning, voice, and live search. Going Gemini-first was the correct choice for image generation and multi-image composites. Going Fal-first was the correct choice for video. Don't fight the model — pick the one that already wants to do your job.

**Reasoning models are a different tool from chat models.** `gpt-5.5` is brilliant for tech pack generation and storyboard planning, but it's not a Realtime model and it doesn't accept `temperature`. The provider's docs hint at this; production debugging makes it concrete.

**Hosted tools (web_search, function calling) collapse a lot of glue code.** The OpenAI Agents SDK's `@function_tool` decorator + `Runner.run()` replaces what was previously hundreds of lines of ADK session management and tool dispatch.

**Architecture matters more than model size.** The biggest wins came from designing the right prompts, caching strategy, classifier (surgical-vs-global), and document pipeline — not from switching models. A well-structured `gpt-5.5` call with proper context outperformed naive `gpt-5.5` calls with weak prompts every time.

**AI-generated documents need a trust layer.** Show the artifact in the UI first, let the designer review, save to DB, then generate the PDF from saved data. Foxit is the final step turning verified data into a professional deliverable.

**Observability is non-optional when the AI surprises you.** When Lux silently rephrased the user's instruction in a way that broke the classifier, no amount of prompt engineering would have caught it without the verbose logs that print the prompt verbatim.

## What's next for TrendSync Brand Factory

- **Multi-brand portfolio management** — Supporting agencies that manage multiple fashion brands, each with distinct guidelines, from one dashboard.
- **Custom company models** — Let brands generate their *own* model catalog with on-brand demographics and aesthetics, not just the shared 12.
- **Runway video customization** — Expose Fal/Grok parameters — venue style, lighting mood, music genre — so designers can fine-tune the cinematic look.
- **Supplier matching** — Match tech pack specifications against a database of global manufacturers, completing the design-to-production pipeline.
- **Mobile companion app** — A voice-first mobile interface using OpenAI Realtime so designers can iterate on collections away from the desk.
- **Foxit watermarking & interactive PDFs** — Brand watermarks for IP protection during vendor review; clickable navigation, embedded color swatches, and interactive measurement tables in lookbooks.

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite, Tailwind CSS |
| Backend | FastAPI (Python) — 2 services + Node.js voice service |
| Voice runtime | Node.js + `ws` + OpenAI Realtime WebSocket |
| AI — reasoning / chat / search / agents | OpenAI Agents SDK Python, OpenAI Responses API, hosted `web_search`, `gpt-5.5` / `gpt-5-mini` / `gpt-4.1` |
| AI — voice | OpenAI Realtime, `gpt-realtime` (fallback `gpt-4o-realtime-preview`) |
| AI — imagery | Google Gemini 3 Pro Image (`gemini-3-pro-image-preview`) on Vertex AI |
| AI — model catalog seed | OpenAI `gpt-image-1.5` |
| AI — video | Fal API — `xai/grok-imagine-video/image-to-video` (default), `fal-ai/veo3/fast/image-to-video` (alternate) |
| Documents | Foxit PDF Services API, python-docx |
| Database | Supabase (PostgreSQL), Redis cache |
| Storage | Google Cloud Storage |
| Auth | Supabase Auth (JWT + RLS) |
| Email | Resend API |
| Collaboration | Miro REST API |

## Development

### Frontend
```bash
npm install
npm run dev       # http://localhost:5173
npm run typecheck
npm run lint
npm run build
```

### Backend (Python services)
```bash
cd trendsync-backend && pip install -r requirements.txt

# Main API gateway (port 8000)
uvicorn services.main-backend.main:app --host 0.0.0.0 --port 8000 --reload

# Video generation service (port 8001) — Fal
uvicorn services.video-gen-service.main:app --host 0.0.0.0 --port 8001 --reload
```

### Voice service (Node.js, port 8002)
```bash
cd trendsync-backend/services/voice-companion
npm install
npm run dev
```

### Required environment variables (`trendsync-backend/.env`)
```
OPENAI_API_KEY=sk-...
OPENAI_TREND_MODEL=gpt-5-mini        # or gpt-4.1 / gpt-5.5
OPENAI_TREND_EFFORT=low              # web_search rejects "minimal"
OPENAI_VOICE_MODEL=gpt-realtime      # or gpt-4o-realtime-preview
OPENAI_MODEL=gpt-5.5                 # default for collection / techpack / storyboard

GOOGLE_APPLICATION_CREDENTIALS=eimis-bot-service-account.json   # Vertex AI
GCS_CREDENTIALS=erica-bot-service-account.json                  # GCS upload
GOOGLE_CLOUD_PROJECT=...
GCS_BUCKET=trendsync-brand-factory-media

FAL_KEY=...
FAL_VIDEO_MODEL=xai/grok-imagine-video/image-to-video    # or fal-ai/veo3/fast/image-to-video

FOXIT_CLIENT_ID=...
FOXIT_CLIENT_SECRET=...

SUPABASE_URL=https://...supabase.co
SUPABASE_SERVICE_ROLE_KEY=...

RESEND_API_KEY=...
REDIS_URL=redis://localhost:6379     # optional
```

### Tests
```bash
cd trendsync-backend
pytest tests/test_edit_classifier.py     # surgical/global classifier regression
```



# Miro MCP Working Solution (AITX Hackathon Team)

This is the exact flow that worked for us, including the fallback that allows reliable board creation.

## 1) Connect the official Miro MCP in Codex

1. Install the Miro MCP app from Marketplace: [Miro MCP for OpenAI Codex](https://miro.com/marketplace/miro-mcp-for-openai-codex)
2. In Miro, select team: `AITX Community Hackathon and Miro`.
3. Restart Codex (or start a new Codex session).
4. In terminal, authenticate the MCP server:

```bash
codex mcp login miro
codex mcp list
```

If `miro` shows `enabled` + `OAuth`, auth is good.

## 2) Create a Miro developer app and get an OAuth token

1. In Miro Developer settings, create/configure your app.
2. Add Redirect URI:

```text
http://localhost:9876/callback
```

3. Ensure scopes include at least:
   - `boards:read`
   - `boards:write`
   - `team:read`
4. Click **Install app and get OAuth token**.
5. Choose organization and team: `AITX Community Hackathon and Miro`.
6. Copy the access token from the install modal.

## 3) Export env vars (`MIRO_ACCESS_TOKEN`, `MIRO_TEAM_ID`)

```bash
export MIRO_ACCESS_TOKEN="PASTE_ACCESS_TOKEN"
```

Get the team ID from the token introspection endpoint:

```bash
curl -s -H "Authorization: Bearer $MIRO_ACCESS_TOKEN" \
  https://api.miro.com/v1/oauth-token
```

Copy `team.id` from the response, then:

```bash
export MIRO_TEAM_ID="PASTE_TEAM_ID"
```

## 4) Verify REST access before MCP fallback

```bash
curl -s -H "Authorization: Bearer $MIRO_ACCESS_TOKEN" \
  "https://api.miro.com/v2/boards?team_id=$MIRO_TEAM_ID&limit=1"
```

If this returns board data, your token and team ID are correct.

## 5) Add the custom REST MCP server (board-creation fallback)

Use the local server in this repo:
`tools/miro-rest-mcp/server.js`

```bash
codex mcp add miro-rest \
  --env MIRO_ACCESS_TOKEN="$MIRO_ACCESS_TOKEN" \
  --env MIRO_TEAM_ID="$MIRO_TEAM_ID" \
  -- node "/Users/eimis/Documents/HACKTHONS-2025/GOOGLE-AGENT-DEVELOPMENT-KIT/TrendSync Brand Factory Open AI/tools/miro-rest-mcp/server.js"
```

Verify config:

```bash
codex mcp get miro-rest --json
```

## 6) Create a test board ("hello world")

### Option A (recommended): use the script in this repo

```bash
./scripts/create-miro-board.sh --name "hello world"
```

### Option B: direct REST call

```bash
curl -s -X POST "https://api.miro.com/v2/boards" \
  -H "Authorization: Bearer $MIRO_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"name\":\"hello world\",\"description\":\"custom mcp test\",\"teamId\":\"$MIRO_TEAM_ID\"}"
```

Open the returned `viewLink`.

## 7) If board looks blank in browser

In our case, creation worked; visibility issue was browser-side.

1. Hard refresh the board tab.
2. Open the `viewLink` in a new tab or incognito.
3. Reset zoom / fit canvas.
4. If needed, place larger test objects so they are easy to spot.

## Notes

- Keep secrets local; do not commit tokens or client secrets.
- If a token was pasted/shared accidentally, rotate it in Miro Developer settings.
- Use one primary flow for creation: custom `miro-rest` MCP or direct REST script.
