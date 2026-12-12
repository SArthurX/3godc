<script setup>
import { onMounted } from 'vue'
import { contactInfo, loadSiteConfig } from '../composables/useSiteConfig.js'

onMounted(() => {
  loadSiteConfig()
})

// ── 免責聲明條款（可依需求自行增修） ──
const disclaimers = [
  {
    title: '一、智慧財產權與模型授權',
    body: '委託人上傳之 3D 模型檔案（.STL / .3MF）或透過第三方平台（如 Printables）匯入之模型，須確保已具備合法使用權、著作權，或該模型之開源授權允許商業代印，抑或已取得原作者同意。本工作室僅提供「設備代工列印服務」，不對委託檔案進行實質權利審查；若涉及侵權或法律爭議，相關責任概由委託人自行承擔。',
  },
  {
    title: '二、FDM 3D 列印工藝特性與公差',
    body: '熱熔堆積（FDM）為逐層堆疊成型工藝，成品表面具有自然層紋、接縫線（Z-Seam）及移除支撐材後之微小接觸痕跡，均屬正常物理現象。一般尺寸公差約為 ±0.2 mm 至 ±0.5%；極薄壁、微小細節或特殊懸空結構可能因材料收縮產生些微形變，恕無法保證與工業射出成型具備同等表面精度或結構強度。',
  },
  {
    title: '三、材質耐溫與使用安全限制',
    body: '預設 PLA 工藝線材之熱變形溫度約為 50°C–55°C，請勿將成品置於高溫環境（如夏日密閉車廂、洗碗機、烘碗機或盛裝熱飲），以免軟化變形。列印成品未經食品容器或醫療器材認證，請勿直接接觸未包裝食品、用於承重結構或影響人身安全之零件；因不當使用所生之損害，本工作室概不負責。',
  },
  {
    title: '四、違禁品拒印原則',
    body: '嚴禁委託列印槍砲彈藥零件、管制刀械、危險物品、開鎖工具或違反法令與善良風俗之物件。本工作室保有審視並無條件取消訂單、拒絕列印之權利。',
  },
  {
    title: '五、客製化代印與退換貨須知',
    body: '3D 代印服務屬「依消費者要求所為之客製化給付」，進入排程列印後恕無法取消或變更檔案。除商品於運送途中嚴重毀損或與委託檔案明顯不符外，恕不適用七日無條件退貨；收到商品若有異常，請於取貨後三日內聯繫客服協助處理。',
  },
  {
    title: '六、建模結構風險與列印失敗處理原則',
    body: '列印失敗多數源於模型本身之建模問題（例如懸空結構缺乏足夠支撐、壁厚過薄、接觸底面積過小或重心不穩等結構問題）；若有大型物件需求，建議可拆分為多個部件分次列印後再行組裝，以提升成型成功率。若因模型結構或支撐問題導致列印失敗，因機台工時與線材皆已實際耗損，恕不退還任何費用，我們仍會將列印失敗之成品妥善包裝並完成出貨。',
  },
]
</script>

<template>
  <section class="max-w-4xl mx-auto px-6 py-12 lg:py-16 animate-fade-in">
    <!-- Page Heading -->
    <div class="mb-10">
      <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-3">Contact &amp; Disclaimer</p>
      <h1 class="font-heading text-3xl md:text-4xl text-charcoal font-medium tracking-wide">
        聯絡我們
      </h1>
      <p class="mt-2 text-sm text-warm-gray leading-relaxed">
        如有客製列印諮詢、特殊尺寸需求或訂單疑問，歡迎透過以下方式與我們聯繫。
      </p>
    </div>

    <!-- ── 聯絡資訊 Card ────────────────────────── -->
    <div class="rounded-xl border border-clay bg-cream/80 p-6 sm:p-8 mb-8">
      <div class="flex items-center justify-between border-b border-clay/60 pb-4 mb-6">
        <div>
          <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">CONTACT INFO</span>
          <h2 class="font-heading text-xl text-charcoal font-medium">聯絡資訊</h2>
        </div>
      </div>

      <address class="not-italic">
        <dl
          class="grid grid-cols-1 gap-x-8 gap-y-5 text-sm"
          :class="contactInfo.phone ? 'sm:grid-cols-2' : 'sm:grid-cols-3'"
        >
          <div>
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">電子信箱 Email</dt>
            <dd class="text-charcoal font-medium">
              <a
                v-if="contactInfo.email"
                :href="`mailto:${contactInfo.email}`"
                class="hover:text-terracotta transition-colors underline underline-offset-4"
              >
                {{ contactInfo.email }}
              </a>
              <span v-else class="text-warm-gray">—</span>
            </dd>
          </div>

          <div v-if="contactInfo.phone">
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">聯絡電話 Phone</dt>
            <dd class="text-charcoal font-medium">
              <a
                :href="`tel:${contactInfo.phone}`"
                class="hover:text-terracotta transition-colors underline underline-offset-4"
              >
                {{ contactInfo.phone }}
              </a>
            </dd>
          </div>

          <div>
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">服務時間 Hours</dt>
            <dd class="text-charcoal font-medium">{{ contactInfo.hours || '—' }}</dd>
          </div>

          <div>
            <dt class="text-xs tracking-[0.15em] uppercase text-light-gray mb-1">工作室地點 Studio</dt>
            <dd class="text-charcoal font-medium">{{ contactInfo.location || '—' }}</dd>
          </div>
        </dl>
      </address>
    </div>

    <!-- ── 免責聲明 Card ────────────────────────── -->
    <div class="rounded-xl border border-clay bg-linen/50 p-6 sm:p-8">
      <div class="border-b border-clay/60 pb-4 mb-6">
        <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray block mb-0.5">DISCLAIMER &amp; TERMS</span>
        <h2 class="font-heading text-xl text-charcoal font-medium">代印服務免責聲明</h2>
      </div>

      <ol class="space-y-5">
        <li v-for="item in disclaimers" :key="item.title" class="text-sm leading-relaxed">
          <h3 class="font-medium text-charcoal mb-1">{{ item.title }}</h3>
          <p class="text-warm-gray text-xs sm:text-sm leading-relaxed">{{ item.body }}</p>
        </li>
      </ol>
    </div>
  </section>
</template>
