<script setup>
import { reactive, ref, computed } from 'vue'

const props = defineProps({
  printers: {
    type: Array,
    default: () => [],
  },
  profiles: {
    type: Array,
    default: () => [],
  },
  loading: {
    type: Boolean,
    default: false,
  },
  saving: {
    type: Boolean,
    default: false,
  },
  testingId: {
    type: String,
    default: '',
  },
  draftTestResult: {
    type: Object,
    default: null,
  },
})

const emit = defineEmits([
  'refresh',
  'create',
  'update',
  'delete',
  'test-saved',
  'test-draft',
  'clear-test-result',
])

const editorOpen = ref(false)
const isEditing = ref(false)
const editingOriginal = ref(null)
const formError = ref('')

const form = reactive({
  id: '',
  name: '',
  driver: 'moonraker',
  material_label: '',
  enabled: true,
  is_default: false,
  artifact_format: 'gcode',
  max_colors: 1,
  profile_ids: [],
  tagsText: '',
  host: '',
  timeout_sec: 10,
  webcam_stream_url: '',
  webcam_snapshot_url: '',
  camera_flip_vertical: true,
  camera_mirror_horizontal: false,
  timelapse_enabled: true,
  use_global_auth: true,
  api_key: '',
  cf_access_client_id: '',
  cf_access_client_secret: '',
  clear_api_key: false,
  clear_cf_access: false,
  bambu_ip: '',
  bambu_serial: '',
  bambu_access_code: '',
  bambu_use_ams: true,
  bambu_ams_slot: 0,
  bambu_bed_leveling: false,
  bambu_flow_cali: false,
  slot_labels: {},
  slot_hidden: {},
  clear_driver_secret: false,
})

function resetFormForCreate(preset = 'moonraker') {
  isEditing.value = false
  editingOriginal.value = null
  formError.value = ''
  emit('clear-test-result')

  const isManual = preset === 'manual'
  const isBambuBridge = preset === 'bambu_bridge'
  Object.assign(form, {
    id: '',
    name: '',
    driver: preset,
    material_label: '',
    enabled: true,
    is_default: props.printers.length === 0,
    artifact_format: isManual ? '3mf' : 'gcode',
    max_colors: isManual ? 4 : 1,
    profile_ids: [],
    tagsText: isManual ? '' : isBambuBridge ? 'bambu, a1-mini' : 'klipper',
    host: '',
    timeout_sec: 10,
    webcam_stream_url: '',
    webcam_snapshot_url: '',
    camera_flip_vertical: true,
    camera_mirror_horizontal: false,
    timelapse_enabled: !isManual,
    use_global_auth: true,
    api_key: '',
    cf_access_client_id: '',
    cf_access_client_secret: '',
    clear_api_key: false,
    clear_cf_access: false,
    bambu_ip: '',
    bambu_serial: '',
    bambu_access_code: '',
    bambu_use_ams: isBambuBridge,
    bambu_ams_slot: 0,
    bambu_bed_leveling: false,
    bambu_flow_cali: false,
    slot_labels: {},
    slot_hidden: {},
    clear_driver_secret: false,
  })
  editorOpen.value = true
}

function openEdit(printer) {
  isEditing.value = true
  editingOriginal.value = printer
  formError.value = ''
  emit('clear-test-result')

  const opts = printer.driver_options || {}
  const slotLabels = {}
  const slotHidden = {}
  for (const [k, v] of Object.entries(opts)) {
    const mLabel = /^slot_label_(\d+)$/.exec(k)
    if (mLabel) slotLabels[mLabel[1]] = String(v || '')
    const mHidden = /^slot_hidden_(\d+)$/.exec(k)
    if (mHidden) slotHidden[mHidden[1]] = ['1', 'true', 'yes', 'on'].includes(String(v || '').toLowerCase())
  }
  Object.assign(form, {
    id: printer.id || '',
    name: printer.name || '',
    driver: printer.driver || 'moonraker',
    material_label: printer.material_label || '',
    enabled: printer.enabled !== false,
    is_default: Boolean(printer.is_default),
    artifact_format: printer.artifact_format || (printer.driver === 'manual' ? '3mf' : 'gcode'),
    max_colors: Number(printer.max_colors || 1),
    profile_ids: Array.isArray(printer.profile_ids) ? [...printer.profile_ids] : [],
    tagsText: Array.isArray(printer.tags) ? printer.tags.join(', ') : '',
    host: printer.host || '',
    timeout_sec: Number(printer.timeout_sec || 10),
    webcam_stream_url: printer.webcam_stream_url || '',
    webcam_snapshot_url: printer.webcam_snapshot_url || '',
    camera_flip_vertical: printer.camera_flip_vertical !== false,
    camera_mirror_horizontal: Boolean(printer.camera_mirror_horizontal),
    timelapse_enabled: printer.timelapse_enabled !== false,
    use_global_auth: printer.use_global_auth !== false,
    api_key: '',
    cf_access_client_id: '',
    cf_access_client_secret: '',
    clear_api_key: false,
    clear_cf_access: false,
    bambu_ip: opts.bambu_ip || '',
    bambu_serial: opts.bambu_serial || '',
    bambu_access_code: '',
    bambu_use_ams:
      opts.use_ams !== undefined
        ? ['1', 'true', 'yes', 'on'].includes(String(opts.use_ams).toLowerCase())
        : Number(printer.max_colors || 1) > 1,
    bambu_ams_slot: Math.max(0, Math.min(15, Number.parseInt(String(opts.ams_slot ?? '0'), 10) || 0)),
    bambu_bed_leveling: ['1', 'true', 'yes', 'on'].includes(String(opts.bed_leveling || '').toLowerCase()),
    bambu_flow_cali: ['1', 'true', 'yes', 'on'].includes(String(opts.flow_cali || '').toLowerCase()),
    slot_labels: slotLabels,
    slot_hidden: slotHidden,
    clear_driver_secret: false,
  })
  editorOpen.value = true
}

function closeEditor() {
  editorOpen.value = false
  formError.value = ''
  emit('clear-test-result')
}

