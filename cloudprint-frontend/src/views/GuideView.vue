<script setup>
import { ref, computed, onMounted } from 'vue'
import GuideStepVisual from '../components/GuideStepVisual.vue'
import { buildGuideSteps, GUIDE_CRAFT_NOTES } from '../data/guideSteps.js'
import { pricingInfo, slicerConfig, siteMeta, loadSiteConfig } from '../composables/useSiteConfig.js'
import { useOnboardingGuide } from '../composables/useOnboardingGuide.js'

const { markSeen, openModal } = useOnboardingGuide()
const copied = ref(false)
let copyTimer = null

const steps = computed(() => buildGuideSteps({ pricingInfo, slicerConfig, siteMeta }))
const buildVolumeText = computed(() => {
  const bv = slicerConfig.buildVolume
  return bv ? `${bv.x} × ${bv.y} × ${bv.z} mm` : '依機台設定自動檢核'
})

onMounted(() => {
  loadSiteConfig()
  // 直接看過完整教學頁即記為已讀，返回首頁不再重複跳出首訪彈窗
  markSeen()
})

async function copyShareLink() {
  const shareUrl = `${window.location.origin}/guide`
  try {
    await navigator.clipboard.writeText(shareUrl)
    copied.value = true
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copied.value = false
    }, 2200)
  } catch {
    // 備援：部分無剪貼簿權限環境忽略
  }
}
</script>

