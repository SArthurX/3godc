# CloudPrint Frontend & Cloudflare Worker

Vue 3 + Vite + Tailwind CSS v4 + Three.js 前端 SPA（支援 `zh-TW` / `en` 雙語切換與完整行動版 RWD），搭配 Cloudflare Workers（Assets + R2 + D1）提供邊緣切片快取、切片使用統計上報、資產直出與 SEO / AEO / GEO 強化。

---

## 核心結構

```text
cloudprint-frontend/
├── src/
│   ├── views/          # HomeView (3D 估價), CheckoutView, OrderView, GuideView, ContactView, AdminView
│   ├── components/     # StlPreview, GcodePreview, PriceCard, MaterialSelector, PrintablesImport, CheckoutForm, LiveStream, admin/* (六大後台分頁)
│   ├── composables/    # useStlViewer, useGcodeViewer, useSliceEstimate, useSiteConfig, useI18n, useOnboardingGuide
│   ├── locales/        # 繁體中文 (zh-TW) 與英文 (en) 介面語系檔
│   └── workers/        # gcodeParser.worker.js (背景解析 3D G-code 擠出路徑)
├── worker.js           # Cloudflare Worker 邊緣入口（路由分流、25MB/200MB 上限、無快取 HTML 防呆與內網 404 封鎖）
├── worker/
│   ├── seo.js          # 動態 /robots.txt, /sitemap.xml, /llms.txt, /llms-full.txt 與 HTMLRewriter JSON-LD
│   ├── slice.js        # D1 切片快取、IP 配額限流、背景上報切片統計與 R2 同步寫入 G-code
│   ├── r2Assets.js     # R2 邊緣直出 G-code / 模型 / 支援 HTTP Range 的縮時影片串流
│   ├── orders.js       # 主後端查詢與 D1 離線高可用降級查單
│   └── proxy.js        # /api/* 反向代理與訂單狀態同步至 D1
├── schema.sql          # Cloudflare D1 資料表定義（slice_cache, slice_rate_limits, orders）
└── wrangler.json       # Cloudflare Workers prod / develop 雙環境設定
```

---

## 常用指令

```bash
# 安裝依賴
npm ci

# 本機開發伺服器（預設代理 /api 至後端）
npm run dev

# 正式建置檢查（產出 dist/）
npm run build

# 部署至 Cloudflare Workers（由 .github/workflows/deploy-frontend.yml 自動執行）
npx wrangler deploy                # main -> production
npx wrangler deploy --env develop  # develop -> staging
```

詳細架構、API 權限與流程請參閱根目錄 [`docs/`](../docs/README.md)。