function onDriverChange() {
  if (!isEditing.value) {
    if (form.driver === 'manual') {
      form.artifact_format = '3mf'
      form.timelapse_enabled = false
      if (form.max_colors === 1) form.max_colors = 4
    } else if (form.driver === 'bambu_bridge') {
      form.artifact_format = 'gcode'
      form.timelapse_enabled = true
      form.max_colors = 1
      if (!form.tagsText.trim() || form.tagsText.trim() === 'klipper') {
        form.tagsText = 'bambu, a1-mini'
      }
    } else {
      form.artifact_format = 'gcode'
      form.timelapse_enabled = true
      if (!form.tagsText.trim() || form.tagsText.trim() === 'bambu, a1-mini') {
        form.tagsText = 'klipper'
      }
    }
  }
}

function toggleProfileBinding(profileId) {
  const idx = form.profile_ids.indexOf(profileId)
  if (idx >= 0) {
    form.profile_ids.splice(idx, 1)
  } else {
    form.profile_ids.push(profileId)
  }
}

function buildPayload() {
  const tags = form.tagsText
    .split(',')
    .map((t) => t.trim().toLowerCase())
    .filter(Boolean)

  const payload = {
    id: form.id.trim().toLowerCase(),
    name: form.name.trim(),
    driver: form.driver,
    material_label: form.material_label.trim(),
    enabled: Boolean(form.enabled),
    is_default: Boolean(form.is_default),
    artifact_format: form.artifact_format,
    max_colors: Math.max(1, Math.min(16, Number(form.max_colors) || 1)),
    profile_ids: [...form.profile_ids],
    tags,
    host: form.host.trim(),
    timeout_sec: Math.max(2, Math.min(60, Number(form.timeout_sec) || 10)),
    webcam_stream_url: form.webcam_stream_url.trim(),
    webcam_snapshot_url: form.webcam_snapshot_url.trim(),
    camera_flip_vertical: Boolean(form.camera_flip_vertical),
    camera_mirror_horizontal: Boolean(form.camera_mirror_horizontal),
    timelapse_enabled: Boolean(form.timelapse_enabled),
    use_global_auth: Boolean(form.use_global_auth),
    clear_api_key: Boolean(form.clear_api_key),
    clear_cf_access: Boolean(form.clear_cf_access),
    clear_driver_secret: Boolean(form.clear_driver_secret),
  }

  if (form.driver === 'bambu_bridge') {
    const driverOptions = {}
    if (form.bambu_ip.trim()) driverOptions.bambu_ip = form.bambu_ip.trim()
    if (form.bambu_serial.trim()) driverOptions.bambu_serial = form.bambu_serial.trim()
    if (form.bambu_access_code.trim()) driverOptions.access_code = form.bambu_access_code.trim()
    driverOptions.use_ams = form.bambu_use_ams ? 'true' : 'false'
    driverOptions.ams_slot = String(Math.max(0, Math.min(15, Number(form.bambu_ams_slot) || 0)))
    driverOptions.bed_leveling = form.bambu_bed_leveling ? 'true' : 'false'
    driverOptions.flow_cali = form.bambu_flow_cali ? 'true' : 'false'
    for (const [idx, val] of Object.entries(form.slot_labels || {})) {
      const clean = String(val || '').trim()
      if (clean) driverOptions[`slot_label_${idx}`] = clean
    }
    for (const [idx, hidden] of Object.entries(form.slot_hidden || {})) {
      if (hidden) driverOptions[`slot_hidden_${idx}`] = 'true'
    }
    payload.driver_options = driverOptions
  }

  if (!form.use_global_auth) {
    if (form.api_key.trim()) payload.api_key = form.api_key.trim()
    if (form.cf_access_client_id.trim()) payload.cf_access_client_id = form.cf_access_client_id.trim()
    if (form.cf_access_client_secret.trim()) payload.cf_access_client_secret = form.cf_access_client_secret.trim()
  }
  return payload
}

function validateBeforeAction(requireId = true) {
  formError.value = ''
  const pid = form.id.trim().toLowerCase()
  if (requireId && !/^[a-z0-9][a-z0-9_-]{1,31}$/.test(pid)) {
    formError.value = '機台代號須為 2~32 碼小寫英數字開頭，僅允許小寫英數、底線 (_) 與連字號 (-)'
    return false
  }
  if (!form.name.trim()) {
    formError.value = '請填寫機台顯示名稱'
    return false
  }
  if (form.driver === 'moonraker' && !form.host.trim()) {
    formError.value = 'Moonraker / Klipper 機台必須填寫主機網址（例如 http://192.168.0.156:7125）'
    return false
  }
  if (form.driver === 'bambu_bridge' && !form.host.trim()) {
    formError.value = 'Bambu LAN 橋接機台必須填寫 Bambu Bridge 網址（例如 https://bambu.quantumiceball.com）'
    return false
  }
  return true
}

function handleTestDraft() {
  if (!validateBeforeAction(false)) return
  emit('test-draft', buildPayload())
}

function handleSubmit() {
  if (!validateBeforeAction(true)) return
  const payload = buildPayload()
  if (isEditing.value) {
    emit('update', {
      printerId: payload.id,
      payload,
      onDone: () => {
        editorOpen.value = false
      },
    })
  } else {
    emit('create', {
      payload,
      onDone: () => {
        editorOpen.value = false
      },
    })
  }
}

function buildQuickUpdatePayload(printer, overrides = {}) {
  return {
    id: printer.id,
    name: printer.name,
    driver: printer.driver,
    material_label: printer.material_label || '',
    enabled: printer.enabled !== false,
    is_default: Boolean(printer.is_default),
    artifact_format: printer.artifact_format,
    max_colors: printer.max_colors,
    profile_ids: printer.profile_ids || [],
    tags: printer.tags || [],
    host: printer.host || '',
    timeout_sec: printer.timeout_sec || 10,
    webcam_stream_url: printer.webcam_stream_url || '',
    webcam_snapshot_url: printer.webcam_snapshot_url || '',
    camera_flip_vertical: printer.camera_flip_vertical !== false,
    camera_mirror_horizontal: Boolean(printer.camera_mirror_horizontal),
    timelapse_enabled: printer.timelapse_enabled !== false,
    use_global_auth: printer.use_global_auth !== false,
    driver_options: printer.driver_options || {},
    ...overrides,
  }
}

function quickSetDefault(printer) {
  emit('update', {
    printerId: printer.id,
    payload: buildQuickUpdatePayload(printer, {
      enabled: true,
      is_default: true,
    }),
  })
}

function quickToggleEnabled(printer) {
  emit('update', {
    printerId: printer.id,
    payload: buildQuickUpdatePayload(printer, {
      enabled: !(printer.enabled !== false),
    }),
  })
}

