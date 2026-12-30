<script setup>
import { defineCustomElement, h } from 'vue'
import { createEditor } from './editor.js'
import StudioPage from './StudioPage.vue'
import styles from './studio.css?inline'

// Keep global chat themes and creator CSS independent of the immersive editor.
if (!customElements.get('xm-theater-editor')) {
  customElements.define(
    'xm-theater-editor',
    defineCustomElement({
      styles: [styles],
      setup() {
        const Editor = { ...createEditor(), render: StudioPage.render }
        return () => h(Editor)
      },
    }),
  )
}
</script>
<template>
  <div ref="mount"><component :is="'xm-theater-editor'" /></div>
</template>
