<template>
  <svg
    aria-hidden="true"
    viewBox="0 0 64 64"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
  >
    <!-- 多片飄浮線條雲朵（圍繞雲臺與龍門架四周） -->
    <path
      d="M8.5 18.2H18.4C20.2 18.2 21.5 16.9 21.5 15.2C21.5 13.7 20.4 12.5 19 12.3C18.4 10.4 16.6 9 14.4 9C12.5 9 10.8 10.1 10.1 11.7C9.7 11.6 9.3 11.5 8.9 11.5C6.9 11.5 5.4 13 5.4 14.9C5.4 16.7 6.8 18.2 8.5 18.2Z"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.04"
      opacity="0.82"
    />
    <path
      d="M47.8 25.5H56.6C58.2 25.5 59.4 24.3 59.4 22.8C59.4 21.5 58.4 20.4 57.1 20.2C56.6 18.6 55 17.5 53.2 17.5C51.5 17.5 50.1 18.4 49.5 19.8C49.2 19.7 48.8 19.6 48.5 19.6C46.8 19.6 45.5 20.9 45.5 22.6C45.5 24.2 46.5 25.5 47.8 25.5Z"
      stroke="currentColor"
      stroke-width="1.75"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.04"
      opacity="0.78"
    />
    <path
      d="M5.6 35.8H12.2C13.4 35.8 14.3 34.9 14.3 33.8C14.3 32.8 13.6 32 12.6 31.8C12.2 30.6 11 29.8 9.6 29.8C8.3 29.8 7.3 30.5 6.8 31.6C5.4 31.7 4.2 32.8 4.2 34.1C4.2 35.1 4.8 35.8 5.6 35.8Z"
      stroke="currentColor"
      stroke-width="1.65"
      stroke-linejoin="round"
      fill="currentColor"
      fill-opacity="0.03"
      opacity="0.64"
    />
    <path
      d="M51.5 36.2H58.2C59.3 36.2 60.2 35.3 60.2 34.3C60.2 33.3 59.4 32.5 58.4 32.4C58 31.4 57 30.8 55.8 30.8C54.6 30.8 53.6 31.5 53.2 32.5"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
      stroke-linejoin="round"
      opacity="0.52"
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
