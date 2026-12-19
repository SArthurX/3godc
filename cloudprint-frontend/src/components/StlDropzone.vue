<script setup>
import { computed, ref } from 'vue'
import { siteMeta } from '../composables/useSiteConfig.js'
import { t } from '../composables/useI18n.js'

const emit = defineEmits(['file-selected', 'files-selected', 'error'])

const isDragging = ref(false)
const dragCounter = ref(0)
const validationErrorState = ref(null)
const validationError = computed(() =>
  validationErrorState.value ? t(validationErrorState.value.key, validationErrorState.value.params) : null
)
const fileInput = ref(null)

const maxFileSizeMb = computed(() => Number(siteMeta.maxUploadSizeMb || 50))
const maxFileSizeBytes = computed(() => maxFileSizeMb.value * 1024 * 1024)
const MAX_FILES_COUNT = 20

function triggerFileInput() {
  if (fileInput.value) {
    fileInput.value.value = ''
    fileInput.value.click()
  }
}

function validateAndEmitList(fileList) {
  validationErrorState.value = null

  const files = Array.from(fileList || []).filter(Boolean)
  if (files.length === 0) {
    return
  }

  if (files.length > MAX_FILES_COUNT) {
    validationErrorState.value = { key: 'dropzone.errorTooManyFiles', params: { max: MAX_FILES_COUNT } }
    emit('error', validationError.value)
    return
  }

  let totalBytes = 0
  for (const file of files) {
    const fileName = file.name || ''
    const lowerName = fileName.toLowerCase()
    if (!lowerName.endsWith('.stl') && !lowerName.endsWith('.3mf')) {
      validationErrorState.value = { key: 'dropzone.errorInvalidFormat', params: { name: fileName } }
      emit('error', validationError.value)
      return
    }
    totalBytes += file.size || 0
  }

  if (totalBytes > maxFileSizeBytes.value) {
    validationErrorState.value = { key: 'dropzone.errorTooLarge', params: { max: maxFileSizeMb.value } }
    emit('error', validationError.value)
    return
  }

  emit('files-selected', files)
  emit('file-selected', files[0])
}

function onFileChange(event) {
  const files = event.target.files
  if (files && files.length > 0) {
    validateAndEmitList(files)
  }
}

function onDragEnter(event) {
  event.preventDefault()
  dragCounter.value++
  isDragging.value = true
}

function onDragOver(event) {
  event.preventDefault()
}

function onDragLeave(event) {
  event.preventDefault()
  dragCounter.value--
  if (dragCounter.value <= 0) {
    dragCounter.value = 0
    isDragging.value = false
  }
}

function onDrop(event) {
  event.preventDefault()
  dragCounter.value = 0
  isDragging.value = false

  const files = event.dataTransfer?.files
  if (files && files.length > 0) {
    validateAndEmitList(files)
  }
}
</script>

<template>
  <div class="w-full">
    <div
      role="button"
      tabindex="0"
      @click="triggerFileInput"
      @keydown.enter.space.prevent="triggerFileInput"
      @dragenter="onDragEnter"
      @dragover="onDragOver"
      @dragleave="onDragLeave"
      @drop="onDrop"
      class="group relative w-full rounded-xl border-2 border-dashed p-10 md:p-14 text-center cursor-pointer select-none transition-all duration-300 ease-out focus:outline-none focus:ring-1 focus:ring-terracotta"
      :class="[
        isDragging
          ? '!border-solid !border-terracotta !bg-oatmeal shadow-sm scale-[1.01]'
          : 'border-clay bg-linen/50 hover:bg-oatmeal/60 hover:border-stone',
      ]"
    >
      <!-- Hidden file input -->
      <input
        ref="fileInput"
        type="file"
        accept=".stl,.3mf"
        multiple
        class="hidden"
        @change="onFileChange"
      />

      <!-- Craft Upload Icon -->
      <div
        class="w-16 h-16 mx-auto mb-5 rounded-full border border-clay bg-cream flex items-center justify-center transition-all duration-300"
        :class="[
          isDragging
            ? 'border-terracotta text-terracotta scale-105'
            : 'text-warm-gray group-hover:border-terracotta group-hover:text-terracotta group-hover:scale-105',
        ]"
      >
        <svg
          class="w-7 h-7"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
        >
          <path
            stroke-linecap="round"
            stroke-linejoin="round"
            d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z"
          />
        </svg>
      </div>

      <!-- Main Heading -->
      <h3
        class="font-heading text-2xl md:text-3xl text-charcoal font-medium tracking-wide mb-2 transition-colors duration-300"
      >
        {{ t('dropzone.heading') }}
      </h3>

      <!-- Subtext -->
      <p
        class="text-xs text-light-gray tracking-[0.15em] uppercase font-body"
      >
        {{ t('dropzone.subtext', { max: maxFileSizeMb }) }}
      </p>

      <!-- Atelier Specs Badges -->
      <div class="mt-6 flex flex-wrap items-center justify-center gap-2 text-[11px] text-warm-gray tracking-wider uppercase">
        <span class="px-2 py-0.5 rounded bg-cream/70 border border-clay/50">{{ t('dropzone.badgeFormats') }}</span>
        <span class="text-stone">·</span>
        <span class="px-2 py-0.5 rounded bg-cream/70 border border-clay/50">{{ t('dropzone.badgeMaxSize', { max: maxFileSizeMb }) }}</span>
        <span class="text-stone">·</span>
        <span class="px-2 py-0.5 rounded bg-cream/70 border border-clay/50">{{ t('dropzone.badgeAutoQuote') }}</span>
      </div>
    </div>

    <!-- Error message banner -->
    <div
      v-if="validationError"
      class="mt-3 px-4 py-2.5 rounded bg-rose/10 border border-rose/30 text-rose text-xs tracking-wide flex items-center justify-between animate-fade-in"
    >
      <div class="flex items-center gap-2">
        <svg class="w-4 h-4 shrink-0" viewBox="0 0 20 20" fill="currentColor">
          <path
            fill-rule="evenodd"
            d="M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Zm-8-5a.75.75 0 0 1 .75.75v4.5a.75.75 0 0 1-1.5 0v-4.5A.75.75 0 0 1 10 5Zm0 10a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
            clip-rule="evenodd"
          />
        </svg>
        <span>{{ validationError }}</span>
      </div>
      <button
        type="button"
        @click="validationErrorState = null"
        class="text-rose hover:text-charcoal transition-colors ml-2"
        :aria-label="t('dropzone.dismissErrorAria')"
      >
        &times;
      </button>
    </div>
  </div>
</template>
