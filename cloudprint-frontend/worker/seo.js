/**
 * SEO / AEO / GEO 邊緣增強模組（Cloudflare Workers）
 *
 * 職責：
 * 1. 共用後端 /api/v1/site-config 讀取（附 60 秒邊緣快取，避免爬蟲流量打爆 Tunnel）
 * 2. 動態輸出 /robots.txt（區分 production / development；明確放行主流搜尋與 AI 爬蟲）
 * 3. 動態輸出 /sitemap.xml
 * 4. 動態輸出 /llms.txt 與 /llms-full.txt（對接即時價格、材質、成型尺寸與免責須知）
 * 5. 透過 HTMLRewriter 針對 HTML 回應注入：
 *    - 路由專屬 <title>、<meta name="description">、canonical、robots、OG / Twitter Card
 *    - 即時價格與 FAQ 的 Schema.org JSON-LD（Organization / WebSite / Service / HowTo / FAQPage）
 *    - 給不執行 JS 的 AI 爬蟲閱讀的語意化 Fallback（Vue 掛載後自動取代，無閃爍、零隱藏作弊）
 */

const SITE_NAME = 'CloudPrint'
const SITE_DISPLAY_NAME = 'CloudPrint 3D 雲端列印'
const SITE_TAGLINE = '以工藝之心，印生活之美'
const DEFAULT_SITE_CONFIG = {
  email: '',
  phone: '',
  hours: '',
  location: '',
  announcement: '',
  pricing: {
    price_per_gram: 3,
    price_per_hour: 30,
    min_print_fee: 80,
    cvs_shipping_fee: 60,
    free_shipping_threshold: 0,
  },
  slicer: {
    configured: false,
    machine_name: '',
    process_name: '',
    filament_name: '',
    filament_type: 'PLA',
    filament_vendor: '',
    layer_height: null,
    infill_density: '',
    nozzle_diameter: null,
    build_volume: null,
  },
  operations: {
    max_upload_size_mb: 50,
  },
}

const SITE_CONFIG_TTL_MS = 60 * 1000
const SITE_CONFIG_FAILURE_TTL_MS = 15 * 1000
let cachedSiteConfig = null
let cachedSiteConfigExpiresAt = 0

/**
 * 讀取並正規化 /api/v1/site-config（附記憶體 TTL 快取與失敗短期快取，避免爬蟲或後端維護時放大延遲）
 */
