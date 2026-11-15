<script setup>
import { computed } from 'vue'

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
  orders: {
    type: Array,
    default: () => [],
  },
})

const emit = defineEmits(['activate', 'refresh'])

const activeProfile = computed(() =>
  props.profiles.find((p) => p.profile_id === props.activeProfileId || p.is_active) || null
)

const queuedMismatchCount = computed(() => {
  if (!activeProfile.value) return 0
  return props.orders.filter(
    (o) =>
      o.status === 'queued' &&
      ((o.profile_id && o.profile_id !== activeProfile.value.profile_id) ||
        (o.config_hash && o.config_hash !== activeProfile.value.config_hash))
  ).length
})
</script>

<template>
  <div class="space-y-5">
    <!-- 頂部說明列 -->
    <div class="bg-linen border border-clay rounded-xl p-5 flex flex-wrap items-center justify-between gap-4">
      <div class="space-y-1">
        <h3 class="font-heading text-lg text-charcoal font-medium">
          3MF 切片設定檔與材質管理
        </h3>
        <p class="text-xs text-warm-gray leading-relaxed">
          從每個 <code class="px-1 py-0.5 bg-cream rounded border border-clay/60">.3mf</code> 的 <code class="px-1 py-0.5 bg-cream rounded border border-clay/60">Metadata/project_settings.config</code> 自動解析線材材質、顏色、溫度、層高與成型尺寸。切換後會永久寫入 <code class="px-1 py-0.5 bg-cream rounded border border-clay/60">data/runtime_config.json</code>，同步至首頁估價與邊緣切片快取。
        </p>
      </div>

      <button
        type="button"
        @click="emit('refresh')"
        :disabled="loading"
        class="px-3.5 py-2 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer disabled:opacity-50 shrink-0"
      >
        {{ loading ? '掃描設定檔中…' : '重新掃描 profiles/' }}
      </button>
    </div>

    <!-- 排隊訂單 Hash 不一致警告 -->
    <div
      v-if="queuedMismatchCount > 0"
      class="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 text-xs text-amber-900 leading-relaxed"
    >
      ⚠ 目前排隊佇列中有 <strong>{{ queuedMismatchCount }} 筆</strong>訂單是在其他 3MF 設定檔／雜湊下切片的；為確保線材與溫度安全，開印調度會自動擋下與目前啟用設定檔不一致的任務（提醒顧客重切或切換回原設定檔後再下發）。
    </div>

    <!-- 無設定檔提示 -->
    <div
      v-if="!loading && profiles.length === 0"
      class="bg-linen border border-clay rounded-xl p-10 text-center text-xs text-warm-gray"
    >
      目前在 <code class="px-1 py-0.5 bg-cream rounded">cloudprint-backend/orca/profiles/</code> 中找不到任何 <code class="px-1 py-0.5 bg-cream rounded">.3mf</code> 設定檔。
    </div>

    <!-- 設定檔卡片列表 -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 gap-4">
      <div
        v-for="prof in profiles"
        :key="prof.profile_id"
        class="rounded-xl border p-5 transition-all flex flex-col justify-between gap-4"
        :class="
          prof.is_active || prof.profile_id === activeProfileId
            ? 'bg-cream border-terracotta shadow-xs ring-1 ring-terracotta/25'
            : 'bg-linen border-clay hover:border-stone'
        "
      >
        <div class="space-y-3">
          <!-- Title + Swatch + Material Badge -->
          <div class="flex items-start justify-between gap-3">
            <div class="flex items-center gap-3 min-w-0">
              <div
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
                  <span class="px-2 py-0.5 rounded-full text-[11px] font-medium border border-terracotta/30 bg-terracotta/10 text-terracotta">
                    {{ prof.filament_type || 'PLA' }}
                  </span>
                  <span
                    v-if="prof.is_active || prof.profile_id === activeProfileId"
                    class="px-2 py-0.5 rounded-full text-[11px] font-medium border border-sage/40 bg-sage/15 text-sage"
                  >
                    ✓ 目前啟用中
                  </span>
                </div>
                <p class="text-xs text-charcoal font-medium mt-0.5 truncate" :title="prof.filament_name">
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
          <div class="text-xs text-warm-gray space-y-1 bg-linen/70 rounded-lg border border-clay/60 p-3">
            <div class="flex items-center justify-between gap-2">
              <span>機型設定</span>
              <span class="text-charcoal font-medium truncate">{{ prof.machine_name }}</span>
            </div>
            <div class="flex items-center justify-between gap-2">
              <span>工藝配置</span>
              <span class="text-charcoal truncate">{{ prof.process_name }}</span>
            </div>
            <div class="flex items-center justify-between gap-2">
              <span>熱床表面</span>
              <span class="text-charcoal truncate">{{ prof.curr_bed_type }}</span>
            </div>
          </div>

          <!-- Specs Grid -->
          <div class="grid grid-cols-3 gap-2 text-[11px]">
            <div class="rounded bg-cream/90 border border-clay/60 px-2.5 py-2">
              <span class="block text-light-gray">噴嘴 / 熱床溫度</span>
              <span class="font-mono font-medium text-charcoal">
                {{ prof.nozzle_target }}°C / {{ prof.bed_target }}°C
              </span>
            </div>
            <div class="rounded bg-cream/90 border border-clay/60 px-2.5 py-2">
              <span class="block text-light-gray">層高 / 填充</span>
              <span class="font-mono font-medium text-charcoal">
                {{ prof.layer_height ?? 0.2 }}mm · {{ prof.infill_density || '15%' }}
              </span>
            </div>
            <div class="rounded bg-cream/90 border border-clay/60 px-2.5 py-2">
              <span class="block text-light-gray">成型體積 (mm)</span>
              <span class="font-mono font-medium text-charcoal">
                {{ prof.build_volume?.x }}×{{ prof.build_volume?.y }}×{{ prof.build_volume?.z }}
              </span>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-3 text-[11px] text-warm-gray">
            <span>噴嘴直徑：Ø{{ prof.nozzle_diameter ?? 0.4 }} mm</span>
            <span class="text-clay">·</span>
            <span>線材密度：{{ prof.filament_density ?? 1.24 }} g/cm³</span>
            <span v-if="prof.filament_color" class="text-clay">·</span>
            <span v-if="prof.filament_color" class="font-mono">色票：{{ prof.filament_color }}</span>
          </div>
        </div>

        <!-- Switch Button -->
        <div class="pt-3 border-t border-clay/60 flex items-center justify-between gap-3">
          <span class="text-[11px] text-warm-gray">
            {{
              prof.is_active || prof.profile_id === activeProfileId
                ? '目前所有新模型都將以此設定檔切片與計價'
                : '點擊切換並套用至前後端切片流程'
            }}
          </span>

          <button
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

    <!-- 多機台群控擴充架構預覽說明 -->
    <div class="rounded-xl border border-clay bg-cream/70 p-5 text-xs text-warm-gray space-y-2">
      <div class="flex items-center justify-between gap-2">
        <p class="font-medium text-charcoal">
          🖨️ 多機台群控擴充預留欄位 (Printer Fleet Registry Roadmap)
        </p>
        <span class="px-2 py-0.5 rounded bg-linen border border-clay font-mono text-[10px]">
          目前節點：1 台活躍機台
        </span>
      </div>
      <p class="leading-relaxed">
        目前系統將所有訂單綁定 <code class="px-1 py-0.5 bg-linen rounded">profile_id</code> 與 <code class="px-1 py-0.5 bg-linen rounded">config_hash</code>。日後擴充多台不同材質／尺寸的 Klipper 印表機時，只需替每台機器建立獨立 <code class="px-1 py-0.5 bg-linen rounded">printer_id</code> 與標籤（如「Ender-PLA-白」「Bambu-PETG-黑」），佇列調度便會依「材質標籤相符 ＋ 機台空閒 ＋ FIFO」自動分配給對應機台開印。
      </p>
    </div>
  </div>
</template>

