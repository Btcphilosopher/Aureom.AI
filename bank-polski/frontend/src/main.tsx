import '@fontsource-variable/brygada-1918'
import '@fontsource/lato/latin-400.css'
import '@fontsource/lato/latin-700.css'
import '@fontsource/lato/latin-ext-400.css'
import '@fontsource/lato/latin-ext-700.css'
import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { App } from './app'
import { I18nProvider } from './i18n'
import { queryClient } from './lib/api'
import { SessionProvider } from './lib/session'
import './styles.css'
import { ToastProvider } from './ui/basics'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <I18nProvider>
        <BrowserRouter>
          <ToastProvider>
            <SessionProvider><App /></SessionProvider>
          </ToastProvider>
        </BrowserRouter>
      </I18nProvider>
    </QueryClientProvider>
  </StrictMode>,
)