export async function fetchSiteConfigForEdge(env, { bypassCache = false } = {}) {
  const now = Date.now()
  if (!bypassCache && cachedSiteConfig && now < cachedSiteConfigExpiresAt) {
    return cachedSiteConfig
  }

  const fallbackEmail = env.CONTACT_EMAIL || env.VITE_CONTACT_EMAIL || ''
  const fallbackPhone = env.CONTACT_PHONE || env.VITE_CONTACT_PHONE || ''
  const wsBaseUrl = env.TUNNEL_BACKEND_URL
    ? String(env.TUNNEL_BACKEND_URL).trim().replace(/^http/i, 'ws').replace(/\/+$/, '')
    : ''

  let backendCfg = null
  if (env.TUNNEL_BACKEND_URL) {
    try {
      const targetUrl = new URL('/api/v1/site-config', env.TUNNEL_BACKEND_URL)
      const headers = {}
      if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
        headers['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID
        headers['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET
      }
      const resp = await fetch(targetUrl.toString(), {
        headers,
        signal: AbortSignal.timeout(2500),
      })
      if (resp.ok) {
        backendCfg = await resp.json()
      }
    } catch (_) {
      // 後端暫時不可達時使用安全預設值，確保 SEO / llms.txt 永不回 5xx
    }
  }

  const merged = {
    ...(backendCfg || {}),
    email: backendCfg?.email || fallbackEmail,
    phone: backendCfg?.phone || fallbackPhone,
    hours: backendCfg?.hours || '',
    location: backendCfg?.location || '',
    announcement: backendCfg?.announcement || '',
    ws_base_url: wsBaseUrl || backendCfg?.ws_base_url || '',
    pricing: {
      ...DEFAULT_SITE_CONFIG.pricing,
      ...(backendCfg?.pricing || {}),
    },
    slicer: {
      ...DEFAULT_SITE_CONFIG.slicer,
      ...(backendCfg?.slicer || {}),
    },
    operations: {
      ...DEFAULT_SITE_CONFIG.operations,
      ...(backendCfg?.operations || {}),
    },
  }

  cachedSiteConfig = merged
  cachedSiteConfigExpiresAt = now + (backendCfg ? SITE_CONFIG_TTL_MS : SITE_CONFIG_FAILURE_TTL_MS)

  return merged
}

/**
 * 將網站設定整理成可直接呈現的人類 / AI 友善摘要數值
 */
function summarizeConfig(cfg) {
  const p = cfg?.pricing || DEFAULT_SITE_CONFIG.pricing
  const s = cfg?.slicer || DEFAULT_SITE_CONFIG.slicer
  const pricePerGram = Number.isFinite(Number(p.price_per_gram)) ? Number(p.price_per_gram) : 3
  const pricePerHour =
    p.price_per_hour !== undefined && p.price_per_hour !== null && Number.isFinite(Number(p.price_per_hour))
      ? Math.max(0, Number(p.price_per_hour))
      : 30
  const pricePerMinuteText = pricePerHour > 0 ? String(Number((pricePerHour / 60).toFixed(2))) : '0'
  const minPrintFee = Number.isFinite(Number(p.min_print_fee)) ? Number(p.min_print_fee) : 80
  const cvsRaw = p.cvs_shipping_fee ?? p.shipping_fee ?? 60
  const cvsShippingFee = Number.isFinite(Number(cvsRaw)) ? Number(cvsRaw) : 60
  const freeThreshold = Number.isFinite(Number(p.free_shipping_threshold))
    ? Number(p.free_shipping_threshold)
    : 0

  let materialLabel = 'PLA 工藝線材'
  if (s.filament_name) {
    materialLabel =
      s.filament_type && !String(s.filament_name).includes(String(s.filament_type))
        ? `${s.filament_type}（${s.filament_name}）`
        : String(s.filament_name)
  } else if (s.filament_type) {
    materialLabel = String(s.filament_type)
  }

  const bv = s.build_volume
  const hasBuildVolume =
    bv &&
    Number(bv.x) > 0 &&
    Number(bv.y) > 0 &&
    Number(bv.z) > 0
  const buildVolumeText = hasBuildVolume
    ? `${Number(bv.x)} × ${Number(bv.y)} × ${Number(bv.z)} mm`
    : '依目前啟用機台設定檔自動檢核'

  const maxUploadMb = Number.isFinite(Number(cfg?.operations?.max_upload_size_mb))
    ? Number(cfg.operations.max_upload_size_mb)
    : 50

  return {
    pricePerGram,
    pricePerHour,
    pricePerMinuteText,
    minPrintFee,
    cvsShippingFee,
    freeThreshold,
    materialLabel,
    filamentType: s.filament_type || 'PLA',
    machineName: s.machine_name || '',
    layerHeight: s.layer_height ? `${s.layer_height} mm` : '',
    infillDensity: s.infill_density ? String(s.infill_density) : '',
    nozzleDiameter: s.nozzle_diameter ? `${s.nozzle_diameter} mm` : '',
    buildVolumeText,
    maxUploadMb,
    email: cfg?.email || '',
    phone: cfg?.phone || '',
    hours: cfg?.hours || '',
    location: cfg?.location || '',
  }
}

/**
 * 核心常見問答（同時用於 JSON-LD FAQPage、/llms.txt 與首頁非 JS 語意摘要）
 */
function buildFaqItems(summary) {
  const freeShippingNote =
    summary.freeThreshold > 0
      ? `，材料費滿 NT$ ${summary.freeThreshold} 享免運優惠`
      : ''

  const hourFormulaPart =
    summary.pricePerHour > 0 ? ` + 列印分鐘 × NT$ ${summary.pricePerMinuteText}/分` : ''
  const hourSummaryPart =
    summary.pricePerHour > 0 ? `、機台工時 NT$ ${summary.pricePerMinuteText}/分鐘` : ''

  return [
    {
      question: 'CloudPrint 3D 列印代印如何計價？需要先加 LINE 問報價嗎？',
      answer: `不需要透過人工或加 LINE 詢價。上傳 STL 或 3MF 檔案（或貼上 Printables 模型連結）後，系統會透過 OrcaSlicer 自動切片計算實際耗材克重與預估工時並即時報價。計價公式為：印製費 = max(NT$ ${summary.minPrintFee} 最低起印費, 無條件進位(克重 × NT$ ${summary.pricePerGram}/g${hourFormulaPart}))；總價 = 印製費 + 7-11 店到店運費 NT$ ${summary.cvsShippingFee}${freeShippingNote}。${hourSummaryPart ? `（含${hourSummaryPart.slice(1)}）` : ''}`,
    },
    {
      question: '支援哪些 3D 模型檔案格式？可以一次印多個模型嗎？',
      answer: `支援 .stl 與 .3mf 檔案上傳（單次上限 ${summary.maxUploadMb} MB），也支援直接貼上 Printables 網址匯入模型。同盤最多支援 20 件模型或重複份數，系統會自動透過 OrcaSlicer 排盤並於網頁提供 3D 模型與 G-code 切片路徑預覽。`,
    },
    {
      question: '目前提供什麼列印材質？最大可印尺寸是多少？',
      answer: `目前線材設定為 ${summary.materialLabel}，最大成型範圍為 ${summary.buildVolumeText}。網頁提供 10% 至 200% 模型縮放拉桿與「最大可印」快速適配，並支援「原始設計」、「面積最大貼床」與「演算法最少支撐」三種擺放策略。`,
    },
    {
      question: 'FDM 3D 列印的公差與 PETG／PLA 耐溫限制為何？',
      answer: 'FDM 熱熔堆積屬於逐層堆疊工藝，成品會有自然層紋與接縫線（Z-Seam），一般尺寸公差約為 ±0.2 mm 至 ±0.5%。常用線材熱變形溫度分別約為 PLA 50°C–55°C、PETG 65°C–75°C，請避免置於高溫環境（如夏日密閉車內、洗碗機或盛裝熱飲），且成品未經食品容器或醫療器材認證。',
    },
    {
      question: '如何付款與取貨？可以看到列印過程嗎？',
      answer: `支援綠界 ECPay 線上刷卡付款，並統一提供台灣 7-11 超商取貨（運費 NT$ ${summary.cvsShippingFee}${freeShippingNote}）。訂單進入排程後，顧客可於訂單進度頁即時查看機台溫度、列印進度、即時影像監控畫面，完成後亦提供縮時攝影紀錄。`,
    },
    {
      question: '委託代印的檔案版權與客製化退換貨規定為何？',
      answer: '委託人須確認上傳或匯入之 3D 模型具備合法授權或原作者同意。因 3D 代印屬「依消費者要求所為之客製化給付」，進入排程列印後恕無法取消或更換檔案，除運送嚴重毀損或與委託檔案明顯不符外，不適用七日無條件退貨。',
    },
  ]
}

/**
 * 依路徑解析對應的 SEO 中繼資料
 */
export function resolveRouteSeo(pathname, origin, cfg) {
  const normalizedPath = pathname === '/' ? '/' : pathname.replace(/\/+$/, '')
  const summary = summarizeConfig(cfg)
  const ogImage = `${origin}/og-image.jpg?v=2`
  const freeNote =
    summary.freeThreshold > 0 ? `，滿 NT$ ${summary.freeThreshold} 免運` : ''

  if (normalizedPath === '/') {
    return {
      key: 'home',
      indexable: true,
      canonical: `${origin}/`,
      title: `${SITE_NAME}｜台灣 3D 列印代印・STL/3MF 即時報價・7-11 取貨`,
      description: `CloudPrint 日常美學工藝品 3D 列印代印服務。免加 LINE 問價，上傳 STL/3MF 或匯入 Printables 網址即透過 OrcaSlicer 自動切片報價（NT$ ${summary.pricePerGram}/g、起印 NT$ ${summary.minPrintFee}），提供 3D 路徑預覽、即時影像監控與 7-11 店到店取貨${freeNote}。`,
      robots: 'index, follow, max-image-preview:large, max-snippet:-1, max-video-preview:-1',
      ogType: 'website',
      ogImage,
      summary,
    }
  }

  if (normalizedPath === '/guide') {
    return {
      key: 'guide',
      indexable: true,
      canonical: `${origin}/guide`,
      title: `使用教學｜4 步驟上手 3D 列印線上報價與 Printables 代印｜${SITE_NAME}`,
      description: `三分鐘上手 CloudPrint 3D 列印代印：上傳 STL/3MF 或貼上 Printables 網址、線上 3D 與 G-code 切片預覽、即時透明報價（NT$ ${summary.pricePerGram}/g、起印 NT$ ${summary.minPrintFee}）與 7-11 超商取貨。`,
      robots: 'index, follow, max-image-preview:large, max-snippet:-1',
      ogType: 'article',
      ogImage,
      summary,
    }
  }

  if (normalizedPath === '/contact') {
    return {
      key: 'contact',
      indexable: true,
      canonical: `${origin}/contact`,
      title: `聯絡我們與 3D 代印須知（公差、PETG/PLA 耐溫、免責聲明）｜${SITE_NAME}`,
      description: `CloudPrint 3D 列印代印工作室聯絡方式、FDM 工藝層紋與 ±0.2mm 公差說明、PETG 與 PLA 耐溫限制、智慧財產權授權與客製化退換貨條款。`,
      robots: 'index, follow, max-image-preview:large, max-snippet:-1',
      ogType: 'website',
      ogImage,
      summary,
    }
  }

  if (normalizedPath === '/order/search') {
    return {
      key: 'order-search',
      indexable: false,
      canonical: `${origin}/order/search`,
      title: `訂單進度查詢｜${SITE_NAME} 3D 雲端列印`,
      description: '輸入訂單編號查詢 CloudPrint 3D 列印即時進度、機台溫度、影像監控與 7-11 物流狀態。',
      robots: 'noindex, follow',
      ogType: 'website',
      ogImage,
      summary,
    }
  }

  // /admin, /checkout, /order/:id 及其他未知或交易路徑
  const isPrivateRoute =
    normalizedPath === '/admin' ||
    normalizedPath.startsWith('/admin/') ||
    normalizedPath === '/checkout' ||
    normalizedPath.startsWith('/order/')

  return {
    key: isPrivateRoute ? 'private' : 'other',
    indexable: false,
    canonical: `${origin}${normalizedPath}`,
    title: `${SITE_NAME} — 3D 雲端列印`,
    description: 'CloudPrint 日常美學工藝品 3D 列印代印服務。',
    robots: 'noindex, nofollow, noarchive',
    ogType: 'website',
    ogImage,
    summary,
  }
}

/**
 * 建立 Schema.org JSON-LD（@graph 組合）
 */
function buildJsonLd(seo, origin) {
  const { summary } = seo
  const orgId = `${origin}/#organization`
  const websiteId = `${origin}/#website`
  const serviceId = `${origin}/#service`

  const organization = {
    '@type': 'Organization',
    '@id': orgId,
    name: SITE_DISPLAY_NAME,
    alternateName: SITE_NAME,
    url: `${origin}/`,
    logo: `${origin}/favicon.svg`,
    image: seo.ogImage,
    slogan: SITE_TAGLINE,
    description:
      '台灣無人化 3D 列印代印服務，以日系選物工藝美學為核心，提供 STL/3MF 上傳自動切片即時報價、即時影像監控與 7-11 超商取貨。',
    areaServed: {
      '@type': 'Country',
      name: 'TW',
    },
    ...(summary.email ? { email: summary.email } : {}),
    ...(summary.phone ? { telephone: summary.phone } : {}),
    ...(summary.location
      ? {
        address: {
          '@type': 'PostalAddress',
          addressCountry: 'TW',
          addressLocality: summary.location,
        },
      }
      : {}),
  }

  const website = {
    '@type': 'WebSite',
    '@id': websiteId,
    url: `${origin}/`,
    name: SITE_DISPLAY_NAME,
    alternateName: SITE_NAME,
    inLanguage: 'zh-TW',
    publisher: { '@id': orgId },
  }

  const service = {
    '@type': 'Service',
    '@id': serviceId,
    name: 'CloudPrint 線上 3D 列印代印服務',
    serviceType: '3D Printing Service',
    provider: { '@id': orgId },
    areaServed: {
      '@type': 'Country',
      name: 'Taiwan',
    },
    url: `${origin}/`,
    description: `上傳 STL/3MF 模型或貼上 Printables 網址，系統透過 OrcaSlicer 自動切片估價，目前材質為 ${summary.materialLabel}，成型範圍 ${summary.buildVolumeText}，完成後以 7-11 店到店取貨配送。`,
    offers: {
      '@type': 'Offer',
      url: `${origin}/`,
      priceCurrency: 'TWD',
      price: String(summary.minPrintFee),
      availability: 'https://schema.org/InStock',
      description: `最低起印費 NT$ ${summary.minPrintFee}/件，耗材計價 NT$ ${summary.pricePerGram}/g${summary.pricePerHour > 0 ? `，機台工時 NT$ ${summary.pricePerMinuteText}/分鐘` : ''}，7-11 店到店運費 NT$ ${summary.cvsShippingFee}${summary.freeThreshold > 0 ? `（滿 NT$ ${summary.freeThreshold} 免運）` : ''}`,
      priceSpecification: {
        '@type': 'UnitPriceSpecification',
        priceCurrency: 'TWD',
        price: String(summary.pricePerGram),
        unitCode: 'GRM',
        unitText: '克',
      },
    },
  }

  const graph = [organization, website, service]

  if (seo.key === 'home' || seo.key === 'guide') {
    graph.push({
      '@type': 'HowTo',
      name: '如何在 CloudPrint 線上即時報價並下單 3D 列印代印',
      description: '免人工溝通，四步驟完成 3D 模型線上自動切片、即時報價與 7-11 取貨下單。',
      inLanguage: 'zh-TW',
      step: [
        {
          '@type': 'HowToStep',
          position: 1,
          name: '上傳 STL / 3MF 或貼上 Printables 網址',
          text: `拖放最多 20 件 .stl / .3mf 模型檔案（上限 ${summary.maxUploadMb} MB），或直接貼上 Printables 公開模型網址匯入。`,
        },
        {
          '@type': 'HowToStep',
          position: 2,
          name: '線上 3D 預覽與自動切片即時報價',
          text: `調整縮放比例（10%–200%）與擺放策略，系統自動以 OrcaSlicer 切片計算耗材克重並即時報價（NT$ ${summary.pricePerGram}/g，最低起印 NT$ ${summary.minPrintFee}），同時可檢視 G-code 列印路徑。`,
        },
        {
          '@type': 'HowToStep',
          position: 3,
          name: '選擇 7-11 門市並線上刷卡付款',
          text: `透過 7-11 電子地圖選擇取貨門市並以綠界 ECPay 線上刷卡完成結帳（運費 NT$ ${summary.cvsShippingFee}）。`,
        },
        {
          '@type': 'HowToStep',
          position: 4,
          name: '即時影像監看列印與超商取貨',
          text: '付款後自動排程列印，可於訂單頁即時監看機台溫度與攝影機畫面，印製完成後寄送至指定 7-11 門市。',
        },
      ],
    })

    if (seo.key === 'home') {
      graph.push({
        '@type': 'FAQPage',
        mainEntity: buildFaqItems(summary).map((item) => ({
          '@type': 'Question',
          name: item.question,
          acceptedAnswer: {
            '@type': 'Answer',
            text: item.answer,
          },
        })),
      })
    } else {
      graph.push({
        '@type': 'BreadcrumbList',
        itemListElement: [
          { '@type': 'ListItem', position: 1, name: SITE_NAME, item: `${origin}/` },
          { '@type': 'ListItem', position: 2, name: '使用教學', item: `${origin}/guide` },
        ],
      })
    }
  } else if (seo.key === 'contact') {
    graph.push({
      '@type': 'ContactPage',
      url: seo.canonical,
      name: seo.title,
      inLanguage: 'zh-TW',
      mainEntity: { '@id': orgId },
    })
  }

  return {
    '@context': 'https://schema.org',
    '@graph': graph,
  }
}

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/**
 * 供不執行 JS 的搜尋與 AI 爬蟲閱讀的語意化 Fallback（放置於 #app 內，Vue mount 後自動取代）
 * 樣式與品牌 Cream/Charcoal 色系一致，避免未載入 JS 時出現突兀畫面，且內容與實際頁面一致。
 */
function buildSemanticFallbackHtml(seo, origin) {
  if (!seo.indexable) return ''
  const { summary } = seo

  if (seo.key === 'guide') {
    const freeNote =
      summary.freeThreshold > 0
        ? `（材料費滿 NT$ ${summary.freeThreshold} 免運）`
        : ''
    return `
<main style="max-width:56rem;margin:0 auto;padding:3rem 1.5rem;font-family:Inter,system-ui,sans-serif;color:#2C2825;line-height:1.7">
  <header style="margin-bottom:2rem">
    <p style="font-size:12px;letter-spacing:0.2em;text-transform:uppercase;color:#7A7267;margin:0 0 0.75rem">User Guide · ${SITE_NAME}</p>
    <h1 style="font-size:2rem;font-weight:500;margin:0 0 0.5rem">四個步驟，將數位模型化為日常美物</h1>
    <p style="color:#7A7267;font-size:0.9rem;margin:0">免加 LINE 問價、不會 3D 建模也能上手的 CloudPrint 使用教學。</p>
  </header>
  <ol style="padding-left:1.25rem;font-size:0.95rem;color:#7A7267">
    <li><strong>上傳 3D 模型或貼上 Printables 網址</strong>：拖放 .stl / .3mf（同盤最多 20 件，上限 ${summary.maxUploadMb} MB），或直接貼上 Printables 免費模型網址一鍵匯入。</li>
    <li><strong>線上 3D 預覽、縮放與擺放調整</strong>：檢視模型與 G-code 切片路徑，支援 10%–200% 縮放（最大成型範圍 ${escapeHtml(summary.buildVolumeText)}）與三種擺放策略。</li>
    <li><strong>自動切片即時報價</strong>：目前線材 ${escapeHtml(summary.materialLabel)}，NT$ ${summary.pricePerGram} / g，最低起印費 NT$ ${summary.minPrintFee} / 件，7-11 取貨運費 NT$ ${summary.cvsShippingFee}${escapeHtml(freeNote)}。</li>
    <li><strong>7-11 取貨下單與即時影像監看</strong>：綠界線上刷卡結帳後，於訂單頁即時監看機台溫度與攝影機畫面，完成附贈縮時攝影。</li>
  </ol>
  <nav style="margin-top:2rem;font-size:0.9rem">
    <a href="${escapeHtml(origin)}/" style="color:#C4956A;margin-right:1.5rem">立即上傳模型試算</a>
    <a href="${escapeHtml(origin)}/contact" style="color:#7A7267">聯絡我們與免責聲明</a>
  </nav>
</main>`
  }

  if (seo.key === 'contact') {
    return `
<main style="max-width:56rem;margin:0 auto;padding:3rem 1.5rem;font-family:Inter,system-ui,sans-serif;color:#2C2825;line-height:1.7">
  <header style="margin-bottom:2rem">
    <p style="font-size:12px;letter-spacing:0.2em;text-transform:uppercase;color:#7A7267;margin:0 0 0.75rem">Contact &amp; Disclaimer</p>
    <h1 style="font-size:2rem;font-weight:500;margin:0 0 0.5rem">聯絡我們 — ${SITE_NAME} 3D 列印代印</h1>
    <p style="color:#7A7267;font-size:0.9rem;margin:0">如有客製列印諮詢、特殊尺寸需求或訂單疑問，歡迎與我們聯繫。</p>
  </header>
  <section style="margin-bottom:2rem">
    <h2 style="font-size:1.25rem;font-weight:500;margin:0 0 0.75rem">聯絡資訊</h2>
    <dl style="margin:0;font-size:0.9rem">
      ${summary.email ? `<dt style="color:#7A7267">電子信箱</dt><dd style="margin:0 0 0.5rem">${escapeHtml(summary.email)}</dd>` : ''}
      ${summary.phone ? `<dt style="color:#7A7267">聯絡電話</dt><dd style="margin:0 0 0.5rem">${escapeHtml(summary.phone)}</dd>` : ''}
      ${summary.hours ? `<dt style="color:#7A7267">服務時間</dt><dd style="margin:0 0 0.5rem">${escapeHtml(summary.hours)}</dd>` : ''}
      ${summary.location ? `<dt style="color:#7A7267">工作室地點</dt><dd style="margin:0 0 0.5rem">${escapeHtml(summary.location)}</dd>` : ''}
    </dl>
  </section>
  <section>
    <h2 style="font-size:1.25rem;font-weight:500;margin:0 0 0.75rem">代印服務免責聲明</h2>
    <ol style="padding-left:1.25rem;font-size:0.9rem;color:#7A7267">
      <li><strong>智慧財產權與模型授權</strong>：委託人上傳之 STL/3MF 或 Printables 模型須具備合法使用與商業代印授權。</li>
      <li><strong>FDM 工藝特性與公差</strong>：逐層堆疊具自然層紋與接縫線，一般尺寸公差約 ±0.2 mm 至 ±0.5%。</li>
      <li><strong>材質耐溫與安全</strong>：PLA 熱變形溫度約 50°C–55°C，未經食品容器或醫療器材認證。</li>
      <li><strong>違禁品拒印原則</strong>：嚴禁槍砲零件、管制刀械與違法物件。</li>
      <li><strong>客製化退換貨須知</strong>：進入排程後恕不取消，除運送嚴重毀損或明顯不符外不適用七日無條件退貨。</li>
      <li><strong>建模結構風險</strong>：若因模型本身懸空、壁厚過薄等結構問題導致列印瑕疵，因工時與線材已耗損恕不退款。</li>
    </ol>
  </section>
  <nav style="margin-top:2rem;font-size:0.9rem"><a href="${escapeHtml(origin)}/" style="color:#C4956A">返回 CloudPrint 3D 列印即時報價首頁</a></nav>
</main>`
  }

  const faqs = buildFaqItems(summary)
  const freeNote =
    summary.freeThreshold > 0
      ? `（材料費滿 NT$ ${summary.freeThreshold} 免運）`
      : ''

  return `
<main style="max-width:72rem;margin:0 auto;padding:3rem 1.5rem;font-family:Inter,system-ui,sans-serif;color:#2C2825;line-height:1.7">
  <header style="margin-bottom:2rem">
    <p style="font-size:12px;letter-spacing:0.2em;text-transform:uppercase;color:#7A7267;margin:0 0 0.75rem">3D Printing Service · ${SITE_NAME}</p>
    <h1 style="font-size:2.25rem;font-weight:500;margin:0 0 0.75rem">${SITE_TAGLINE}</h1>
    <p style="color:#7A7267;max-width:42rem;margin:0">
      上傳您的 STL / 3MF 3D 模型或貼上 Printables 網址，透過 OrcaSlicer 自動切片即時報價。支援多件同盤自動排盤、3D 切片路徑預覽、列印即時影像監控與台灣 7-11 超商取貨。
    </p>
  </header>
  <section style="margin-bottom:2rem">
    <h2 style="font-size:1.25rem;font-weight:500;margin:0 0 0.75rem">透明計價與線材規格</h2>
    <ul style="padding-left:1.25rem;font-size:0.95rem;color:#7A7267">
      <li>目前線材：${escapeHtml(summary.materialLabel)}</li>
      <li>成型範圍：${escapeHtml(summary.buildVolumeText)}</li>
      <li>耗材單價：NT$ ${summary.pricePerGram} / g${summary.pricePerHour > 0 ? `；機台工時費：NT$ ${summary.pricePerMinuteText} / 分鐘` : ''}（最低起印費 NT$ ${summary.minPrintFee} / 件）</li>
      <li>配送方式：7-11 超商取貨 NT$ ${summary.cvsShippingFee}${escapeHtml(freeNote)}</li>
      <li>計費公式：印製費 = max(NT$ ${summary.minPrintFee}, ⌈克重 × NT$ ${summary.pricePerGram}${summary.pricePerHour > 0 ? ` + 分鐘 × NT$ ${summary.pricePerMinuteText}` : ''}⌉)，總價 = 印製費 + 運費</li>
    </ul>
  </section>
  <section style="margin-bottom:2rem">
    <h2 style="font-size:1.25rem;font-weight:500;margin:0 0 0.75rem">常見問題 FAQ</h2>
    <dl style="margin:0;font-size:0.9rem">
      ${faqs
      .map(
        (f) =>
          `<dt style="font-weight:500;color:#2C2825;margin-top:0.75rem">${escapeHtml(f.question)}</dt><dd style="margin:0.25rem 0 0;color:#7A7267">${escapeHtml(f.answer)}</dd>`
      )
      .join('')}
    </dl>
  </section>
  <nav style="font-size:0.9rem">
    <a href="${escapeHtml(origin)}/contact" style="color:#C4956A;margin-right:1.5rem">聯絡我們與代印免責聲明</a>
    <a href="${escapeHtml(origin)}/llms.txt" style="color:#7A7267">llms.txt</a>
  </nav>
</main>`
}

/**
 * 處理 GET /robots.txt
 */
export function handleRobotsTxt(url, env) {
  const isDev = env.ENVIRONMENT === 'development'
  if (isDev) {
    return new Response('User-agent: *\nDisallow: /\n', {
      status: 200,
      headers: {
        'Content-Type': 'text/plain; charset=utf-8',
        'Cache-Control': 'public, max-age=300',
      },
    })
  }

  const origin = url.origin
  const body = [
    '# CloudPrint Robots Policy',
    `# AI / LLM Guide: ${origin}/llms.txt`,
    '',
    'User-agent: *',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    '# Explicitly allow major AI search & generative crawlers on public pages',
    'User-agent: GPTBot',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    'User-agent: OAI-SearchBot',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    'User-agent: ChatGPT-User',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    'User-agent: ClaudeBot',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    'User-agent: PerplexityBot',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    'User-agent: Google-Extended',
    'Allow: /',
    'Disallow: /admin',
    'Disallow: /checkout',
    'Disallow: /order/',
    'Disallow: /api/',
    '',
    `Sitemap: ${origin}/sitemap.xml`,
    '',
  ].join('\n')

  return new Response(body, {
    status: 200,
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'public, max-age=3600',
    },
  })
}

