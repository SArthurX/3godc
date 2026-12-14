<script setup>
import { ref, reactive, computed, watch } from 'vue'
import { commerceConfig, contactInfo, pricingInfo } from '../composables/useSiteConfig.js'

const DRAFT_STORAGE_KEY = 'cloudprint_checkout_draft'

const props = defineProps({
  selectedStore: {
    type: Object,
    default: null, // { storeId: string, storeName: string }
  },
  initialValues: {
    type: Object,
    default: () => ({ name: '', phone: '', email: '' }),
  },
  devMode: {
    type: Boolean,
    default: false,
  },
  submitting: {
    type: Boolean,
    default: false,
  },
  finalTotal: {
    type: Number,
    default: null,
  },
})

const emit = defineEmits(['submit'])

function loadDraft() {
  try {
    const raw = sessionStorage.getItem(DRAFT_STORAGE_KEY)
    return raw ? JSON.parse(raw) : {}
  } catch (_) {
    return {}
  }
}

const draft = loadDraft()

// 表單輸入值（支援行動端同頁前往 7-11 地圖後返回自動還原草稿）
const name = ref(props.initialValues.name || draft.name || '')
const phone = ref(props.initialValues.phone || draft.phone || '')
const email = ref(props.initialValues.email || draft.email || '')
const combineNotes = ref(draft.combineNotes || '')
const showTermsModal = ref(false)

watch([name, phone, email, combineNotes], ([n, p, e, c]) => {
  try {
    sessionStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify({ name: n, phone: p, email: e, combineNotes: c }))
  } catch (_) {}
})

const touched = reactive({
  name: false,
  phone: false,
  email: false,
})

// ── 欄位驗證邏輯 (統一採用 7-11 店到店) ─────────────────
const errors = computed(() => {
  const errs = {}

  if (!name.value.trim()) {
    errs.name = '請填寫收件人真實姓名'
  }

  const cleanPhone = phone.value.trim()
  if (!cleanPhone) {
    errs.phone = '請填寫聯絡電話'
  } else if (!/^09\d{8}$/.test(cleanPhone)) {
    errs.phone = '電話格式需為 09 開頭之 10 碼數字（例：0912345678）'
  }

  const cleanEmail = email.value.trim()
  if (!cleanEmail) {
    errs.email = '請填寫電子郵件（接收訂單狀態與付款通知）'
  } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
    errs.email = '請填寫正確格式的電子郵件'
  }

  return errs
})

const hasStore = computed(() => !!(props.selectedStore && props.selectedStore.storeId))

const isFormValid = computed(() => (
  !errors.value.name &&
  !errors.value.phone &&
  !errors.value.email &&
  hasStore.value
))

const isEcpay = computed(
  () => commerceConfig.paymentProvider === 'ecpay' && (props.finalTotal === null || props.finalTotal > 0)
)
const ecpayMethodLabel = computed(() => {
  const m = String(commerceConfig.ecpayPaymentMethods || 'Credit').trim()
  if (m === 'Credit_ATM') return '信用卡 / Apple Pay / ATM 轉帳'
  if (m === 'Credit_ATM_CVS' || m === 'ALL') return '信用卡 / Apple Pay / ATM / 超商代碼'
  if (m === 'ATM') return 'ATM 虛擬帳號轉帳'
  if (m === 'CVS') return '超商代碼繳費'
  return '綠界線上信用卡一次付清'
})
const ecpayCtaLabel = computed(() => {
  const m = String(commerceConfig.ecpayPaymentMethods || 'Credit').trim()
  if (m === 'Credit') return '前往綠界信用卡付款'
  return '前往綠界安全付款（刷卡 / 轉帳）'
})
const brandName = computed(() => contactInfo.brandName || 'CloudPrint 雲端列印工坊')

function handleSubmit() {
  touched.name = true
  touched.phone = true
  touched.email = true

  if (!isFormValid.value || props.submitting) return

  emit('submit', {
    shippingMethod: 'cvs',
    name: name.value.trim(),
    phone: phone.value.trim(),
    email: email.value.trim(),
    combineNotes: combineNotes.value.trim(),
    storeId: props.selectedStore?.storeId || '',
    storeName: props.selectedStore?.storeName || '',
    storeAddress: props.selectedStore?.storeAddress || props.selectedStore?.address || '',
  })
}
</script>

