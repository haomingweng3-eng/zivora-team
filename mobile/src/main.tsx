import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { cloudClient } from './services/cloudClient'

void cloudClient.init().catch(() => window.alert('无法读取连接凭据，请在设置中重新配对')).finally(() => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
})
