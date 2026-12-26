import { lazy, Suspense, useEffect, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Alert, Box } from '@mui/material'
import { loadMe } from './api'
import { Loading } from './components'
import { Shell } from './Shell'
import type { Me } from './types'

const LoginPage = lazy(() => import('./pages/LoginPage').then((module) => ({ default: module.LoginPage })))
const OverviewPage = lazy(() => import('./pages/OverviewPage').then((module) => ({ default: module.OverviewPage })))
const AccountsPage = lazy(() => import('./pages/AccountsPage').then((module) => ({ default: module.AccountsPage })))

export function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [loading, setLoading] = useState(true)
  const [unauthenticated, setUnauthenticated] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    loadMe().then(setMe).catch((reason: unknown) => {
      if (reason && typeof reason === 'object' && 'status' in reason && reason.status === 401) setUnauthenticated(true)
      else setError(reason instanceof Error ? reason.message : '无法连接管理服务')
    }).finally(() => setLoading(false))
  }, [])

  if (loading) return <Loading label="正在确认登录状态…" />
  if (error) return <Box maxWidth={560} mx="auto" mt={10}><Alert severity="error">{error}</Alert></Box>

  return <Suspense fallback={<Loading label="正在打开页面…" />}><BrowserRouter basename="/fleet">
    <Routes>
      <Route path="login" element={me ? <Navigate to="/" replace /> : <LoginPage onLogin={(value) => { setUnauthenticated(false); setMe(value) }} />} />
      <Route path="*" element={unauthenticated || !me ? <Navigate to="/login" replace /> : <AuthenticatedRoutes me={me} />} />
    </Routes>
  </BrowserRouter></Suspense>
}

function AuthenticatedRoutes({ me }: { me: Me }) {
  return <Routes><Route element={<Shell me={me} />}>
    <Route index element={<OverviewPage me={me} />} />
    <Route path="accounts" element={me.admin ? <AccountsPage me={me} /> : <Navigate to="/" replace />} />
    <Route path="*" element={<Navigate to="/" replace />} />
  </Route></Routes>
}
