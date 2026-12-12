<script setup>
import { ref, onMounted } from 'vue'
import { authState, fetchMe } from '../composables/useAuth.js'

const plans = ref([
  {
    plan: 'free',
    name: '免費入門版',
    monthly_price_twd: 0,
    summary: '純幾何算法極速報價（免切片算力）、專屬接單頁、下載客人原檔手動印製',
    features: [
      '專屬商店網址 /s/你的店名',
      '純幾何體積與表面積演算法即時報價',
      '最多 3 組材質單價設定與 1 台機台',
      '支援綠界 BYOG 自帶金流與 7-11 店到店',
      '接單後下載客戶原始 STL / 3MF 手動印製',
    ],
  },
  {
    plan: 'pro',
    name: '進階切片版',
    monthly_price_twd: 299,
    highlighted: true,
    summary: 'OrcaSlicer 真實精準切片報價、3D G-code 逐層路徑預覽、多材質 .3mf 設定檔',
    features: [
      '包含免費版全部功能',
      '雲端 OrcaSlicer 真實切片精算克重與工時',
      '前端 3D G-code 逐層路徑預覽（提升成交信任感）',
      '上傳多組 .3mf 設定檔自動解析線材與熱床範圍',
      '每月 500 次精準切片額度、最多 15 組材質',
    ],
  },
  {
    plan: 'studio',
    name: '專業連線版',
    monthly_price_twd: 799,
    summary: '含進階版全部功能 ＋ 雲端 Edge Agent 直連機台一鍵開印、即時溫度／鏡頭與自動縮時',
    features: [
      '包含進階版全部功能',
      'Outbound Edge Agent 免開 Port 直連 Moonraker / Bambu LAN',
      '一鍵遠端派工開印與訂單狀態自動同步',
      '顧客訂單頁即時溫度、進度與攝影機串流監看',
      '每月 3,000 次切片額度、最多 25 台機台與自動縮時',
    ],
  },
])

onMounted(async () => {
  await fetchMe()
  try {
    const resp = await fetch('/api/v1/shops/plans')
    if (resp.ok) {
      const data = await resp.json()
      if (Array.isArray(data.plans) && data.plans.length) {
        plans.value = plans.value.map((local) => {
          const remote = data.plans.find((p) => p.plan === local.plan)
          return remote ? { ...local, ...remote } : local
        })
      }
    }
  } catch (_) {}
})
</script>

