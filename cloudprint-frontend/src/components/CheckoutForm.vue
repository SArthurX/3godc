<script setup>
import { ref, reactive, computed, watch } from 'vue'

const props = defineProps({
  selectedStore: {
    type: Object,
    default: null, // { storeId: string, storeName: string }
  },
  initialValues: {
    type: Object,
    default: () => ({ name: '', phone: '', email: '', myshipOrderId: '' }),
  },
  devMode: {
    type: Boolean,
    default: false,
  },
  currentShippingMethod: {
    type: String,
    default: 'myship', // 'myship' | 'cvs'
  },
})

const emit = defineEmits(['submit', 'update:shippingMethod'])

// 運送方式切換：'myship' (賣貨便，運費 $38+處理費 $20) | 'cvs' (店到店，運費 $60)
const shippingMethod = ref(props.currentShippingMethod)

watch(() => props.currentShippingMethod, (newVal) => {
  shippingMethod.value = newVal
})

function setShippingMethod(method) {
  shippingMethod.value = method
  emit('update:shippingMethod', method)
}

// 表單輸入值
const name = ref(props.initialValues.name || '')
const phone = ref(props.initialValues.phone || '')
const email = ref(props.initialValues.email || '')
const myshipOrderId = ref(props.initialValues.myshipOrderId || '')
const combineNotes = ref('')

const touched = reactive({
  name: false,
  phone: false,
  email: false,
  myshipOrderId: false,
})

// 當開發模式啟用時，自動填入測試數據
watch(
  () => props.devMode,
  (isDev) => {
    if (isDev) {
      name.value = '林測試 (Dev Tester)'
      phone.value = '0912345678'
      email.value = 'tester@cloudprint.tw'
      myshipOrderId.value = 'GM2610248501710'
      combineNotes.value = '【開發測試後門單】跳過金流與下單審核'
    }
  },
  { immediate: true }
)

// ── 欄位驗證邏輯 ──────────────────────────────
const errors = computed(() => {
  const errs = {}

  // 模式一：賣貨便
  if (shippingMethod.value === 'myship') {
    const cleanMyship = myshipOrderId.value.trim()
    if (!cleanMyship) {
      errs.myshipOrderId = '請填寫 7-11 賣貨便訂單編號（便於系統勾稽與核對 Email 通知）'
    }

    const cleanEmail = email.value.trim()
    if (!cleanEmail) {
      errs.email = '請填寫電子郵件（核對賣貨便成立通知）'
    } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      errs.email = '請填寫正確格式的電子郵件'
    }
  }

  // 模式二：店到店
  if (shippingMethod.value === 'cvs') {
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
      errs.email = '請填寫電子郵件'
    } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) {
      errs.email = '請填寫正確格式的電子郵件'
    }
  }

  return errs
})

// 門市是否已選取 (僅店到店模式需要)
const hasStore = computed(() => {
  if (shippingMethod.value === 'myship') return true
  if (props.devMode) return true
  return !!(props.selectedStore && props.selectedStore.storeId)
})