<template>
  <form @submit.prevent="handleSubmit" class="space-y-6 font-body" novalidate>
    <!-- ── 單一配送方式說明卡 (7-11 店到店) ──────────────── -->
    <div class="p-3.5 rounded border border-clay/80 bg-cream/80 flex items-center justify-between gap-3">
      <div>
        <div class="flex items-center gap-2">
          <span class="text-xs font-medium text-charcoal">7-11 店到店取貨</span>
          <span class="text-[10px] px-1.5 py-0.5 rounded bg-terracotta/10 text-terracotta font-mono">
            {{ isEcpay ? ecpayMethodLabel : '線上下單' }}
          </span>
        </div>
        <p class="text-[11px] text-warm-gray font-light mt-1 leading-relaxed">
          {{ isEcpay
            ? '付款完成後自動進入列印佇列，成品將配送至您指定的 7-ELEVEN 門市取貨（請攜帶證件領取）。'
            : '送出訂單後自動進入列印佇列，成品將配送至您指定的 7-ELEVEN 門市取貨。' }}
        </p>
      </div>
      <div class="text-right shrink-0">
        <span class="text-[10px] uppercase tracking-wider text-stone block">運費</span>
        <span class="text-sm font-mono font-medium text-charcoal">NT$ {{ pricingInfo.cvsShippingFee }}</span>
      </div>
    </div>

    <!-- ── 7-11 店到店取貨人與門市表單 ─────────────────── -->
    <div class="space-y-5">
      <!-- 收件人姓名 -->
      <div>
        <label for="recipient-name" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          收件人真實姓名 <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-name"
          v-model="name"
          type="text"
          placeholder="請填寫與證件相符之中文姓名（門市取貨核對用）"
          autocomplete="name"
          @blur="touched.name = true"
          class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all text-sm font-light"
          :class="touched.name && errors.name ? 'border-rose' : 'border-clay'"
        />
        <p v-if="touched.name && errors.name" class="mt-1.5 text-xs text-rose font-light">
          {{ errors.name }}
        </p>
      </div>

      <!-- 聯絡電話 -->
      <div>
        <label for="recipient-phone" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          聯絡電話 (09開頭) <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-phone"
          v-model="phone"
          type="tel"
          maxlength="10"
          placeholder="例：0912345678（到店簡訊通知）"
          autocomplete="tel"
          @blur="touched.phone = true"
          class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all text-sm font-light tracking-wide"
          :class="touched.phone && errors.phone ? 'border-rose' : 'border-clay'"
        />
        <p v-if="touched.phone && errors.phone" class="mt-1.5 text-xs text-rose font-light">
          {{ errors.phone }}
        </p>
      </div>

      <!-- 電子郵件 -->
      <div>
        <label for="recipient-email" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          Email <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-email"
          v-model="email"
          type="email"
          placeholder="例：atelier@cloudprint.tw"
          autocomplete="email"
          @blur="touched.email = true"
          class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all text-sm font-light"
          :class="touched.email && errors.email ? 'border-rose' : 'border-clay'"
        />
        <p v-if="touched.email && errors.email" class="mt-1.5 text-xs text-rose font-light">
          {{ errors.email }}
        </p>
      </div>

      <!-- 7-11 門市選擇插槽 -->
      <div class="pt-1">
        <label class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          取貨門市 (7-ELEVEN) <span class="text-terracotta">*</span>
        </label>
        <slot></slot>
        <p
          v-if="!hasStore && (touched.name || touched.phone || touched.email)"
          class="mt-2 text-xs text-warm-gray font-light flex items-center gap-1.5"
        >
          <span class="inline-block w-1.5 h-1.5 rounded-full bg-terracotta shrink-0"></span>
          <span>請點選按鈕選擇 7-11 取件門市</span>
        </p>
      </div>

      <!-- 訂單備註 -->
      <div>
        <label for="combine-notes" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-1.5">
          訂單備註（選填）
        </label>
        <input
          id="combine-notes"
          v-model="combineNotes"
          type="text"
          maxlength="120"
          placeholder="例：需與前單合併寄送／特殊包裝注意事項"
          class="w-full border border-clay rounded px-4 py-2.5 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta text-xs font-light"
        />
      </div>
    </div>

    <!-- ── 結帳確認付款按鈕 ────────────────────────── -->
    <div class="pt-4">
      <button
        type="submit"
        :disabled="!isFormValid || submitting"
        class="w-full rounded px-6 py-3.5 text-sm tracking-[0.15em] uppercase font-body font-normal transition-all duration-300 flex items-center justify-center gap-2"
        :class="isFormValid && !submitting
          ? 'bg-terracotta text-cream hover:bg-copper cursor-pointer shadow-sm active:scale-[0.99]'
          : 'bg-clay/60 text-light-gray cursor-not-allowed opacity-60'"
      >
        <span>
          {{ submitting
            ? (isEcpay ? '正在跳轉至綠界付款…' : '正在建立訂單…')
            : (isEcpay ? ecpayCtaLabel : '確認送出訂單') }}
        </span>
        <svg v-if="!submitting" class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3" />
        </svg>
      </button>

      <p class="text-center text-[11px] text-light-gray tracking-wide mt-3 font-light">
        按下送出即代表您已閱讀並同意
        <button
          type="button"
          @click="showTermsModal = true"
          class="underline text-warm-gray hover:text-terracotta cursor-pointer transition-colors"
        >
          {{ brandName }} 服務條款與退換貨須知
        </button>
      </p>
    </div>

    <!-- ── 服務條款與退換貨政策彈窗（金流審查必要揭露） ────────── -->
    <div
      v-if="showTermsModal"
      class="fixed inset-0 z-50 flex items-center justify-center bg-charcoal/50 backdrop-blur-[2px] p-4"
      @click.self="showTermsModal = false"
    >
      <div class="bg-linen border border-clay rounded-xl max-w-lg w-full max-h-[82vh] flex flex-col shadow-xl">
        <div class="px-5 py-4 border-b border-clay flex items-center justify-between">
          <h3 class="font-heading text-base text-charcoal font-medium">
            {{ brandName }} 服務條款與退換貨須知
          </h3>
          <button
            type="button"
            @click="showTermsModal = false"
            class="text-xs text-warm-gray hover:text-charcoal cursor-pointer px-2 py-1"
          >
            關閉 ✕
          </button>
        </div>

        <div class="p-5 overflow-y-auto text-xs text-charcoal/90 leading-relaxed space-y-3.5 font-light">
          <div>
            <h4 class="font-medium text-charcoal mb-1">1. 客製化製造與七天鑑賞期排除說明</h4>
            <p>
              本服務屬依消費者提供之 3D 模型檔案（STL / 3MF）所進行之客製化積層製造給付，依《通訊交易解除權合理例外情事適用準則》第 2 條第 2 款規定，經付款確認排程列印後，除商品本身瑕疵或運送損壞外，不適用七日無條件退貨解除權。
            </p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">2. 線上付款與取消退款規定</h4>
            <p>
              信用卡交易委託綠界科技（ECPay）SSL 安全收銀台處理。於機台尚未正式開印前，若因模型檢核失敗或您主動來信取消訂單，我們將辦理免費重新報價或全額刷退；若已開始列印耗材成型，恕無法因個人因素取消退款。
            </p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">3. 瑕疵補印與配送責任</h4>
            <p>
              出貨前均經過外觀與尺寸檢查。若您收件時發現列印嚴重斷層、缺件或運輸破損，請於取貨後 3 日內拍照並聯繫客服，經確認後將免費為您重新列印補寄或辦理退款。
            </p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">4. 7-11 店到店取貨須知</h4>
            <p>
              請務必填寫與身分證件相符之真實姓名及 09 開頭手機門號，貨到門市後需攜帶證件取貨（不需於門市再付款）。逾期未領遭退回之再次寄送運費需由買方自行負擔。
            </p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">5. 隱私權與模型保密</h4>
            <p>
              您上傳之 3D 模型與個人聯絡資訊僅供本次切片計價、列印排程及物流寄送使用，不會對外公開或轉作他用；客服信箱：{{ contactInfo.email || '請見網站聯絡方式' }}。
            </p>
          </div>
        </div>

        <div class="px-5 py-3 border-t border-clay flex justify-end bg-cream/60 rounded-b-xl">
          <button
            type="button"
            @click="showTermsModal = false"
            class="px-4 py-1.5 rounded bg-terracotta text-cream hover:bg-copper text-xs cursor-pointer"
          >
            我已閱讀並了解
          </button>
        </div>
      </div>
    </div>
  </form>
</template>
