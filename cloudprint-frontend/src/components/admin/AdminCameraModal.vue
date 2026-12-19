<script setup>
import { onMounted, onUnmounted } from 'vue'
import LiveStream from '../LiveStream.vue'

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  printer: {
    type: Object,
    default: null,
  },
  adminToken: {
    type: String,
    default: '',
  },
  actionBusyId: {
    type: String,
    default: '',
  },
  cameraFlipVertical: {
    type: Boolean,
    default: true,
  },
  cameraMirrorHorizontal: {
    type: Boolean,
    default: false,
  },
  machineLabel: {
    type: String,
    default: '',
  },
  printerId: {
    type: String,
    default: '',
  },
  capabilities: {
    type: Object,
    default: () => ({}),
  },
  customerStreamPaused: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(['close', 'pause', 'resume', 'cancel', 'estop', 'toggle-customer-stream'])

function onKeydown(e) {
  if (e.key === 'Escape' && props.open) {
    emit('close')
  }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-50 flex items-center justify-center p-4 bg-charcoal/75 backdrop-blur-xs animate-fade-in"
      @click.self="emit('close')"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="管理員即時機台攝影機視窗"
        class="w-full max-w-3xl bg-linen border border-clay rounded-2xl shadow-2xl overflow-hidden"
      >
        <!-- Header -->
        <div class="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 border-b border-clay/70 bg-cream/90">
          <div class="flex items-center gap-2.5">
            <span
              class="w-2.5 h-2.5 rounded-full"
              :class="printer?.is_connected ? 'bg-sage animate-pulse' : 'bg-rose'"
            ></span>
            <div>
              <h3 class="font-heading text-base text-charcoal font-medium">
                即時攝影機監控（全時可查看）
              </h3>
              <p class="text-[11px] text-warm-gray">
                機台狀態：<strong class="text-charcoal">{{ printer?.is_connected ? (printer.state || '已連線') : '離線' }}</strong>
                <span class="mx-2 text-clay">|</span>
                噴頭 {{ printer?.nozzle_temp ?? 0 }}°C / {{ printer?.nozzle_target ?? 0 }}°C
                <span class="mx-2 text-clay">|</span>
                熱床 {{ printer?.bed_temp ?? 0 }}°C / {{ printer?.bed_target ?? 0 }}°C
                <template v-if="printer?.state === 'printing' || printer?.state === 'paused'">
                  <span class="mx-2 text-clay">|</span>
                  進度 {{ printer?.progress ?? 0 }}%
                </template>
              </p>
            </div>
          </div>

          <button
            type="button"
            @click="emit('close')"
            class="px-3 py-1 rounded border border-clay bg-linen hover:border-terracotta text-xs text-warm-gray hover:text-charcoal cursor-pointer transition-colors"
          >
            關閉 (ESC)
          </button>
        </div>

        <!-- Stream Body -->
        <div class="p-4 bg-charcoal/5 space-y-3">
          <div
            v-if="customerStreamPaused"
            class="rounded-lg border border-amber-500/40 bg-amber-500/15 px-3.5 py-2 text-xs text-amber-900 flex flex-wrap items-center justify-between gap-2"
          >
            <span>🙈 目前已暫停顧客端即時畫面（僅管理員可見）；處理完畢後請記得按「恢復顧客畫面」。</span>
          </div>
          <LiveStream
            v-if="open"
            :admin-mode="true"
            :admin-token="adminToken"
            :printer-id="printerId"
            :status="printer?.state || 'standby'"
            :flip-vertical="cameraFlipVertical"
            :mirror-horizontal="cameraMirrorHorizontal"
            :machine-label="machineLabel"
          />
        </div>

        <!-- Footer Controls -->
        <div class="px-5 py-3.5 border-t border-clay/70 bg-cream/80 flex flex-wrap items-center justify-between gap-3">
          <p class="text-[11px] text-warm-gray">
            攝影機在待機、暫停、印後清理檢查或異常狀態皆可開啟；結束後關閉視窗即停止伺服器端串流拉取。
          </p>

          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              :disabled="!!actionBusyId"
              @click="emit('toggle-customer-stream')"
              class="px-3 py-1.5 rounded border text-xs font-medium cursor-pointer transition-colors disabled:opacity-50"
              :class="
                customerStreamPaused
                  ? 'border-amber-600 bg-amber-600 text-cream hover:bg-amber-700'
                  : 'border-amber-600/40 bg-amber-500/10 text-amber-900 hover:bg-amber-500/20'
              "
            >
              {{ customerStreamPaused ? '👁 恢復顧客畫面' : '🙈 暫停顧客畫面' }}
            </button>
            <button
              v-if="capabilities?.supports_pause_resume !== false && printer?.state === 'printing'"
              type="button"
              :disabled="!!actionBusyId"
              @click="emit('pause')"
              class="px-3 py-1.5 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer disabled:opacity-50"
            >
              ⏸ 暫停列印
            </button>
            <button
              v-if="capabilities?.supports_pause_resume !== false && printer?.state === 'paused'"
              type="button"
              :disabled="!!actionBusyId"
              @click="emit('resume')"
              class="px-3 py-1.5 rounded bg-sage text-cream hover:opacity-90 text-xs cursor-pointer disabled:opacity-50"
            >
              ▶ 繼續列印
            </button>
            <button
              v-if="capabilities?.supports_cancel !== false && (printer?.state === 'printing' || printer?.state === 'paused')"
              type="button"
              :disabled="!!actionBusyId"
              @click="emit('cancel')"
              class="px-3 py-1.5 rounded border border-rose/50 bg-cream text-rose hover:bg-rose/10 text-xs cursor-pointer disabled:opacity-50"
            >
              ⏹ 溫和終止
            </button>
            <button
              v-if="capabilities?.supports_emergency_stop !== false"
              type="button"
              :disabled="!!actionBusyId"
              @click="emit('estop')"
              class="px-3 py-1.5 rounded bg-rose text-cream hover:opacity-90 text-xs cursor-pointer disabled:opacity-50"
            >
              🛑 緊急停止 (M112)
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