function isPrinterUsingAms(printer) {
  const raw = printer?.driver_options?.use_ams
  if (raw !== undefined && raw !== '') {
    return ['1', 'true', 'yes', 'on'].includes(String(raw).toLowerCase())
  }
  return Number(printer?.max_colors || 1) > 1
}

function getPrinterAmsSlot(printer) {
  const n = Number.parseInt(String(printer?.driver_options?.ams_slot ?? '0'), 10)
  return Number.isFinite(n) && n >= 0 && n <= 15 ? n : 0
}

function formatAmsSlotLabel(slot) {
  const idx = Number.isFinite(slot) ? Math.max(0, Math.min(15, slot)) : 0
  const unitChar = String.fromCharCode(65 + Math.floor(idx / 4))
  return `${unitChar}${(idx % 4) + 1}`
}

function buildFallbackAmsTrays(liveTrays) {
  if (Array.isArray(liveTrays) && liveTrays.length > 0) {
    return liveTrays
  }
  return [0, 1, 2, 3].map((slot) => ({
    slot,
    label: `A${slot + 1}`,
    material: '',
    sub_brand: '',
    color: '',
    empty: true,
    active: false,
    unprobed: true,
  }))
}

const editorAmsTrays = computed(() => {
  const testTrays = props.draftTestResult?.ams_trays
  if (Array.isArray(testTrays) && testTrays.length > 0) return testTrays
  const origTrays = editingOriginal.value?.telemetry?.ams_trays
  return buildFallbackAmsTrays(origTrays)
})

const boundProfileSlots = computed(() => {
  const firstBoundId = form.profile_ids?.[0]
  if (!firstBoundId) return []
  const matched = props.profiles.find((p) => p.profile_id === firstBoundId)
  return Array.isArray(matched?.filament_slots) ? matched.filament_slots : []
})

function quickSelectAmsSlot(printer, slot, useAms = true) {
  emit('update', {
    printerId: printer.id,
    payload: buildQuickUpdatePayload(printer, {
      driver_options: {
        ...(printer.driver_options || {}),
        use_ams: useAms ? 'true' : 'false',
        ams_slot: String(Math.max(0, Math.min(15, Number(slot) || 0))),
      },
    }),
  })
}

const driverLabel = (drv) => {
  if (drv === 'moonraker') return 'Moonraker / Klipper'
  if (drv === 'bambu_bridge') return 'Bambu LAN 橋接 (A1 Mini / P1 / X1)'
  if (drv === 'manual') return '手動 / 檔案匯出履約'
  return drv || 'unknown'
}

const hasSavedMoonraker = computed(() => props.printers.some((p) => p.driver === 'moonraker'))
</script>

