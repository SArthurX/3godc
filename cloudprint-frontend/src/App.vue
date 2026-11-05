<script setup>
import { useRouter, useRoute } from 'vue-router'
import { ref, reactive, computed, onMounted } from 'vue'

const route = useRoute()
const router = useRouter()

const isHome = computed(() => route.name === 'home')
const pricingOpen = ref(false)

// ── 價目表設定（與切片報價引擎同步） ──
const pricingInfo = {
  pricePerGram: 3,                     // 每克單價 (NT$/g)
  minPrintFee: 80,                     // 最低起印費 (NT$)
  shippingFee: 60,                     // 超商運費 (NT$)
  material: 'PLA 工藝線材',            // 使用線材
}

// ── 聯絡資訊（電話與信箱支援 Vite 建置變數與 Cloudflare 後台 Runtime 變數，免寫入 wrangler.json） ──
const contactInfo = reactive({
  email: import.meta.env.VITE_CONTACT_EMAIL || '',
  phone: import.meta.env.VITE_CONTACT_PHONE || '',
  hours: '週一至週五 10:00 – 18:00',   // 服務時間
  location: '台灣・台北市',             // 工作室地點
})

onMounted(async () => {
  try {
    const resp = await fetch('/api/v1/site-config')
    if (!resp.ok) return
    const data = await resp.json()
    if (data.email) contactInfo.email = data.email
    if (data.phone) contactInfo.phone = data.phone
  } catch (_) {}
})

function onPricingFocusOut(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    pricingOpen.value = false
  }
}
</script>

