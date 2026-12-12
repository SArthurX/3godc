<script setup>
import { ref, reactive, computed, onMounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  fetchAuthConfig,
  fetchMe,
  signInWithGoogle,
  completeOnboarding,
} from '../composables/useAuth.js'

const route = useRoute()
const router = useRouter()

const isRegisterIntent = computed(() => route.name === 'register')
const googleBtnContainer = ref(null)

const loadingConfig = ref(true)
const googleEnabled = ref(false)
const googleClientId = ref('')
const busy = ref(false)
const errorMsg = ref('')

// Step 2: 首次 Google 登入後的 1 步開店引導狀態
const onboardingToken = ref('')
const googleProfile = ref(null)
const shopForm = reactive({
  shop_name: '',
  shop_slug: '',
  region: 'TW',
  currency: 'TWD',
})

const cleanSlugPreview = computed(() =>
  (shopForm.shop_slug || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-|-$/g, '')
)

function onRegionChange() {
  shopForm.currency = shopForm.region === 'GLOBAL' ? 'USD' : 'TWD'
}

let gsiScriptPromise = null
function loadGoogleIdentityScript() {
  if (window.google?.accounts?.id) return Promise.resolve()
  if (gsiScriptPromise) return gsiScriptPromise
  gsiScriptPromise = new Promise((resolve, reject) => {
    const existing = document.querySelector('script[src="https://accounts.google.com/gsi/client"]')
    if (existing) {
      existing.addEventListener('load', () => resolve(), { once: true })
      existing.addEventListener('error', () => reject(new Error('無法載入 Google 登入服務')), { once: true })
      return
    }
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.async = true
    script.defer = true
    script.onload = () => resolve()
    script.onerror = () => reject(new Error('無法載入 Google 登入服務，請檢查網路連線或廣告阻擋器。'))
    document.head.appendChild(script)
  })
  return gsiScriptPromise
}

async function handleGoogleCredential(response) {
  const credential = response?.credential
  if (!credential) {
    errorMsg.value = '未收到 Google 登入憑證，請再試一次。'
    return
  }
  errorMsg.value = ''
  busy.value = true
  try {
    const data = await signInWithGoogle(credential)
    if (!data.needs_onboarding) {
      router.replace('/dashboard')
      return
    }
    onboardingToken.value = data.onboarding_token || ''
    googleProfile.value = data.profile || null
    const suggestedName = data.profile?.display_name ? `${data.profile.display_name} 的 3D 工作室` : ''
    shopForm.shop_name = shopForm.shop_name || suggestedName
    shopForm.shop_slug = shopForm.shop_slug || data.profile?.suggested_slug || ''
  } catch (err) {
    errorMsg.value = err?.message || 'Google 登入失敗，請稍後再試。'
  } finally {
    busy.value = false
  }
}

async function initGoogleButton() {
  if (!googleClientId.value) return
  try {
    await loadGoogleIdentityScript()
    await nextTick()
    if (!googleBtnContainer.value || !window.google?.accounts?.id) return
    window.google.accounts.id.initialize({
      client_id: googleClientId.value,
      callback: handleGoogleCredential,
      auto_select: false,
      cancel_on_tap_outside: true,
    })
    googleBtnContainer.value.innerHTML = ''
    window.google.accounts.id.renderButton(googleBtnContainer.value, {
      type: 'standard',
      theme: 'outline',
      size: 'large',
      shape: 'rectangular',
      text: 'continue_with',
      width: 320,
      locale: 'zh_TW',
    })
  } catch (err) {
    errorMsg.value = err?.message || '初始化 Google 登入按鈕失敗。'
  }
}

async function submitOnboarding() {
  if (!onboardingToken.value) {
    errorMsg.value = '登入憑證已逾時，請重新點擊 Google 登入。'
    return
  }
  errorMsg.value = ''
  busy.value = true
  try {
    await completeOnboarding({
      onboarding_token: onboardingToken.value,
      shop_name: shopForm.shop_name,
      shop_slug: cleanSlugPreview.value,
      region: shopForm.region,
      currency: shopForm.currency,
    })
    router.replace('/dashboard')
  } catch (err) {
    errorMsg.value = err?.message || '建立商店失敗，請檢查輸入資料。'
  } finally {
    busy.value = false
  }
}

function resetOnboarding() {
  onboardingToken.value = ''
  googleProfile.value = null
  errorMsg.value = ''
  nextTick(() => initGoogleButton())
}

onMounted(async () => {
  const loggedIn = await fetchMe()
  if (loggedIn) {
    router.replace('/dashboard')
    return
  }
  const cfg = await fetchAuthConfig()
  googleEnabled.value = cfg.google_enabled
  googleClientId.value = cfg.google_client_id
  loadingConfig.value = false
  if (cfg.google_enabled) {
    await initGoogleButton()
  }
})
</script>

