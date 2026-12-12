import { ref } from 'vue'
import { useOnceHint } from './useOnceHint.js'

const onboardingHint = useOnceHint('onboarding_guide')
const isModalOpen = ref(false)
const activeStep = ref(0)
const hasActiveWorkspace = ref(false)

/**
 * 全站共用的前導教學狀態管理
 * - 首訪自動於首頁觸發精簡 4 步彈窗（透過 useOnceHint 持久化，只顯示一次）
 * - 使用者造訪 /guide 完整教學頁後自動標記已讀，返回首頁不再重複彈窗
 * - 追蹤首頁是否已上傳模型，讓導覽列點擊「使用教學」時不打斷工作區狀態
 */
export function useOnboardingGuide() {
  function openModal(stepIndex = 0) {
    activeStep.value = Math.max(0, Math.min(3, Number(stepIndex) || 0))
    isModalOpen.value = true
  }

  function closeModal() {
    isModalOpen.value = false
    onboardingHint.dismiss()
  }

  function markSeen() {
    onboardingHint.dismiss()
  }

  function openIfFirstVisit() {
    if (hasActiveWorkspace.value) return false
    const shouldShow = onboardingHint.showIfFirst()
    if (shouldShow) {
      activeStep.value = 0
      isModalOpen.value = true
    }
    return shouldShow
  }

  function setWorkspaceActive(active) {
    hasActiveWorkspace.value = Boolean(active)
  }

  return {
    isModalOpen,
    activeStep,
    hasActiveWorkspace,
    hasSeen: onboardingHint.hasSeen,
    openModal,
    closeModal,
    markSeen,
    openIfFirstVisit,
    setWorkspaceActive,
  }
}