<template>
  <div class="max-w-6xl mx-auto px-6 py-12 sm:py-20 space-y-20">
    <!-- Hero -->
    <section class="text-center max-w-3xl mx-auto space-y-6">
      <p class="text-xs tracking-[0.25em] uppercase text-terracotta font-medium">
        3D Printing Commerce SaaS
      </p>
      <h1 class="font-heading text-4xl sm:text-5xl text-charcoal font-medium leading-tight">
        三分鐘，把你的 3D 印表機<br class="hidden sm:inline" />
        變成全自動報價接單店
      </h1>
      <p class="text-sm sm:text-base text-warm-gray leading-relaxed font-light max-w-2xl mx-auto">
        不用再每天手動打開切片軟體幫客人估價。註冊即可擁有專屬網址
        <code class="px-1.5 py-0.5 rounded bg-linen border border-clay text-charcoal text-xs">/s/your-shop</code>，
        支援多材質自訂定價、自有金流（綠界 / Stripe 預留）與從演算法快估到雲端機台直連的完整成長階梯。
      </p>

      <div class="flex flex-wrap items-center justify-center gap-3 pt-2">
        <router-link
          v-if="!authState.authenticated"
          to="/register"
          class="px-6 py-3 rounded-lg bg-terracotta text-cream hover:bg-copper transition-colors text-sm font-medium tracking-wide shadow-xs"
        >
          免費註冊開店 →
        </router-link>
        <router-link
          v-else
          to="/dashboard"
          class="px-6 py-3 rounded-lg bg-terracotta text-cream hover:bg-copper transition-colors text-sm font-medium tracking-wide shadow-xs"
        >
          進入我的商店後台 ({{ authState.tenant?.name }}) →
        </router-link>

        <router-link
          v-if="!authState.authenticated"
          to="/login"
          class="px-5 py-3 rounded-lg border border-clay bg-linen text-charcoal hover:border-terracotta transition-colors text-sm"
        >
          已有帳號・Google 登入
        </router-link>
        <router-link
          v-else-if="authState.tenant?.slug"
          :to="`/s/${authState.tenant.slug}`"
          class="px-5 py-3 rounded-lg border border-clay bg-linen text-charcoal hover:border-terracotta transition-colors text-sm"
        >
          前往我的賣場 ↗
        </router-link>
        <router-link
          to="/"
          class="px-5 py-3 rounded-lg border border-clay/70 text-warm-gray hover:text-charcoal hover:border-stone transition-colors text-sm"
        >
          體驗旗艦店下單示範
        </router-link>
      </div>
    </section>

    <!-- 3-Tier Pricing -->
    <section class="space-y-8">
      <div class="text-center space-y-2">
        <span class="text-[11px] tracking-[0.22em] uppercase text-warm-gray">Pricing Plans</span>
        <h2 class="font-heading text-3xl text-charcoal font-medium">依工作室階段彈性升級</h2>
        <p class="text-xs sm:text-sm text-warm-gray font-light">
          零抽成、店家自帶金流直接入帳；從免費幾何快估起步，隨時升級真實切片與雲端機台連線。
        </p>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-3 gap-6">
        <div
          v-for="p in plans"
          :key="p.plan"
          class="rounded-2xl border p-6 sm:p-7 flex flex-col justify-between transition-all"
          :class="
            p.highlighted
              ? 'bg-linen border-terracotta shadow-md'
              : 'bg-linen/60 border-clay'
          "
        >
          <div class="space-y-4">
            <div class="flex items-center justify-between">
              <h3 class="font-heading text-xl text-charcoal font-medium">{{ p.name }}</h3>
              <span
                v-if="p.highlighted"
                class="px-2.5 py-0.5 rounded-full text-[10px] tracking-wider uppercase bg-terracotta/15 text-terracotta border border-terracotta/30 font-medium"
              >
                最受歡迎
              </span>
            </div>

            <div class="flex items-baseline gap-1">
              <span class="font-heading text-3xl text-charcoal font-medium tabular-nums">
                {{ p.monthly_price_twd === 0 ? '免費' : `NT$ ${p.monthly_price_twd}` }}
              </span>
              <span v-if="p.monthly_price_twd > 0" class="text-xs text-warm-gray">/ 月</span>
            </div>

            <p class="text-xs text-warm-gray leading-relaxed">{{ p.summary }}</p>

            <ul class="space-y-2.5 pt-3 border-t border-clay/60 text-xs text-charcoal">
              <li v-for="(feat, idx) in p.features" :key="idx" class="flex items-start gap-2">
                <span class="text-sage font-bold mt-0.5">✓</span>
                <span>{{ feat }}</span>
              </li>
            </ul>
          </div>

          <div class="pt-6 mt-6 border-t border-clay/50">
            <router-link
              :to="authState.authenticated ? '/dashboard' : '/register'"
              class="block w-full text-center py-2.5 rounded-lg text-xs font-medium tracking-wide transition-colors"
              :class="
                p.highlighted
                  ? 'bg-terracotta text-cream hover:bg-copper'
                  : 'bg-cream border border-clay text-charcoal hover:border-terracotta'
              "
            >
              {{ p.monthly_price_twd === 0 ? '免費立即啟用' : '註冊並體驗方案' }}
            </router-link>
          </div>
        </div>
      </div>
    </section>

    <!-- Architecture Highlights -->
    <section class="grid grid-cols-1 md:grid-cols-3 gap-6">
      <div class="rounded-xl border border-clay bg-linen/50 p-6 space-y-2">
        <p class="text-xs font-mono text-terracotta">01 / MULTI-MATERIAL</p>
        <h3 class="font-heading text-lg text-charcoal font-medium">多材質與 .3mf 獨立定價</h3>
        <p class="text-xs text-warm-gray leading-relaxed">
          為 PLA、PETG、ABS 或精細層高各自建立選項與克重／工時單價，顧客在賣場下拉切換立即重算報價。
        </p>
      </div>
      <div class="rounded-xl border border-clay bg-linen/50 p-6 space-y-2">
        <p class="text-xs font-mono text-terracotta">02 / BYOG COMMERCE</p>
        <h3 class="font-heading text-lg text-charcoal font-medium">自帶金流・跨國預留</h3>
        <p class="text-xs text-warm-gray leading-relaxed">
          台灣店家填寫自己的綠界金鑰即享 7-11 店到店與線上刷卡（AES 加密存放），並預留海外 Stripe 與多幣別結構。
        </p>
      </div>
      <div class="rounded-xl border border-clay bg-linen/50 p-6 space-y-2">
        <p class="text-xs font-mono text-terracotta">03 / ZERO-PORT AGENT</p>
        <h3 class="font-heading text-lg text-charcoal font-medium">安全免開 Port 機台連線</h3>
        <p class="text-xs text-warm-gray leading-relaxed">
          Studio 方案透過外連 Edge Agent 安全串接自家 Moonraker／Bambu 區網機台，穿透 NAT 防火牆且零 SSRF 風險。
        </p>
      </div>
    </section>
  </div>
</template>