/**
 * 處理 GET /sitemap.xml
 */
export function handleSitemapXml(url, env) {
  if (env.ENVIRONMENT === 'development') {
    const emptyXml =
      '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>\n'
    return new Response(emptyXml, {
      status: 200,
      headers: {
        'Content-Type': 'application/xml; charset=utf-8',
        'Cache-Control': 'public, max-age=300',
      },
    })
  }

  const origin = url.origin
  const pages = [
    { loc: `${origin}/`, changefreq: 'weekly', priority: '1.0' },
    { loc: `${origin}/guide`, changefreq: 'monthly', priority: '0.8' },
    { loc: `${origin}/contact`, changefreq: 'monthly', priority: '0.7' },
  ]

  const xml = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ...pages.map(
      (p) =>
        `  <url>\n    <loc>${escapeHtml(p.loc)}</loc>\n    <changefreq>${p.changefreq}</changefreq>\n    <priority>${p.priority}</priority>\n  </url>`
    ),
    '</urlset>',
    '',
  ].join('\n')

  return new Response(xml, {
    status: 200,
    headers: {
      'Content-Type': 'application/xml; charset=utf-8',
      'Cache-Control': 'public, max-age=3600',
    },
  })
}

/**
 * 處理 GET /llms.txt 與 /llms-full.txt（GEO / AEO 專用的即時結構化 Markdown 說明書）
 */
