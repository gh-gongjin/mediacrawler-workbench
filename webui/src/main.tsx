import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from './App'
import './index.css'
import './i18n'
// Initialize theme store early to prevent flash of wrong theme
import './store/themeStore'
import { migrateLegacyKeys } from './lib/storage'
import { isPopoutPlayerWindow } from '@/lib/popoutPlayer'
import { PopoutPlayer } from '@/components/player/PopoutPlayer'
import { EngineGate } from '@/components/layout/EngineGate'

migrateLegacyKeys()

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
})

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      {/* 独立播放器窗口只加载一块视频，绕开工作台外壳与登录门 */}
      {isPopoutPlayerWindow() ? (
        <PopoutPlayer />
      ) : (
        <EngineGate>
          <App />
        </EngineGate>
      )}
    </QueryClientProvider>
  </React.StrictMode>,
)
