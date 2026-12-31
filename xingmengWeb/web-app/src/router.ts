import { getToken } from './api/client'
import { createRouter, createWebHashHistory } from 'vue-router'
import ExploreView from './views/ExploreView.vue'
import TheaterView from './views/TheaterView.vue'
import StageView from './views/StageView.vue'
import StoriesView from './views/StoriesView.vue'
import ArchiveView from './views/ArchiveView.vue'
import CardDetailView from './views/CardDetailView.vue'
import ChatView from './views/ChatView.vue'
import CommunityView from './views/CommunityView.vue'
import StudioView from './views/StudioView.vue'
import AiStudioView from './views/AiStudioView.vue'
import ModsView from './views/ModsView.vue'
import MessagesView from './views/MessagesView.vue'
import MeView from './views/MeView.vue'
import AuthView from './views/AuthView.vue'

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', name: 'home', component: ExploreView },
    { path: '/theater', name: 'theater', component: TheaterView },
    { path: '/theater/summer', name: 'summer', component: () => import('./views/SummerStageView.vue') },
    { path: '/stage/:id', name: 'stage', component: StageView },
    { path: '/stories', name: 'stories', component: StoriesView },
    { path: '/archive/:id', name: 'archive', component: ArchiveView },
    { path: '/card/:id', name: 'card', component: CardDetailView },
    { path: '/chat/:id', name: 'chat', component: ChatView },
    { path: '/community', name: 'community', component: CommunityView },
    { path: '/studio', name: 'studio', component: StudioView },
    { path: '/ai-studio', name: 'ai-studio', component: () => import('./theater/StudioHost.vue') },
    { path: '/ai-studio/legacy', name: 'ai-studio-legacy', component: AiStudioView },
    { path: '/mods', name: 'mods', component: ModsView },
    { path: '/messages', name: 'messages', component: MessagesView },
    { path: '/me', name: 'me', component: MeView },
    { path: '/auth', name: 'auth', component: AuthView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(to=>{
 if(!getToken() && !['home','card','theater','community','mods','auth'].includes(String(to.name)))return {path:'/auth',query:{redirect:to.fullPath}}
})
