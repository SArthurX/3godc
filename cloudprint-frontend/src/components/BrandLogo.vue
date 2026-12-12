<template>
  <svg
    aria-hidden="true"
    viewBox="0 0 64 64"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
  >
    <!-- 中國風古典雙卷祥雲（環繞雲臺與龍門架四周） -->
    <!-- 1. 左上古典雙卷祥雲 -->
    <path
      d="M4.5 18.2H21.2C23.5 18.2 24.8 16.5 24.5 14.5C24.2 12.6 22.4 11.4 20.5 11.8C19.8 9.2 17.2 7.8 14.6 8.5C12.2 9.2 11 11.4 11.5 13.5C9.5 13.2 7.8 14.5 7.8 16.2C7.8 17.3 8.6 18.2 9.8 18.2"
      stroke="currentColor"
      stroke-width="1.75"
      stroke-linecap="round"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.05"
      opacity="0.86"
    />
    <path
      d="M14.2 13.6C15.5 14.4 17.1 13.7 17.2 12.3C17.3 11.2 16.2 10.6 15.3 11.1"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
      opacity="0.86"
    />
    <path d="M4.5 21H14.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.45" />

    <!-- 2. 右側古典祥雲 -->
    <path
      d="M59.5 24.8H46.8C44.8 24.8 43.6 23.3 43.9 21.5C44.2 19.8 45.8 18.8 47.4 19.2C48.1 16.9 50.4 15.7 52.7 16.3C54.8 16.9 55.9 18.9 55.4 20.8C57.1 20.6 58.6 21.8 58.5 23.3"
      stroke="currentColor"
      stroke-width="1.7"
      stroke-linecap="round"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.05"
      opacity="0.82"
    />
    <path
      d="M53.1 20.8C51.9 21.5 50.5 20.9 50.4 19.7C50.3 18.8 51.2 18.2 52 18.6"
      stroke="currentColor"
      stroke-width="1.45"
      stroke-linecap="round"
      opacity="0.82"
    />
    <path d="M50.5 27.3H59.2" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" opacity="0.42" />

    <!-- 3. 左下繞雲臺流雲 -->
    <path
      d="M3.8 36H14C15.5 36 16.4 34.8 16.2 33.4C16 32.1 14.7 31.3 13.4 31.6C12.9 30 11.2 29.2 9.6 29.7C8.1 30.2 7.5 31.7 8 33C8.5 33.9 9.7 34.1 10.5 33.5C11.1 33 11 32.2 10.4 31.9"
      stroke="currentColor"
      stroke-width="1.6"
      stroke-linecap="round"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.04"
      opacity="0.72"
    />
    <path d="M5.5 38.4H11.5" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" opacity="0.38" />

    <!-- 4. 右下陶土點綴小祥雲 -->
    <path
      d="M60 36.8H51.4C49.9 36.8 49 35.7 49.2 34.3C49.4 33 50.7 32.2 52 32.5C52.6 31.2 54.2 30.6 55.6 31.2C56.8 31.8 57.1 33.2 56.4 34.2C55.9 34.9 54.9 35 54.3 34.5"
      class="stroke-terracotta"
      stroke-width="1.55"
      stroke-linecap="round"
      stroke-linejoin="round"
      opacity="0.68"
    />

    <!-- 底部 30° 等角 3D 列印平臺（線條＋立體側面厚度） -->
    <polygon points="32,54 54,44 54,47.6 32,57.6" fill="currentColor" fill-opacity="0.11" />
    <path
      d="M10 44V47.6L32 57.6L54 47.6V44"
      stroke="currentColor"
      stroke-width="1.9"
      stroke-linejoin="round"
    />
    <line x1="32" y1="54" x2="32" y2="57.6" stroke="currentColor" stroke-width="1.45" opacity="0.55" />
    <polygon
      points="32,34 54,44 32,54 10,44"
      stroke="currentColor"
      stroke-width="2"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.04"
    />

    <!-- 後側右立柱 -->
    <path
      d="M44 37.5V12.5"
      stroke="currentColor"
      stroke-width="2.25"
      stroke-linecap="round"
    />

    <!-- 中央懸浮陶土原子（三軌道＋原子核） -->
    <ellipse
      cx="32"
      cy="40.5"
      rx="8.4"
      ry="3.1"
      transform="rotate(-24 32 40.5)"
      class="stroke-terracotta"
      stroke-width="1.6"
    />
    <ellipse
      cx="32"
      cy="40.5"
      rx="8.4"
      ry="3.1"
      transform="rotate(36 32 40.5)"
      class="stroke-terracotta"
      stroke-width="1.6"
    />
    <ellipse
      cx="32"
      cy="40.5"
      rx="8.4"
      ry="3.1"
      transform="rotate(94 32 40.5)"
      class="stroke-terracotta"
      stroke-width="1.6"
    />
    <circle cx="32" cy="40.5" r="2.15" class="fill-terracotta" />

    <!-- 前側左立柱與斜向等角龍門橫樑 -->
    <path
      d="M20 48.5V23.5L44 12.5"
      stroke="currentColor"
      stroke-width="2.3"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <!-- X 軸導軌 -->
    <line x1="20" y1="28.6" x2="44" y2="17.6" stroke="currentColor" stroke-width="1.35" opacity="0.38" />

    <!-- 陶土等角噴頭 -->
    <path
      d="M29.2 21.8L34.8 19.2V24.2L32 28.4L29.2 26.6V21.8Z"
      class="fill-terracotta"
    />
  </svg>
</template>