<template>
  <div class="max-w-md mx-auto px-6 py-14 sm:py-20">
    <div class="bg-linen border border-clay rounded-2xl p-6 sm:p-8 shadow-xs space-y-6">
      <!-- Step 1: Google Sign-In -->
      <template v-if="!onboardingToken">
        <div class="text-center space-y-2">
          <p class="text-[11px] tracking-[0.22em] uppercase text-terracotta font-medium">
            Google Account
          </p>
          <h1 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium">
            {{ isRegisterIntent ? '免費開啟你的 3D 代印賣場' : '店家登入 / 免費開店' }}
          </h1>
          <p class="text-xs text-warm-gray leading-relaxed">
            直接使用 Google 帳號安全登入，免記密碼、免收驗證信。<br />
            首次登入只需 30 秒設定店名即可擁有專屬賣場。
          </p>
        </div>

        <p v-if="errorMsg" class="text-xs text-rose bg-rose/10 border border-rose/30 rounded-lg px-3.5 py-2.5">
          {{ errorMsg }}
        </p>

        <div v-if="loadingConfig" class="py-8 text-center text-xs text-warm-gray">
          正在載入 Google 登入服務…
        </div>

        <div v-else-if="googleEnabled" class="space-y-4">
          <div class="flex justify-center min-h-[44px]">
            <div ref="googleBtnContainer" :class="busy ? 'opacity-50 pointer-events-none' : ''"></div>
          </div>
          <p v-if="busy" class="text-center text-xs text-warm-gray animate-pulse">
            正在驗證 Google 帳號…
          </p>
          <div class="pt-3 border-t border-clay/50 text-[11px] text-light-gray text-center space-y-1">
            <p>我們僅讀取您的 Google 信箱、姓名與頭像以建立商店管理身分</p>
            <p>不會存取您的 Google 雲端硬碟或任何其他資料</p>
          </div>
        </div>

        <div v-else class="rounded-xl bg-cream border border-clay p-4 text-xs text-warm-gray space-y-2">
          <p class="font-medium text-charcoal">尚未設定 Google OAuth Client ID</p>
          <p class="leading-relaxed">
            請於後端環境變數填入 <code class="px-1.5 py-0.5 rounded bg-linen border border-clay text-charcoal">GOOGLE_CLIENT_ID</code> 後重啟服務，即可啟用 Google 一鍵登入。
          </p>
        </div>
      </template>

      <!-- Step 2: First-time Google User Shop Onboarding -->
      <template v-else>
        <div class="space-y-3">
          <div class="flex items-center gap-3 p-3 rounded-xl bg-cream border border-clay/70">
            <img
              v-if="googleProfile?.avatar_url"
              :src="googleProfile.avatar_url"
              alt="Google Avatar"
              class="w-10 h-10 rounded-full border border-clay shrink-0"
              referrerpolicy="no-referrer"
            />
            <div class="min-w-0 flex-1">
              <p class="text-xs font-medium text-charcoal truncate">
                {{ googleProfile?.display_name || '新店家' }}
              </p>
              <p class="text-[11px] text-warm-gray truncate">
                {{ googleProfile?.email }}
              </p>
            </div>
            <button
              type="button"
              @click="resetOnboarding"
              class="text-[11px] text-warm-gray hover:text-charcoal underline shrink-0 cursor-pointer"
            >
              切換帳號
            </button>
          </div>

          <div>
            <h1 class="font-heading text-2xl text-charcoal font-medium">最後一步：建立你的賣場</h1>
            <p class="text-xs text-warm-gray mt-1">
              免費方案立即享有專屬網址與演算法即時估價，之後隨時可在後台升級。
            </p>
          </div>
        </div>

        <p v-if="errorMsg" class="text-xs text-rose bg-rose/10 border border-rose/30 rounded-lg px-3.5 py-2.5">
          {{ errorMsg }}
        </p>

        <form @submit.prevent="submitOnboarding" class="space-y-4 text-xs">
          <div class="space-y-1.5">
            <label class="text-warm-gray block">商店名稱</label>
            <input
              v-model="shopForm.shop_name"
              type="text"
              required
              minlength="2"
              maxlength="120"
              placeholder="例：森木 3D 工藝所"
              class="w-full border border-clay rounded-lg px-3.5 py-2.5 bg-cream text-charcoal focus:outline-none focus:border-terracotta"
            />
          </div>

          <div class="space-y-1.5">
            <label class="text-warm-gray block">專屬賣場代號（英數與連字號）</label>
            <input
              v-model="shopForm.shop_slug"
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
                v-model="shopForm.region"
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
                v-model="shopForm.currency"
                class="w-full border border-clay rounded-lg px-3 py-2.5 bg-cream text-charcoal font-mono"
              >
                <option value="TWD">TWD (NT$)</option>
                <option value="USD">USD ($)</option>
                <option value="EUR">EUR (€)</option>
                <option value="JPY">JPY (¥)</option>
              </select>
            </div>
          </div>

          <button
            type="submit"
            :disabled="busy"
            class="w-full py-3 rounded-lg bg-terracotta text-cream hover:bg-copper transition-colors font-medium tracking-wide cursor-pointer disabled:opacity-50"
          >
            {{ busy ? '建立商店中…' : '完成並開啟 3D 代印賣場' }}
          </button>
        </form>
      </template>
    </div>
  </div>
</template>
