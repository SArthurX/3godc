# CloudPrint (3godc)

**English | [繁體中文](./README.zh-TW.md)**

An automated 3D printing cloud platform designed around a warm Japanese atelier & ceramic craft aesthetic (with built-in English / Traditional Chinese i18n).

Built with a decoupled, cloud-native architecture:
- **Edge & Frontend**: Vue 3 + Vite + Tailwind CSS v4 + Three.js (in-browser STL & G-code toolpath preview) hosted on **Cloudflare Workers + R2 + D1**
- **Backend & Slicing**: FastAPI (`cloudprint-backend`) + headless **OrcaSlicer** microservice (`orca/`) + lightweight JSON email microservice (`mailer/`) + standalone **Telegram Bot** alerts, running on Oracle Cloud Ampere A1 (ARM64) or local/self-hosted Docker
- **Multi-Printer Hardware Control**: Unified `PrinterDriver` abstraction supporting **Klipper / Moonraker**, **Bambu Lab LAN Mode + AMS** (via the lightweight [`bambu-bridge`](./bambu-bridge/README.md) gateway), and manual fulfillment printers — with slicing and order intake fully decoupled from physical printer power state

---

## Key Features

- **Instant Slicing & Quoting**: Multi-file `.stl` / `.3mf` upload, OrcaSlicer auto-arrange, print strength presets, material-first auto-dispatch across idle printers, and two-tier edge + backend caching
- **Commerce & Logistics**: Pluggable payment & logistics layer (ECPay Credit / ATM / CVS + 7-ELEVEN C2C store map, verified combine-order free shipping, coupons, or payment-free queue mode)
- **Live Monitoring & Timelapse**: Real-time SSE telemetry, per-printer WebSocket camera streaming (with 60s one-time tickets, 1-minute post-print window, and admin customer-stream pause), and automatic HD timelapse upload to R2
- **Admin Console (`/admin`)**: Dual-track auth (Cloudflare Zero Trust Access JWT / `ADMIN_TOKEN`), 6-tab dashboard covering order queue & reprint, multi-printer CRUD, `.3mf` profile management, slicing analytics, dynamic pricing/Telegram settings, and cross-service live log streaming

---

## Documentation

Full technical documentation is maintained in [`docs/`](./docs/) (currently written in Traditional Chinese):

- 📘 **[Vision & Architecture (`docs/VISION.md`)](./docs/VISION.md)** — Product vision, system topology, storage design, API reference, and roadmap
- ⚙️ **[System Workflow (`docs/WORKFLOW.md`)](./docs/WORKFLOW.md)** — End-to-end slicing, caching, checkout/webhook flows, dispatch, security, and CI/CD
- 🔐 **[API Auth & Keys (`docs/API_AUTH.md`)](./docs/API_AUTH.md)** — Authentication boundaries, Cloudflare Zero Trust JWT, `ADMIN_TOKEN`, and order `access_token`
- 🔌 **[Partner Integration (`docs/PARTNER_INTEGRATION.md`)](./docs/PARTNER_INTEGRATION.md)** — Internal partner gateway, cross-domain store map, and HMAC callbacks
- 📜 **[Changelog & Security Audit (`docs/CHANGELOG.md`)](./docs/CHANGELOG.md)** — Feature matrix, security audit tracker (SEC-01~12), and release history
- 🗺️ **[Docs Index (`docs/README.md`)](./docs/README.md)** — Documentation map
- 🖨️ **[Bambu Lab Home Bridge (`bambu-bridge/README.md`)](./bambu-bridge/README.md)** — Running the `uv`-managed Bambu LAN gateway (MQTTS / FTPS / Camera) on Raspberry Pi

---

## Quick Start

### Backend (FastAPI)
```bash
cd cloudprint-backend
cp .env.example .env
uv run uvicorn app.main:app --reload --port 8000
```

### Frontend (Vue 3)
```bash
cd cloudprint-frontend
npm ci
npm run dev
```

---

## License

This project is licensed under the **[GNU General Public License v3.0 (GPL-3.0)](./LICENSE)**.
