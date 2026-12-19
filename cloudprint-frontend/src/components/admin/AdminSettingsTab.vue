<script setup>
import { reactive, ref, watch, computed } from 'vue'
import { formatPricePerMinute } from '../../composables/useSiteConfig.js'

const props = defineProps({
  config: {
    type: Object,
    default: null,
  },
  saving: {
    type: Boolean,
    default: false,
  },
  telegramBusy: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(['save', 'test-telegram', 'detect-telegram-chat'])

const previewWeightG = ref(25)
const previewTimeMin = ref(90)
const newCoupon = reactive({
  code: '',
  discount: 20,
  max_uses: 0,
  description: '',
  enabled: true,
})
const couponAddError = ref('')

const draft = reactive({
  pricing: {
    price_per_gram: 3,
    price_per_hour: 30,
    min_print_fee: 80,
    cvs_shipping_fee: 60,
    free_shipping_threshold: 0,
  },
  commerce: {
    payment_provider: 'none',
    logistics_provider: 'mock',
    ecpay_test_mode: true,
    ecpay_payment_methods: 'Credit',
  },
  coupons: [],
  site: {
    printer_display_name: '',
    material_display_name: '',
    site_announcement: '',
    contact_email: '',
    contact_phone: '',
    contact_line_url: '',
    contact_hours: '',
    contact_location: '',
    camera_flip_vertical: true,
    camera_mirror_horizontal: false,
  },
  operations: {
    max_upload_size_mb: 50,
    slice_timeout_sec: 120,
  },
  notifications: {
    telegram_enabled: true,
    telegram_bot_token: '',
    clear_telegram_bot_token: false,
    telegram_chat_id: '',
    admin_order_email_enabled: true,
  },
})

function syncDraftFromConfig(cfg) {
  if (!cfg) return
  if (cfg.pricing) Object.assign(draft.pricing, cfg.pricing)
  if (cfg.commerce) Object.assign(draft.commerce, cfg.commerce)
  if (Array.isArray(cfg.coupons)) {
    draft.coupons = cfg.coupons.map((c) => ({
      ...c,
      max_uses: Number(c.max_uses || 0),
      used_count: Number(c.used_count || 0),
    }))
  }
  if (cfg.site) Object.assign(draft.site, cfg.site)
  if (cfg.operations) Object.assign(draft.operations, cfg.operations)
  if (cfg.notifications) {
    draft.notifications.telegram_enabled = Boolean(cfg.notifications.telegram_enabled)
    draft.notifications.telegram_chat_id = String(cfg.notifications.telegram_chat_id || '')
    draft.notifications.admin_order_email_enabled = Boolean(cfg.notifications.admin_order_email_enabled)
    draft.notifications.telegram_bot_token = ''
    draft.notifications.clear_telegram_bot_token = false
  }
}

watch(() => props.config, (val) => syncDraftFromConfig(val), { immediate: true, deep: true })

const previewPricePerMin = computed(() => formatPricePerMinute(draft.pricing.price_per_hour))

// 即時試算預覽
const previewMaterialCost = computed(() => {
  const w = Math.max(0, Number(previewWeightG.value) || 0)
  const mins = Math.max(0, Number(previewTimeMin.value) || 0)
  const rawMat = w * Number(draft.pricing.price_per_gram || 0)
  const rawTime = (mins / 60) * Math.max(0, Number(draft.pricing.price_per_hour || 0))
  return Math.max(Number(draft.pricing.min_print_fee || 0), Math.ceil(rawMat + rawTime))
})

const previewFreeShip = computed(() => {
  const th = Number(draft.pricing.free_shipping_threshold || 0)
  return th > 0 && previewMaterialCost.value >= th
})

const previewCvsTotal = computed(() => {
  const ship = previewFreeShip.value ? 0 : Number(draft.pricing.cvs_shipping_fee || 0)
  return previewMaterialCost.value + ship
})

const ecpayProdMissingKeys = computed(
  () =>
    draft.commerce.payment_provider === 'ecpay' &&
    !draft.commerce.ecpay_test_mode &&
    !props.config?.security?.ecpay_merchant_keys_configured
)

function addCoupon() {
  couponAddError.value = ''
  const code = newCoupon.code.trim().toUpperCase()
  if (!/^[A-Z0-9_-]{2,32}$/.test(code)) {
    couponAddError.value = '優惠碼僅允許 2~32 碼大寫英數字、底線或連字號'
    return
  }
  if (draft.coupons.some((c) => c.code === code)) {
    couponAddError.value = `優惠碼 ${code} 已存在`
    return
  }
  const discount = Math.max(1, Math.min(10000, Math.round(Number(newCoupon.discount) || 0)))
  const maxUses = Math.max(0, Math.min(100000, Math.round(Number(newCoupon.max_uses) || 0)))
  draft.coupons.push({
    code,
    discount,
    max_uses: maxUses,
    used_count: 0,
    description: newCoupon.description.trim() || `折抵 NT$ ${discount}`,
    enabled: true,
  })
  newCoupon.code = ''
  newCoupon.discount = 20
  newCoupon.max_uses = 0
  newCoupon.description = ''
}

function removeCoupon(idx) {
  draft.coupons.splice(idx, 1)
}

function handleSubmit() {
  const notifPatch = {
    telegram_enabled: Boolean(draft.notifications.telegram_enabled),
    telegram_chat_id: String(draft.notifications.telegram_chat_id || '').trim(),
    admin_order_email_enabled: Boolean(draft.notifications.admin_order_email_enabled),
    clear_telegram_bot_token: Boolean(draft.notifications.clear_telegram_bot_token),
  }
  if (draft.notifications.telegram_bot_token.trim()) {
    notifPatch.telegram_bot_token = draft.notifications.telegram_bot_token.trim()
  }

  emit('save', {
    pricing: { ...draft.pricing },
    commerce: { ...draft.commerce },
    coupons: draft.coupons.map((c) => ({
      code: String(c.code || '').trim().toUpperCase(),
      discount: Number(c.discount || 0),
      max_uses: Math.max(0, Math.round(Number(c.max_uses || 0))),
      description: String(c.description || '').trim(),
      enabled: Boolean(c.enabled),
    })),
    site: { ...draft.site },
    operations: { ...draft.operations },
    notifications: notifPatch,
  })
}

function handleDetectTelegramChat() {
  emit('detect-telegram-chat', {
    bot_token: draft.notifications.telegram_bot_token.trim() || null,
    onDetected(chatId) {
      if (chatId) draft.notifications.telegram_chat_id = String(chatId)
    },
  })
}

function handleTestTelegram() {
  emit('test-telegram', {
    bot_token: draft.notifications.telegram_bot_token.trim() || null,
    chat_id: draft.notifications.telegram_chat_id.trim() || null,
  })
}
</script>

<template>
  <form @submit.prevent="handleSubmit" class="space-y-6">
    <!-- Top Save Bar -->
    <div class="bg-linen border border-clay rounded-xl p-4 sm:p-5 flex flex-wrap items-center justify-between gap-3 sm:gap-4">
      <div class="min-w-0">
        <h3 class="font-heading text-lg text-charcoal font-medium">
          動態計價、金流與系統設定
        </h3>
        <p class="text-xs text-warm-gray break-words">
          儲存後寫入後端 <code class="px-1 py-0.5 bg-cream rounded">data/runtime_config.json</code>，即時套用於切片試算、Worker 快取重算、結帳與前後端頁面。
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2.5 w-full sm:w-auto">
        <button
          type="button"
          @click="syncDraftFromConfig(config)"
          class="px-3.5 py-2 rounded border border-clay bg-cream hover:border-stone text-xs text-warm-gray hover:text-charcoal cursor-pointer"
        >
          還原修改
        </button>
        <button
          type="submit"
          :disabled="saving"
          class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs font-medium cursor-pointer disabled:opacity-50"
        >
          {{ saving ? '儲存套用中…' : '✓ 儲存設定並立即生效' }}
        </button>
      </div>
    </div>

    <!-- 1. 計價與運費公式 + 試算預覽 -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-5">
      <div class="border-b border-clay/60 pb-3">
        <h4 class="font-heading text-base text-charcoal font-medium">計價與運費公式 (Pricing & Shipping)</h4>
        <p class="text-[11px] text-warm-gray mt-0.5">
          印製費 = max(最低起印費, ⌈克重 × 每克單價 + 工時(小時) × 機台工時費⌉) ；總額另加 7-11 店到店運費（滿額自動免運）
        </p>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 text-xs">
        <label class="block space-y-1.5">
          <span class="text-warm-gray">每克耗材單價 (NT$/g)</span>
          <input
            v-model.number="draft.pricing.price_per_gram"
            type="number"
            min="1"
            max="500"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">
            機台工時費 (NT$/小時，0 = 停用)
            <span v-if="draft.pricing.price_per_hour > 0" class="text-terracotta ml-1">
              · 前台顯示 NT$ {{ previewPricePerMin }}/分
            </span>
          </span>
          <input
            v-model.number="draft.pricing.price_per_hour"
            type="number"
            min="0"
            max="500"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">最低起印費 (NT$)</span>
          <input
            v-model.number="draft.pricing.min_print_fee"
            type="number"
            min="0"
            max="5000"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">滿額免運門檻 (NT$，0 = 停用)</span>
          <input
            v-model.number="draft.pricing.free_shipping_threshold"
            type="number"
            min="0"
            max="100000"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">7-11 店到店運費 (NT$)</span>
          <input
            v-model.number="draft.pricing.cvs_shipping_fee"
            type="number"
            min="0"
            max="1000"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>
      </div>

      <!-- 公式試算預覽條 -->
      <div class="rounded-lg border border-clay/70 bg-cream/85 p-4 flex flex-wrap items-center justify-between gap-4 text-xs">
        <div class="flex flex-wrap items-center gap-2.5">
          <span class="text-warm-gray">即時試算：重量</span>
          <input
            v-model.number="previewWeightG"
            type="number"
            min="1"
            max="2000"
            class="w-20 border border-clay rounded px-2 py-1 bg-linen text-charcoal font-mono text-center"
          />
          <span class="text-warm-gray">g、工時</span>
          <input
            v-model.number="previewTimeMin"
            type="number"
            min="0"
            max="5000"
            class="w-20 border border-clay rounded px-2 py-1 bg-linen text-charcoal font-mono text-center"
          />
          <span class="text-warm-gray">分鐘</span>
        </div>

        <div class="flex flex-wrap items-center gap-4">
          <span>印製費 <strong class="font-mono text-charcoal">NT$ {{ previewMaterialCost }}</strong></span>
          <span>店到店總計 <strong class="font-mono text-terracotta">NT$ {{ previewCvsTotal }}</strong></span>
          <span v-if="previewFreeShip" class="px-2 py-0.5 rounded bg-sage/15 text-sage border border-sage/30">已達免運門檻</span>
        </div>
      </div>
    </section>

    <!-- 2. 金流與物流設定 -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-5">
      <div class="border-b border-clay/60 pb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 class="font-heading text-base text-charcoal font-medium">金流與物流供應商 (Payment & Logistics)</h4>
          <p class="text-[11px] text-warm-gray mt-0.5">
            切換是否跳轉綠界收銀台與測試／正式模式；特店 HashKey/HashIV 機密仍只存於後端環境檔案 <code class="px-1 bg-cream rounded">.env.commerce</code>
          </p>
        </div>
        <div class="flex items-center gap-2 text-[11px]">
          <span
            class="px-2 py-0.5 rounded border"
            :class="config?.security?.ecpay_merchant_keys_configured ? 'bg-sage/15 text-sage border-sage/30' : 'bg-cream text-warm-gray border-clay'"
          >
            綠界金流正式金鑰：{{ config?.security?.ecpay_merchant_keys_configured ? '已載入' : '未填寫 (僅 Stage)' }}
          </span>
        </div>
      </div>

      <div
        v-if="ecpayProdMissingKeys"
        class="p-3 rounded-lg border border-rose/40 bg-rose/10 text-xs text-rose"
      >
        ⚠ 已關閉測試模式但偵測到尚未設定正式綠界金鑰 (ECPAY_MERCHANT_ID/HASH_KEY/HASH_IV)，系統將採安全阻斷（回傳 503，不會降級至 Stage 測試特店）。
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
        <label class="block space-y-1.5">
          <span class="text-warm-gray">金流供應商 (Payment Provider)</span>
          <select
            v-model="draft.commerce.payment_provider"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          >
            <option value="none">none · 免線上付款直入排隊</option>
            <option value="mock">mock · 模擬測試付款</option>
            <option value="ecpay">ecpay · 綠界 AioCheckOut V5</option>
          </select>
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">物流地圖供應商 (Logistics Provider)</span>
          <select
            v-model="draft.commerce.logistics_provider"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          >
            <option value="mock">mock · 手動輸入門市 / 賣貨便</option>
            <option value="ecpay">ecpay · 綠界 7-11 C2C 電子地圖</option>
          </select>
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">綠界支援付款方式 (ECPay Methods)</span>
          <select
            v-model="draft.commerce.ecpay_payment_methods"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          >
            <option value="Credit_ATM">Credit_ATM · 信用卡 + ATM 轉帳（含 Apple Pay）</option>
            <option value="Credit_ATM_CVS">Credit_ATM_CVS · 信用卡 + ATM + 超商代碼</option>
            <option value="Credit">Credit · 僅信用卡</option>
            <option value="ALL">ALL · 綠界全開</option>
            <option value="ATM">ATM · 僅虛擬帳號轉帳</option>
            <option value="CVS">CVS · 僅超商代碼</option>
          </select>
        </label>

        <div class="flex flex-col justify-end">
          <label class="flex items-center gap-2.5 p-2.5 rounded border border-clay bg-cream cursor-pointer">
            <input
              v-model="draft.commerce.ecpay_test_mode"
              type="checkbox"
              class="accent-terracotta w-4 h-4"
            />
            <span class="text-charcoal font-medium">啟用綠界 Stage 測試環境</span>
          </label>
        </div>
      </div>
    </section>

    <!-- 3. 優惠碼管理 -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-4">
      <div class="border-b border-clay/60 pb-3">
        <h4 class="font-heading text-base text-charcoal font-medium">優惠折扣碼管理 (Coupons)</h4>
        <p class="text-[11px] text-warm-gray mt-0.5">
          同支手機門號限兌換同一組優惠碼一次；可為各優惠碼設定總使用次數上限（0 = 不限）
        </p>
      </div>

      <div class="space-y-2.5">
        <div
          v-for="(c, idx) in draft.coupons"
          :key="c.code"
          class="grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center bg-cream/80 border border-clay/70 rounded-lg p-3 text-xs min-w-0"
        >
          <div class="md:col-span-2 space-y-0.5 min-w-0">
            <div class="font-mono font-semibold text-charcoal break-all">{{ c.code }}</div>
            <div class="text-[11px]" :class="c.max_uses > 0 && c.used_count >= c.max_uses ? 'text-rose font-medium' : 'text-warm-gray'">
              已用 {{ c.used_count ?? 0 }}{{ c.max_uses > 0 ? ` / ${c.max_uses}` : '（不限）' }}
              <span v-if="c.max_uses > 0 && c.used_count >= c.max_uses">· 已額滿</span>
            </div>
          </div>
          <div class="md:col-span-2 flex items-center gap-1.5 min-w-0">
            <span class="text-warm-gray shrink-0">-NT$</span>
            <input
              v-model.number="c.discount"
              type="number"
              min="1"
              max="10000"
              class="w-full min-w-0 border border-clay rounded px-2 py-1 bg-linen font-mono text-charcoal"
            />
          </div>
          <div class="md:col-span-2 flex items-center gap-1.5 min-w-0">
            <span class="text-warm-gray shrink-0">上限</span>
            <input
              v-model.number="c.max_uses"
              type="number"
              min="0"
              max="100000"
              title="總使用次數上限（0 表示不限）"
              class="w-full min-w-0 border border-clay rounded px-2 py-1 bg-linen font-mono text-charcoal"
            />
          </div>
          <div class="md:col-span-4 min-w-0">
            <input
              v-model="c.description"
              type="text"
              maxlength="120"
              class="w-full min-w-0 border border-clay rounded px-2.5 py-1 bg-linen text-charcoal"
              placeholder="優惠說明"
            />
          </div>
          <div class="md:col-span-2 flex flex-wrap items-center justify-between md:justify-end gap-2.5">
            <label class="inline-flex items-center gap-1.5 cursor-pointer">
              <input v-model="c.enabled" type="checkbox" class="accent-sage" />
              <span :class="c.enabled ? 'text-sage font-medium' : 'text-warm-gray'">
                {{ c.enabled ? '啟用' : '停用' }}
              </span>
            </label>
            <button
              type="button"
              @click="removeCoupon(idx)"
              class="text-rose hover:underline cursor-pointer"
            >
              移除
            </button>
          </div>
        </div>
      </div>

      <!-- Add New Coupon -->
      <div class="pt-3 border-t border-clay/60 grid grid-cols-1 md:grid-cols-12 gap-2.5 items-center text-xs">
        <div class="md:col-span-2">
          <input
            v-model="newCoupon.code"
            type="text"
            placeholder="新優惠碼 (例: SPRING50)"
            class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono uppercase text-charcoal"
          />
        </div>
        <div class="md:col-span-2">
          <input
            v-model.number="newCoupon.discount"
            type="number"
            min="1"
            max="10000"
            placeholder="折抵金額"
            class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono text-charcoal"
          />
        </div>
        <div class="md:col-span-2">
          <input
            v-model.number="newCoupon.max_uses"
            type="number"
            min="0"
            max="100000"
            placeholder="總上限 (0=不限)"
            title="總使用次數上限（0 表示不限）"
            class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono text-charcoal"
          />
        </div>
        <div class="md:col-span-4">
          <input
            v-model="newCoupon.description"
            type="text"
            placeholder="優惠顯示說明"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </div>
        <div class="md:col-span-2 flex justify-end">
          <button
            type="button"
            @click="addCoupon"
            class="w-full md:w-auto px-3.5 py-2 rounded border border-clay bg-cream hover:border-terracotta text-charcoal font-medium cursor-pointer"
          >
            + 新增優惠碼
          </button>
        </div>
      </div>
      <p v-if="couponAddError" class="text-xs text-rose">{{ couponAddError }}</p>
    </section>

    <!-- 4. 前後端共用商店資訊、鏡頭方向與運行限制 -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-5">
      <div class="border-b border-clay/60 pb-3">
        <h4 class="font-heading text-base text-charcoal font-medium">商店資訊、公告、鏡頭方向與安全限制</h4>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
        <label class="block space-y-1.5 sm:col-span-2">
          <span class="text-warm-gray">首頁公告橫幅（留空則隱藏）</span>
          <input
            v-model="draft.site.site_announcement"
            type="text"
            maxlength="240"
            placeholder="例：農曆年期間照常接單，預計 48 小時內安排出貨"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5 sm:col-span-2">
          <span class="text-warm-gray">對外顯示機台名稱（留空自動讀取 3MF）</span>
          <input
            v-model="draft.site.printer_display_name"
            type="text"
            placeholder="自動帶入 .3mf 設定檔機型"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5 sm:col-span-2">
          <span class="text-warm-gray">
            首頁「目前線材」自訂顯示名稱（選填）—— 填入後將直接取代 3MF 內的線材廠牌與機型（例如填「霧面純白 PETG」，首頁即只顯示「目前線材：霧面純白 PETG」）
          </span>
          <input
            v-model="draft.site.material_display_name"
            type="text"
            maxlength="80"
            placeholder="例：霧面純白 PETG（留空則自動讀取 3MF 內線材名稱；若個別機台已設定專屬線材名稱，以機台設定優先）"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">客服 Email（留空將沿用 Worker Secret 設定）</span>
          <input
            v-model="draft.site.contact_email"
            type="email"
            placeholder="atelier@quantumiceball.com"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">客服電話（留空將沿用 Worker Secret 設定）</span>
          <input
            v-model="draft.site.contact_phone"
            type="text"
            placeholder="09xx-xxx-xxx"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">官方 LINE 連結（留空將沿用 Worker 環境變數設定）</span>
          <input
            v-model="draft.site.contact_line_url"
            type="url"
            maxlength="200"
            placeholder="https://lin.ee/xxxxxxx"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">服務時間</span>
          <input
            v-model="draft.site.contact_hours"
            type="text"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">工作室地點</span>
          <input
            v-model="draft.site.contact_location"
            type="text"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">單檔上傳大小上限 (MB，邊緣快取直切上限 25MB，超額走後端)</span>
          <input
            v-model.number="draft.operations.max_upload_size_mb"
            type="number"
            min="1"
            max="200"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>

        <label class="block space-y-1.5">
          <span class="text-warm-gray">切片超時上限 (秒，15~600)</span>
          <input
            v-model.number="draft.operations.slice_timeout_sec"
            type="number"
            min="15"
            max="600"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
        </label>
      </div>

      <!-- Camera orientation checkboxes -->
      <div class="pt-2 flex flex-wrap gap-4 text-xs">
        <label class="inline-flex items-center gap-2 px-3 py-2 rounded border border-clay bg-cream cursor-pointer">
          <input v-model="draft.site.camera_flip_vertical" type="checkbox" class="accent-terracotta w-4 h-4" />
          <span class="text-charcoal">攝影機畫面垂直翻轉 180°（倒吊支架適用）</span>
        </label>
        <label class="inline-flex items-center gap-2 px-3 py-2 rounded border border-clay bg-cream cursor-pointer">
          <input v-model="draft.site.camera_mirror_horizontal" type="checkbox" class="accent-terracotta w-4 h-4" />
          <span class="text-charcoal">攝影機畫面左右鏡像翻轉</span>
        </label>
      </div>
    </section>

    <!-- 4.5 即時通知設定（Telegram Bot 與管理員新訂單 Email） -->
    <section class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-5">
      <div class="border-b border-clay/60 pb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 class="font-heading text-base text-charcoal font-medium">管理員即時通知 (Telegram Bot & Email)</h4>
          <p class="text-[11px] text-warm-gray mt-0.5">
            新訂單付款成立、列印完工、機台異常急停、顧客留言／回饋／改門市時主動通知；Bot Token 採唯寫遮罩儲存（權限 0600）
          </p>
        </div>
        <span
          class="px-2 py-0.5 rounded border text-[11px]"
          :class="
            config?.notifications?.has_telegram_bot_token && config?.notifications?.telegram_chat_id
              ? 'bg-sage/15 text-sage border-sage/30'
              : 'bg-cream text-warm-gray border-clay'
          "
        >
          Telegram Bot：{{
            config?.notifications?.has_telegram_bot_token && config?.notifications?.telegram_chat_id
              ? '✓ 已就緒'
              : '尚未完成設定'
          }}
        </span>
      </div>

      <div class="flex flex-wrap gap-3 text-xs">
        <label class="inline-flex items-center gap-2 px-3 py-2 rounded border border-clay bg-cream cursor-pointer">
          <input v-model="draft.notifications.admin_order_email_enabled" type="checkbox" class="accent-terracotta w-4 h-4" />
          <span class="text-charcoal">新訂單付款成立時寄送通知信至工作室客服信箱</span>
        </label>
        <label class="inline-flex items-center gap-2 px-3 py-2 rounded border border-clay bg-cream cursor-pointer">
          <input v-model="draft.notifications.telegram_enabled" type="checkbox" class="accent-terracotta w-4 h-4" />
          <span class="text-charcoal">啟用 Telegram Bot 即時推播</span>
        </label>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
        <label class="block space-y-1.5">
          <span class="text-warm-gray flex items-center justify-between gap-2">
            <span>Telegram Bot Token（唯寫遮罩）</span>
            <span v-if="config?.notifications?.has_telegram_bot_token" class="text-[11px] text-sage">
              {{ config.notifications.telegram_bot_token_from_env ? '✓ 來自 .env' : '✓ 已儲存（留空保留原值）' }}
            </span>
          </span>
          <input
            v-model="draft.notifications.telegram_bot_token"
            type="password"
            autocomplete="new-password"
            :placeholder="config?.notifications?.has_telegram_bot_token ? '••••••••••（如需更換請貼入新 Token）' : '123456789:AAH...'"
            class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
          />
          <label
            v-if="config?.notifications?.has_telegram_bot_token && !config?.notifications?.telegram_bot_token_from_env"
            class="inline-flex items-center gap-1.5 text-[11px] text-rose cursor-pointer"
          >
            <input v-model="draft.notifications.clear_telegram_bot_token" type="checkbox" class="accent-rose" />
            <span>清除已儲存的 Bot Token</span>
          </label>
        </label>

        <div class="space-y-1.5">
          <label class="block space-y-1.5">
            <span class="text-warm-gray">Telegram Chat ID（先到 Telegram 對 Bot 傳 /start 再按自動偵測）</span>
            <div class="flex gap-2">
              <input
                v-model="draft.notifications.telegram_chat_id"
                type="text"
                placeholder="例：123456789"
                class="flex-1 min-w-0 border border-clay rounded px-3 py-2 bg-cream text-charcoal font-mono"
              />
              <button
                type="button"
                @click="handleDetectTelegramChat"
                :disabled="telegramBusy"
                class="px-3 py-2 rounded border border-clay bg-cream hover:border-terracotta text-charcoal whitespace-nowrap cursor-pointer disabled:opacity-50"
              >
                🔍 自動偵測
              </button>
            </div>
          </label>
        </div>
      </div>

      <div class="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs">
        <p class="text-[11px] text-warm-gray">
          填完 Token 與 Chat ID 後可先按右側測試推播，確認收到訊息後記得點上方「儲存設定並立即生效」。
        </p>
        <button
          type="button"
          @click="handleTestTelegram"
          :disabled="telegramBusy"
          class="px-3.5 py-2 rounded border border-terracotta/50 bg-terracotta/10 hover:bg-terracotta/20 text-charcoal font-medium cursor-pointer disabled:opacity-50"
        >
          {{ telegramBusy ? '發送中…' : '🔔 發送 Telegram 測試推播' }}
        </button>
      </div>
    </section>

    <!-- 5. 基礎建設與機密狀態 (唯讀診斷) -->
    <section v-if="config" class="bg-linen border border-clay rounded-xl p-4 sm:p-5 text-xs text-warm-gray space-y-3">
      <p class="font-medium text-charcoal">基礎建設與驗證狀態（唯讀 · 機密金鑰僅存於伺服器 .env / .env.commerce）</p>
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div class="rounded border border-clay/60 bg-cream/70 p-3 space-y-1 min-w-0">
          <p class="text-charcoal font-medium">後台安全驗證</p>
          <p>ADMIN_TOKEN：{{ config.security?.admin_token_configured ? '✓ 已設定' : '✗ 未設定' }}</p>
          <p>Zero Trust JWT：{{ config.security?.zero_trust_jwt_configured ? '✓ 已啟用' : '未啟用' }}</p>
        </div>
        <div class="rounded border border-clay/60 bg-cream/70 p-3 space-y-1 min-w-0">
          <p class="text-charcoal font-medium">切片節點</p>
          <p>模式：{{ config.slicer?.mock_slicer ? 'Mock 模擬' : 'OrcaSlicer 實切' }}</p>
          <p>遠端切片：{{ config.slicer?.remote_slicer_configured ? '✓ 已連結 Cloud Orca' : '本機切片' }}</p>
        </div>
        <div class="rounded border border-clay/60 bg-cream/70 p-3 space-y-1 min-w-0">
          <p class="text-charcoal font-medium">硬體與資產</p>
          <p>已註冊列印機：{{ config.endpoints?.printers_count ?? 0 }} 台（於「印表機管理」維護）</p>
          <p>R2 公開網域：{{ config.endpoints?.r2_public_domain ? '✓ 已設定' : '未設定' }}</p>
          <p>R2 縮時上傳：{{ config.endpoints?.r2_upload_configured ? '✓ 已設定' : '未設定' }}</p>
          <p>Email 微服務：{{ config.endpoints?.mailer_configured ? '✓ 已連結' : '未啟用' }}</p>
          <p>Partner 介面：{{ config.endpoints?.partner_api_configured ? '✓ 已啟用' : '未啟用' }}</p>
        </div>
        <div class="rounded border border-clay/60 bg-cream/70 p-3 space-y-1 min-w-0">
          <p class="text-charcoal font-medium">公開網域</p>
          <p class="break-all" :title="config.endpoints?.public_frontend_url">前端：{{ config.endpoints?.public_frontend_url }}</p>
          <p class="break-all" :title="config.endpoints?.public_backend_url">後端：{{ config.endpoints?.public_backend_url }}</p>
        </div>
      </div>
    </section>
  </form>
</template>

