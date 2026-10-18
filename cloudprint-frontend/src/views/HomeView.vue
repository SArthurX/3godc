<script setup>
import { ref, computed } from 'vue'
import StlDropzone from '../components/StlDropzone.vue'
import StlPreview from '../components/StlPreview.vue'
import PriceCard from '../components/PriceCard.vue'
import { useSliceEstimate } from '../composables/useSliceEstimate.js'

const selectedFile = ref(null)
const hasFile = computed(() => !!selectedFile.value)
const { estimate, loading, result, error, reset } = useSliceEstimate()

function onFileSelected(file) {
  selectedFile.value = file
  reset()
  estimate(file)
}

function onReset() {
  selectedFile.value = null
  reset()
}
</script>

<template>
  <div class="animate-fade-in">
    <!-- ── Hero Section (before upload) ──────────── -->
    <section v-if="!hasFile" class="min-h-[80vh] flex flex-col items-center justify-center px-6 py-16">
      <div class="text-center mb-12 max-w-lg">
        <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-4">3D Printing Service</p>
        <h1 class="font-heading text-4xl md:text-5xl text-charcoal font-medium leading-tight mb-4">
          以工藝之心<br />印生活之美
        </h1>
        <p class="text-warm-gray text-sm leading-relaxed max-w-md mx-auto">
          上傳您的 3D 模型，我們為您精心列印每一件作品。<br />
          從花瓶到飾品，讓數位設計化為觸手可及的日常美學。
        </p>
      </div>

      <div class="w-full max-w-xl">
        <StlDropzone @file-selected="onFileSelected" />
      </div>

      <!-- Features -->
      <div class="mt-16 grid grid-cols-3 gap-8 max-w-lg stagger-children">
        <div class="text-center animate-slide-up">
          <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center">
            <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z" />
            </svg>
          </div>
          <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">上傳模型</p>
        </div>
        <div class="text-center animate-slide-up">
          <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center">
            <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M9.568 3H5.25A2.25 2.25 0 0 0 3 5.25v4.318c0 .597.237 1.17.659 1.591l9.581 9.581c.699.699 1.78.872 2.607.33a18.095 18.095 0 0 0 5.223-5.223c.542-.827.369-1.908-.33-2.607L11.16 3.66A2.25 2.25 0 0 0 9.568 3Z" />
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 6h.008v.008H6V6Z" />
            </svg>
          </div>
          <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">即時報價</p>
        </div>
        <div class="text-center animate-slide-up">
          <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center">
            <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
            </svg>
          </div>
          <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">精心印製</p>
        </div>
      </div>
    </section>

    <!-- ── Workspace (after upload) ─────────────── -->
    <section v-else class="max-w-6xl mx-auto px-6 py-10">
      <!-- Back / Reset -->
      <button
        @click="onReset"
        class="inline-flex items-center gap-2 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 mb-8"
      >
        <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 19.5 3 12m0 0 7.5-7.5M3 12h18" />
        </svg>
        <span class="tracking-wide">重新選擇檔案</span>
      </button>

      <div class="grid grid-cols-1 lg:grid-cols-5 gap-8 lg:gap-12">
        <!-- Left: 3D Preview -->
        <div class="lg:col-span-3 animate-fade-in">
          <p class="text-xs tracking-[0.15em] uppercase text-warm-gray mb-4">模型預覽</p>
          <StlPreview :file="selectedFile" />

          <!-- File info -->
          <div class="mt-4 flex items-center gap-3 text-xs text-light-gray">
            <span>{{ selectedFile?.name }}</span>
            <span class="text-clay">·</span>
            <span>{{ (selectedFile?.size / 1024 / 1024).toFixed(2) }} MB</span>
          </div>
        </div>

        <!-- Right: Pricing -->
        <div class="lg:col-span-2 animate-fade-in" style="animation-delay: 150ms">
          <p class="text-xs tracking-[0.15em] uppercase text-warm-gray mb-4">報價試算</p>

          <!-- Error -->
          <div v-if="error" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">{{ error }}</p>
            <button
              @click="estimate(selectedFile)"
              class="mt-3 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 transition-colors"
            >
              重新嘗試
            </button>
          </div>

          <PriceCard :result="result" :loading="loading" />
        </div>
      </div>
    </section>
  </div>
</template>
