<script setup>
import { computed, ref, watch } from 'vue'

const MAX_3MF_BYTES = 25 * 1024 * 1024

const props = defineProps({
  profiles: {
    type: Array,
    default: () => [],
  },
  activeProfileId: {
    type: String,
    default: '',
  },
  loading: {
    type: Boolean,
    default: false,
  },
  switchingId: {
    type: String,
    default: '',
  },
  uploading: {
    type: Boolean,
    default: false,
  },
  deletingId: {
    type: String,
    default: '',
  },
  uploadError: {
    type: String,
    default: '',
  },
  orders: {
    type: Array,
    default: () => [],
  },
  printers: {
    type: Array,
    default: () => [],
  },
})

const emit = defineEmits(['activate', 'bind-printer', 'upload', 'delete', 'refresh'])

const fileInputRef = ref(null)
const pendingFile = ref(null)
const customProfileId = ref('')
const setActiveAfterUpload = ref(false)
const bindPrinterIdAfterUpload = ref('')
const localError = ref('')
const dragOver = ref(false)
const confirmDeleteId = ref('')

const hasPrinters = computed(() => props.printers.length > 0)

function getBoundPrinters(profileId) {
  return props.printers.filter((p) => {
    const pids = Array.isArray(p.profile_ids) ? p.profile_ids : []
    if (pids.length > 0) return pids.includes(profileId)
    return Boolean(props.activeProfileId && profileId === props.activeProfileId)
  })
}

function isExplicitlyBoundTo(profileId, printer) {
  const pids = Array.isArray(printer?.profile_ids) ? printer.profile_ids : []
  if (pids.length > 0) return pids.includes(profileId)
  return Boolean(props.activeProfileId && profileId === props.activeProfileId)
}

function isProfileInUse(prof) {
  if (hasPrinters.value) {
    return getBoundPrinters(prof.profile_id).length > 0 || prof.profile_id === props.activeProfileId
  }
  return Boolean(prof.is_active || prof.profile_id === props.activeProfileId)
}

function isProfileHighlighted(prof) {
  if (hasPrinters.value) {
    return getBoundPrinters(prof.profile_id).length > 0
  }
  return Boolean(prof.is_active || prof.profile_id === props.activeProfileId)
}

const activeProfile = computed(() =>
  props.profiles.find((p) => p.profile_id === props.activeProfileId || p.is_active) || null
)

watch(
  () => props.profiles.length,
  (len) => {
    if (len === 0 && !pendingFile.value) {
      setActiveAfterUpload.value = true
    }
  },
  { immediate: true }
)

watch(
  () => props.uploading,
  (busy, prevBusy) => {
    if (prevBusy && !busy && !props.uploadError) {
      pendingFile.value = null
      customProfileId.value = ''
      if (fileInputRef.value) fileInputRef.value.value = ''
    }
  }
)

const queuedMismatchCount = computed(() => {
  return props.orders.filter((o) => {
    if (o.status !== 'queued') return false
    const targetPrinter = props.printers.find(
      (p) => p.id === (o.resolved_printer_id || o.printer_id)
    )
    if (targetPrinter && Array.isArray(targetPrinter.profile_ids) && targetPrinter.profile_ids.length > 0) {
      return Boolean(o.profile_id && !targetPrinter.profile_ids.includes(o.profile_id))
    }
    if (!activeProfile.value) return false
    return Boolean(
      (o.profile_id && o.profile_id !== activeProfile.value.profile_id) ||
        (o.config_hash && o.config_hash !== activeProfile.value.config_hash)
    )
  }).length
})

const effectiveUploadError = computed(() => localError.value || props.uploadError)

function sanitizeProfileSlug(name) {
  const stem = String(name || '').replace(/\.3mf$/i, '').trim()
  const cleaned = stem
    .replace(/[^a-zA-Z0-9_-]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 64)
  if (!cleaned || cleaned.toLowerCase() === 'active') return 'custom_profile'
  return cleaned
}

