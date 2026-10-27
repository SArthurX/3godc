<script setup>
import { useRouter, useRoute } from 'vue-router'
import { computed } from 'vue'

const route = useRoute()
const router = useRouter()

const isHome = computed(() => route.name === 'home')
</script>

<template>
  <div class="min-h-screen flex flex-col">
    <!-- ── Header ──────────────────────────────── -->
    <header class="border-b border-clay/50">
      <div class="max-w-6xl mx-auto px-6 py-5 flex items-center justify-between">
        <!-- Logo -->
        <router-link to="/" class="group flex items-center gap-3">
          <div class="w-8 h-8 rounded-full border border-clay flex items-center justify-center group-hover:border-terracotta transition-colors duration-300">
            <svg class="w-4 h-4 text-terracotta" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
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

    <!-- ── Footer ──────────────────────────────── -->
    <footer class="border-t border-clay/50 mt-auto">
      <div class="max-w-6xl mx-auto px-6 py-8">
        <div class="flex flex-col sm:flex-row items-center justify-between gap-4">
          <div class="flex items-center gap-2">
            <span class="font-heading text-sm text-warm-gray">CloudPrint</span>
            <span class="text-clay">·</span>
            <span class="text-xs text-light-gray tracking-[0.1em]">以工藝之心，印生活之美</span>
          </div>
          <p class="text-xs text-light-gray tracking-wide">
            © 2026 CloudPrint. Crafted with care.
          </p>
        </div>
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
