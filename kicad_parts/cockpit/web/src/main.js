import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import './style.css'

const app = createApp(App).use(createPinia())
// focus an element when it mounts (used by the inline todo editor)
app.directive('focus', { mounted: (el) => el.focus() })
app.mount('#app')
