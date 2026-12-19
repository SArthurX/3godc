<script setup>
import { useRouter, useRoute } from 'vue-router'
import { ref, computed, onMounted } from 'vue'
import { pricingInfo, contactInfo, slicerConfig, loadSiteConfig, formatPricePerMinute } from './composables/useSiteConfig.js'
import { useOnboardingGuide } from './composables/useOnboardingGuide.js'
import { DARK_MODE_ENABLED, isDarkTheme, initTheme, toggleTheme } from './composables/useTheme.js'
import { isEnglish, toggleLocale, t } from './composables/useI18n.js'
import BrandLogo from './components/BrandLogo.vue'
import GuideModal from './components/GuideModal.vue'

const route = useRoute()
const router = useRouter()
const { hasActiveWorkspace, openModal } = useOnboardingGuide()

const isHome = computed(() => route.name === 'home')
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
  if (contactInfo.location) items.push({ key: 'location', label: t('footer.studio'), text: contactInfo.location })
  if (contactInfo.hours) items.push({ key: 'hours', label: t('footer.hours'), text: contactInfo.hours })
  if (contactInfo.email) items.push({ key: 'email', label: t('footer.email'), text: contactInfo.email, href: `mailto:${contactInfo.email}` })
  if (contactInfo.phone) items.push({ key: 'phone', label: t('footer.phone'), text: contactInfo.phone, href: `tel:${contactInfo.phone}` })
  return items
})

onMounted(() => {
  initTheme()
  loadSiteConfig()
})

function onPricingFocusOut(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    pricingOpen.value = false
  }
}
</script>