function acceptCandidateFile(file) {
  localError.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.3mf')) {
    localError.value = '僅支援上傳副檔名為 .3mf 的 OrcaSlicer 專案設定檔。'
    return
  }
  if (file.size <= 0) {
    localError.value = '檔案內容為空，請重新匯出 .3mf 後再上傳。'
    return
  }
  if (file.size > MAX_3MF_BYTES) {
    localError.value = '3MF 設定檔不可超過 25MB。'
    return
  }
  pendingFile.value = file
  customProfileId.value = sanitizeProfileSlug(file.name)
}

function onFileChange(event) {
  const f = event.target?.files?.[0] || null
  acceptCandidateFile(f)
}

function onDropFile(event) {
  dragOver.value = false
  const f = event.dataTransfer?.files?.[0] || null
  acceptCandidateFile(f)
}

function clearPendingFile() {
  pendingFile.value = null
  customProfileId.value = ''
  localError.value = ''
  if (fileInputRef.value) fileInputRef.value.value = ''
}

function submitUpload() {
  localError.value = ''
  if (!pendingFile.value) {
    localError.value = '請先選擇欲上傳的 .3mf 設定檔。'
    return
  }
  const cleanId = customProfileId.value.trim()
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(cleanId) || cleanId.toLowerCase() === 'active') {
    localError.value = '設定檔代號只允許 1～64 碼英數字、底線 (_) 與連字號 (-)，且不可為 active。'
    return
  }
  emit('upload', {
    file: pendingFile.value,
    profileId: cleanId,
    setActive: hasPrinters.value ? false : setActiveAfterUpload.value,
    printerId: hasPrinters.value ? bindPrinterIdAfterUpload.value : '',
  })
}

function requestDelete(profileId) {
  if (confirmDeleteId.value === profileId) {
    confirmDeleteId.value = ''
    emit('delete', profileId)
    return
  }
  confirmDeleteId.value = profileId
}
</script>