<template>
  <article class="max-w-5xl mx-auto px-6 py-12 lg:py-16 animate-fade-in">
    <!-- ── Hero Header ───────────────────────────── -->
    <header class="border-b border-clay/60 pb-10 mb-12">
      <p class="text-xs tracking-[0.22em] uppercase text-warm-gray mb-3">User Guide · How It Works</p>
      <div class="flex flex-col lg:flex-row lg:items-end justify-between gap-6">
        <div class="max-w-2xl">
          <h1 class="font-heading text-3xl sm:text-4xl md:text-5xl text-charcoal font-medium tracking-wide leading-tight">
            四個步驟，將數位模型化為日常美物
          </h1>
          <p class="mt-4 text-sm text-warm-gray leading-relaxed">
            不需要加 LINE 等待人工回覆，也不必先學會 3D 建模。從準備檔案、自動切片即時報價到 7-11 超商取貨，三分鐘帶你快速上手 CloudPrint。
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2.5 shrink-0">
          <router-link
            to="/"
            class="inline-flex items-center gap-1.5 rounded-lg bg-terracotta hover:bg-copper px-4 py-2.5 text-xs font-medium tracking-wide text-cream transition-colors"
          >
            <span>立即上傳模型試算</span>
            <span aria-hidden="true">→</span>
          </router-link>

          <button
            type="button"
            @click="copyShareLink"
            class="inline-flex items-center gap-1.5 rounded-lg border border-clay bg-cream hover:border-terracotta/60 px-3.5 py-2.5 text-xs text-charcoal transition-colors cursor-pointer"
          >
            <svg
              v-if="!copied"
              class="w-3.5 h-3.5 text-warm-gray"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              stroke-width="1.6"
            >
              <path
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M13.19 8.688a4.5 4.5 0 0 1 1.242 7.244l-4.5 4.5a4.5 4.5 0 0 1-6.364-6.364l1.757-1.757m13.35-.622 1.757-1.757a4.5 4.5 0 0 0-6.364-6.364l-4.5 4.5a4.5 4.5 0 0 0 1.242 7.244"
              />
            </svg>
            <span :class="copied ? 'text-sage font-medium' : ''">
              {{ copied ? '已複製教學連結 ✓' : '複製教學連結' }}
            </span>
          </button>

          <button
            type="button"
            @click="openModal(0)"
            class="text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 px-1.5 py-2 transition-colors cursor-pointer"
          >
            快速卡片導覽
          </button>
        </div>
      </div>

      <!-- 即時透明規格與價目速覽列 -->
      <dl class="mt-8 grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">耗材計價</dt>
          <dd class="text-sm font-medium text-charcoal tabular-nums">
            NT$ {{ pricingInfo.pricePerGram }} / g
            <span class="block text-[11px] font-normal text-warm-gray mt-0.5">
              起印 NT$ {{ pricingInfo.minPrintFee }} / 件
            </span>
          </dd>
        </div>

        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">7-11 純取貨</dt>
          <dd class="text-sm font-medium text-charcoal tabular-nums">
            運費 NT$ {{ pricingInfo.cvsShippingFee }}
            <span v-if="pricingInfo.freeShippingThreshold > 0" class="block text-[11px] font-normal text-sage mt-0.5">
              滿 NT$ {{ pricingInfo.freeShippingThreshold }} 免運
            </span>
            <span v-else class="block text-[11px] font-normal text-warm-gray mt-0.5">
              綠界線上刷卡結帳
            </span>
          </dd>
        </div>

        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">目前線材</dt>
          <dd class="text-sm font-medium text-charcoal truncate" :title="pricingInfo.material || 'PLA'">
            {{ pricingInfo.material || slicerConfig.filamentType || 'PLA 工藝線材' }}
            <span class="block text-[11px] font-normal text-warm-gray mt-0.5">
              支援 STL / 3MF
            </span>
          </dd>
        </div>

        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">最大成型範圍</dt>
          <dd class="text-sm font-medium text-charcoal font-mono">
            {{ buildVolumeText }}
            <span class="block text-[11px] font-sans font-normal text-warm-gray mt-0.5">
              同盤最多 20 件
            </span>
          </dd>
        </div>
      </dl>
    </header>

    <!-- ── 4 Steps Visual Walkthrough ────────────── -->
    <section aria-label="四步驟使用教學" class="space-y-12 sm:space-y-16 mb-16">
      <div
        v-for="(step, idx) in steps"
        :key="step.key"
        class="grid grid-cols-1 lg:grid-cols-12 gap-6 lg:gap-10 items-center"
      >
        <!-- Visual Mockup -->
        <div
          class="lg:col-span-6"
          :class="idx % 2 === 1 ? 'lg:order-2' : ''"
        >
          <GuideStepVisual :step="step.key" />
        </div>

        <!-- Step Copy -->
        <div
          class="lg:col-span-6"
          :class="idx % 2 === 1 ? 'lg:order-1' : ''"
        >
          <div class="flex items-baseline gap-3 mb-2">
            <span class="font-heading text-3xl text-terracotta/85 font-light leading-none">{{ step.num }}</span>
            <span class="text-[10px] tracking-[0.22em] uppercase text-light-gray">{{ step.eyebrow }}</span>
          </div>

          <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium leading-snug">
            {{ step.title }}
          </h2>

          <p class="mt-3 text-sm text-warm-gray leading-relaxed">
            {{ step.summary }}
          </p>

          <ul class="mt-4 space-y-2">
            <li
              v-for="bullet in step.bullets"
              :key="bullet"
              class="flex items-start gap-2.5 text-xs sm:text-sm text-charcoal/90 leading-relaxed"
            >
              <span class="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-terracotta"></span>
              <span>{{ bullet }}</span>
            </li>
          </ul>

          <div class="mt-4 rounded-lg border border-clay/70 bg-linen/60 px-3.5 py-2.5 text-xs text-warm-gray leading-relaxed">
            <span class="font-medium text-charcoal">小技巧：</span>{{ step.tip }}
          </div>
        </div>
      </div>
    </section>

    <!-- ── Craft Notes / Quick FAQ ───────────────── -->
    <section class="border-t border-clay/60 pt-12 mb-14">
      <div class="mb-8 flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <p class="text-[10px] tracking-[0.22em] uppercase text-light-gray mb-1.5">GOOD TO KNOW</p>
          <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium">新手常見疑問與工藝須知</h2>
        </div>
        <router-link
          to="/contact"
          class="text-xs text-warm-gray hover:text-terracotta underline underline-offset-4 transition-colors"
        >
          閱讀完整免責聲明與聯絡方式 →
        </router-link>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div
          v-for="note in GUIDE_CRAFT_NOTES"
          :key="note.title"
          class="rounded-xl border border-clay/80 bg-cream/75 p-5"
        >
          <h3 class="text-sm font-medium text-charcoal mb-2">{{ note.title }}</h3>
          <p class="text-xs sm:text-sm text-warm-gray leading-relaxed">{{ note.body }}</p>
        </div>
      </div>
    </section>

    <!-- ── Bottom CTA Banner ─────────────────────── -->
    <section class="rounded-2xl border border-clay bg-linen/70 px-6 py-10 sm:px-10 text-center">
      <p class="text-[10px] tracking-[0.22em] uppercase text-warm-gray mb-2">READY TO PRINT</p>
      <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium">
        準備好試算你的第一件 3D 作品了嗎？
      </h2>
      <p class="mt-2 text-xs sm:text-sm text-warm-gray max-w-md mx-auto leading-relaxed">
        上傳 STL / 3MF 或貼上 Printables 網址即可免費自動切片估價，滿意再下單。
      </p>
      <div class="mt-6 flex flex-wrap items-center justify-center gap-3">
        <router-link
          to="/"
          class="inline-flex items-center gap-2 rounded-lg bg-charcoal hover:bg-charcoal/85 px-6 py-3 text-xs sm:text-sm font-medium tracking-wide text-cream transition-colors"
        >
          <span>前往上傳模型</span>
          <span aria-hidden="true">→</span>
        </router-link>
        <router-link
          to="/contact"
          class="inline-flex items-center gap-1.5 rounded-lg border border-clay bg-cream hover:border-terracotta/60 px-5 py-3 text-xs sm:text-sm text-charcoal transition-colors"
        >
          <span>有問題想先詢問</span>
        </router-link>
      </div>
    </section>
  </article>
</template>