// 全表單驗證狀態
const isFormValid = computed(() => {
  if (props.devMode) return true

  if (shippingMethod.value === 'myship') {
    return !errors.value.myshipOrderId && !errors.value.email
  }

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
  touched.myshipOrderId = true

  if (!isFormValid.value && !props.devMode) return

  emit('submit', {
    shippingMethod: shippingMethod.value,
    name: name.value.trim() || (shippingMethod.value === 'myship' ? '賣貨便客戶' : '測試收件人'),
    phone: phone.value.trim() || (shippingMethod.value === 'myship' ? '0900000000' : '0912345678'),
    email: email.value.trim(),
    myshipOrderId: myshipOrderId.value.trim(),
    combineNotes: combineNotes.value.trim(),
    storeId: props.selectedStore?.storeId || (props.devMode ? '981245' : ''),
    storeName: props.selectedStore?.storeName || (props.devMode ? '7-ELEVEN 藝文門市' : ''),
    storeAddress: props.selectedStore?.storeAddress || props.selectedStore?.address || (props.devMode ? '台北市大安區青田街 12 巷 4 號' : ''),
  })
}
</script>

<template>
  <form @submit.prevent="handleSubmit" class="space-y-6 font-body" novalidate>
    <!-- ── 運送模式切換 Tab ────────────────────────── -->
    <div class="space-y-2">
      <label class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-1">
        選擇寄送與取貨管道 <span class="text-terracotta">*</span>
      </label>

      <div class="grid grid-cols-2 gap-3">
        <!-- Tab 1: 賣貨便模式 -->
        <button
          type="button"
          @click="setShippingMethod('myship')"
          class="relative text-left p-3.5 rounded border transition-all duration-300 cursor-pointer flex flex-col justify-between"
          :class="shippingMethod === 'myship'
            ? 'border-terracotta bg-cream shadow-xs ring-1 ring-terracotta/30'
            : 'border-clay bg-linen/60 hover:bg-cream text-warm-gray'"
        >
          <div class="flex items-center justify-between w-full mb-1">
            <span class="text-xs font-medium" :class="shippingMethod === 'myship' ? 'text-charcoal' : 'text-warm-gray'">
              7-11 賣貨便下單
            </span>
            <span class="text-[10px] px-1.5 py-0.5 rounded font-mono" :class="shippingMethod === 'myship' ? 'bg-terracotta text-cream' : 'bg-clay/50 text-stone'">
              推薦
            </span>
          </div>
          <p class="text-[11px] text-light-gray leading-tight">
            運費 $38 + 處理費 $20 · 可多件合併
          </p>
        </button>

        <!-- Tab 2: 一般店到店模式 -->
        <button
          type="button"
          @click="setShippingMethod('cvs')"
          class="relative text-left p-3.5 rounded border transition-all duration-300 cursor-pointer flex flex-col justify-between"
          :class="shippingMethod === 'cvs'
            ? 'border-terracotta bg-cream shadow-xs ring-1 ring-terracotta/30'
            : 'border-clay bg-linen/60 hover:bg-cream text-warm-gray'"
        >
          <div class="flex items-center justify-between w-full mb-1">
            <span class="text-xs font-medium" :class="shippingMethod === 'cvs' ? 'text-charcoal' : 'text-warm-gray'">
              7-11 店到店直寄
            </span>
            <span class="text-[10px] px-1.5 py-0.5 rounded font-mono bg-clay/50 text-stone">
              常溫
            </span>
          </div>
          <p class="text-[11px] text-light-gray leading-tight">
            直接填寫門市 · 運費 $60
          </p>
        </button>
      </div>
    </div>

    <!-- ════════════════════════════════════════════════════ -->
    <!-- 模式一：7-11 賣貨便表單區塊                        -->
    <!-- ════════════════════════════════════════════════════ -->
    <div v-if="shippingMethod === 'myship'" class="space-y-5 animate-fade-in">
      <!-- 賣貨便下單專屬引導卡片 -->
      <div class="p-4 rounded-lg bg-cream/90 border border-clay/80 space-y-3">
        <div class="flex items-start gap-2.5">
          <span class="w-5 h-5 rounded-full bg-terracotta text-cream text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5">
            1
          </span>
          <div class="text-xs leading-relaxed">
            <p class="font-medium text-charcoal mb-0.5">點擊前往 7-11 賣貨便專屬賣場建立訂單：</p>
            <p class="text-warm-gray text-[11px]">
              賣貨便收取 38 元運費 + 20 元人工處理費。完成後您將取得一組「賣貨便訂單編號」。
            </p>
          </div>
        </div>

        <a
          href="https://myship.7-11.com.tw/cart/confirm/GM2610248501710"
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex items-center justify-center gap-2 w-full py-2.5 px-4 rounded bg-charcoal text-cream hover:bg-black transition-colors text-xs font-medium tracking-wider shadow-xs"
        >
          <span>開啟 7-11 賣貨便下單連結 (GM2610248501710)</span>
          <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 6H5.25A2.25 2.25 0 0 0 3 8.25v10.5A2.25 2.25 0 0 0 5.25 21h10.5A2.25 2.25 0 0 0 18 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25" />
          </svg>
        </a>
      </div>

      <!-- 回填賣貨便訂單編號 -->
      <div>
        <label for="myship-order-id" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          賣貨便訂單編號 (Order ID) <span class="text-terracotta">*</span>
        </label>
        <input
          id="myship-order-id"
          v-model="myshipOrderId"
          type="text"
          placeholder="例：GM2610248501710 或 12 碼編號"
          @blur="touched.myshipOrderId = true"
          class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all text-sm font-mono tracking-wider"
          :class="touched.myshipOrderId && errors.myshipOrderId ? 'border-rose' : 'border-clay'"
        />
        <p
          v-if="touched.myshipOrderId && errors.myshipOrderId"
          class="mt-1.5 text-xs text-rose font-light flex items-center gap-1"
        >
          <span>{{ errors.myshipOrderId }}</span>
        </p>
        <p class="mt-1 text-[11px] text-light-gray font-light">
          ✦ 若一次印多件作品，填寫相同編號即可為您裝箱合併寄出。
        </p>
      </div>

      <!-- 電子郵件 (核對賣貨便成立通知信) -->
      <div>
        <label for="myship-email" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          通知 Email (核對賣貨便下單信箱) <span class="text-terracotta">*</span>
        </label>
        <input
          id="myship-email"
          v-model="email"
          type="email"
          placeholder="例：yourname@example.com"
          @blur="touched.email = true"
          class="w-full border rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta focus:ring-1 focus:ring-terracotta/20 transition-all text-sm font-light"
          :class="touched.email && errors.email ? 'border-rose' : 'border-clay'"
        />
        <p
          v-if="touched.email && errors.email"
          class="mt-1.5 text-xs text-rose font-light flex items-center gap-1"
        >
          <span>{{ errors.email }}</span>
        </p>
      </div>

      <!-- 合併備註 -->
      <div>
        <label for="combine-notes" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          合併寄送備註（可選）
        </label>
        <input
          id="combine-notes"
          v-model="combineNotes"
          type="text"
          placeholder="例：與剛才的 Phone Stand 合併裝箱"
          class="w-full border border-clay rounded px-4 py-2.5 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta text-xs font-light"
        />
      </div>
    </div>

    <!-- ════════════════════════════════════════════════════ -->
    <!-- 模式二：7-11 店到店直寄表單區塊                     -->
    <!-- ════════════════════════════════════════════════════ -->
    <div v-else class="space-y-5 animate-fade-in">
      <!-- 收件人姓名 -->
      <div>
        <label for="recipient-name" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2">
          收件人真實姓名 <span class="text-terracotta">*</span>
        </label>
        <input
          id="recipient-name"
          v-model="name"
          type="text"
          placeholder="例：林工藝"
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
          placeholder="例：0912345678"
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
          v-if="!hasStore && !devMode && (touched.name || touched.phone || touched.email)"
          class="mt-2 text-xs text-warm-gray font-light flex items-center gap-1.5"
        >
          <span class="inline-block w-1.5 h-1.5 rounded-full bg-terracotta shrink-0"></span>
          <span>請點選按鈕選擇 7-11 取件門市</span>
        </p>
      </div>
    </div>

    <!-- ── 結帳確認付款按鈕 ────────────────────────── -->
    <div class="pt-4">
      <button
        type="submit"
        :disabled="!isFormValid"
        class="w-full rounded px-6 py-3.5 text-sm tracking-[0.15em] uppercase font-body font-normal transition-all duration-300 flex items-center justify-center gap-2"
        :class="isFormValid
          ? (devMode ? 'bg-sage text-charcoal hover:bg-sage/80 cursor-pointer shadow-md font-medium' : 'bg-terracotta text-cream hover:bg-copper cursor-pointer shadow-sm active:scale-[0.99]')
          : 'bg-clay/60 text-light-gray cursor-not-allowed opacity-60'"
      >
        <span v-if="devMode">⚡ 開發特權直印 · 一鍵開印 (免付款)</span>
        <span v-else-if="shippingMethod === 'myship'">送出賣貨便訂單並付款</span>
        <span v-else>確認付款</span>
        <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3" />
        </svg>
      </button>

      <p class="text-center text-[11px] text-light-gray tracking-wide mt-3 font-light">
        {{ devMode ? '✦ 開發者後門直通已就緒，按下即可直連 Ender-3 V3 KE 開印。' : '按下送出即代表您已閱讀並同意 CloudPrint 工藝代印服務條款' }}
      </p>
    </div>
  </form>
</template>
