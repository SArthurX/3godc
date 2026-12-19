<script setup>
import { ref, reactive, computed, watch } from 'vue'
import { commerceConfig, contactInfo, pricingInfo } from '../composables/useSiteConfig.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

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
    errs.name = t('checkout.errNameRequired')
  }

  const cleanPhone = phone.value.trim()
  if (!cleanPhone) {
    errs.phone = t('checkout.errPhoneRequired')
  } else if (!/^09\d{8}$/.test(cleanPhone)) {
    errs.phone = t('checkout.errPhoneFormat')
  }

  const cleanEmail = email.value.trim()
  if (!cleanEmail) {
    errs.email = t('checkout.errEmailRequired')
  } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
    errs.email = t('checkout.errEmailFormat')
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
  if (m === 'Credit_ATM') return t('checkout.ecpayMethodCreditAtm')
  if (m === 'Credit_ATM_CVS' || m === 'ALL') return t('checkout.ecpayMethodAll')
  if (m === 'ATM') return t('checkout.ecpayMethodAtm')
  if (m === 'CVS') return t('checkout.ecpayMethodCvs')
  return t('checkout.ecpayMethodCredit')
})
const ecpayCtaLabel = computed(() => {
  const m = String(commerceConfig.ecpayPaymentMethods || 'Credit').trim()
  if (m === 'Credit') return t('checkout.ecpayCtaCredit')
  return t('checkout.ecpayCtaMulti')
})
const brandName = computed(() => contactInfo.brandName || t('checkout.defaultBrandName'))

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
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-xs font-medium text-charcoal">{{ t('checkout.cvsPickupTitle') }}</span>
          <span class="text-[10px] px-1.5 py-0.5 rounded bg-terracotta/10 text-terracotta font-mono">
            {{ isEcpay ? ecpayMethodLabel : t('checkout.onlineOrderBadge') }}
          </span>
        </div>
        <p class="text-[11px] text-warm-gray font-light mt-1 leading-relaxed">
          {{ isEcpay ? t('checkout.cvsDescEcpay') : t('checkout.cvsDescDirect') }}
        </p>
      </div>
      <div class="text-right shrink-0">
        <span class="text-[10px] uppercase tracking-wider text-stone block">{{ t('checkout.shippingShortLabel') }}</span>
        <span class="text-sm font-mono font-medium text-charcoal">NT$ {{ pricingInfo.cvsShippingFee }}</span>
      </div>
    </div>

    <!-- ── 7-11 店到店取貨人與門市表單 ─────────────────── -->
    <div class="space-y-5">
      <!-- 收件人姓名 -->
      <div>
        <label for="recipient-name" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          {{ t('checkout.fieldName') }} <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-name"
          v-model="name"
          type="text"
          :placeholder="t('checkout.fieldNamePlaceholder')"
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
          {{ t('checkout.fieldPhone') }} <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-phone"
          v-model="phone"
          type="tel"
          maxlength="10"
          :placeholder="t('checkout.fieldPhonePlaceholder')"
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
          {{ t('checkout.fieldEmail') }} <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-email"
          v-model="email"
          type="email"
          :placeholder="t('checkout.fieldEmailPlaceholder')"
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
          {{ t('checkout.fieldStore') }} <span class="text-terracotta">*</span>
        </label>
        <slot></slot>
        <p
          v-if="!hasStore && (touched.name || touched.phone || touched.email)"
          class="mt-2 text-xs text-warm-gray font-light flex items-center gap-1.5"
        >
          <span class="inline-block w-1.5 h-1.5 rounded-full bg-terracotta shrink-0"></span>
          <span>{{ t('checkout.fieldStoreRequired') }}</span>
        </p>
      </div>

      <!-- 訂單備註 -->
      <div>
        <label for="combine-notes" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-1.5">
          {{ t('checkout.fieldNotes') }}
        </label>
        <input
          id="combine-notes"
          v-model="combineNotes"
          type="text"
          maxlength="120"
          :placeholder="t('checkout.fieldNotesPlaceholder')"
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
            ? (isEcpay ? t('checkout.btnSubmittingEcpay') : t('checkout.btnSubmittingDirect'))
            : (isEcpay ? ecpayCtaLabel : t('checkout.btnSubmitDirect')) }}
        </span>
        <svg v-if="!submitting" class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3" />
        </svg>
      </button>

      <p class="text-center text-[11px] text-light-gray tracking-wide mt-3 font-light">
        {{ t('checkout.termsAgreePrefix') }}
        <button
          type="button"
          @click="showTermsModal = true"
          class="underline text-warm-gray hover:text-terracotta cursor-pointer transition-colors"
        >
          {{ t('checkout.termsLinkText', { brand: brandName }) }}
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
            {{ t('checkout.termsLinkText', { brand: brandName }) }}
          </h3>
          <button
            type="button"
            @click="showTermsModal = false"
            class="text-xs text-warm-gray hover:text-charcoal cursor-pointer px-2 py-1"
          >
            {{ t('checkout.termsClose') }}
          </button>
        </div>

        <div class="p-5 overflow-y-auto text-xs text-charcoal/90 leading-relaxed space-y-3.5 font-light">
          <div>
            <h4 class="font-medium text-charcoal mb-1">{{ t('checkout.terms1Title') }}</h4>
            <p>{{ t('checkout.terms1Body') }}</p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">{{ t('checkout.terms2Title') }}</h4>
            <p>{{ t('checkout.terms2Body') }}</p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">{{ t('checkout.terms3Title') }}</h4>
            <p>{{ t('checkout.terms3Body') }}</p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">{{ t('checkout.terms4Title') }}</h4>
            <p>{{ t('checkout.terms4Body') }}</p>
          </div>
          <div>
            <h4 class="font-medium text-charcoal mb-1">{{ t('checkout.terms5Title') }}</h4>
            <p>
              {{ t('checkout.terms5Body', { email: contactInfo.email || t('checkout.termsContactFallback') }) }}
            </p>
          </div>
        </div>

        <div class="px-5 py-3 border-t border-clay flex justify-end bg-cream/60 rounded-b-xl">
          <button
            type="button"
            @click="showTermsModal = false"
            class="px-4 py-1.5 rounded bg-terracotta text-cream hover:bg-copper text-xs cursor-pointer"
          >
            {{ t('checkout.termsAckBtn') }}
          </button>
        </div>
      </div>
    </div>
  </form>
</template>
