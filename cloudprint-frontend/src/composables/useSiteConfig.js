import { reactive } from 'vue'

// ── 價目表設定（與切片報價引擎同步） ──
export const pricingInfo = reactive({
  pricePerGram: 3,                     // 每克單價 (NT$/g)
  minPrintFee: 80,                     // 最低起印費 (NT$)
  shippingFee: 60,                     // 超商運費 (NT$)
  material: 'PLA 工藝線材',            // 使用線材
})

// ── 聯絡資訊（電話與信箱支援 Vite 建置變數與 Cloudflare 後台 Runtime 變數，服務時間與地點可直接於此修改） ──
export const contactInfo = reactive({
  email: import.meta.env.VITE_CONTACT_EMAIL || '',
  phone: import.meta.env.VITE_CONTACT_PHONE || '',
  hours: '週一至週五 10:00 – 18:00',   // 服務時間
  location: '台灣・台北市',             // 工作室地點
})

let fetched = false

export async function loadSiteConfig() {
  if (fetched) return
  fetched = true
  try {
    const resp = await fetch('/api/v1/site-config')
    if (!resp.ok) return
    const data = await resp.json()
    if (data.email) contactInfo.email = data.email
    if (data.phone) contactInfo.phone = data.phone
  } catch (_) {}
}