export async function handleLlmsTxt(url, env, { full = false } = {}) {
  const origin = url.origin
  const cfg = await fetchSiteConfigForEdge(env)
  const s = summarizeConfig(cfg)
  const faqs = buildFaqItems(s)
  const freeShippingLine =
    s.freeThreshold > 0
      ? `- 免運門檻：材料費滿 NT$ ${s.freeThreshold} 免運`
      : '- 免運門檻：依當時網站公告為準'

  const specLines = [
    `- 目前線材材質：${s.materialLabel}`,
    `- 最大成型體積：${s.buildVolumeText}`,
    ...(s.machineName ? [`- 機台配置：${s.machineName}`] : []),
    ...(s.nozzleDiameter ? [`- 噴嘴口徑：${s.nozzleDiameter}`] : []),
    ...(s.layerHeight ? [`- 層高設定：${s.layerHeight}`] : []),
    ...(s.infillDensity ? [`- 填充率：${s.infillDensity}`] : []),
    `- 單次上傳上限：${s.maxUploadMb} MB，同盤最多 20 件模型（OrcaSlicer 自動排盤）`,
  ]

  const contactLines = [
    ...(s.email ? [`- Email：${s.email}`] : []),
    ...(s.phone ? [`- 電話：${s.phone}`] : []),
    ...(s.hours ? [`- 服務時間：${s.hours}`] : []),
    ...(s.location ? [`- 工作室地點：${s.location}`] : []),
  ]

  const lines = [
    `# ${SITE_NAME}`,
    '',
    `> ${SITE_NAME} 是台灣的自助式線上 3D 列印代印服務（「${SITE_TAGLINE}」），主打日系溫潤選物工藝美學。無需加 LINE 或等待人工回覆報價，使用者上傳 .stl / .3mf 檔案或貼上 Printables 網址，系統即透過 OrcaSlicer 雲端切片引擎自動計算實際耗材克重並即時報價，支援 3D 切片路徑預覽、綠界 ECPay 線上刷卡、列印即時影像監控與台灣 7-11 超商取貨。`,
    '',
    '## 核心差異化特色',
    '- 全自助即時報價：上傳模型秒速以真實 OrcaSlicer 引擎切片計算克重（含必要支撐），免人工溝通。',
    '- 支援 Printables 一鍵匯入：直接貼上 Printables 模型頁面網址即可匯入估價。',
    '- 線上 3D 與 G-code 預覽：下單前可調整 10%–200% 縮放、切換三種擺放策略（原始設計 / 面積最大貼床 / 演算法最少支撐），並檢視實際切片層紋路徑。',
    '- 多件同盤自動排盤：一次上傳最多 20 件 .stl / .3mf 模型自動排盤切片。',
    '- 列印過程透明可見：付款排程後可於訂單頁觀看即時機台溫度、進度百分比、攝影機即時畫面與成品縮時影片。',
    '',
    '## 即時透明計價（TWD）',
    `- 耗材單價：NT$ ${s.pricePerGram} / g`,
    ...(s.pricePerHour > 0 ? [`- 機台工時費：NT$ ${s.pricePerMinuteText} / 分鐘`] : []),
    `- 最低起印費：NT$ ${s.minPrintFee} / 件`,
    `- 7-11 超商取貨運費：NT$ ${s.cvsShippingFee}`,
    freeShippingLine,
    `- 計費公式：印製費 = max(NT$ ${s.minPrintFee}, ceil(實際耗材克重 × NT$ ${s.pricePerGram}${s.pricePerHour > 0 ? ` + 預估分鐘 × NT$ ${s.pricePerMinuteText}` : ''}))；總價 = 印製費 + 運費`,
    '',
    '## 機台、線材與檔案規格',
    ...specLines,
    '',
    '## 重要頁面',
    `- [首頁與線上即時切片報價](${origin}/): 上傳 STL/3MF 或 Printables 網址，立即 3D 預覽與試算報價。`,
    `- [使用教學 (User Guide)](${origin}/guide): 四步驟圖文教學，涵蓋 Printables 找模型匯入、縮放擺放、即時報價與即時影像監看。`,
    `- [聯絡我們與代印免責聲明](${origin}/contact): 工作室聯絡方式、FDM 公差說明、PLA 耐溫限制與客製化退換貨條款。`,
    `- [完整 AI 說明文件 (llms-full.txt)](${origin}/llms-full.txt): 包含完整常見問答與工藝免責條款。`,
    '',
  ]

  if (contactLines.length > 0) {
    lines.push('## 聯絡方式', ...contactLines, '')
  }

  if (full) {
    lines.push('## 常見問題（FAQ）')
    for (const item of faqs) {
      lines.push(`### ${item.question}`, item.answer, '')
    }
    lines.push(
      '## 工藝特性與免責聲明重點',
      '1. 智慧財產權：委託人須確保上傳或匯入之模型具備合法使用與商業代印授權。',
      '2. FDM 工藝與公差：成品具自然層紋、Z-Seam 接縫線與支撐接觸痕跡，尺寸公差約 ±0.2 mm 至 ±0.5%。',
      '3. PLA 耐溫與安全：PLA 熱變形溫度約 50°C–55°C，請避開高溫環境；未經食品容器或醫療器材認證。',
      '4. 違禁品拒印：嚴禁槍砲零件、管制刀械、危險物品與違法物件。',
      '5. 客製化退換貨：屬依消費者要求之客製化給付，進入排程後恕不取消，不適用七日無條件退貨。',
      '6. 結構風險：因模型本身懸空、壁厚過薄等建模缺陷導致列印瑕疵時，因工時與耗材已損耗恕不退款，成品仍會妥善包裝寄出。',
      ''
    )
  }

  return new Response(lines.join('\n'), {
    status: 200,
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'public, max-age=300',
    },
  })
}

