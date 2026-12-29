<script setup lang="ts">
import { computed } from 'vue'
import { darkTheme, dateZhCN, NConfigProvider, NGlobalStyle, NMessageProvider, zhCN } from 'naive-ui'
import { authState } from './api'
import { darkThemeOverrides, lightThemeOverrides } from './theme'
import ConsoleShell from './components/ConsoleShell.vue'

const naiveTheme = computed(() => (authState.theme === 'dark' ? darkTheme : null))
const overrides = computed(() => (authState.theme === 'dark' ? darkThemeOverrides : lightThemeOverrides))
</script>

<template>
  <NConfigProvider :theme="naiveTheme" :theme-overrides="overrides" :locale="zhCN" :date-locale="dateZhCN">
    <NGlobalStyle />
    <NMessageProvider>
      <ConsoleShell />
    </NMessageProvider>
  </NConfigProvider>
</template>
