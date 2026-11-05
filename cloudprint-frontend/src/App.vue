<script setup>
import { useRouter, useRoute } from 'vue-router'
import { computed } from 'vue'

const route = useRoute()
const router = useRouter()

const isHome = computed(() => route.name === 'home')

// ── 聯絡資訊（電話與信箱讀取環境變數，服務時間與地點可直接於此填寫） ──
const contactInfo = {
  email: import.meta.env.VITE_CONTACT_EMAIL || '',
  phone: import.meta.env.VITE_CONTACT_PHONE || '',
  hours: '週一至週五 10:00 – 18:00',   // 服務時間
  location: '台灣・台北市',             // 工作室地點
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