<template>
  <div class="min-h-screen flex flex-col overflow-x-hidden">
    <!-- ── Header ──────────────────────────────── -->
    <header class="border-b border-clay/50">
      <div class="max-w-6xl mx-auto px-4 sm:px-6 py-3.5 sm:py-5 flex flex-wrap items-center justify-between gap-y-2 gap-x-3">
        <!-- Logo -->
        <router-link to="/" class="group flex items-center gap-2.5 sm:gap-3 shrink-0">
          <div class="w-9 h-9 rounded-full border border-clay bg-oatmeal/70 flex items-center justify-center text-charcoal group-hover:border-terracotta transition-colors duration-300">
            <BrandLogo class="w-6 h-6" />
          </div>
          <div>
            <span class="font-heading text-xl text-charcoal tracking-wide">CloudPrint</span>
            <span class="hidden sm:inline text-xs text-light-gray ml-2 tracking-[0.15em] uppercase">{{ t('common.brandSubtitle') }}</span>
          </div>
        </router-link>

        <!-- Nav -->
        <nav class="flex items-center gap-x-3 gap-y-1.5 sm:gap-6 flex-wrap justify-end">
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
              class="inline-flex items-center gap-1 text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide cursor-pointer whitespace-nowrap"
              :class="{ 'text-charcoal': pricingOpen }"
            >
              <span>{{ t('nav.pricing') }}</span>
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
              :aria-label="t('pricingGuide.ariaLabel')"
              class="fixed left-4 right-4 top-16 sm:absolute sm:left-1/2 sm:right-auto sm:-translate-x-1/2 sm:top-full sm:w-80 pt-3 z-50 transition-all duration-200 ease-out origin-top"
              :class="
                pricingOpen
                  ? 'opacity-100 scale-100 translate-y-0 pointer-events-auto visible'
                  : 'opacity-0 scale-95 -translate-y-1 pointer-events-none invisible'
              "
            >
              <div class="w-full sm:w-80 max-w-sm mx-auto rounded-xl border border-clay bg-cream/95 backdrop-blur-md p-5 shadow-xl text-left">
                <div class="flex items-start justify-between border-b border-clay/60 pb-3 mb-4">
                  <div>
                    <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">
                      PRICING GUIDE
                    </span>
                    <p class="font-heading text-lg text-charcoal font-medium">{{ t('pricingGuide.title') }}</p>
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
                    <dt class="tracking-[0.08em] text-warm-gray">{{ t('pricingGuide.filamentUnit') }}</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.pricePerGram }} / g</dd>
                  </div>

                  <div v-if="pricingInfo.pricePerHour > 0" class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">{{ t('pricingGuide.machineTime') }}</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">{{ t('pricingGuide.perMinute', { price: pricePerMinuteLabel }) }}</dd>
                  </div>

                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">{{ t('pricingGuide.minPrintFee') }}</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">{{ t('pricingGuide.perPiece', { price: pricingInfo.minPrintFee }) }}</dd>
                  </div>

                  <div class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">{{ t('pricingGuide.cvsShipping') }}</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-charcoal font-medium tabular-nums">NT$ {{ pricingInfo.cvsShippingFee }}</dd>
                  </div>

                  <div v-if="pricingInfo.freeShippingThreshold > 0" class="flex items-baseline justify-between">
                    <dt class="tracking-[0.08em] text-warm-gray">{{ t('pricingGuide.freeShippingThreshold') }}</dt>
                    <span aria-hidden="true" class="flex-1 mx-2.5 border-b border-dotted border-clay/80"></span>
                    <dd class="text-sage font-medium tabular-nums">{{ t('pricingGuide.overAmount', { price: pricingInfo.freeShippingThreshold }) }}</dd>
                  </div>
                </dl>

                <!-- 計費公式說明 -->
                <div class="rounded-lg bg-linen/70 border border-clay/60 px-3.5 py-2.5 text-[11px] space-y-1 text-warm-gray">
                  <p class="font-medium text-charcoal">
                    <template v-if="pricingInfo.pricePerHour > 0">
                      {{ t('pricingGuide.formulaWithTime', { min: pricingInfo.minPrintFee, perGram: pricingInfo.pricePerGram, perMin: pricePerMinuteLabel }) }}
                    </template>
                    <template v-else>
                      {{ t('pricingGuide.formulaWeightOnly', { min: pricingInfo.minPrintFee, perGram: pricingInfo.pricePerGram }) }}
                    </template>
                  </p>
                  <p>
                    {{ pricingInfo.pricePerHour > 0 ? t('pricingGuide.totalWithTime', { ship: pricingInfo.cvsShippingFee }) : t('pricingGuide.totalWeightOnly', { ship: pricingInfo.cvsShippingFee }) }}
                    <span v-if="pricingInfo.freeShippingThreshold > 0" class="text-sage">
                      {{ t('pricingGuide.freeShipNote', { threshold: pricingInfo.freeShippingThreshold }) }}
                    </span>
                  </p>
                </div>

                <p class="mt-3 text-[11px] text-light-gray leading-relaxed">
                  {{ pricingInfo.pricePerHour > 0 ? t('pricingGuide.footnoteWithTime') : t('pricingGuide.footnoteWeightOnly') }}
                </p>
              </div>
            </div>
          </div>

          <!-- 使用教學（貼連結分享 / 隨時查閱；若正預覽模型則改開彈窗不打斷） -->
          <router-link to="/guide" custom v-slot="{ href, navigate }">
            <a
              :href="href"
              @click="onGuideNavClick($event, navigate)"
              class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide whitespace-nowrap"
              :class="{ 'text-charcoal font-medium': isGuide }"
            >
              {{ t('nav.guide') }}
            </a>
          </router-link>

          <!-- 聯絡我們（含免責聲明） -->
          <router-link
            to="/contact"
            class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide whitespace-nowrap"
            :class="{ 'text-charcoal font-medium': isContact }"
          >
            {{ t('nav.contact') }}
          </router-link>

          <router-link
            to="/"
            class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide whitespace-nowrap"
            :class="{ 'text-charcoal font-medium': isHome }"
          >
            {{ t('nav.service') }}
          </router-link>

          <router-link
            to="/order/search"
            class="text-xs sm:text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 tracking-wide whitespace-nowrap"
          >
            {{ t('nav.trackOrder') }}
          </router-link>

          <!-- 語系切換 (繁中 / EN) -->
          <button
            type="button"
            @click="toggleLocale"
            :aria-label="t('nav.switchLangAria')"
            :title="t('nav.switchLangTitle')"
            class="inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-clay/80 bg-oatmeal/60 hover:border-terracotta text-[11px] font-medium tracking-wider text-warm-gray hover:text-charcoal transition-colors duration-200 cursor-pointer shrink-0"
          >
            <span :class="!isEnglish ? 'text-charcoal font-semibold' : 'opacity-55'">中</span>
            <span aria-hidden="true" class="text-clay">/</span>
            <span :class="isEnglish ? 'text-terracotta font-semibold' : 'opacity-55'">EN</span>
          </button>

          <!-- 主題切換（目前由 DARK_MODE_ENABLED 關閉，預設固定原版淺米白） -->
          <button
            v-if="DARK_MODE_ENABLED"
            type="button"
            @click="toggleTheme"
            :aria-label="isDarkTheme ? t('nav.switchToLight') : t('nav.switchToDark')"
            :title="isDarkTheme ? t('nav.switchToLight') : t('nav.switchToDark')"
            class="w-8 h-8 rounded-full border border-clay/80 bg-oatmeal/60 hover:border-terracotta text-warm-gray hover:text-charcoal flex items-center justify-center transition-colors duration-300 cursor-pointer shrink-0"
          >
            <!-- Sun icon (currently dark -> switch to light) -->
            <svg
              v-if="isDarkTheme"
              aria-hidden="true"
              class="w-4 h-4 text-terracotta"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
            </svg>
            <!-- Moon icon (currently light -> switch to dark gray) -->
            <svg
              v-else
              aria-hidden="true"
              class="w-4 h-4"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
            </svg>
          </button>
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
      <div class="max-w-6xl mx-auto px-4 sm:px-6 py-4 flex flex-col lg:flex-row items-center justify-between gap-y-2 gap-x-6 text-xs text-light-gray text-center">
        <div class="flex items-center gap-2 shrink-0">
          <span class="font-heading text-sm text-warm-gray">CloudPrint</span>
          <span aria-hidden="true" class="text-clay">·</span>
          <span class="tracking-[0.1em]">{{ t('common.tagline') }}</span>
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
          © 2026 QuantumIceBall. Crafted with care.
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
