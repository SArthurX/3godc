<script setup>
import { ref, reactive, computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { loginAccount, registerAccount } from '../composables/useAuth.js'

const route = useRoute()
const router = useRouter()

const mode = ref(route.name === 'register' ? 'register' : 'login')
watch(
  () => route.name,
  (val) => {
    if (val === 'register' || val === 'login') mode.value = val
  }
)

const busy = ref(false)
const errorMsg = ref('')

const loginForm = reactive({
  email: '',
  password: '',
})

const regForm = reactive({
  email: '',
  password: '',
  display_name: '',
  shop_name: '',
  shop_slug: '',
  region: 'TW',
  currency: 'TWD',
})

const cleanSlugPreview = computed(() =>
  (regForm.shop_slug || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, '-')
    .replace(/-+/g, '-')
)

function onRegionChange() {
  regForm.currency = regForm.region === 'GLOBAL' ? 'USD' : 'TWD'
}

async function submitLogin() {
  errorMsg.value = ''
  busy.value = true
  try {
    await loginAccount(loginForm.email, loginForm.password)
    router.push('/dashboard')
  } catch (err) {
    errorMsg.value = err?.message || '登入失敗'
  } finally {
    busy.value = false
  }
}

async function submitRegister() {
  errorMsg.value = ''
  busy.value = true
  try {
    await registerAccount({
      email: regForm.email,
      password: regForm.password,
      display_name: regForm.display_name,
      shop_name: regForm.shop_name,
      shop_slug: cleanSlugPreview.value,
      region: regForm.region,
      currency: regForm.currency,
    })
    router.push('/dashboard')
  } catch (err) {
    errorMsg.value = err?.message || '註冊失敗'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="max-w-md mx-auto px-6 py-14 sm:py-20">
    <div class="bg-linen border border-clay rounded-2xl p-6 sm:p-8 shadow-xs space-y-6">
      <div class="flex rounded-lg bg-cream border border-clay p-1 text-xs font-medium">
        <button
          type="button"
          @click="mode = 'login'; errorMsg = ''"
          class="flex-1 py-2 rounded-md transition-colors cursor-pointer"
          :class="mode === 'login' ? 'bg-charcoal text-cream' : 'text-warm-gray hover:text-charcoal'"
        >
          店家登入
        </button>
        <button
          type="button"
          @click="mode = 'register'; errorMsg = ''"
          class="flex-1 py-2 rounded-md transition-colors cursor-pointer"
          :class="mode === 'register' ? 'bg-charcoal text-cream' : 'text-warm-gray hover:text-charcoal'"
        >
          免費註冊開店
        </button>
      </div>

      <p v-if="errorMsg" class="text-xs text-rose bg-rose/10 border border-rose/30 rounded-lg px-3.5 py-2.5">
        {{ errorMsg }}
      </p>

      <!-- Login Form -->
      <form v-if="mode === 'login'" @submit.prevent="submitLogin" class="space-y-4 text-xs">
        <div class="space-y-1.5">
          <label class="text-warm-gray block">電子信箱</label>
          <input
            v-model="loginForm.email"
            type="email"
            required
            autocomplete="email"
            placeholder="studio@example.com"
            class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>

        <div class="space-y-1.5">
          <label class="text-warm-gray block">密碼</label>
          <input
            v-model="loginForm.password"
            type="password"
            required
            autocomplete="current-password"
            class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>

        <button
          type="submit"
          :disabled="busy"
          class="w-full py-3 rounded-lg bg-terracotta text-cream hover:bg-copper transition-colors font-medium tracking-wide cursor-pointer disabled:opacity-50"
        >
          {{ busy ? '登入中…' : '登入管理後台' }}
        </button>
      </form>

      <!-- Register Form -->
      <form v-else @submit.prevent="submitRegister" class="space-y-4 text-xs">
        <div class="space-y-1.5">
          <label class="text-warm-gray block">商店名稱</label>
          <input
            v-model="regForm.shop_name"
            type="text"
            required
            placeholder="例：森木 3D 工藝所"
            class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>

        <div class="space-y-1.5">
          <label class="text-warm-gray block">專屬賣場代號（英數與連字號）</label>
          <input
            v-model="regForm.shop_slug"
            type="text"
            required
            minlength="3"
            maxlength="48"
            placeholder="例：moriki-3d"
            class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal font-mono focus:outline-none focus:border-terracotta"
          />
          <p class="text-[11px] text-light-gray font-mono">
            賣場網址：/s/{{ cleanSlugPreview || 'your-shop' }}
          </p>
        </div>

        <div class="grid grid-cols-2 gap-3">
          <div class="space-y-1.5">
            <label class="text-warm-gray block">營運地區</label>
            <select
              v-model="regForm.region"
              @change="onRegionChange"
              class="w-full border border-clay rounded-lg px-3 py-2.5 bg-cream text-charcoal"
            >
              <option value="TW">台灣 (7-11 / 綠界)</option>
              <option value="GLOBAL">國際 (地址宅配)</option>
            </select>
          </div>
          <div class="space-y-1.5">
            <label class="text-warm-gray block">結算幣別</label>
            <select
              v-model="regForm.currency"
              class="w-full border border-clay rounded-lg px-3 py-2.5 bg-cream text-charcoal font-mono"
            >
              <option value="TWD">TWD (NT$)</option>
              <option value="USD">USD ($)</option>
              <option value="EUR">EUR (€)</option>
              <option value="JPY">JPY (¥)</option>
            </select>
          </div>
        </div>

        <div class="space-y-1.5">
          <label class="text-warm-gray block">管理員電子信箱</label>
          <input
            v-model="regForm.email"
            type="email"
            required
            autocomplete="email"
            placeholder="owner@example.com"
            class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>

        <div class="space-y-1.5">
          <label class="text-warm-gray block">密碼（至少 8 碼）</label>
          <input
            v-model="regForm.password"
            type="password"
            required
            minlength="8"
            autocomplete="new-password"
            class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>

        <button
          type="submit"
          :disabled="busy"
          class="w-full py-3 rounded-lg bg-terracotta text-cream hover:bg-copper transition-colors font-medium tracking-wide cursor-pointer disabled:opacity-50"
        >
          {{ busy ? '建立商店中…' : '建立免費 3D 代印賣場' }}
        </button>
      </form>
    </div>
  </div>
</template>
