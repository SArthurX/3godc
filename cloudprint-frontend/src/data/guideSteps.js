/**
 * CloudPrint 前導教學與 /guide 完整教學頁共用的步驟資料
 * 單一資料來源，確保首訪彈窗與完整教學頁的文案、價目與規格始終同步。
 */
import { t as defaultT } from '../composables/useI18n.js'
import { formatPricePerMinute } from '../composables/useSiteConfig.js'

export function buildGuideSteps({ pricingInfo, slicerConfig, siteMeta, availableMaterials, t = defaultT } = {}) {
  const pricePerGram = pricingInfo?.pricePerGram ?? 3
  const pricePerHour = Math.max(0, Number(pricingInfo?.pricePerHour ?? 0))
  const pricePerMin = formatPricePerMinute(pricePerHour)
  const minPrintFee = pricingInfo?.minPrintFee ?? 80
  const cvsFee = pricingInfo?.cvsShippingFee ?? 60
  const freeThreshold = Number(pricingInfo?.freeShippingThreshold || 0)
  const maxMb = Number(siteMeta?.maxUploadSizeMb || 50)

  const mats = Array.isArray(availableMaterials) ? availableMaterials : []
  let material = ''
  if (mats.length > 1) {
    const types = [...new Set(mats.map((m) => String(m.filamentType || '').trim()).filter(Boolean))]
    material = types.length > 0
      ? t('pricingGuide.multiMaterialBadge', { types: types.join(' / '), count: mats.length })
      : t('pricingGuide.multiColorCount', { count: mats.length })
  } else {
    const rawMat = String(pricingInfo?.material || slicerConfig?.filamentType || t('guide.defaultMaterial')).trim()
    material = rawMat.replace(/\s*@[^）)]+/g, '').trim()
  }

  const bv = slicerConfig?.buildVolume
  const buildVolumeText = bv ? `${bv.x} × ${bv.y} × ${bv.z} mm` : t('guide.defaultBuildVolume')

  return [
    {
      num: '01',
      key: 'upload',
      eyebrow: t('guide.step1Eyebrow'),
      title: t('guide.step1Title'),
      shortTitle: t('guide.step1ShortTitle'),
      summary: t('guide.step1Summary'),
      bullets: [
        t('guide.step1Bullet1', { maxMb }),
        t('guide.step1Bullet2'),
        t('guide.step1Bullet3'),
      ],
      tip: t('guide.step1Tip'),
    },
    {
      num: '02',
      key: 'preview',
      eyebrow: t('guide.step2Eyebrow'),
      title: t('guide.step2Title'),
      shortTitle: t('guide.step2ShortTitle'),
      summary: t('guide.step2Summary'),
      bullets: [
        t('guide.step2Bullet1', { buildVolume: buildVolumeText }),
        t('guide.step2Bullet2'),
        t('guide.step2Bullet3'),
      ],
      tip: t('guide.step2Tip'),
    },
    {
      num: '03',
      key: 'pricing',
      eyebrow: t('guide.step3Eyebrow'),
      title: t('guide.step3Title'),
      shortTitle: t('guide.step3ShortTitle'),
      summary: pricePerHour > 0 ? t('guide.step3SummaryWithTime') : t('guide.step3Summary'),
      bullets: [
        pricePerHour > 0
          ? t('guide.step3Bullet1WithTime', { material, pricePerGram, pricePerMin })
          : t('guide.step3Bullet1', { material, pricePerGram }),
        t('guide.step3Bullet2', { minPrintFee }),
        freeThreshold > 0
          ? t('guide.step3Bullet3Free', { cvsFee, freeThreshold })
          : t('guide.step3Bullet3Flat', { cvsFee }),
      ],
      tip: pricePerHour > 0 ? t('guide.step3TipWithTime') : t('guide.step3Tip'),
    },
    {
      num: '04',
      key: 'track',
      eyebrow: t('guide.step4Eyebrow'),
      title: t('guide.step4Title'),
      shortTitle: t('guide.step4ShortTitle'),
      summary: t('guide.step4Summary'),
      bullets: [
        t('guide.step4Bullet1'),
        t('guide.step4Bullet2'),
        t('guide.step4Bullet3'),
      ],
      tip: t('guide.step4Tip'),
    },
  ]
}

export function buildGuideCraftNotes(t = defaultT) {
  return [
    {
      title: t('guide.note1Title'),
      body: t('guide.note1Body'),
    },
    {
      title: t('guide.note2Title'),
      body: t('guide.note2Body'),
    },
    {
      title: t('guide.note3Title'),
      body: t('guide.note3Body'),
    },
    {
      title: t('guide.note4Title'),
      body: t('guide.note4Body'),
    },
  ]
}

export const getGuideCraftNotes = buildGuideCraftNotes
export const GUIDE_CRAFT_NOTES = buildGuideCraftNotes(defaultT)
