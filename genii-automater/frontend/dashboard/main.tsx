import '@fontsource-variable/public-sans/index.css'
import '@fontsource/ibm-plex-mono/latin-400.css'
import '../components/styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ApiError } from '../components/api'
import { Toasts } from '../components/ui'
import { App } from './App'

const client = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 5_000, retry: (n, e) => n < 2 && (!(e instanceof ApiError) || e.status === 0 || e.status >= 500) },
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}><Toasts><App /></Toasts></QueryClientProvider>
  </StrictMode>,
)
