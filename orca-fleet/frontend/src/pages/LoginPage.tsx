import { useEffect, useRef, useState } from 'react'
import { Alert, Box, Button, Card, CardContent, CircularProgress, Stack, TextField, Typography } from '@mui/material'
import TerminalRounded from '@mui/icons-material/TerminalRounded'
import { api, json, setCsrf } from '../api'
import { clearBrowserState } from '../auth'
import type { Me } from '../types'

export function LoginPage({ onLogin }: { onLogin: (me: Me) => void }) {
  const shellChallenge = document.querySelector<HTMLMetaElement>('meta[name="csrf-token"]')?.content ?? ''
  const initialChallenge = shellChallenge && shellChallenge !== '__FLEET_LOGIN_CSRF__' ? shellChallenge : ''
  const [challenge, setChallenge] = useState(initialChallenge)
  const requestedChallenge = useRef(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function refreshChallenge() {
    const result = await api<{ csrf: string }>('/fleet/api/login-challenge')
    setChallenge(result.csrf)
  }
  useEffect(() => {
    if (initialChallenge || requestedChallenge.current) return
    requestedChallenge.current = true
    refreshChallenge().catch((reason) => setError(reason.message))
  }, [initialChallenge])

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      const result = await api<{ redirect: string; account_id: string }>('/fleet/login', json('POST', { username, password, csrf: challenge }))
      await clearBrowserState(result.account_id)
      if (result.redirect === '/') { location.assign('/'); return }
      const me = await api<Me>('/fleet/api/me')
      setCsrf(me.csrf)
      onLogin(me)
      history.replaceState(null, '', '/fleet/')
    } catch (reason) {
      setPassword('')
      setError(reason instanceof Error ? reason.message : '登录失败')
      await refreshChallenge().catch(() => undefined)
    } finally { setBusy(false) }
  }

  return <Box minHeight="100vh" display="grid" sx={{ gridTemplateColumns: { xs: '1fr', md: '1.15fr .85fr' }, background: '#101c2c' }}>
    <Stack justifyContent="flex-end" p={{ xs: 4, md: 8 }} sx={{ color: 'white', background: 'radial-gradient(circle at 20% 20%, #216d69 0, #101c2c 57%)' }}>
      <TerminalRounded sx={{ fontSize: 46, color: '#76c9bd' }} /><Typography variant="h1" sx={{ fontSize: { xs: 38, md: 58 }, maxWidth: 650, mt: 3 }}>每个人的 Orca，<br />团队统一的多用户入口。</Typography>
      <Typography sx={{ color: '#b8c8cc', maxWidth: 560, mt: 2, fontSize: 18 }}>登录后进入自己的独立 Orca 工作台；需要桌面客户端时，下载官方 Orca 客户端并连接你的专属服务器地址。</Typography>
    </Stack>
    <Box display="flex" alignItems="center" justifyContent="center" p={3} bgcolor="background.default"><Card sx={{ width: '100%', maxWidth: 440 }}><CardContent sx={{ p: { xs: 3, sm: 5 } }}>
      <Typography variant="h1">登录 Orca Fleet</Typography><Typography color="text.secondary" mt={1} mb={4}>使用平台账号继续</Typography>
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      <Stack component="form" onSubmit={submit} gap={2.5}>
        <TextField label="账号" autoComplete="username" required inputProps={{ maxLength: 64 }} value={username} onChange={(e) => setUsername(e.target.value)} />
        <TextField label="密码" type="password" autoComplete="current-password" required inputProps={{ maxLength: 256 }} value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button type="submit" variant="contained" size="large" disabled={busy || !challenge}>{busy ? <CircularProgress size={24} color="inherit" /> : '登录'}</Button>
      </Stack>
    </CardContent></Card></Box>
  </Box>
}
