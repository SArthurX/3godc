<script setup>
import { ref } from 'vue'
import { usePrintables } from '../composables/usePrintables.js'

const emit = defineEmits(['imported'])

const url = ref('')
const { status, error, model, resolve, download, reset } = usePrintables()

function formatSize(bytes) {
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

async function pick(file) {
  const stl = await download(file)
  if (!stl) return
  emit('imported', stl, {
    source: 'printables',
    name: model.value.name,
    author: model.value.author,
    license: model.value.license,
    url: model.value.url,
    thumbnail: file.thumbnail_url || model.value.thumbnail_url,
  })
  reset()
  url.value = ''
}

async function submit() {
  const m = await resolve(url.value)
  if (!m) return
  // 網址指定了檔案（#preview.file.<id>）或只有一個 STL 時直接帶入，不需要再選
  const target = m.files.find((f) => f.id === m.preselected_file_id) || (m.files.length === 1 ? m.files[0] : null)
  if (target) await pick(target)
}

function cancel() {
  reset()
}
</script>

<template>
  <div class="w-full">
    <div class="flex items-center gap-4 mb-5">
      <span class="flex-1 h-px bg-clay"></span>
      <span class="text-xs tracking-[0.2em] uppercase text-warm-gray">或貼上 Printables 網址</span>
      <span class="flex-1 h-px bg-clay"></span>
    </div>

    <!-- URL 輸入 -->
    <form v-if="status === 'idle' || status === 'resolving'" class="flex gap-2" @submit.prevent="submit">
      <input
        id="printables-url"
        v-model="url"
        type="url"
        inputmode="url"
        placeholder="https://www.printables.com/model/..."
        :disabled="status === 'resolving'"
        aria-label="Printables 模型網址"
        class="flex-1 min-w-0 px-4 py-3 rounded-lg border border-clay bg-cream text-sm text-charcoal placeholder:text-light-gray focus:outline-none focus:border-terracotta transition-colors disabled:opacity-60"
      />
      <button
        id="printables-submit"
        type="submit"
        :disabled="status === 'resolving' || !url.trim()"
        class="shrink-0 px-5 py-3 rounded-lg border border-terracotta text-terracotta text-sm tracking-wide hover:bg-terracotta hover:text-cream transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {{ status === 'resolving' ? '解析中…' : '匯入模型' }}
      </button>
    </form>

    <!-- 多檔案：讓使用者選擇 -->
    <div v-else class="rounded-lg border border-clay bg-cream/70 p-4">
      <div class="flex items-start justify-between gap-3 mb-3">
        <img
          v-if="model.thumbnail_url"
          :src="model.thumbnail_url"
          alt=""
          referrerpolicy="no-referrer"
          class="w-14 h-14 shrink-0 rounded object-cover border border-clay"
        />
        <div class="min-w-0 flex-1">
          <p class="font-heading text-charcoal truncate">{{ model.name }}</p>
          <p class="text-xs text-warm-gray mt-0.5">
            {{ model.author }} · {{ model.license }}
          </p>
        </div>
        <button
          type="button"
          class="shrink-0 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4"
          :disabled="status === 'downloading'"
          @click="cancel"
        >
          重新輸入
        </button>
      </div>
      <p class="text-xs text-light-gray mb-2">此模型有 {{ model.files.length }} 個模型檔（STL / 3MF），請選擇要列印的檔案：</p>
      <ul class="space-y-2" role="listbox" aria-label="模型檔案">
        <li v-for="f in model.files" :key="f.id">
          <button
            type="button"
            role="option"
            :disabled="status === 'downloading'"
            class="w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded border border-clay bg-cream text-left hover:border-terracotta transition-colors disabled:opacity-60 disabled:cursor-wait"
            @click="pick(f)"
          >
            <img
              v-if="f.thumbnail_url"
              :src="f.thumbnail_url"
              alt=""
              loading="lazy"
              referrerpolicy="no-referrer"
              class="w-10 h-10 shrink-0 rounded object-contain bg-linen/60"
            />
            <span class="flex-1 min-w-0 text-sm text-charcoal truncate">{{ f.name }}</span>
            <span class="shrink-0 text-xs text-warm-gray tabular-nums">{{ formatSize(f.size_bytes) }}</span>
          </button>
        </li>
      </ul>
      <p v-if="status === 'downloading'" class="mt-3 text-xs text-warm-gray flex items-center gap-2">
        <span class="w-3.5 h-3.5 rounded-full border-2 border-clay border-t-terracotta animate-spin"></span>
        下載模型中…
      </p>
    </div>

    <p v-if="status === 'downloading' && model?.files.length === 1" class="mt-3 text-xs text-warm-gray flex items-center gap-2">
      <span class="w-3.5 h-3.5 rounded-full border-2 border-clay border-t-terracotta animate-spin"></span>
      下載模型中…
    </p>
    <p v-if="error" class="mt-3 text-xs text-rose" role="alert">{{ error }}</p>
  </div>
</template>
