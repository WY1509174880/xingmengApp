<script setup>
defineProps(['s', 'n'])
const paths = {
  play: 'M6 4.8Q6 3 7.7 4L20 11Q21.6 12 20 13L7.7 20Q6 21 6 19Z',
  arrow: 'M4 12H20M13 5L20 12L13 19',
  back: 'M20 12H4M11 5L4 12L11 19',
  down: 'M6 9L12 15L18 9',
  right: 'M9 6L15 12L9 18',
  left: 'M15 6L9 12L15 18',
  cloud: 'M6 18a4 4 0 0 1-.7-7.94A7 7 0 0 1 19 9a4.6 4.6 0 0 1 0 9M8.5 15.5l2.5 2.5 5.5-6',
  check: 'M4 12L10 18L20 6',
  plus: 'M5 12H19M12 5V19',
  close: 'M6 6L18 18M6 18L18 6',
  minus: 'M5 12H19',
  menu: 'M4 12h.5M11.8 12h.5M19 12h.5',
  edit: 'M4 16 17 3q1-1 2 0l2 2q1 1 0 2L8 20l-5 1zM14 6l4 4M12 21h9',
  image: 'M4 3h16q1 0 1 1v16q0 1-1 1H4q-1 0-1-1V4q0-1 1-1M3 17l5-5 4 4 4-5 5 6M15 7a1.5 1.5 0 1 0 .1 0',
  spark: 'M10 3Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 3ZM19 1v7M15.5 4.5h7M20 17v5M17.5 19.5h5',
  feather: 'M4 20L16 8M6 18V12L14 4a4.2 4.2 0 0 1 6 6l-3 3h-4l2 2-3 3Z',
  upload: 'M12 16V3M6 9l6-6 6 6M4 15v5q0 1 1 1h14q1 0 1-1v-5',
  download: 'M12 3v13m-6-6 6 6 6-6M4 16v4q0 1 1 1h14q1 0 1-1v-4',
  refresh: 'M20 9A8.4 8.4 0 0 0 5 6L3 9M3 4v5h5M4 15a8.4 8.4 0 0 0 15 3l2-3M21 20v-5h-5',
  undo: 'M9 5 3 11 9 17M3 11h11a7 7 0 0 1 7 7',
  lock: 'M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2M7 10V7a5 5 0 0 1 10 0v3M12 14v3',
  expand: 'M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6',
  trash: 'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
  panel: 'M3 4h18v16H3zM9 4v16',
  branch: 'M6 4v12m12-8q0 6-12 6M6 16a2.5 2.5 0 1 0 .01 0M18 3a2.5 2.5 0 1 0 .01 0',
  person: 'M12 3a4 4 0 1 0 .1 0M4 21a8 7 0 0 1 16 0',
  film: 'M3 3h18v18H3zM7 3v18M17 3v18M3 9h4m10 0h4M3 15h4m10 0h4',
  doc: 'M5 3h10l4 4v14H5zM14 3v5h5M9 12h6M9 16h6',
  folder: 'M2 6q0-2 2-2h6l2 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Z',
  pin: 'M5 10a7 7 0 1 1 14 0q0 5-7 12-7-7-7-12ZM12 7a2.6 2.6 0 1 0 .1 0',
  send: 'M3 11 21 3 13 21l-2-8ZM11 13 21 3',
  eye: 'M2 12Q12-3 22 12Q12 27 2 12ZM12 9a3 3 0 1 0 .1 0',
  help: 'M12 2a10 10 0 1 0 .01 0M9 9a3 3 0 1 1 5 2.3Q12 12 12 14M12 17h.1',
  clock: 'M12 2a10 10 0 1 0 .01 0M12 6v6l4 2',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  share: 'M4 17v4h16v-4M12 16V3M6 9l6-6 6 6',
  moon: 'M20.6 14.5A9 9 0 0 1 9.5 3.4a9 9 0 1 0 11.1 11.1Z',
  wand: 'M3 18 16 5l3 3L6 21ZM12 9l3 3M6 3v6M3 6h6M19 13v6m-3-3h6',
  copy: 'M9 8h11v13H9zM15 5V3H4v13h2',
  book: 'M12 6Q8 3 2 5V19Q8 17 12 20Q16 17 22 19V5Q16 3 12 6V20',
  pause: 'M8 5v14M16 5v14',
  layers: 'M2 7l10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5',
}
</script>
<template>
  <svg
    :width="s || 18"
    :height="s || 18"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.7"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <path :d="paths[n]" />
  </svg>
</template>
