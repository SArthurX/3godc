<script setup>
import { useRouter, useRoute } from 'vue-router'
import { ref, computed, onMounted } from 'vue'
import { pricingInfo, contactInfo, slicerConfig, loadSiteConfig, formatPricePerMinute } from './composables/useSiteConfig.js'
import { authState, fetchMe } from './composables/useAuth.js'
import { useOnboardingGuide } from './composables/useOnboardingGuide.js'
import GuideModal from './components/GuideModal.vue'

const route = useRoute()
const router = useRouter()
const { hasActiveWorkspace, openModal } = useOnboardingGuide()

const isHome = computed(() => route.name === 'home')
const isSaas = computed(() => route.name === 'saas')
const isGuide = computed(() => route.name === 'guide')
const isContact = computed(() => route.name === 'contact')
const pricingOpen = ref(false)
const pricePerMinuteLabel = computed(() => formatPricePerMinute(pricingInfo.pricePerHour))

function onGuideNavClick(event, navigate) {
  // 若使用者正在首頁檢視已上傳的模型且為一般左鍵點擊，改開彈窗以免切頁清空工作區
  const isPlainClick =
    !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && event.button === 0
  if (isPlainClick && isHome.value && hasActiveWorkspace.value) {
    event.preventDefault()
    openModal(0)
    return
  }
  navigate(event)
}

const footerContactItems = computed(() => {
  const items = []
  if (contactInfo.location) items.push({ key: 'location', label: '工作室', text: contactInfo.location })
  if (contactInfo.hours) items.push({ key: 'hours', label: '服務時間', text: contactInfo.hours })
  if (contactInfo.email) items.push({ key: 'email', label: '信箱', text: contactInfo.email, href: `mailto:${contactInfo.email}` })
  if (contactInfo.phone) items.push({ key: 'phone', label: '電話', text: contactInfo.phone, href: `tel:${contactInfo.phone}` })
  return items
})

onMounted(() => {
  loadSiteConfig()
  fetchMe()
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
            <span class="hidden sm:inline text-xs text-light-gray ml-2 tracking-[0.15em] uppercase">3D 雲端列印</span>
          </div>
        </router-link>

        <!-- Nav -->
        <nav class="flex items-center gap-3.5 sm:gap-6">
          <!-- 價目表（最左邊，懸浮視窗） -->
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
              class="inline-flex items-center gap-1 text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide cursor-pointer"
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
              class="absolute left-0 sm:left-1/2 sm:right-auto sm:-translate-x-1/2 top-full pt-3 z-50 transition-all duration-200 ease-out origin-top"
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
                  <span class="inline-flex items-center gap-1.5 text-[10px] tracking-wider text-terracotta border border-terracotta/30 bg-terracotta/10 px-2 py-0.5 rounded max-w-[140px] truncate">
                    <span
                      v-if="slicerConfig.filamentColor"
                      class="w-2 h-2 rounded-full shrink-0 border border-charcoal/20"
                      :style="{ backgroundColor: slicerConfig.filamentColor }"
                    ></span>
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

                  <div v-if="pricingInfo.pricePerHour > 0" class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">機台工時費</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricePerMinuteLabel }} / 分鐘</dd>
                  </div>

                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">最低起印費</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.minPrintFee }} / 件</dd>
                  </div>

                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">超商取貨運費</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.cvsShippingFee }}</dd>
                  </div>

                  <div v-if="pricingInfo.freeShippingThreshold > 0" class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">免運門檻</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-sage font-medium tabular-nums">滿 NT$ {{ pricingInfo.freeShippingThreshold }}</dd>
                  </div>
                </dl>

                <!-- 計費公式說明 -->
                <div class="rounded-lg bg-linen/70 border border-clay/60 px-3.5 py-2.5 text-[11px] space-y-1 text-warm-gray">
                  <p class="font-medium text-charcoal">
                    <template v-if="pricingInfo.pricePerHour > 0">
                      印製費 = max(NT$ {{ pricingInfo.minPrintFee }}, ⌈克重 × NT$ {{ pricingInfo.pricePerGram }} + 分鐘 × NT$ {{ pricePerMinuteLabel }}⌉)
                    </template>
                    <template v-else>
                      材料費 = max(NT$ {{ pricingInfo.minPrintFee }}, ⌈克重 × NT$ {{ pricingInfo.pricePerGram }}⌉)
                    </template>
                  </p>
                  <p>
                    總價 = {{ pricingInfo.pricePerHour > 0 ? '印製費' : '材料費' }} + 運費 NT$ {{ pricingInfo.cvsShippingFee }}
                    <span v-if="pricingInfo.freeShippingThreshold > 0" class="text-sage">
                      （滿 NT$ {{ pricingInfo.freeShippingThreshold }} 免運）
                    </span>
                  </p>
                </div>

                <p class="mt-3 text-[11px] text-light-gray leading-relaxed">
                  上傳 STL / 3MF 後，系統會透過切片引擎計算實際耗材克重{{ pricingInfo.pricePerHour > 0 ? '與預估工時' : '（含必要支撐）' }}並即時報價。
                </p>
              </div>
            </div>
          </div>

          <!-- 使用教學（貼連結分享 / 隨時查閱；若正預覽模型則改開彈窗不打斷） -->
          <router-link to="/guide" custom v-slot="{ href, navigate }">
            <a
              :href="href"
              @click="onGuideNavClick($event, navigate)"
              class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide"
              :class="{ 'text-charcoal font-medium': isGuide }"
            >
              使用教學
            </a>
          </router-link>

          <!-- 聯絡我們（含免責聲明） -->
          <router-link
            to="/contact"
            class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide"
            :class="{ 'text-charcoal font-medium': isContact }"
          >
            聯絡我們
          </router-link>

          <router-link
            to="/"
            class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide"
            :class="{ 'text-charcoal font-medium': isHome }"
          >
            代印服務
          </router-link>

          <router-link
            to="/order/search"
            class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide"
          >
            訂單查詢
          </router-link>

          <router-link
            :to="authState.authenticated ? '/dashboard' : '/saas'"
            class="px-3 py-1.5 rounded-lg text-xs font-medium transition-colors"
            :class="
              authState.authenticated
                ? 'bg-terracotta text-cream hover:bg-copper'
                : isSaas
                  ? 'bg-charcoal text-cream'
                  : 'border border-clay bg-linen text-charcoal hover:border-terracotta'
            "
          >
            {{ authState.authenticated ? '我的商店後台' : '機主開店' }}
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

        <address
          v-if="footerContactItems.length > 0"
          class="not-italic flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-warm-gray"
        >
          <template v-for="(item, idx) in footerContactItems" :key="item.key">
            <span v-if="idx > 0" aria-hidden="true" class="text-clay">·</span>
            <span>
              {{ item.label }}
              <a
                v-if="item.href"
                :href="item.href"
                class="hover:text-terracotta transition-colors"
              >{{ item.text }}</a>
              <template v-else>{{ item.text }}</template>
            </span>
          </template>
        </address>

        <p class="tracking-wide shrink-0">
          © 2026 CloudPrint. Crafted with care.
        </p>
      </div>
    </footer>

    <!-- 全站共用前導教學 4 步彈窗 -->
    <GuideModal />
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