<template>
  <div class="min-h-screen flex flex-col">
    <!-- ── Header ──────────────────────────────── -->
    <header class="border-b border-clay/50">
      <div class="max-w-6xl mx-auto px-6 py-5 flex items-center justify-between">
        <!-- Logo -->
        <router-link to="/" class="group flex items-center gap-3">
          <div class="w-8 h-8 rounded-full border border-clay flex items-center justify-center group-hover:border-terracotta transition-colors duration-300">
            <svg aria-hidden="true" class="w-4 h-4 text-terracotta" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
              <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </div>
          <div>
            <span class="font-heading text-xl text-charcoal tracking-wide">CloudPrint</span>
            <span class="hidden sm:inline text-xs text-light-gray ml-2 tracking-[0.15em] uppercase">3D 工藝代印</span>
          </div>
        </router-link>

        <!-- Nav -->
        <nav class="flex items-center gap-6">
          <router-link
            to="/"
            class="text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide"
            :class="{ 'text-charcoal': isHome }"
          >
            代印服務
          </router-link>

          <!-- 價目表（懸浮視窗） -->
          <div
            class="relative"
            @mouseenter="pricingOpen = true"
            @mouseleave="pricingOpen = false"
            @focusin="pricingOpen = true"
            @focusout="onPricingFocusOut"
            @keydown.esc="pricingOpen = false"
          >
            <button
              type="button"
              :aria-expanded="pricingOpen"
              aria-describedby="pricing-popover"
              @click="pricingOpen = !pricingOpen"
              class="inline-flex items-center gap-1 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide cursor-pointer"
              :class="{ 'text-charcoal': pricingOpen }"
            >
              <span>價目表</span>
              <svg
                aria-hidden="true"
                class="w-3.5 h-3.5 text-light-gray transition-transform duration-200"
                :class="{ 'rotate-180 text-terracotta': pricingOpen }"
                viewBox="0 0 20 20"
                fill="currentColor"
              >
                <path
                  fill-rule="evenodd"
                  d="M5.22 8.22a.75.75 0 0 1 1.06 0L10 11.94l3.72-3.72a.75.75 0 1 1 1.06 1.06l-4.25 4.25a.75.75 0 0 1-1.06 0L5.22 9.28a.75.75 0 0 1 0-1.06Z"
                  clip-rule="evenodd"
                />
              </svg>
            </button>

            <!-- 懸浮視窗（pt-3 作為游標移入橋樑，滿足 WCAG 1.4.13 Hoverable） -->
            <div
              id="pricing-popover"
              role="region"
              aria-label="計價方式與價目表"
              class="absolute right-0 sm:left-1/2 sm:right-auto sm:-translate-x-1/2 top-full pt-3 z-50 transition-all duration-200 ease-out origin-top"
              :class="
                pricingOpen
                  ? 'opacity-100 scale-100 translate-y-0 pointer-events-auto visible'
                  : 'opacity-0 scale-95 -translate-y-1 pointer-events-none invisible'
              "
            >
              <div class="w-72 sm:w-80 rounded-xl border border-clay bg-cream/95 backdrop-blur-md p-5 shadow-xl text-left">
                <div class="flex items-start justify-between border-b border-clay/60 pb-3 mb-4">
                  <div>
                    <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">
                      PRICING GUIDE
                    </span>
                    <p class="font-heading text-lg text-charcoal font-medium">計價方式</p>
                  </div>
                  <span class="text-[10px] tracking-wider text-terracotta border border-terracotta/30 bg-terracotta/10 px-2 py-0.5 rounded">
                    {{ pricingInfo.material }}
                  </span>
                </div>

                <!-- 計價項目 -->
                <dl class="space-y-2.5 text-xs mb-4">
                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">耗材單價</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.pricePerGram }} / g</dd>
                  </div>

                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">最低起印費</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.minPrintFee }} / 件</dd>
                  </div>

                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">超商取貨運費</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.shippingFee }}</dd>
                  </div>
                </dl>

                <!-- 計費公式說明 -->
                <div class="rounded-lg bg-linen/70 border border-clay/60 px-3.5 py-2.5 text-[11px] space-y-1 text-warm-gray">
                  <p class="font-medium text-charcoal">
                    材料費 = max(NT$ {{ pricingInfo.minPrintFee }}, ⌈克重 × NT$ {{ pricingInfo.pricePerGram }}⌉)
                  </p>
                  <p>總價 = 材料費 + 運費 NT$ {{ pricingInfo.shippingFee }}</p>
                </div>

                <p class="mt-3 text-[11px] text-light-gray leading-relaxed">
                  上傳 STL / 3MF 後，系統會透過切片引擎計算實際耗材克重（含必要支撐）並即時報價。
                </p>
              </div>
            </div>
          </div>

          <router-link
            to="/order/search"
            class="text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide"
          >
            訂單查詢
          </router-link>
        </nav>
      </div>
    </header>

    <!-- ── Main Content ────────────────────────── -->
    <main class="flex-1">
      <router-view v-slot="{ Component }">
        <transition name="page" mode="out-in">
          <component :is="Component" />
        </transition>
      </router-view>
    </main>

    <!-- ── Footer & Contact Info (Single Compact Row) ── -->
    <footer class="border-t border-clay/50 mt-auto">
      <div class="max-w-6xl mx-auto px-6 py-4 flex flex-col lg:flex-row items-center justify-between gap-y-2 gap-x-6 text-xs text-light-gray">
        <div class="flex items-center gap-2 shrink-0">
          <span class="font-heading text-sm text-warm-gray">CloudPrint</span>
          <span aria-hidden="true" class="text-clay">·</span>
          <span class="tracking-[0.1em]">以工藝之心，印生活之美</span>
        </div>

        <address class="not-italic flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-warm-gray">
          <span v-if="contactInfo.email">
            信箱 <a :href="`mailto:${contactInfo.email}`" class="hover:text-terracotta transition-colors">{{ contactInfo.email }}</a>
          </span>
          <span v-if="contactInfo.email && (contactInfo.phone || contactInfo.hours || contactInfo.location)" aria-hidden="true" class="text-clay">·</span>

          <span v-if="contactInfo.phone">
            電話 <a :href="`tel:${contactInfo.phone}`" class="hover:text-terracotta transition-colors">{{ contactInfo.phone }}</a>
          </span>
          <span v-if="contactInfo.phone && (contactInfo.hours || contactInfo.location)" aria-hidden="true" class="text-clay">·</span>

          <span v-if="contactInfo.hours">服務時間 {{ contactInfo.hours }}</span>
          <span v-if="contactInfo.hours && contactInfo.location" aria-hidden="true" class="text-clay">·</span>

          <span v-if="contactInfo.location">工作室 {{ contactInfo.location }}</span>
        </address>

        <p class="tracking-wide shrink-0">
          © 2026 QuantumIceBall. Crafted with care.
        </p>
      </div>
    </footer>
  </div>
</template>

<style scoped>
/* Page transition */
.page-enter-active,
.page-leave-active {
  transition: opacity 0.3s ease, transform 0.3s ease;
}
.page-enter-from {
  opacity: 0;
  transform: translateY(8px);
}
.page-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
