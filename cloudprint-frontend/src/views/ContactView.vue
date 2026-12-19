<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { contactInfo, loadSiteConfig } from '../composables/useSiteConfig.js'
import { useI18n } from '../composables/useI18n.js'

const { t, formatApiError, localizeSiteText } = useI18n()

onMounted(() => {
  loadSiteConfig()
})

// ── 線上留言表單狀態 ──
const form = reactive({
  name: '',
  email: '',
  subject: '',
  message: '',
  website: '', // honeypot
})
const submitting = ref(false)
const submitSuccess = ref(false)
const submitError = ref('')

function resetForm() {
  form.name = ''
  form.email = ''
  form.subject = ''
  form.message = ''
  form.website = ''
  submitSuccess.value = false
  submitError.value = ''
}

async function submitContactForm() {
  submitError.value = ''
  const name = form.name.trim()
  const email = form.email.trim()
  const subject = form.subject.trim()
  const message = form.message.trim()

  if (!name) {
    submitError.value = t('contact.errNameRequired')
    return
  }
  if (!email) {
    submitError.value = t('contact.errEmailRequired')
    return
  }
  if (message.length < 5) {
    submitError.value = t('contact.errMessageTooShort')
    return
  }

  submitting.value = true
  try {
    const resp = await fetch('/api/v1/contact', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CloudPrint-Client': '1',
      },
      body: JSON.stringify({
        name,
        email,
        subject,
        message,
        website: form.website,
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      const detailText = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail
      submitError.value = data.code
        ? formatApiError(data.code, detailText)
        : (detailText || t('contact.errSubmitFailed'))
      return
    }
    submitSuccess.value = true
    form.name = ''
    form.email = ''
    form.subject = ''
    form.message = ''
    form.website = ''
  } catch (_) {
    submitError.value = t('errors.NETWORK_ERROR')
  } finally {
    submitting.value = false
  }
}

// ── 免責聲明條款（可依需求自行增修） ──
const disclaimers = computed(() => [
  {
    key: 'ip',
    title: t('contact.disclaimer1Title'),
    body: t('contact.disclaimer1Body'),
  },
  {
    key: 'fdm',
    title: t('contact.disclaimer2Title'),
    body: t('contact.disclaimer2Body'),
  },
  {
    key: 'safety',
    title: t('contact.disclaimer3Title'),
    body: t('contact.disclaimer3Body'),
  },
  {
    key: 'prohibited',
    title: t('contact.disclaimer4Title'),
    body: t('contact.disclaimer4Body'),
  },
  {
    key: 'custom',
    title: t('contact.disclaimer5Title'),
    body: t('contact.disclaimer5Body'),
  },
  {
    key: 'defects',
    title: t('contact.disclaimer6Title'),
    body: t('contact.disclaimer6Body'),
  },
])
</script>

<template>
  <section class="max-w-4xl mx-auto px-4 sm:px-6 py-8 lg:py-16 animate-fade-in">
    <!-- Page Heading -->
    <div class="mb-10">
      <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-3">{{ t('contact.eyebrow') }}</p>
      <h1 class="font-heading text-3xl md:text-4xl text-charcoal font-medium tracking-wide">
        {{ t('contact.title') }}
      </h1>
      <p class="mt-2 text-sm text-warm-gray leading-relaxed">
        {{ t('contact.subtitle') }}
      </p>
    </div>

    <!-- ── 聯絡資訊 Card ────────────────────────── -->
    <div class="rounded-xl border border-clay bg-cream/80 p-5 sm:p-8 mb-8">
      <div class="flex items-center justify-between border-b border-clay/60 pb-4 mb-6">
        <div>
          <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">{{ t('contact.infoEyebrow') }}</span>
          <h2 class="font-heading text-xl text-charcoal font-medium">{{ t('contact.infoTitle') }}</h2>
        </div>
      </div>

      <address class="not-italic">
        <dl
          class="grid grid-cols-1 gap-x-8 gap-y-5 text-sm"
          :class="contactInfo.lineUrl ? 'sm:grid-cols-2' : 'sm:grid-cols-3'"
        >
          <div class="min-w-0">
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">{{ t('contact.labelEmail') }}</dt>
            <dd class="text-charcoal font-medium">
              <a
                v-if="contactInfo.email"
                :href="`mailto:${contactInfo.email}`"
                class="hover:text-terracotta transition-colors underline underline-offset-4 break-all"
              >
                {{ contactInfo.email }}
              </a>
              <span v-else class="text-warm-gray">—</span>
            </dd>
          </div>

          <div v-if="contactInfo.lineUrl">
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">{{ t('contact.labelLine') }}</dt>
            <dd class="text-charcoal font-medium">
              <a
                :href="contactInfo.lineUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="inline-flex items-center gap-1.5 hover:text-terracotta transition-colors underline underline-offset-4"
              >
                <span class="w-2 h-2 rounded-full bg-[#06C755] shrink-0" aria-hidden="true"></span>
                <span>{{ t('contact.addLineLink') }}</span>
              </a>
            </dd>
          </div>

          <div>
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">{{ t('contact.labelHours') }}</dt>
            <dd class="text-charcoal font-medium">{{ localizeSiteText(contactInfo.hours) || '—' }}</dd>
          </div>

          <div>
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">{{ t('contact.labelStudio') }}</dt>
            <dd class="text-charcoal font-medium">{{ localizeSiteText(contactInfo.location) || '—' }}</dd>
          </div>
        </dl>
      </address>
    </div>

    <!-- ── 線上留言給工作室 Card ─────────────────── -->
    <div class="rounded-xl border border-clay bg-cream/80 p-5 sm:p-8 mb-8">
      <div class="border-b border-clay/60 pb-4 mb-6">
        <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">{{ t('contact.formEyebrow') }}</span>
        <h2 class="font-heading text-xl text-charcoal font-medium">{{ t('contact.formTitle') }}</h2>
        <p class="mt-1 text-xs text-warm-gray">
          {{ t('contact.formSubtitle') }}
        </p>
      </div>

      <!-- 成功送出確認橫幅 -->
      <div
        v-if="submitSuccess"
        class="rounded-lg border border-sage/40 bg-sage/15 p-5 text-sm text-charcoal space-y-3 animate-fade-in"
        role="status"
      >
        <div class="flex items-start gap-2.5">
          <svg class="w-5 h-5 text-sage shrink-0 mt-0.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l6 6 9-13.5" />
          </svg>
          <div>
            <p class="font-medium text-charcoal">{{ t('contact.successTitle') }}</p>
            <p class="text-xs text-warm-gray mt-1 leading-relaxed">
              {{ t('contact.successDesc') }}
            </p>
          </div>
        </div>
        <button
          type="button"
          @click="resetForm"
          class="inline-flex items-center px-3.5 py-1.5 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal transition-colors cursor-pointer"
        >
          {{ t('contact.sendAnotherBtn') }}
        </button>
      </div>

      <form v-else @submit.prevent="submitContactForm" class="space-y-4">
        <!-- Honeypot -->
        <input
          v-model="form.website"
          type="text"
          name="website"
          tabindex="-1"
          autocomplete="off"
          aria-hidden="true"
          class="hidden"
        />

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label for="contact-name" class="block text-xs tracking-[0.12em] uppercase text-warm-gray mb-1.5">
              {{ t('contact.fieldName') }} <span class="text-terracotta">*</span>
            </label>
            <input
              id="contact-name"
              v-model="form.name"
              type="text"
              required
              maxlength="64"
              :placeholder="t('contact.fieldNamePlaceholder')"
              class="w-full border border-clay rounded px-3.5 py-2.5 bg-cream text-charcoal placeholder-light-gray text-sm focus:outline-none focus:border-terracotta transition-colors"
            />
          </div>

          <div>
            <label for="contact-email" class="block text-xs tracking-[0.12em] uppercase text-warm-gray mb-1.5">
              {{ t('contact.fieldEmail') }} <span class="text-terracotta">*</span>
            </label>
            <input
              id="contact-email"
              v-model="form.email"
              type="email"
              required
              maxlength="128"
              :placeholder="t('contact.fieldEmailPlaceholder')"
              class="w-full border border-clay rounded px-3.5 py-2.5 bg-cream text-charcoal placeholder-light-gray text-sm focus:outline-none focus:border-terracotta transition-colors"
            />
          </div>
        </div>

        <div>
          <label for="contact-subject" class="block text-xs tracking-[0.12em] uppercase text-warm-gray mb-1.5">
            {{ t('contact.fieldSubject') }}
          </label>
          <input
            id="contact-subject"
            v-model="form.subject"
            type="text"
            maxlength="120"
            :placeholder="t('contact.fieldSubjectPlaceholder')"
            class="w-full border border-clay rounded px-3.5 py-2.5 bg-cream text-charcoal placeholder-light-gray text-sm focus:outline-none focus:border-terracotta transition-colors"
          />
        </div>

        <div>
          <label for="contact-message" class="block text-xs tracking-[0.12em] uppercase text-warm-gray mb-1.5">
            {{ t('contact.fieldMessage') }} <span class="text-terracotta">*</span>
          </label>
          <textarea
            id="contact-message"
            v-model="form.message"
            rows="4"
            required
            minlength="5"
            maxlength="2000"
            :placeholder="t('contact.fieldMessagePlaceholder')"
            class="w-full border border-clay rounded px-3.5 py-2.5 bg-cream text-charcoal placeholder-light-gray text-sm focus:outline-none focus:border-terracotta transition-colors resize-y"
          ></textarea>
        </div>

        <!-- 錯誤提示橫幅 -->
        <div
          v-if="submitError"
          class="rounded-lg border border-rose/30 bg-rose/10 px-4 py-3 text-xs text-rose"
          role="alert"
        >
          {{ submitError }}
        </div>

        <div class="pt-1 flex justify-end">
          <button
            type="submit"
            :disabled="submitting"
            class="w-full sm:w-auto bg-terracotta text-cream hover:bg-copper disabled:opacity-60 disabled:cursor-not-allowed rounded px-6 py-3 text-xs sm:text-sm tracking-[0.1em] uppercase font-body transition-colors duration-200 cursor-pointer shadow-xs"
          >
            {{ submitting ? t('contact.submittingBtn') : t('contact.submitBtn') }}
          </button>
        </div>
      </form>
    </div>

    <!-- ── 免責聲明 Card ────────────────────────── -->
    <div class="rounded-xl border border-clay bg-linen/50 p-5 sm:p-8">
      <div class="border-b border-clay/60 pb-4 mb-6">
        <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">{{ t('contact.disclaimerEyebrow') }}</span>
        <h2 class="font-heading text-xl text-charcoal font-medium">{{ t('contact.disclaimerTitle') }}</h2>
      </div>

      <ol class="space-y-5">
        <li v-for="item in disclaimers" :key="item.key" class="text-sm leading-relaxed">
          <h3 class="font-medium text-charcoal mb-1">{{ item.title }}</h3>
          <p class="text-warm-gray text-xs sm:text-sm leading-relaxed">{{ item.body }}</p>
        </li>
      </ol>
    </div>
  </section>
</template>
