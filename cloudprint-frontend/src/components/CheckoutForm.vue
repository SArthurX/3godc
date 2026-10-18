<script setup>
import { ref, reactive, computed } from 'vue'

const props = defineProps({
  selectedStore: {
    type: Object,
    default: null, // { storeId: string, storeName: string }
  },
  initialValues: {
    type: Object,
    default: () => ({ name: '', phone: '', email: '' }),
  },
})

const emit = defineEmits(['submit'])

const name = ref(props.initialValues.name || '')
const phone = ref(props.initialValues.phone || '')
const email = ref(props.initialValues.email || '')

const touched = reactive({
  name: false,
  phone: false,
  email: false,
})

// ── 欄位驗證邏輯 ──────────────────────────────
const errors = computed(() => {
  const errs = {}

  // 姓名驗證
  if (!name.value.trim()) {
    errs.name = '請填寫收件人姓名'
  }

  // 電話驗證：09 開頭且共 10 碼數字
  const cleanPhone = phone.value.trim()
  if (!cleanPhone) {
    errs.phone = '請填寫聯絡電話'
  } else if (!/^09\d{8}$/.test(cleanPhone)) {
    errs.phone = '電話格式需為 09 開頭之 10 碼數字（例：0912345678）'
  }

  // Email 驗證
  const cleanEmail = email.value.trim()
  if (!cleanEmail) {
    errs.email = '請填寫電子郵件'
  } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
    errs.email = '請填寫正確格式的電子郵件（例：name@example.com）'
  }

  return errs
})

// 門市是否已選取
const hasStore = computed(() => {
  return !!(props.selectedStore && props.selectedStore.storeId)
})

// 全表單驗證狀態
const isFormValid = computed(() => {
  return (
    !errors.value.name &&
    !errors.value.phone &&
    !errors.value.email &&
    hasStore.value
  )
})

function handleSubmit() {
  touched.name = true
  touched.phone = true
  touched.email = true

  if (!isFormValid.value) return

  emit('submit', {
    name: name.value.trim(),
    phone: phone.value.trim(),
    email: email.value.trim(),
    storeId: props.selectedStore?.storeId || '',
    storeName: props.selectedStore?.storeName || '',
    storeAddress: props.selectedStore?.storeAddress || props.selectedStore?.address || '',
  })
}
</script>

<template>
  <form @submit.prevent="handleSubmit" class="space-y-6 font-body" novalidate>
    <!-- 收件人姓名 (Recipient Name) -->
    <div>
      <label for="recipient-name" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
        收件人姓名 <span class="text-terracotta">*</span>
      </label>
      <input
        id="recipient-name"
        v-model="name"
        type="text"
        placeholder="例：林工藝"
        autocomplete="name"
        @blur="touched.name = true"
        class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all duration-300 text-sm font-light"
        :class="touched.name && errors.name ? 'border-rose focus:border-rose focus:ring-rose/20' : 'border-clay'"
      />
      <p
        v-if="touched.name && errors.name"
        class="mt-1.5 text-xs text-rose font-light flex items-center gap-1 animate-fade-in"
      >
        <svg class="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <circle cx="12" cy="12" r="9" />
          <path stroke-linecap="round" d="M12 8v4m0 4h.01" />
        </svg>
        <span>{{ errors.name }}</span>
      </p>
    </div>

    <!-- 聯絡電話 (Phone) -->
    <div>
      <label for="recipient-phone" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
        聯絡電話 <span class="text-terracotta">*</span>
      </label>
      <input
        id="recipient-phone"
        v-model="phone"
        type="tel"
        maxlength="10"
        placeholder="例：0912345678"
        autocomplete="tel"
        @blur="touched.phone = true"
        class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all duration-300 text-sm font-light tracking-wide"
        :class="touched.phone && errors.phone ? 'border-rose focus:border-rose focus:ring-rose/20' : 'border-clay'"
      />
      <p
        v-if="touched.phone && errors.phone"
        class="mt-1.5 text-xs text-rose font-light flex items-center gap-1 animate-fade-in"
      >
        <svg class="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <circle cx="12" cy="12" r="9" />
          <path stroke-linecap="round" d="M12 8v4m0 4h.01" />
        </svg>
        <span>{{ errors.phone }}</span>
      </p>
    </div>

    <!-- 電子郵件 (Email) -->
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
        class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all duration-300 text-sm font-light"
        :class="touched.email && errors.email ? 'border-rose focus:border-rose focus:ring-rose/20' : 'border-clay'"
      />
      <p
        v-if="touched.email && errors.email"
        class="mt-1.5 text-xs text-rose font-light flex items-center gap-1 animate-fade-in"
      >
        <svg class="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <circle cx="12" cy="12" r="9" />
          <path stroke-linecap="round" d="M12 8v4m0 4h.01" />
        </svg>
        <span>{{ errors.email }}</span>
      </p>
    </div>

    <!-- 7-11 門市選擇插槽 (Store Selector Slot) -->
    <div class="pt-1">
      <label class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
        取貨門市 (7-ELEVEN) <span class="text-terracotta">*</span>
      </label>
      <slot></slot>
      <!-- 未選擇門市時的溫和提示 -->
      <p
        v-if="!hasStore && (touched.name || touched.phone || touched.email)"
        class="mt-2 text-xs text-warm-gray font-light flex items-center gap-1.5 animate-fade-in"
      >
        <span class="inline-block w-1.5 h-1.5 rounded-full bg-terracotta shrink-0"></span>
        <span>請點選按鈕選擇 7-11 取件門市</span>
      </p>
    </div>

    <!-- 結帳確認付款按鈕 (Submit Button) -->
    <div class="pt-4">
      <button
        type="submit"
        :disabled="!isFormValid"
        class="w-full rounded px-6 py-3.5 text-sm tracking-[0.15em] uppercase font-body font-normal transition-all duration-300 flex items-center justify-center gap-2"
        :class="isFormValid
          ? 'bg-terracotta text-cream hover:bg-copper cursor-pointer shadow-sm active:scale-[0.99]'
          : 'bg-clay/60 text-light-gray cursor-not-allowed opacity-60'"
      >
        <span>確認付款</span>
        <svg class="w-4 h-4 transition-transform duration-300 group-hover:translate-x-1" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3" />
        </svg>
      </button>

      <p class="text-center text-[11px] text-light-gray tracking-wide mt-3 font-light">
        按下確認付款即代表您已閱讀並同意 CloudPrint 工藝代印服務條款
      </p>
    </div>
  </form>
</template>