/**
 * 透過 Cloudflare HTMLRewriter 在邊緣強化 HTML 回應的 SEO / AEO / GEO 訊號
 */
export async function enhanceHtmlResponse(response, url, env) {
  if (response.status !== 200) {
    return response
  }

  const contentType = response.headers.get('content-type') || ''
  if (!contentType.toLowerCase().includes('text/html')) {
    return response
  }

  // 若為檔案型靜態資源路徑誤返 HTML，跳過處理
  if (/\.[a-z0-9]{2,6}$/i.test(url.pathname) && !url.pathname.endsWith('.html')) {
    return response
  }

  const normalizedPath = url.pathname === '/' ? '/' : url.pathname.replace(/\/+$/, '')
  const needsLiveConfig =
    normalizedPath === '/' || normalizedPath === '/guide' || normalizedPath === '/contact'
  const cfg = needsLiveConfig ? await fetchSiteConfigForEdge(env) : null
  const seo = resolveRouteSeo(url.pathname, url.origin, cfg)
  const isDev = env.ENVIRONMENT === 'development'
  const robotsContent = isDev ? 'noindex, nofollow, noarchive' : seo.robots

  const jsonLdScript = seo.indexable
    ? `<script type="application/ld+json">${JSON.stringify(buildJsonLd(seo, url.origin)).replace(/</g, '\\u003c')}</script>`
    : ''

  const headInjectHtml = [
    `<link rel="canonical" href="${escapeHtml(seo.canonical)}" />`,
    `<meta name="robots" content="${escapeHtml(robotsContent)}" />`,
    `<meta property="og:type" content="${escapeHtml(seo.ogType)}" />`,
    `<meta property="og:site_name" content="${SITE_DISPLAY_NAME}" />`,
    `<meta property="og:locale" content="zh_TW" />`,
    `<meta property="og:title" content="${escapeHtml(seo.title)}" />`,
    `<meta property="og:description" content="${escapeHtml(seo.description)}" />`,
    `<meta property="og:url" content="${escapeHtml(seo.canonical)}" />`,
    `<meta property="og:image" content="${escapeHtml(seo.ogImage)}" />`,
    `<meta property="og:image:width" content="1200" />`,
    `<meta property="og:image:height" content="630" />`,
    `<meta property="og:image:alt" content="${SITE_NAME} — ${SITE_TAGLINE}" />`,
    `<meta name="twitter:card" content="summary_large_image" />`,
    `<meta name="twitter:title" content="${escapeHtml(seo.title)}" />`,
    `<meta name="twitter:description" content="${escapeHtml(seo.description)}" />`,
    `<meta name="twitter:image" content="${escapeHtml(seo.ogImage)}" />`,
    `<link rel="alternate" type="text/plain" title="LLMs.txt" href="${escapeHtml(url.origin)}/llms.txt" />`,
    jsonLdScript,
  ]
    .filter(Boolean)
    .join('\n    ')

  const fallbackHtml = buildSemanticFallbackHtml(seo, url.origin)

  let rewriter = new HTMLRewriter()
    .on('title', {
      element(el) {
        el.setInnerContent(seo.title)
      },
    })
    .on('meta[name="description"]', {
      element(el) {
        el.setAttribute('content', seo.description)
      },
    })
    .on('head', {
      element(el) {
        el.append(`\n    ${headInjectHtml}\n  `, { html: true })
      },
    })

  if (fallbackHtml) {
    rewriter = rewriter.on('div#app', {
      element(el) {
        el.setInnerContent(fallbackHtml, { html: true })
      },
    })
  }

  const transformed = rewriter.transform(response)
  const headers = new Headers(transformed.headers)
  // 內容已於邊緣動態改寫，移除原始靜態 index.html 的 ETag 以免快取不一致；
  // HTML 採 no-cache/must-revalidate，避免新版部署後殘留舊 index.html 指向已刪除的 hashed chunk
  headers.delete('etag')
  headers.delete('last-modified')
  headers.set('Cache-Control', seo.indexable && !isDev ? 'public, max-age=0, must-revalidate' : 'no-store')
  if (!seo.indexable || isDev) {
    headers.set('X-Robots-Tag', 'noindex, nofollow, noarchive')
  }
  headers.set('Vary', 'Accept-Encoding')

  return new Response(transformed.body, {
    status: transformed.status,
    statusText: transformed.statusText,
    headers,
  })
}