<template>
  <div class="space-y-5">
    <!-- 頂部操作列 -->
    <div class="bg-linen border border-clay rounded-xl p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3 sm:gap-4">
      <div class="min-w-0">
        <h3 class="font-heading text-lg text-charcoal font-medium">
          多印表機群組與連線管理 (Printer Fleet)
        </h3>
        <p class="text-xs text-warm-gray mt-0.5 break-words">
          所有機台 IP、攝影機網址、驅動能力與 .3mf 綁定集中寫入 <code class="px-1 py-0.5 bg-cream rounded">data/runtime_config.json</code>，免修改 <code class="px-1 py-0.5 bg-cream rounded">.env</code> 即時熱重載生效。
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2 w-full sm:w-auto">
        <button
          type="button"
          @click="emit('refresh')"
          :disabled="loading"
          class="px-3 py-2 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer disabled:opacity-50"
        >
          {{ loading ? '同步中…' : '↻ 重新檢測狀態' }}
        </button>
        <button
          type="button"
          @click="resetFormForCreate('bambu_bridge')"
          class="px-3.5 py-2 rounded border border-sage/60 bg-sage/15 text-charcoal hover:bg-sage/25 text-xs font-medium cursor-pointer"
        >
          + 新增 Bambu 機台 (Bridge)
        </button>
        <button
          type="button"
          @click="resetFormForCreate('moonraker')"
          class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs font-medium cursor-pointer"
        >
          + 新增 Klipper / Moonraker
        </button>
      </div>
    </div>

    <!-- 新增 / 編輯表單面板 -->
    <form
      v-if="editorOpen"
      @submit.prevent="handleSubmit"
      class="bg-cream border-2 border-terracotta/40 rounded-xl p-4 sm:p-6 space-y-5 shadow-xs"
    >
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-clay/60 pb-3">
        <div>
          <h4 class="font-heading text-base text-charcoal font-medium">
            {{ isEditing ? `編輯列印機：${form.name} (${form.id})` : '新增列印機至群組' }}
          </h4>
          <p class="text-[11px] text-warm-gray mt-0.5">
            支援 Klipper / Moonraker 與 Bambu LAN 橋接 (A1 Mini / P1 / X1)，所有連線參數與對外線材名稱皆集中於後台設定。
          </p>
        </div>
        <button
          type="button"
          @click="closeEditor"
          class="px-2.5 py-1 rounded border border-clay bg-linen text-xs text-warm-gray hover:text-charcoal cursor-pointer"
        >
          ✕ 關閉
        </button>
      </div>

      <div v-if="formError" class="p-3 rounded-lg border border-rose/40 bg-rose/10 text-xs text-rose">
        ⚠ {{ formError }}
      </div>

      <!-- 基本資料 -->
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 text-xs">
        <label class="block space-y-1.5">
          <span class="text-warm-gray">機台代號 (唯一 Slug，2~32 碼)</span>
          <input
            v-model="form.id"
            type="text"
            :disabled="isEditing"
            placeholder="例：ender3_main 或 bambu_a1_mini"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal font-mono disabled:opacity-60"
            required
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">顯示名稱</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="80"
            placeholder="例：Ender-3 V3 KE 或 Bambu A1 Mini AMS"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal"
            required
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">列印機驅動 (Driver)</span>
          <select
            v-model="form.driver"
            @change="onDriverChange"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal"
          >
            <option value="moonraker">moonraker · Klipper 網路自動化機台</option>
            <option value="bambu_bridge">bambu_bridge · Bambu LAN 橋接 (A1 Mini / P1 / X1)</option>
            <option v-if="form.driver === 'manual'" value="manual">manual · 舊版手動模式</option>
          </select>
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">履約檔案格式</span>
          <select
            v-model="form.artifact_format"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal font-mono"
          >
            <option value="gcode">.gcode (切片直印)</option>
            <option value="3mf">.3mf (多色／專案工程檔)</option>
          </select>
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">最多同時色數</span>
          <input
            v-model.number="form.max_colors"
            type="number"
            min="1"
            max="16"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">機台標籤（逗號分隔，供路由比對）</span>
          <input
            v-model="form.tagsText"
            type="text"
            placeholder="例：bambu, a1-mini 或 klipper, pla"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5 sm:col-span-2 lg:col-span-3">
          <span class="text-warm-gray">對外顯示線材名稱 (選填)</span>
          <input
            v-model="form.material_label"
            type="text"
            maxlength="80"
            placeholder="例：霧面象牙白 PLA（留空則用 3MF 預設名稱，不暴露線材廠牌或機型）"
            class="w-full border border-clay rounded px-3 py-2 bg-linen text-charcoal"
          />
          <span class="block text-[11px] text-warm-gray/85">
            填入後，首頁與結帳頁將直接顯示此自訂文字（優先於全站預設與 3MF 內的線材廠牌／機型名稱）。
          </span>
        </label>
      </div>

      <!-- 網路與攝影機設定 -->
      <div class="rounded-lg border border-clay/70 bg-linen/70 p-4 space-y-4">
        <p class="text-xs font-medium text-charcoal">
          連線與攝影機位址（內建防 SSRF 檢查；支援區網 IP、Tailscale 與 Cloudflare Tunnel HTTPS）
        </p>

        <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 text-xs">
          <label class="block space-y-1.5 sm:col-span-2">
            <span class="text-warm-gray">
              {{
                form.driver === 'bambu_bridge'
                  ? 'Bambu Bridge 網址 (例：https://bambu.quantumiceball.com) *必填'
                  : `主機網址 (Host URL)${form.driver === 'moonraker' ? ' *必填' : '（手動機台可留空）'}`
              }}
            </span>
            <input
              v-model="form.host"
              type="url"
              :placeholder="
                form.driver === 'bambu_bridge'
                  ? 'https://bambu.quantumiceball.com'
                  : 'http://192.168.0.156:7125 或 https://printer.example.com'
              "
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
          </label>

          <label class="block space-y-1.5">
            <span class="text-warm-gray">連線逾時 (秒，2~60)</span>
            <input
              v-model.number="form.timeout_sec"
              type="number"
              min="2"
              max="60"
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
          </label>

          <label class="block space-y-1.5 sm:col-span-2 lg:col-span-2 min-w-0">
            <span class="text-warm-gray">攝影機 MJPEG 串流網址（選填）</span>
            <input
              v-model="form.webcam_stream_url"
              type="url"
              :placeholder="
                form.driver === 'bambu_bridge'
                  ? '留空自動使用 Bridge 內建 /camera/stream'
                  : 'http://192.168.0.156/webcam/?action=stream'
              "
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
          </label>

          <label class="block space-y-1.5 sm:col-span-2 lg:col-span-1 min-w-0">
            <span class="text-warm-gray">攝影機單張快照網址（選填）</span>
            <input
              v-model="form.webcam_snapshot_url"
              type="url"
              :placeholder="
                form.driver === 'bambu_bridge'
                  ? '留空自動使用 Bridge 內建 /camera/snapshot'
                  : 'http://192.168.0.156/webcam/?action=snapshot'
              "
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
          </label>
        </div>

        <div
          v-if="form.driver === 'bambu_bridge'"
          class="rounded-lg border border-sage/40 bg-sage/8 p-3.5 space-y-3 text-xs"
        >
          <div>
            <p class="font-medium text-charcoal">Bambu LAN 機台連線參數（集中於後台管理，免改 Bridge .env）</p>
            <p class="text-[11px] text-warm-gray mt-0.5">
              於機台螢幕開啟「區域網路模式 (LAN Only) + 開發者模式」後，直接填入下列三項資訊即可控制多台 Bambu 機台。
            </p>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label class="block space-y-1">
              <span class="text-warm-gray">Bambu 區網 IP (bambu_ip)</span>
              <input
                v-model="form.bambu_ip"
                type="text"
                placeholder="例：192.168.0.180"
                class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
              />
            </label>
            <label class="block space-y-1">
              <span class="text-warm-gray">機台序號 (Serial)</span>
              <input
                v-model="form.bambu_serial"
                type="text"
                placeholder="例：0309DA4B1234567"
                class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
              />
            </label>
            <div class="space-y-1">
              <div class="flex items-center justify-between">
                <span class="text-warm-gray">8 碼存取碼 (Access Code)</span>
                <span v-if="editingOriginal?.has_driver_secret" class="text-[10px] text-sage">✓ 已儲存</span>
              </div>
              <input
                v-model="form.bambu_access_code"
                type="password"
                autocomplete="new-password"
                :placeholder="editingOriginal?.has_driver_secret ? '留空維持既有存取碼' : '輸入 8 碼存取碼'"
                class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
              />
              <label v-if="editingOriginal?.has_driver_secret" class="inline-flex items-center gap-1.5 text-[11px] text-rose cursor-pointer">
                <input v-model="form.clear_driver_secret" type="checkbox" class="accent-rose" />
                <span>清除已存 Access Code</span>
              </label>
            </div>
          </div>
          <!-- AMS / AMS Lite 進料設定 -->
          <div class="pt-2 border-t border-sage/25 space-y-2.5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <label class="inline-flex items-center gap-2 cursor-pointer">
                <input v-model="form.bambu_use_ams" type="checkbox" class="accent-terracotta w-4 h-4" />
                <span class="font-medium text-charcoal">使用 AMS / AMS Lite 自動進料</span>
              </label>
              <span class="text-[11px] text-warm-gray">
                {{ form.bambu_use_ams ? `目前開印進料槽：${formatAmsSlotLabel(form.bambu_ams_slot)}（槽 ${form.bambu_ams_slot + 1}）` : '已關閉 AMS（改走外掛料架 External Spool）' }}
              </span>
            </div>

            <div v-if="form.bambu_use_ams" class="grid grid-cols-2 sm:grid-cols-4 gap-2">
              <button
                v-for="tray in editorAmsTrays"
                :key="'edit-ams-' + tray.slot"
                type="button"
                @click="form.bambu_ams_slot = tray.slot"
                class="p-2.5 rounded-lg border text-left transition-all cursor-pointer space-y-1"
                :class="
                  form.bambu_ams_slot === tray.slot
                    ? 'border-terracotta bg-terracotta/10 ring-1 ring-terracotta/40'
                    : 'border-clay bg-cream hover:border-stone'
                "
              >
                <div class="flex items-center justify-between gap-1.5">
                  <span class="font-mono font-semibold text-charcoal text-[11px]">
                    {{ tray.label }} · 槽 {{ tray.slot + 1 }}
                  </span>
                  <span
                    class="w-3.5 h-3.5 rounded-full border border-charcoal/20 shrink-0"
                    :style="tray.color ? { backgroundColor: tray.color } : {}"
                    :class="tray.color ? '' : 'bg-clay/40'"
                    :title="tray.color || '未回報顏色'"
                  ></span>
                </div>
                <p class="text-[11px] truncate" :class="tray.empty ? 'text-warm-gray' : 'text-charcoal font-medium'">
                  {{ tray.unprobed ? '待連線偵測' : tray.empty ? '空槽 / 未設定' : (tray.sub_brand || tray.material) }}
                </p>
                <div class="flex items-center justify-between text-[10px] text-warm-gray">
                  <span>{{ tray.active ? '● 目前進料中' : (form.bambu_ams_slot === tray.slot ? '✓ 開印使用此槽' : '點擊選用') }}</span>
                  <span v-if="tray.remain !== null && tray.remain !== undefined">{{ tray.remain }}%</span>
                </div>
              </button>
            </div>
          </div>

          <!-- 多槽 3MF 前台線材顯示名稱與可見性（當綁定的 .3mf 含 2 槽以上時顯示） -->
          <div
            v-if="boundProfileSlots.length > 1"
            class="pt-2 border-t border-sage/25 space-y-2"
          >
            <div>
              <p class="font-medium text-charcoal">多槽 .3mf 前台線材顯示設定（自動對應 AMS 槽位與專屬溫度）</p>
              <p class="text-[11px] text-warm-gray mt-0.5">
                顧客選擇下列任一材質／顏色時，系統會以該槽專屬溫度與密度切片，並於開印時自動指定對應 AMS 槽位進料。
              </p>
            </div>
            <div class="space-y-1.5">
              <div
                v-for="s in boundProfileSlots"
                :key="'slot-cfg-' + s.slot"
                class="grid grid-cols-1 sm:grid-cols-12 gap-2 items-center rounded-lg border border-clay/70 bg-cream/80 px-3 py-2"
              >
                <div class="sm:col-span-5 flex items-center gap-2 min-w-0">
                  <span
                    class="w-3.5 h-3.5 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: s.filament_color || '#d4ccc2' }"
                  ></span>
                  <div class="min-w-0">
                    <p class="text-[11px] font-medium text-charcoal truncate">
                      <span class="font-mono">{{ s.label }}</span> · {{ s.filament_type }}（{{ s.nozzle_target }}°C / {{ s.bed_target }}°C）
                    </p>
                    <p class="text-[10px] text-warm-gray truncate">{{ s.filament_name }}</p>
                  </div>
                </div>
                <div class="sm:col-span-5">
                  <input
                    v-model="form.slot_labels[String(s.slot)]"
                    type="text"
                    maxlength="80"
                    :placeholder="`對外顯示名（留空顯示 ${s.filament_name.replace(/\s*@.*$/, '')}）`"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen text-xs text-charcoal"
                  />
                </div>
                <label class="sm:col-span-2 inline-flex items-center gap-1.5 text-[11px] text-warm-gray cursor-pointer justify-start sm:justify-end">
                  <input v-model="form.slot_hidden[String(s.slot)]" type="checkbox" class="accent-rose" />
                  <span>前台隱藏</span>
                </label>
              </div>
            </div>
          </div>

          <!-- 開印前自動校準選項（預設均關閉以縮短起印時間，換板或換新線材時可手動勾選） -->
          <div class="pt-2 border-t border-sage/25 flex flex-wrap gap-x-5 gap-y-2">
            <label class="inline-flex items-center gap-2 cursor-pointer">
              <input v-model="form.bambu_bed_leveling" type="checkbox" class="accent-terracotta w-4 h-4" />
              <span class="text-charcoal">開印前自動熱床調平 (Bed Leveling)</span>
            </label>
            <label class="inline-flex items-center gap-2 cursor-pointer">
              <input v-model="form.bambu_flow_cali" type="checkbox" class="accent-terracotta w-4 h-4" />
              <span class="text-charcoal">開印前動態流量校準 (Flow Calibration)</span>
            </label>
          </div>

          <p class="text-[11px] text-warm-gray">
            ✦ 鏡頭網址留空時，自動使用 Bambu Bridge 內建的 Port 6000 鏡頭 (<code class="px-1 bg-cream rounded">/camera/stream</code>) 與快照 (<code class="px-1 bg-cream rounded">/camera/snapshot</code>)。
          </p>
        </div>

        <div class="flex flex-wrap gap-4 text-xs">
          <label class="inline-flex items-center gap-2 cursor-pointer">
            <input v-model="form.camera_flip_vertical" type="checkbox" class="accent-terracotta w-4 h-4" />
            <span class="text-charcoal">鏡頭垂直翻轉 180°</span>
          </label>
          <label class="inline-flex items-center gap-2 cursor-pointer">
            <input v-model="form.camera_mirror_horizontal" type="checkbox" class="accent-terracotta w-4 h-4" />
            <span class="text-charcoal">鏡頭左右鏡像</span>
          </label>
          <label
            v-if="form.driver === 'moonraker' || form.driver === 'bambu_bridge'"
            class="inline-flex items-center gap-2 cursor-pointer"
          >
            <input v-model="form.timelapse_enabled" type="checkbox" class="accent-terracotta w-4 h-4" />
            <span class="text-charcoal">
              {{
                form.driver === 'bambu_bridge'
                  ? '完工通知自動夾帶縮時攝影 (Bambu Bridge 縮時)'
                  : '完工通知自動夾帶縮時攝影 (moonraker-timelapse)'
              }}
            </span>
          </label>
          <label class="inline-flex items-center gap-2 cursor-pointer">
            <input v-model="form.enabled" type="checkbox" class="accent-terracotta w-4 h-4" />
            <span class="text-charcoal">啟用此機台</span>
          </label>
          <label class="inline-flex items-center gap-2 cursor-pointer">
            <input v-model="form.is_default" type="checkbox" class="accent-terracotta w-4 h-4" />
            <span class="text-charcoal">設為全站預設機台</span>
          </label>
        </div>
      </div>

      <!-- 認證憑證設定（唯寫遮罩） -->
      <div class="rounded-lg border border-clay/70 bg-linen/70 p-4 space-y-3 text-xs">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p class="font-medium text-charcoal">連線認證憑證（唯寫保護 · API 永不回傳明文）</p>
          <div class="flex items-center gap-3">
            <label class="inline-flex items-center gap-1.5 cursor-pointer">
              <input v-model="form.use_global_auth" :value="true" type="radio" class="accent-terracotta" />
              <span>共用 .env 全域憑證</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer">
              <input v-model="form.use_global_auth" :value="false" type="radio" class="accent-terracotta" />
              <span>此機台獨立憑證</span>
            </label>
          </div>
        </div>

        <div v-if="!form.use_global_auth" class="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
          <div class="space-y-1">
            <div class="flex items-center justify-between">
              <span class="text-warm-gray">
                {{ form.driver === 'bambu_bridge' ? 'Bridge API Key (X-Api-Key)' : 'Moonraker API Key' }}
              </span>
              <span v-if="editingOriginal?.has_api_key" class="text-[10px] text-sage">✓ 已儲存</span>
            </div>
            <input
              v-model="form.api_key"
              type="password"
              autocomplete="new-password"
              :placeholder="editingOriginal?.has_api_key ? '留空維持既有金鑰' : '選填 X-Api-Key'"
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
            <label v-if="editingOriginal?.has_api_key" class="inline-flex items-center gap-1.5 text-[11px] text-rose cursor-pointer">
              <input v-model="form.clear_api_key" type="checkbox" class="accent-rose" />
              <span>清除已存 API Key</span>
            </label>
          </div>

          <div class="space-y-1">
            <div class="flex items-center justify-between">
              <span class="text-warm-gray">CF Access Client ID</span>
              <span v-if="editingOriginal?.has_cf_access" class="text-[10px] text-sage">✓ 已儲存</span>
            </div>
            <input
              v-model="form.cf_access_client_id"
              type="password"
              autocomplete="new-password"
              :placeholder="editingOriginal?.has_cf_access ? '留空維持既有設定' : '選填 Service Token ID'"
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
          </div>

          <div class="space-y-1">
            <span class="text-warm-gray block">CF Access Client Secret</span>
            <input
              v-model="form.cf_access_client_secret"
              type="password"
              autocomplete="new-password"
              :placeholder="editingOriginal?.has_cf_access ? '留空維持既有設定' : '選填 Service Token Secret'"
              class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
            />
            <label v-if="editingOriginal?.has_cf_access" class="inline-flex items-center gap-1.5 text-[11px] text-rose cursor-pointer">
              <input v-model="form.clear_cf_access" type="checkbox" class="accent-rose" />
              <span>清除已存 CF Access</span>
            </label>
          </div>
        </div>
      </div>

      <!-- 綁定 .3mf Profile -->
      <div class="rounded-lg border border-clay/70 bg-linen/70 p-4 space-y-2.5 text-xs">
        <div>
          <p class="font-medium text-charcoal">綁定切片設定檔 (.3mf Profiles · 選填)</p>
          <p class="text-[11px] text-warm-gray mt-0.5">
            使用下列設定檔建立的訂單（含主站與外部品牌 Partner）將自動歸屬此台列印機，並作為後續自動派單比對依據。
          </p>
        </div>

        <div v-if="profiles.length === 0" class="text-[11px] text-warm-gray italic">
          尚未載入任何 .3mf 設定檔，請先至「3MF 設定檔與材質」分頁上傳。
        </div>
        <div v-else class="flex flex-wrap gap-2">
          <button
            v-for="prof in profiles"
            :key="prof.profile_id"
            type="button"
            @click="toggleProfileBinding(prof.profile_id)"
            class="px-2.5 py-1.5 rounded-lg border text-[11px] font-mono transition-colors cursor-pointer inline-flex items-center gap-1.5"
            :class="
              form.profile_ids.includes(prof.profile_id)
                ? 'bg-charcoal text-cream border-charcoal'
                : 'bg-cream text-warm-gray border-clay hover:border-terracotta'
            "
          >
            <span>{{ form.profile_ids.includes(prof.profile_id) ? '✓' : '+' }}</span>
            <span>{{ prof.profile_id }}.3mf</span>
            <span class="opacity-75">({{ prof.filament_type }})</span>
          </button>
        </div>
      </div>

      <!-- 草稿測試結果提示 -->
      <div
        v-if="draftTestResult"
        class="p-3 rounded-lg border text-xs"
        :class="
          draftTestResult.success
            ? 'bg-sage/15 border-sage/40 text-charcoal'
            : 'bg-rose/10 border-rose/30 text-rose'
        "
      >
        {{ draftTestResult.success ? '✓' : '✗' }} {{ draftTestResult.message }}
      </div>

      <!-- 表單底部操作 -->
      <div class="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-clay/60">
        <button
          type="button"
          @click="handleTestDraft"
          :disabled="testingId === '__draft__' || saving"
          class="px-3.5 py-2 rounded border border-terracotta/50 bg-linen text-terracotta hover:bg-terracotta/10 text-xs cursor-pointer disabled:opacity-50"
        >
          {{ testingId === '__draft__' ? '連線測試中…' : '🧪 儲存前先測試連線' }}
        </button>

        <div class="flex items-center gap-2.5">
          <button
            type="button"
            @click="closeEditor"
            class="px-3.5 py-2 rounded border border-clay bg-linen text-xs text-warm-gray hover:text-charcoal cursor-pointer"
          >
            取消
          </button>
          <button
            type="submit"
            :disabled="saving"
            class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs font-medium cursor-pointer disabled:opacity-50"
          >
            {{ saving ? '儲存套用中…' : isEditing ? '✓ 儲存變更並熱重載' : '✓ 新增機台並即時生效' }}
          </button>
        </div>
      </div>
    </form>

    <!-- 機台列表空狀態 -->
    <div
      v-if="printers.length === 0 && !editorOpen"
      class="bg-linen border border-clay rounded-xl p-10 text-center space-y-3"
    >
      <p class="text-sm text-charcoal font-medium">尚未註冊任何列印機</p>
      <p class="text-xs text-warm-gray max-w-md mx-auto">
        不需編輯伺服器 .env，直接點擊下方按鈕填入 Klipper Moonraker 或 Bambu LAN Bridge 設定即可開始使用。
      </p>
      <div class="flex flex-wrap justify-center gap-2 pt-1">
        <button
          type="button"
          @click="resetFormForCreate('moonraker')"
          class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs font-medium cursor-pointer"
        >
          + 新增 Klipper / Moonraker
        </button>
        <button
          type="button"
          @click="resetFormForCreate('bambu_bridge')"
          class="px-4 py-2 rounded border border-sage/60 bg-sage/15 hover:bg-sage/25 text-xs text-charcoal font-medium cursor-pointer"
        >
          + 新增 Bambu 機台 (Bridge)
        </button>
      </div>
    </div>

    <!-- 已註冊機台卡片群組 -->
    <div v-else-if="printers.length > 0" class="grid grid-cols-1 lg:grid-cols-2 gap-4">
      <div
        v-for="p in printers"
        :key="p.id"
        class="bg-linen border rounded-xl p-4 sm:p-5 flex flex-col justify-between gap-4 min-w-0"
        :class="p.enabled !== false ? 'border-clay' : 'border-clay/60 opacity-80'"
      >
        <div class="space-y-3 min-w-0">
          <!-- 標題列 -->
          <div class="flex flex-wrap items-start justify-between gap-2.5">
            <div class="space-y-1 min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2 min-w-0">
                <span
                  class="w-2.5 h-2.5 rounded-full shrink-0"
                  :class="
                    p.enabled === false
                      ? 'bg-stone'
                      : p.capabilities?.supports_telemetry
                        ? p.telemetry?.is_connected
                          ? 'bg-sage'
                          : 'bg-rose'
                        : 'bg-indigo-500'
                  "
                ></span>
                <h4 class="font-heading text-base text-charcoal font-medium break-words">{{ p.name }}</h4>
                <span class="font-mono text-[11px] px-1.5 py-0.5 rounded bg-cream border border-clay text-warm-gray break-all">
                  {{ p.id }}
                </span>
                <span
                  v-if="p.is_default"
                  class="text-[10px] px-2 py-0.5 rounded-full bg-terracotta/15 text-terracotta border border-terracotta/30 font-medium"
                >
                  ★ 預設機台
                </span>
              </div>

              <div class="flex flex-wrap items-center gap-2 text-[11px] text-warm-gray">
                <span class="px-2 py-0.5 rounded bg-cream border border-clay text-charcoal">
                  {{ driverLabel(p.driver) }}
                </span>
                <span class="font-mono">.{{ p.artifact_format }}</span>
                <span>· {{ p.max_colors > 1 ? `多色 (${p.max_colors} 色)` : '單色' }}</span>
                <span>· 待印佇列 <strong class="text-charcoal">{{ p.queue_count ?? 0 }}</strong> 筆</span>
              </div>
            </div>

            <!-- 一鍵切換前台開放 / 關閉開關 -->
            <button
              type="button"
              role="switch"
              :aria-checked="p.enabled !== false"
              :disabled="saving || Boolean(p.printing_order_id)"
              @click="quickToggleEnabled(p)"
              :title="
                p.printing_order_id
                  ? `機台正在列印 ${p.printing_order_id}，無法切換開放狀態`
                  : p.enabled !== false
                    ? '點擊關閉機台（前台將灰化不可選）'
                    : '點擊開放機台至前台接單'
              "
              class="inline-flex items-center gap-2 px-2.5 py-1 rounded-full border text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed shrink-0"
              :class="
                p.enabled !== false
                  ? 'border-sage/50 bg-sage/15 text-sage hover:bg-sage/25'
                  : 'border-clay bg-stone/15 text-warm-gray hover:text-charcoal'
              "
            >
              <span
                class="relative inline-flex h-4 w-7 shrink-0 items-center rounded-full transition-colors"
                :class="p.enabled !== false ? 'bg-sage' : 'bg-stone/50'"
              >
                <span
                  class="inline-block h-3 w-3 transform rounded-full bg-cream shadow-2xs transition-transform"
                  :class="p.enabled !== false ? 'translate-x-3.5' : 'translate-x-0.5'"
                ></span>
              </span>
              <span>{{ p.enabled !== false ? '前台開放中' : '已關閉（前台灰化）' }}</span>
            </button>
          </div>

          <!-- 即時遙測或能力資訊 -->
          <div class="rounded-lg border border-clay/60 bg-cream/75 p-3 text-xs space-y-1.5 min-w-0">
            <template v-if="p.capabilities?.supports_telemetry">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="text-warm-gray">
                  即時狀態：
                  <strong :class="p.telemetry?.is_connected ? 'text-charcoal' : 'text-rose'">
                    {{ p.telemetry?.is_connected ? (p.telemetry.state || '已連線') : '離線 / 未連線' }}
                  </strong>
                </span>
                <span class="font-mono text-[11px] text-warm-gray">
                  噴嘴 {{ p.telemetry?.nozzle_temp ?? 0 }}°C / 熱床 {{ p.telemetry?.bed_temp ?? 0 }}°C
                </span>
              </div>
              <p v-if="p.host" class="font-mono text-[11px] text-warm-gray min-w-0 break-all" :title="p.host">
                位址：{{ p.host }}
              </p>
              <p
                v-if="p.driver === 'bambu_bridge' && (p.driver_options?.bambu_ip || p.driver_options?.bambu_serial || p.has_driver_secret)"
                class="font-mono text-[11px] text-warm-gray flex flex-wrap gap-x-3 gap-y-0.5 min-w-0 break-all"
              >
                <span v-if="p.driver_options?.bambu_ip">區網 IP：{{ p.driver_options.bambu_ip }}</span>
                <span v-if="p.driver_options?.bambu_serial">序號：{{ p.driver_options.bambu_serial }}</span>
                <span v-if="p.has_driver_secret" class="text-sage">Access Code ✓</span>
              </p>

              <!-- Bambu AMS / AMS Lite 即時槽位狀態與快速切換 -->
              <div
                v-if="p.driver === 'bambu_bridge'"
                class="pt-2 mt-1.5 border-t border-clay/50 space-y-1.5"
              >
                <div class="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span class="text-warm-gray">
                    進料來源：
                    <strong class="text-charcoal">
                      {{
                        isPrinterUsingAms(p)
                          ? `AMS ${formatAmsSlotLabel(getPrinterAmsSlot(p))}（槽 ${getPrinterAmsSlot(p) + 1}）`
                          : '外掛料架 (External Spool)'
                      }}
                    </strong>
                  </span>
                  <button
                    type="button"
                    @click="quickSelectAmsSlot(p, getPrinterAmsSlot(p), !isPrinterUsingAms(p))"
                    :disabled="saving"
                    class="text-[10px] px-2 py-0.5 rounded border border-clay bg-linen hover:border-terracotta text-warm-gray hover:text-charcoal cursor-pointer disabled:opacity-40"
                  >
                    {{ isPrinterUsingAms(p) ? '改走外掛料架' : '切換使用 AMS' }}
                  </button>
                </div>

                <div
                  v-if="p.telemetry?.ams_trays?.length || isPrinterUsingAms(p)"
                  class="grid grid-cols-2 sm:grid-cols-4 gap-1.5"
                >
                  <button
                    v-for="tray in buildFallbackAmsTrays(p.telemetry?.ams_trays)"
                    :key="p.id + '-ams-' + tray.slot"
                    type="button"
                    @click="quickSelectAmsSlot(p, tray.slot, true)"
                    :disabled="saving"
                    :title="`點擊將下筆開印切換至 AMS ${tray.label}（槽 ${tray.slot + 1}）`"
                    class="px-2 py-1.5 rounded border text-left transition-colors cursor-pointer disabled:opacity-50"
                    :class="
                      isPrinterUsingAms(p) && getPrinterAmsSlot(p) === tray.slot
                        ? 'border-terracotta bg-terracotta/12 text-charcoal ring-1 ring-terracotta/30'
                        : 'border-clay/70 bg-linen/80 hover:border-terracotta/60 text-warm-gray'
                    "
                  >
                    <div class="flex items-center justify-between gap-1">
                      <span class="font-mono text-[10px] font-semibold text-charcoal">{{ tray.label }}</span>
                      <span
                        class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                        :style="tray.color ? { backgroundColor: tray.color } : {}"
                        :class="tray.color ? '' : 'bg-clay/40'"
                      ></span>
                    </div>
                    <p class="text-[10px] truncate mt-0.5" :class="tray.empty ? 'text-warm-gray/80' : 'text-charcoal'">
                      {{ tray.unprobed ? '待回報' : tray.empty ? '空槽' : (tray.sub_brand || tray.material) }}
                    </p>
                  </button>
                </div>
              </div>
            </template>
            <template v-else>
              <p class="text-charcoal">
                手動下載 <code class="px-1 bg-linen rounded">.{{ p.artifact_format }}</code> 並於訂單列標記列印與完工狀態（不輪詢 Moonraker）。
              </p>
            </template>

            <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-warm-gray pt-0.5">
              <span>鏡頭：{{ p.capabilities?.supports_camera ? '✓ 已設定' : '未設定' }}</span>
              <span v-if="p.driver === 'moonraker' || p.driver === 'bambu_bridge'">
                縮時：{{ p.capabilities?.supports_timelapse ? '✓ 啟用' : '停用' }}
              </span>
              <span>
                憑證：{{
                  p.use_global_auth
                    ? '共用 .env'
                    : [p.has_api_key ? 'API Key ✓' : '', p.has_cf_access ? 'CF Access ✓' : ''].filter(Boolean).join(' · ') || '獨立(無憑證)'
                }}
              </span>
            </div>
          </div>

          <!-- 對外顯示線材、綁定 Profiles 與 Tags -->
          <div
            v-if="p.material_label || (p.profile_ids && p.profile_ids.length) || (p.tags && p.tags.length)"
            class="flex flex-wrap gap-1.5 text-[10px]"
          >
            <span
              v-if="p.material_label"
              class="px-2 py-0.5 rounded bg-terracotta/12 border border-terracotta/30 text-charcoal font-medium"
            >
              ✦ 對外線材：{{ p.material_label }}
            </span>
            <span
              v-for="pid in p.profile_ids || []"
              :key="'prof-' + pid"
              class="px-2 py-0.5 rounded bg-sage/10 border border-sage/30 text-charcoal font-mono"
            >
              🧵 {{ pid }}.3mf
            </span>
            <span
              v-for="tag in p.tags || []"
              :key="'tag-' + tag"
              class="px-2 py-0.5 rounded bg-cream border border-clay text-warm-gray font-mono"
            >
              #{{ tag }}
            </span>
          </div>
        </div>

        <!-- 卡片底部按鈕 -->
        <div class="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-clay/60">
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              @click="emit('test-saved', p)"
              :disabled="testingId === p.id"
              class="px-3 py-1.5 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer disabled:opacity-50"
            >
              {{ testingId === p.id ? '測試中…' : '🧪 測試連線' }}
            </button>
            <button
              type="button"
              @click="openEdit(p)"
              class="px-3 py-1.5 rounded border border-terracotta/40 bg-terracotta/10 text-terracotta hover:bg-terracotta/20 text-xs cursor-pointer"
            >
              ✎ 編輯設定
            </button>
            <button
              v-if="!p.is_default"
              type="button"
              @click="quickSetDefault(p)"
              :disabled="saving"
              class="px-3 py-1.5 rounded border border-clay bg-cream hover:border-sage text-xs text-warm-gray hover:text-charcoal cursor-pointer disabled:opacity-50"
            >
              ★ 設為預設
            </button>
          </div>

          <button
            type="button"
            @click="emit('delete', p)"
            :disabled="Boolean(p.printing_order_id) || saving"
            :title="p.printing_order_id ? `機台正在列印 ${p.printing_order_id}，無法刪除` : '移除此列印機'"
            class="px-2.5 py-1.5 rounded border border-clay text-xs text-warm-gray hover:text-rose hover:border-rose/40 cursor-pointer disabled:opacity-40"
          >
            刪除
          </button>
        </div>
      </div>
    </div>

    <!-- 擴充提示 -->
    <div v-if="!hasSavedMoonraker && printers.length > 0" class="text-[11px] text-warm-gray px-1">
      提示：目前群組尚未加入 Moonraker / Klipper 網路型列印機；隨時可按右上角「+ 新增 Klipper / Moonraker」填入內網 IP 或 Tunnel 網址。
    </div>
  </div>
</template>

