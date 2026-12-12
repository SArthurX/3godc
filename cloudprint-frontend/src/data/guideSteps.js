/**
 * CloudPrint 前導教學與 /guide 完整教學頁共用的步驟資料
 * 單一資料來源，確保首訪彈窗與完整教學頁的文案、價目與規格始終同步。
 */

export function buildGuideSteps({ pricingInfo, slicerConfig, siteMeta }) {
  const pricePerGram = pricingInfo?.pricePerGram ?? 3
  const minPrintFee = pricingInfo?.minPrintFee ?? 80
  const cvsFee = pricingInfo?.cvsShippingFee ?? 60
  const freeThreshold = Number(pricingInfo?.freeShippingThreshold || 0)
  const maxMb = Number(siteMeta?.maxUploadSizeMb || 50)
  const material = pricingInfo?.material || slicerConfig?.filamentType || 'PLA 工藝線材'
  const bv = slicerConfig?.buildVolume
  const buildVolumeText = bv ? `${bv.x} × ${bv.y} × ${bv.z} mm` : '依機台成型範圍自動檢核'

  return [
    {
      num: '01',
      key: 'upload',
      eyebrow: 'PREPARE & UPLOAD',
      title: '上傳 3D 模型，或直接貼上 Printables 網址',
      shortTitle: '上傳模型或貼網址',
      summary:
        '拖放 .stl / .3mf 檔案即可開始；不會 3D 建模也沒關係，直接去 Printables 挑選免費模型並貼上頁面網址，就能一鍵匯入。',
      bullets: [
        `支援 .stl 與 .3mf 格式，單次上傳上限 ${maxMb} MB`,
        '同盤最多可放 20 件模型或調整份數，OrcaSlicer 自動排盤',
        '貼上 Printables 公開模型網址即可直接抓檔試算',
      ],
      tip: '剛入門推薦先到 printables.com 搜尋花瓶、收納盒或小擺飾，複製網址貼回首頁就能馬上體驗報價！',
    },
    {
      num: '02',
      key: 'preview',
      eyebrow: '3D PREVIEW & ADJUST',
      title: '線上 3D 檢視，自由縮放與切換擺放方向',
      shortTitle: '預覽縮放與擺放',
      summary:
        '下單前就能在網頁旋轉檢視模型外觀與真實 G-code 切片路徑，並即時微調大小與貼床方向，減少不必要的支撐痕跡。',
      bullets: [
        `目前最大成型範圍：${buildVolumeText}`,
        '右下角支援 10%–200% 縮放，超限時可按「最大可印」一鍵適配',
        '右上角可切換「原始設計」「面積最大貼床」「演算法最少支撐」',
      ],
      tip: '切片完成後會自動切至「切片預覽」，你可以直接看每一層的實際走線與支撐位置。',
    },
    {
      num: '03',
      key: 'pricing',
      eyebrow: 'INSTANT TRANSPARENT QUOTE',
      title: '自動切片即時報價，免加 LINE 等回覆',
      shortTitle: '即時透明報價',
      summary:
        '系統會以 OrcaSlicer 雲端切片引擎計算實際耗材克重（含必要支撐），幾秒內算出明確總價，價格完全公開透明。',
      bullets: [
        `目前線材：${material}，耗材計價 NT$ ${pricePerGram} / g`,
        `最低起印費 NT$ ${minPrintFee} / 件（材料費取起印費與克重計價較高者）`,
        freeThreshold > 0
          ? `7-11 店到店運費 NT$ ${cvsFee}，材料費滿 NT$ ${freeThreshold} 免運`
          : `統一 7-11 超商純取貨，運費 NT$ ${cvsFee}`,
      ],
      tip: '公式：材料費 = max(起印費, ⌈克重 × 單價⌉)，確認滿意再下單，試算完全免費。',
    },
    {
      num: '04',
      key: 'track',
      eyebrow: 'CHECKOUT & LIVE MONITOR',
      title: '選 7-11 門市刷卡下單，全程看即時影像',
      shortTitle: '下單與即時監看',
      summary:
        '線上挑選取貨的 7-11 門市並完成綠界刷卡，作品進入列印後，就能透過訂單頁像看陶瓷入窯一樣即時監看進度。',
      bullets: [
        '綠界 ECPay 線上刷卡＋電子地圖直選 7-11 純取貨門市',
        '訂單進度頁提供即時影像畫面、機台溫度與完成百分比',
        '列印完成自動寄發通知，並附贈專屬列印縮時攝影影片',
      ],
      tip: '結帳完成後記得收藏訂單編號或保留通知信，隨時可從導覽列「訂單查詢」回來監看進度。',
    },
  ]
}

export const GUIDE_CRAFT_NOTES = [
  {
    title: '沒學過 3D 建模也能印嗎？',
    body: '可以！推薦到 Printables（printables.com）搜尋喜歡的免費設計，確認授權允許代印後，直接複製該網頁連結貼回 CloudPrint 首頁即可匯入報價。',
  },
  {
    title: '成品表面會有紋路嗎？',
    body: 'FDM 屬於逐層堆疊成型工藝，成品表面具有細緻自然層紋與微小接縫線，一般尺寸公差約 ±0.2 mm 至 ±0.5%，這也是 3D 列印特有的手作質感。',
  },
  {
    title: 'PLA 材質日常使用要注意什麼？',
    body: 'PLA 熱變形溫度約 50°C–55°C，請避開夏日密閉車廂、洗碗機或盛裝熱飲；成品亦未經食品容器或醫療器材認證，適合擺飾、花器與日常收納小物。',
  },
  {
    title: '模型太大印不下怎麼辦？',
    body: '上傳後若提示超出成型範圍，可先點右下角縮放卡片的「最大可印」等比縮小；若是大型作品，建議拆分成多個部件分次列印後再行組裝。',
  },
]
