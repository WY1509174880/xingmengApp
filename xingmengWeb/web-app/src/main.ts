import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router'
import './styles/app.css'
import './styles/reading.css'

createApp(App).use(router).mount('#root')