<template>
  <div class="space-y-5">
    <!-- 頂部說明列 -->
    <div class="bg-linen border border-clay rounded-xl p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3 sm:gap-4">
      <div class="space-y-1 min-w-0">
        <h3 class="font-heading text-lg text-charcoal font-medium">
          3MF 切片設定檔與材質管理
        </h3>
        <p class="text-xs text-warm-gray leading-relaxed break-words">
          可直接從管理網頁上傳 OrcaSlicer 匯出的 <code class="px-1 py-0.5 bg-cream rounded border border-clay/60">.3mf</code>（免跟著版控部署更新），儲存於持久化目錄 <code class="px-1 py-0.5 bg-cream rounded border border-clay/60">data/profiles/</code> 並自動解析機型、材質、溫度與成型範圍。
        </p>
      </div>

      <button
        type="button"
        @click="emit('refresh')"
        :disabled="loading"
        class="px-3.5 py-2 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer disabled:opacity-50 shrink-0"
      >
        {{ loading ? '掃描設定檔中…' : '重新整理列表' }}
      </button>
    </div>

    <!-- 上傳 .3mf 卡片 -->
    <div class="bg-cream border border-clay rounded-xl p-4 sm:p-5 space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 class="text-sm font-medium text-charcoal">
            上傳新 .3mf 切片設定檔
          </h4>
          <p class="text-[11px] text-warm-gray mt-0.5">
            後端會強制檢查 ZIP 結構安全（限 25MB、防 Zip-bomb／路徑穿越／外部 <code class="font-mono">post_process</code> 腳本注入）並核驗完整溫度與熱床尺寸欄位。
          </p>
        </div>
      </div>

      <div
        class="border-2 border-dashed rounded-xl p-5 text-center transition-colors cursor-pointer"
        :class="dragOver ? 'border-terracotta bg-terracotta/5' : 'border-clay hover:border-stone bg-linen/50'"
        @dragover.prevent="dragOver = true"
        @dragleave.prevent="dragOver = false"
        @drop.prevent="onDropFile"
        @click="fileInputRef?.click()"
      >
        <input
          ref="fileInputRef"
          type="file"
          accept=".3mf"
          class="hidden"
          @change="onFileChange"
        />
        <p v-if="!pendingFile" class="text-xs text-charcoal">
          點擊選擇或拖曳 <span class="font-mono font-medium">.3mf</span> 專案設定檔到此處（最大 25MB）
        </p>
        <div v-else class="flex flex-wrap items-center justify-center gap-2 sm:gap-3 text-xs min-w-0">
          <span class="font-mono font-medium text-charcoal break-all">{{ pendingFile.name }}</span>
          <span class="text-warm-gray">({{ (pendingFile.size / 1024).toFixed(1) }} KB)</span>
          <button
            type="button"
            @click.stop="clearPendingFile"
            class="px-2 py-0.5 rounded border border-clay bg-cream text-[11px] text-warm-gray hover:text-charcoal cursor-pointer"
          >
            重新選擇
          </button>
        </div>
      </div>

      <div v-if="pendingFile" class="grid grid-cols-1 sm:grid-cols-12 gap-3 items-end">
        <label class="sm:col-span-5 block space-y-1">
          <span class="text-[11px] text-warm-gray block">設定檔代號 (英數字 / _ / -)</span>
          <input
            v-model="customProfileId"
            type="text"
            maxlength="64"
            placeholder="例如 petg_matte_02"
            class="w-full px-3 py-2 rounded border border-clay bg-linen text-xs font-mono text-charcoal focus:outline-none focus:border-terracotta"
          />
        </label>

        <label v-if="hasPrinters" class="sm:col-span-4 block space-y-1">
          <span class="text-[11px] text-warm-gray block">上傳後直接綁定至機台</span>
          <select
            v-model="bindPrinterIdAfterUpload"
            class="w-full px-3 py-2 rounded border border-clay bg-linen text-xs text-charcoal focus:outline-none focus:border-terracotta"
          >
            <option value="">僅儲存，稍後再綁定</option>
            <option v-for="p in printers" :key="'upload-bind-' + p.id" :value="p.id">
              綁定至「{{ p.name }}」({{ p.id }})
            </option>
          </select>
        </label>

        <label v-else class="sm:col-span-4 flex items-center gap-2 text-xs text-charcoal py-2 cursor-pointer select-none">
          <input
            v-model="setActiveAfterUpload"
            type="checkbox"
            class="accent-terracotta w-4 h-4 rounded"
          />
          <span>上傳驗證後立即設為預設</span>
        </label>

        <div class="sm:col-span-3 flex justify-end">
          <button
            type="button"
            :disabled="uploading"
            @click="submitUpload"
            class="w-full sm:w-auto px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs font-medium transition-colors cursor-pointer disabled:opacity-50"
          >
            {{ uploading ? '安全檢查並上傳中…' : '驗證並上傳 3MF' }}
          </button>
        </div>
      </div>

      <div
        v-if="effectiveUploadError"
        class="p-3 rounded-lg border border-rose/30 bg-rose/10 text-xs text-rose"
      >
        {{ effectiveUploadError }}
      </div>
    </div>

    <!-- 排隊訂單 Hash 不一致警告 -->
    <div
      v-if="queuedMismatchCount > 0"
      class="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 text-xs text-amber-900 leading-relaxed"
    >
      ⚠ 目前排隊佇列中有 <strong>{{ queuedMismatchCount }} 筆</strong>訂單與其歸屬機台目前綁定的 3MF 設定檔不一致；為確保線材與溫度安全，開印調度會自動擋下不一致的任務（請重新切片或切回原綁定設定檔）。
    </div>

    <!-- 無設定檔提示 -->
    <div
      v-if="!loading && profiles.length === 0"
      class="bg-linen border border-clay rounded-xl p-10 text-center text-xs text-warm-gray"
    >
      目前尚未設定任何 <code class="px-1 py-0.5 bg-cream rounded">.3mf</code> 切片設定檔，請先於上方區塊上傳從 OrcaSlicer 匯出的 <code class="px-1 py-0.5 bg-cream rounded">.3mf</code>。
    </div>

    <!-- 設定檔卡片列表 -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 gap-4">
      <div
        v-for="prof in profiles"
        :key="prof.profile_id"
        class="rounded-xl border p-4 sm:p-5 transition-all flex flex-col justify-between gap-4 min-w-0"
        :class="
          isProfileHighlighted(prof)
            ? 'bg-cream border-terracotta shadow-xs ring-1 ring-terracotta/25'
            : 'bg-linen border-clay hover:border-stone'
        "
      >
        <div class="space-y-3 min-w-0">
          <!-- Title + Swatch + Material Badge -->
          <div class="flex flex-wrap items-start justify-between gap-2.5 sm:gap-3">
            <div class="flex items-center gap-3 min-w-0 flex-1">
              <div
                v-if="prof.filament_slots && prof.filament_slots.length > 1"
                class="w-9 h-9 rounded-full border border-clay overflow-hidden grid grid-cols-2 grid-rows-2 shrink-0 shadow-2xs"
                :title="`多槽設定檔（共 ${prof.filament_slots.length} 槽）`"
              >
                <span
                  v-for="s in prof.filament_slots.slice(0, 4)"
                  :key="prof.profile_id + '-sw-' + s.slot"
                  :style="{ backgroundColor: s.filament_color || '#E8E2D8' }"
                ></span>
              </div>
              <div
                v-else
                class="w-9 h-9 rounded-full border border-clay flex items-center justify-center shrink-0 shadow-2xs"
                :style="{ backgroundColor: prof.filament_color || '#E8E2D8' }"
                :title="prof.filament_color ? `線材色票 ${prof.filament_color}` : '未指定線材色票'"
              >
                <span
                  v-if="!prof.filament_color"
                  class="text-[10px] font-mono text-warm-gray"
                >3MF</span>
              </div>
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="font-mono text-sm font-semibold text-charcoal truncate">
                    {{ prof.profile_id }}.3mf
                  </span>
                  <span
                    v-if="prof.filament_slots && prof.filament_slots.length > 1"
                    class="px-2 py-0.5 rounded-full text-[11px] font-medium border border-terracotta/30 bg-terracotta/10 text-terracotta"
                  >
                    多槽 · {{ prof.filament_slots.length }} 槽耗材
                  </span>
                  <span
                    v-else
                    class="px-2 py-0.5 rounded-full text-[11px] font-medium border border-terracotta/30 bg-terracotta/10 text-terracotta"
                  >
                    {{ prof.filament_type || '未標示' }}
                  </span>
                  <template v-if="hasPrinters">
                    <span
                      v-for="bp in getBoundPrinters(prof.profile_id)"
                      :key="prof.profile_id + '-bp-' + bp.id"
                      class="px-2 py-0.5 rounded-full text-[11px] font-medium border border-sage/40 bg-sage/15 text-sage"
                    >
                      ✓ {{ bp.name }}
                    </span>
                  </template>
                  <span
                    v-else-if="prof.is_active || prof.profile_id === activeProfileId"
                    class="px-2 py-0.5 rounded-full text-[11px] font-medium border border-sage/40 bg-sage/15 text-sage"
                  >
                    ✓ 目前啟用中
                  </span>
                </div>
                <p
                  v-if="prof.filament_slots && prof.filament_slots.length > 1"
                  class="text-xs text-warm-gray mt-0.5 truncate"
                >
                  {{ prof.filament_slots.map((s) => `${s.label}:${s.filament_type}`).join(' · ') }}
                </p>
                <p v-else class="text-xs text-charcoal font-medium mt-0.5 truncate" :title="prof.filament_name">
                  {{ prof.filament_name }}
                  <span v-if="prof.filament_vendor" class="text-warm-gray font-normal">
                    · {{ prof.filament_vendor }}
                  </span>
                </p>
              </div>
            </div>

            <span class="font-mono text-[10px] px-2 py-0.5 rounded bg-linen border border-clay text-warm-gray shrink-0">
              #{{ prof.config_hash }}
            </span>
          </div>

          <!-- Machine & Process -->
          <div class="text-xs text-warm-gray space-y-1 bg-linen/70 rounded-lg border border-clay/60 p-3 min-w-0">
            <div class="flex items-center justify-between gap-2 min-w-0">
              <span class="shrink-0">機型設定</span>
              <span class="text-charcoal font-medium truncate min-w-0">{{ prof.machine_name }}</span>
            </div>
            <div class="flex items-center justify-between gap-2 min-w-0">
              <span class="shrink-0">工藝配置</span>
              <span class="text-charcoal truncate min-w-0">{{ prof.process_name }}</span>
            </div>
            <div class="flex items-center justify-between gap-2 min-w-0">
              <span class="shrink-0">熱床表面</span>
              <span class="text-charcoal truncate min-w-0">{{ prof.curr_bed_type }}</span>
            </div>
          </div>

          <!-- Specs Grid -->
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2 text-[11px]">
            <div class="rounded bg-cream/90 border border-clay/60 px-2.5 py-2">
              <span class="block text-light-gray">
                {{ prof.filament_slots && prof.filament_slots.length > 1 ? '槽 1 預設溫度' : '噴嘴 / 熱床溫度' }}
              </span>
              <span class="font-mono font-medium text-charcoal">
                {{ prof.nozzle_target }}°C / {{ prof.bed_target }}°C
              </span>
            </div>
            <div class="rounded bg-cream/90 border border-clay/60 px-2.5 py-2">
              <span class="block text-light-gray">層高 / 填充</span>
              <span class="font-mono font-medium text-charcoal">
                {{ prof.layer_height ?? '—' }}mm · {{ prof.infill_density || '—' }}
              </span>
            </div>
            <div class="rounded bg-cream/90 border border-clay/60 px-2.5 py-2">
              <span class="block text-light-gray">成型體積 (mm)</span>
              <span class="font-mono font-medium text-charcoal">
                {{ prof.build_volume?.x }}×{{ prof.build_volume?.y }}×{{ prof.build_volume?.z }}
              </span>
            </div>
          </div>

          <!-- 多槽耗材明細列表（當 3MF 含 2 槽以上時展開各槽完整資訊） -->
          <div
            v-if="prof.filament_slots && prof.filament_slots.length > 1"
            class="rounded-lg border border-clay/70 bg-cream/85 p-3 space-y-2"
          >
            <div class="flex items-center justify-between text-[11px]">
              <span class="font-medium text-charcoal">內含多槽線材設定（共 {{ prof.filament_slots.length }} 槽）</span>
              <span class="text-warm-gray">噴嘴 Ø{{ prof.nozzle_diameter ?? '—' }} mm</span>
            </div>
            <div class="space-y-1.5">
              <div
                v-for="s in prof.filament_slots"
                :key="prof.profile_id + '-slot-' + s.slot"
                class="flex flex-wrap items-center justify-between gap-2 rounded border border-clay/60 bg-linen/70 px-2.5 py-1.5 text-[11px]"
              >
                <div class="flex items-center gap-2 min-w-0 flex-1">
                  <span class="font-mono font-semibold text-charcoal shrink-0">{{ s.label }}</span>
                  <span
                    class="w-3 h-3 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: s.filament_color || '#E8E2D8' }"
                    :title="s.filament_color || '未指定色票'"
                  ></span>
                  <span class="px-1.5 py-0.5 rounded bg-terracotta/10 text-terracotta font-medium text-[10px] shrink-0">
                    {{ s.filament_type }}
                  </span>
                  <span class="text-charcoal truncate" :title="s.filament_name">
                    {{ s.filament_name }}
                  </span>
                </div>
                <div class="flex items-center gap-2 font-mono text-[10px] text-warm-gray shrink-0">
                  <span>{{ s.nozzle_target }}°C / {{ s.bed_target }}°C</span>
                  <span v-if="s.filament_density">· {{ s.filament_density }}g/cm³</span>
                </div>
              </div>
            </div>
          </div>

          <div v-else class="flex flex-wrap items-center gap-3 text-[11px] text-warm-gray">
            <span>噴嘴直徑：Ø{{ prof.nozzle_diameter ?? '—' }} mm</span>
            <span class="text-clay">·</span>
            <span>線材密度：{{ prof.filament_density ?? '—' }} g/cm³</span>
            <span v-if="prof.filament_color" class="text-clay">·</span>
            <span v-if="prof.filament_color" class="font-mono">色票：{{ prof.filament_color }}</span>
          </div>
        </div>

        <!-- Per-Printer Bind & Delete Actions -->
        <div class="pt-3 border-t border-clay/60 flex flex-wrap items-center justify-between gap-2.5">
          <div v-if="hasPrinters" class="flex flex-wrap items-center gap-1.5 min-w-0 flex-1">
            <button
              v-for="p in printers"
              :key="prof.profile_id + '-bind-' + p.id"
              type="button"
              :disabled="isExplicitlyBoundTo(prof.profile_id, p) || switchingId === `${prof.profile_id}:${p.id}`"
              @click="emit('bind-printer', { profileId: prof.profile_id, printerId: p.id })"
              class="px-3 py-1.5 rounded text-xs font-medium transition-colors cursor-pointer disabled:cursor-default shrink-0"
              :class="
                isExplicitlyBoundTo(prof.profile_id, p)
                  ? 'bg-sage/15 text-sage border border-sage/35'
                  : 'bg-terracotta/10 text-terracotta border border-terracotta/30 hover:bg-terracotta hover:text-cream disabled:opacity-50'
              "
            >
              {{
                switchingId === `${prof.profile_id}:${p.id}`
                  ? '綁定中…'
                  : isExplicitlyBoundTo(prof.profile_id, p)
                    ? `✓ 已綁定 ${p.name}`
                    : `綁定至 ${p.name}`
              }}
            </button>
          </div>
          <span v-else class="text-[11px] text-warm-gray break-words min-w-0">
            {{
              prof.is_active || prof.profile_id === activeProfileId
                ? '目前所有新模型都將以此設定檔切片與計價'
                : '點擊切換並套用至前後端切片流程'
            }}
          </span>

          <div class="flex flex-wrap items-center gap-2 shrink-0">
            <template v-if="!isProfileInUse(prof)">
              <button
                v-if="confirmDeleteId === prof.profile_id"
                type="button"
                @click="confirmDeleteId = ''"
                class="px-2.5 py-1.5 rounded border border-clay bg-linen text-[11px] text-warm-gray hover:text-charcoal cursor-pointer"
              >
                取消
              </button>
              <button
                type="button"
                :disabled="deletingId === prof.profile_id"
                @click="requestDelete(prof.profile_id)"
                class="px-3 py-1.5 rounded border text-xs font-medium transition-colors cursor-pointer disabled:opacity-50"
                :class="
                  confirmDeleteId === prof.profile_id
                    ? 'border-rose bg-rose text-cream'
                    : 'border-rose/30 bg-rose/5 text-rose hover:bg-rose/10'
                "
              >
                {{
                  deletingId === prof.profile_id
                    ? '刪除中…'
                    : confirmDeleteId === prof.profile_id
                      ? '確認刪除'
                      : '刪除'
                }}
              </button>
            </template>

            <button
              v-if="!hasPrinters"
              type="button"
              :disabled="prof.is_active || prof.profile_id === activeProfileId || switchingId === prof.profile_id"
              @click="emit('activate', prof.profile_id)"
              class="px-4 py-1.5 rounded text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-default shrink-0"
              :class="
                prof.is_active || prof.profile_id === activeProfileId
                  ? 'bg-sage/15 text-sage border border-sage/30'
                  : 'bg-terracotta text-cream hover:bg-copper'
              "
            >
              {{
                switchingId === prof.profile_id
                  ? '切換中…'
                  : prof.is_active || prof.profile_id === activeProfileId
                    ? '啟用中'
                    : '啟用此設定檔'
              }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

