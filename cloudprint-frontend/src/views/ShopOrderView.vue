<script setup>
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const slug = String(route.params.slug || '').trim().toLowerCase()
const orderNumber = ref(String(route.params.orderNumber || '').trim())
const phoneInput = ref('')
const loading = ref(false)
const errorMsg = ref('')
const order = ref(null)

function extractToken() {
  const hash = (route.hash || window.location.hash || '').replace(/^#/, '')
  const params = new URLSearchParams(hash)
  return params.get('token') || sessionStorage.getItem(`order_token_${orderNumber.value}`) || ''
}

async function fetchOrder() {
  if (!orderNumber.value) return
  loading.value = true
  errorMsg.value = ''
  const token = extractToken()
  try {
    const headers = { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' }
    if (token) headers['X-Order-Token'] = token
    const resp = await fetch(`/api/v1/shops/${encodeURIComponent(slug)}/orders/lookup`, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        order_number: orderNumber.value,
        phone: phoneInput.value.trim() || null,
        token: token || null,
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      errorMsg.value = data.detail || '請輸入訂購電話以驗證身分'
      order.value = null
      return
    }
    order.value = data.order
  } catch (err) {
    errorMsg.value = `查詢失敗：${err?.message || '網路異常'}`
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (orderNumber.value && extractToken()) {
    fetchOrder()
  }
})
</script>

<template>
  <div class="max-w-2xl mx-auto px-6 py-12 space-y-6">
    <div class="flex items-center justify-between">
      <router-link :to="`/s/${slug}`" class="text-xs text-warm-gray hover:text-charcoal">
        ← 返回賣場
      </router-link>
      <span class="text-xs font-mono text-light-gray">/s/{{ slug }}</span>
    </div>

    <div v-if="order" class="bg-linen border border-clay rounded-2xl p-6 sm:p-8 space-y-5">
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-clay/60 pb-4">
        <div>
          <p class="text-[11px] uppercase tracking-[0.2em] text-warm-gray">{{ order.shop_name }}</p>
          <h1 class="font-heading text-2xl text-charcoal font-medium">{{ order.order_number }}</h1>
        </div>
        <span class="px-3 py-1 rounded-full text-xs bg-sage/15 text-sage border border-sage/40 font-mono">
          {{ order.status }}
        </span>
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
        <div class="bg-cream/60 rounded-lg border border-clay/60 p-4 space-y-1.5">
          <p class="text-warm-gray font-medium">收件資訊</p>
          <p>姓名：{{ order.customer?.name || '—' }}</p>
          <p>電話：{{ order.customer?.phone || '—' }}</p>
          <p>信箱：{{ order.customer?.email || '—' }}</p>
          <p v-if="order.shipping?.storeName">取件門市：{{ order.shipping.storeName }}</p>
          <p v-if="order.shipping?.address">收件地址：{{ order.shipping.address }}</p>
        </div>

        <div class="bg-cream/60 rounded-lg border border-clay/60 p-4 space-y-1.5">
          <p class="text-warm-gray font-medium">規格與金額</p>
          <p>材質：{{ order.pricing?.profile_name || '—' }}</p>
          <p>重量 / 工時：{{ order.pricing?.weight_g ?? '—' }} g · {{ order.pricing?.print_time_human || '—' }}</p>
          <p>印製費：{{ order.currency }} {{ order.pricing?.material_cost ?? 0 }}</p>
          <p>運費：{{ order.currency }} {{ order.pricing?.shipping_cost ?? 0 }}</p>
          <p class="font-medium text-terracotta text-sm pt-1">
            實付總額：{{ order.currency }} {{ order.pricing?.total_price ?? 0 }}
          </p>
        </div>
      </div>
    </div>

    <form v-else @submit.prevent="fetchOrder" class="bg-linen border border-clay rounded-2xl p-6 space-y-4 text-xs">
      <h1 class="font-heading text-xl text-charcoal font-medium">查詢訂單進度</h1>
      <input v-model="orderNumber" required placeholder="訂單編號" class="w-full border border-clay rounded-lg px-3 py-2.5 bg-cream font-mono" />
      <input v-model="phoneInput" required placeholder="訂購電話" class="w-full border border-clay rounded-lg px-3 py-2.5 bg-cream" />
      <p v-if="errorMsg" class="text-rose">{{ errorMsg }}</p>
      <button type="submit" :disabled="loading" class="w-full py-2.5 rounded-lg bg-terracotta text-cream hover:bg-copper font-medium cursor-pointer">
        {{ loading ? '查詢中…' : '查詢訂單' }}
      </button>
    </form>
  </div>
</template>
