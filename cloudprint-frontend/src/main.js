import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import './style.css'

/* ── Routes ───────────────────────────────────── */
const routes = [
  {
    path: '/',
    name: 'home',
    component: () => import('./views/HomeView.vue'),
    meta: {
      title: 'CloudPrint — 台灣 3D 列印代印｜STL/3MF 即時切片報價・7-11 取貨',
      description:
        'CloudPrint 日常美學工藝品 3D 列印代印服務。免加 LINE 問價，上傳 STL/3MF 或貼上 Printables 網址自動切片即時報價，支援 3D 路徑預覽、即時影像監控與 7-11 超商取貨。',
      robots: 'index, follow',
    },
  },
  {
    path: '/checkout',
    name: 'checkout',
    component: () => import('./views/CheckoutView.vue'),
    meta: {
      title: '結帳與 7-11 門市選擇｜CloudPrint 3D 雲端列印',
      description: '選擇 7-11 取貨門市並透過綠界 ECPay 完成 3D 列印代印結帳。',
      robots: 'noindex, nofollow, noarchive',
    },
  },
  {
    path: '/order/:id',
    name: 'order',
    component: () => import('./views/OrderView.vue'),
    meta: {
      title: '訂單進度與即時影像｜CloudPrint 3D 雲端列印',
      description: '查詢 CloudPrint 3D 列印即時進度、機台溫度、影像監控與 7-11 物流狀態。',
      robots: 'noindex, nofollow, noarchive',
    },
  },
  {
    path: '/guide',
    name: 'guide',
    component: () => import('./views/GuideView.vue'),
    meta: {
      title: '使用教學｜4 步驟上手 3D 列印線上報價與 Printables 代印｜CloudPrint',
      description:
        '三分鐘上手 CloudPrint 3D 列印代印：上傳 STL/3MF 或貼上 Printables 網址、線上 3D 與 G-code 切片預覽、即時透明報價、7-11 超商取貨與即時影像監看。',
      robots: 'index, follow',
    },
  },
  {
    path: '/contact',
    name: 'contact',
    component: () => import('./views/ContactView.vue'),
    meta: {
      title: '聯絡我們與 3D 代印須知（公差、PLA 耐溫、免責聲明）｜CloudPrint',
      description:
        'CloudPrint 3D 列印代印工作室聯絡方式、FDM 工藝層紋與 ±0.2mm 公差說明、PLA 50°C–55°C 耐溫限制、智慧財產權授權與客製化退換貨條款。',
      robots: 'index, follow',
    },
  },
  {
    path: '/admin',
    name: 'admin',
    component: () => import('./views/AdminView.vue'),
    meta: {
      title: '管理控制台｜CloudPrint',
      description: 'CloudPrint 內部管理控制台。',
      robots: 'noindex, nofollow, noarchive',
    },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

function upsertMeta(selector, attrs) {
  let el = document.head.querySelector(selector)
  if (!el) {
    el = document.createElement('meta')
    document.head.appendChild(el)
  }
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, v)
  }
}

function upsertCanonical(href) {
  let el = document.head.querySelector('link[rel="canonical"]')
  if (!el) {
    el = document.createElement('link')
    el.setAttribute('rel', 'canonical')
    document.head.appendChild(el)
  }
  el.setAttribute('href', href)
}

router.afterEach((to) => {
  const title = to.meta?.title || 'CloudPrint — 3D 雲端列印'
  const description = to.meta?.description || ''
  const isOrderSearch = to.name === 'order' && to.params?.id === 'search'
  const finalTitle = isOrderSearch ? '訂單進度查詢｜CloudPrint 3D 雲端列印' : title
  const robots = isOrderSearch ? 'noindex, follow' : (to.meta?.robots || 'index, follow')
  const canonical = `${window.location.origin}${to.path === '/' ? '/' : to.path.replace(/\/+$/, '')}`

  document.title = finalTitle
  if (description) {
    upsertMeta('meta[name="description"]', { name: 'description', content: description })
    upsertMeta('meta[property="og:description"]', { property: 'og:description', content: description })
  }
  upsertMeta('meta[name="robots"]', { name: 'robots', content: robots })
  upsertMeta('meta[property="og:title"]', { property: 'og:title', content: finalTitle })
  upsertMeta('meta[property="og:url"]', { property: 'og:url', content: canonical })
  upsertCanonical(canonical)
})

const CHUNK_RELOAD_KEY = 'cloudprint_chunk_reload_at'

function reloadOnceForStaleChunk(targetPath) {
  try {
    const now = Date.now()
    const last = Number(sessionStorage.getItem(CHUNK_RELOAD_KEY) || 0)
    if (now - last < 15000) return
    sessionStorage.setItem(CHUNK_RELOAD_KEY, String(now))
  } catch (_) {}
  if (targetPath && typeof targetPath === 'string') {
    window.location.assign(targetPath)
  } else {
    window.location.reload()
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('vite:preloadError', (event) => {
    event.preventDefault()
    reloadOnceForStaleChunk()
  })
}

router.onError((error, to) => {
  const msg = String(error?.message || error || '')
  if (
    msg.includes('Failed to fetch dynamically imported module') ||
    msg.includes('Importing a module script failed') ||
    msg.includes('error loading dynamically imported module') ||
    msg.includes('Loading chunk')
  ) {
    reloadOnceForStaleChunk(to?.fullPath)
  }
})

/* ── App ──────────────────────────────────────── */
const app = createApp(App)
app.use(router)
app.mount('#app')
