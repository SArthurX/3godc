<script setup>
import { computed } from 'vue'

const props = defineProps({
  stats: {
    type: Object,
    default: null,
  },
  loading: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(['refresh'])

const today = computed(() => props.stats?.today || { total: 0, cache_hits: 0, compute: 0, failed: 0, unique_visitors: 0, paid_orders: 0 })
const last7d = computed(() => props.stats?.last_7d || { total: 0, cache_hits: 0, compute: 0, failed: 0, unique_visitors: 0 })
const last30d = computed(() => props.stats?.last_30d || { total: 0, cache_hits: 0, compute: 0, failed: 0, unique_visitors: 0 })
const allTime = computed(
  () =>
    props.stats?.all_time || {
      total: 0,
      cache_hits: 0,
      compute: 0,
      failed: 0,
      cache_hit_rate_pct: 0,
      paid_orders: 0,
      conversion_rate_pct: 0,
    }
)
const dailySeries = computed(() => props.stats?.daily_series || [])
const recentEvents = computed(() => props.stats?.recent || [])

const maxDailyTotal = computed(() => {
  const peak = Math.max(...dailySeries.value.map((d) => Number(d.total || 0)), 1)
  return peak
})

function barHeightPct(count) {
  const n = Number(count || 0)
  if (n <= 0) return 0
  return Math.max(4, Math.round((n / maxDailyTotal.value) * 100))
}

function formatSourceLabel(src) {
  const s = String(src || '').toLowerCase()
  if (s === 'edge_d1_cache') return { text: 'D1 快取', cls: 'bg-sage/15 text-sage border-sage/30' }
  if (s === 'edge_r2_cache') return { text: 'R2 快取', cls: 'bg-sage/15 text-sage border-sage/30' }
  if (s === 'edge_orca') return { text: '邊緣→Orca', cls: 'bg-terracotta/15 text-terracotta border-terracotta/30' }
  return { text: '後端切片', cls: 'bg-cream text-charcoal border-clay' }
}

function formatTime(iso) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString('zh-TW', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

function formatDuration(sec) {
  const n = Number(sec || 0)
  if (!Number.isFinite(n) || n <= 0) return '—'
  const mins = Math.max(1, Math.round(n / 60))
  if (mins < 60) return `${mins} 分`
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return m > 0 ? `${h}h ${m}m` : `${h}h`
}
</script>

<template>
  <div class="space-y-6">
    <!-- Top Header -->
    <div class="bg-linen border border-clay rounded-xl p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3">
      <div>
        <h3 class="font-heading text-lg text-charcoal font-medium">切片使用量與轉換統計</h3>
        <p class="text-xs text-warm-gray mt-0.5">
          自動彙總 Cloudflare Worker 邊緣快取命中、直連 OrcaSlicer 與主後端切片請求（IP 僅做不可逆雜湊估算不重複訪客數）
        </p>
      </div>
      <button
        type="button"
        @click="emit('refresh')"
        :disabled="loading"
        class="px-3.5 py-2 rounded-lg border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer disabled:opacity-50"
      >
        {{ loading ? '載入中…' : '↻ 重新整理統計' }}
      </button>
    </div>

    <!-- 4 KPI Cards -->
    <div class="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
      <div class="bg-linen border border-clay rounded-xl p-4 space-y-1">
        <p class="text-[11px] uppercase tracking-wider text-warm-gray">今日切片 ({{ stats?.today_date || '—' }})</p>
        <p class="font-heading text-2xl sm:text-3xl font-medium text-charcoal tabular-nums">
          {{ today.total }} <span class="text-xs font-sans font-normal text-warm-gray">次</span>
        </p>
        <p class="text-[11px] text-warm-gray">
          約 <strong class="text-charcoal">{{ today.unique_visitors }}</strong> 位不重複訪客 · 今日成單 <strong class="text-sage">{{ today.paid_orders }}</strong> 筆
        </p>
      </div>

      <div class="bg-linen border border-clay rounded-xl p-4 space-y-1">
        <p class="text-[11px] uppercase tracking-wider text-warm-gray">近 7 天使用量</p>
        <p class="font-heading text-2xl sm:text-3xl font-medium text-charcoal tabular-nums">
          {{ last7d.total }} <span class="text-xs font-sans font-normal text-warm-gray">次</span>
        </p>
        <p class="text-[11px] text-warm-gray">
          約 <strong class="text-charcoal">{{ last7d.unique_visitors }}</strong> 位不重複訪客 · 實際運算 {{ last7d.compute }} 次
        </p>
      </div>

      <div class="bg-linen border border-clay rounded-xl p-4 space-y-1">
        <p class="text-[11px] uppercase tracking-wider text-warm-gray">近 30 天使用量</p>
        <p class="font-heading text-2xl sm:text-3xl font-medium text-charcoal tabular-nums">
          {{ last30d.total }} <span class="text-xs font-sans font-normal text-warm-gray">次</span>
        </p>
        <p class="text-[11px] text-warm-gray">
          約 <strong class="text-charcoal">{{ last30d.unique_visitors }}</strong> 位不重複訪客 · 快取省下 {{ last30d.cache_hits }} 次
        </p>
      </div>

      <div class="bg-linen border border-clay rounded-xl p-4 space-y-1">
        <p class="text-[11px] uppercase tracking-wider text-warm-gray">累計總切片 / 轉換率</p>
        <p class="font-heading text-2xl sm:text-3xl font-medium text-terracotta tabular-nums">
          {{ allTime.total }} <span class="text-xs font-sans font-normal text-warm-gray">次</span>
        </p>
        <p class="text-[11px] text-warm-gray">
          快取命中 <strong class="text-sage">{{ allTime.cache_hit_rate_pct }}%</strong> · 成單轉換 <strong class="text-charcoal">{{ allTime.conversion_rate_pct }}%</strong>（{{ allTime.paid_orders }} 單）
        </p>
      </div>
    </div>

    <!-- 14-Day Trend Chart (Pure CSS) -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-clay/60 pb-3">
        <div>
          <h4 class="font-heading text-base text-charcoal font-medium">近 14 天每日切片趨勢</h4>
          <p class="text-[11px] text-warm-gray">滑鼠移至長條可檢視當日實際運算、邊緣快取與不重複人數</p>
        </div>
        <div class="flex items-center gap-3 text-[11px] text-warm-gray">
          <span class="inline-flex items-center gap-1.5">
            <span class="w-2.5 h-2.5 rounded-xs bg-terracotta"></span>
            實際切片運算
          </span>
          <span class="inline-flex items-center gap-1.5">
            <span class="w-2.5 h-2.5 rounded-xs bg-sage"></span>
            邊緣快取命中
          </span>
        </div>
      </div>

      <div v-if="dailySeries.length === 0" class="py-10 text-center text-xs text-warm-gray">
        尚無每日統計資料
      </div>

      <div v-else class="grid grid-cols-14 gap-1.5 sm:gap-2 items-end h-44 pt-4">
        <div
          v-for="day in dailySeries"
          :key="day.date"
          class="flex flex-col items-center h-full justify-end group"
          :title="`${day.date}\n總切片：${day.total} 次（運算 ${day.compute} / 快取 ${day.cache_hits} / 失敗 ${day.failed}）\n不重複訪客：${day.unique_visitors} 人`"
        >
          <span class="text-[10px] font-mono text-warm-gray mb-1 opacity-80 group-hover:text-charcoal group-hover:font-semibold">
            {{ day.total > 0 ? day.total : '' }}
          </span>
          <div class="w-full max-w-[26px] flex-1 flex flex-col justify-end bg-cream/60 rounded-t overflow-hidden border border-clay/40">
            <div
              v-if="day.cache_hits > 0"
              class="w-full bg-sage/85 transition-all"
              :style="{ height: `${barHeightPct(day.cache_hits)}%` }"
            ></div>
            <div
              v-if="day.compute > 0"
              class="w-full bg-terracotta/90 transition-all"
              :style="{ height: `${barHeightPct(day.compute)}%` }"
            ></div>
          </div>
          <span class="mt-1.5 text-[10px] font-mono text-warm-gray whitespace-nowrap">{{ day.label }}</span>
          <span class="text-[9px] text-light-gray" v-if="day.unique_visitors > 0">{{ day.unique_visitors }}人</span>
          <span class="text-[9px] text-transparent select-none" v-else>0</span>
        </div>
      </div>
    </section>

    <!-- Recent Slice Activity Table -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-3">
      <div class="border-b border-clay/60 pb-3 flex items-center justify-between">
        <h4 class="font-heading text-base text-charcoal font-medium">最近 20 筆切片紀錄</h4>
        <span class="text-[11px] text-warm-gray">累計失敗／攔截：{{ allTime.failed }} 次</span>
      </div>

      <div v-if="recentEvents.length === 0" class="py-8 text-center text-xs text-warm-gray">
        目前尚無切片紀錄，有訪客上傳試算後會即時顯示於此。
      </div>

      <div v-else class="overflow-x-auto">
        <table class="w-full text-left text-xs border-collapse">
          <thead>
            <tr class="border-b border-clay/70 text-[11px] text-warm-gray">
              <th class="py-2 pr-3 font-medium">時間</th>
              <th class="py-2 pr-3 font-medium">模型檔名</th>
              <th class="py-2 pr-3 font-medium">來源</th>
              <th class="py-2 pr-3 font-medium">重量 / 工時</th>
              <th class="py-2 pr-3 font-medium">報價</th>
              <th class="py-2 font-medium">訪客雜湊</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-clay/40">
            <tr v-for="(ev, idx) in recentEvents" :key="`${ev.ts}-${idx}`" class="hover:bg-cream/50">
              <td class="py-2 pr-3 font-mono text-[11px] text-warm-gray whitespace-nowrap">{{ formatTime(ev.ts) }}</td>
              <td class="py-2 pr-3 text-charcoal max-w-[220px] truncate" :title="ev.filename">
                {{ ev.filename || '—' }}
                <span v-if="ev.status === 'error'" class="ml-1 text-[10px] text-rose">(失敗)</span>
              </td>
              <td class="py-2 pr-3 whitespace-nowrap">
                <span
                  class="px-1.5 py-0.5 rounded border text-[10px]"
                  :class="formatSourceLabel(ev.source).cls"
                >
                  {{ formatSourceLabel(ev.source).text }}
                </span>
              </td>
              <td class="py-2 pr-3 font-mono text-[11px] text-charcoal whitespace-nowrap">
                {{ ev.weight_g != null ? `${ev.weight_g} g` : '—' }}
                <span v-if="ev.print_time_sec" class="text-warm-gray"> / {{ formatDuration(ev.print_time_sec) }}</span>
              </td>
              <td class="py-2 pr-3 font-mono text-charcoal whitespace-nowrap">
                {{ ev.total_price != null ? `NT$ ${ev.total_price}` : '—' }}
              </td>
              <td class="py-2 font-mono text-[11px] text-light-gray whitespace-nowrap">
                {{ ev.visitor || '—' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
