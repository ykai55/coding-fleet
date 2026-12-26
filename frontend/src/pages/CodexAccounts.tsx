import { useEffect, useState } from 'react'
import { Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Link, Stack, TextField, Typography } from '@mui/material'
import { api, json } from '../api'
import { ConfirmDialog, ErrorAlert } from '../components'

interface CodexAccount {
  id: string; label: string; email: string | null; status: string; active: boolean
  model_count: number; catalog_error: string | null
}
interface Login {
  id: string; status: string; expires_at: number; interval: number
  verification_url?: string; user_code?: string; error: string | null
}
interface Accounts { accounts: CodexAccount[]; logins: Login[]; active_id: string | null }
interface Availability { enabled: boolean; status: string; stale: boolean }

const statusLabels: Record<string, string> = {
  ready: '已连接', disabled: '已停用', reauth: '需要重新授权', not_connected: '尚未连接',
  refreshing: '正在刷新认证',
  pending: '等待 OpenAI 授权', exchanging: '正在完成授权', connected: '授权成功',
  failed: '授权失败，请重新连接', cancelled: '已取消', expired: '授权已过期，请重新连接',
}

export function CodexAccounts({ admin }: { admin: boolean }) {
  const [data, setData] = useState<Accounts | null>(null)
  const [availability, setAvailability] = useState<Availability | null>(null)
  const [error, setError] = useState<unknown>()
  const [busy, setBusy] = useState(false)
  const [connecting, setConnecting] = useState<{ id?: string; label: string } | null>(null)
  const [login, setLogin] = useState<Login | null>(null)
  const [removing, setRemoving] = useState<CodexAccount | null>(null)

  async function load() {
    if (admin) setData(await api<Accounts>('/fleet/api/codex/accounts'))
    else setAvailability(await api<Availability>('/fleet/api/codex/availability'))
  }
  useEffect(() => {
    const controller = new AbortController()
    if (admin) {
      void api<Accounts>('/fleet/api/codex/accounts', { signal: controller.signal }).then(value => {
        setData(value)
        setLogin(value.logins[0] ?? null)
      }).catch(reason => { if (!controller.signal.aborted) setError(reason) })
    } else {
      void api<Availability>('/fleet/api/codex/availability', { signal: controller.signal }).then(setAvailability)
        .catch(reason => { if (!controller.signal.aborted) setError(reason) })
    }
    return () => controller.abort()
  }, [admin])

  const loginId = login?.id
  useEffect(() => {
    if (!loginId) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      try {
        const value = await api<Login>(`/fleet/api/codex/logins/${loginId}`, { signal: controller.signal })
        if (controller.signal.aborted) return
        setError(undefined)
        setLogin(value)
        if (value.status === 'pending' || value.status === 'exchanging') timer = setTimeout(() => void poll(), Math.max(1, value.interval) * 1000)
        else await load()
      } catch (reason) {
        if (!controller.signal.aborted) {
          setError(reason)
          timer = setTimeout(() => void poll(), 5000)
        }
      }
    }
    void poll()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [loginId])

  async function start() {
    if (!connecting) return
    setBusy(true); setError(undefined)
    try {
      const value = await api<Login>('/fleet/api/codex/logins', json('POST', { label: connecting.label.trim(), account_id: connecting.id }))
      setLogin(value); setConnecting(null)
    } catch (reason) { setError(reason) } finally { setBusy(false) }
  }
  async function closeLogin() {
    if (!login) return
    setBusy(true)
    try {
      if (login.status === 'pending' || login.status === 'exchanging') await api(`/fleet/api/codex/logins/${login.id}`, { method: 'DELETE' })
      setLogin(null); await load()
    } catch (reason) { setError(reason) } finally { setBusy(false) }
  }
  async function update(account: CodexAccount, change: { active?: boolean; disabled?: boolean }) {
    setBusy(true); setError(undefined)
    try { await api(`/fleet/api/codex/accounts/${account.id}`, json('PATCH', change)); await load() }
    catch (reason) { setError(reason) } finally { setBusy(false) }
  }
  async function refresh(account: CodexAccount) {
    setBusy(true); setError(undefined)
    try { await api(`/fleet/api/codex/accounts/${account.id}/models`, json('POST', {})); await load() }
    catch (reason) { setError(reason) } finally { setBusy(false) }
  }
  async function remove() {
    if (!removing) return
    setBusy(true); setError(undefined)
    try { await api(`/fleet/api/codex/accounts/${removing.id}`, { method: 'DELETE' }); setRemoving(null); await load() }
    catch (reason) { setError(reason) } finally { setBusy(false) }
  }

  return <Box mb={3}>
    <Card><CardContent>
      <Stack direction="row" alignItems="center" gap={2} flexWrap="wrap" mb={2}>
        <Typography variant="h2" flex={1}>共享 Codex 账号</Typography>
        {admin && <Button variant="contained" disabled={busy} onClick={() => setConnecting({ label: '' })}>连接 Codex</Button>}
      </Stack>
      <Typography color="text.secondary" mb={2}>管理员完成 OpenAI 授权后，平台统一维护认证并转发模型请求。首次接入或更新模型目录后，通过平台重启开发机，选择“平台 Codex”中的模型。</Typography>
      {error != null && <Box mb={2}><ErrorAlert error={error}/></Box>}
      {!admin && <Alert severity={availability?.enabled && availability.status === 'ready' ? 'success' : 'info'}>
        {availability?.enabled && availability.status === 'ready' ? '平台 Codex 已连接；在开发机中选择可用模型。' : `Codex：${statusLabels[availability?.status ?? ''] ?? '正在查询状态'}。如需接入或恢复授权，请联系管理员。`}
      </Alert>}
      {admin && <>
        <Alert severity="info" sx={{ mb: 2 }}>当前共享账号用于新会话；已有会话继续使用原账号。停用或移除账号后，其绑定会话将无法继续调用。</Alert>
        {data?.accounts.length === 0 && <Typography color="text.secondary">尚未连接 Codex 账号。</Typography>}
        <Stack gap={2}>{data?.accounts.map(account => <Box key={account.id} sx={{ bgcolor: 'action.hover', p: 2, borderRadius: 2 }}>
          <Stack direction="row" alignItems="center" gap={1} flexWrap="wrap">
            <Typography variant="h3">{account.label}</Typography>
            <Chip size="small" label={statusLabels[account.status] ?? account.status} color={account.status === 'ready' ? 'success' : 'default'}/>
            {account.active && <Chip size="small" color="primary" label="当前共享账号"/>}
          </Stack>
          <Typography variant="body2" color="text.secondary" mt={1}>{account.email ?? 'Codex 账号'} · {account.model_count} 个模型</Typography>
          {account.catalog_error && <Alert severity="warning" sx={{ mt: 1 }}>{account.catalog_error === 'quota_exhausted' ? '账号额度不足；可等待额度恢复或为新会话选择其他账号。' : '模型目录同步失败，保留上次成功结果。请检查授权后刷新目录。'}</Alert>}
          <Stack direction="row" gap={1} flexWrap="wrap" mt={2}>
            {!account.active && account.status === 'ready' && <Button disabled={busy} onClick={() => void update(account, { active: true })}>设为共享账号</Button>}
            <Button disabled={busy} onClick={() => setConnecting({ id: account.id, label: account.label })}>重新授权</Button>
            <Button disabled={busy || account.status !== 'ready'} onClick={() => void refresh(account)}>刷新模型目录</Button>
            <Button disabled={busy} onClick={() => void update(account, { disabled: account.status !== 'disabled' })}>{account.status === 'disabled' ? '启用' : '停用'}</Button>
            <Button disabled={busy} color="error" onClick={() => setRemoving(account)}>移除账号</Button>
          </Stack>
        </Box>)}</Stack>
      </>}
    </CardContent></Card>
    <Dialog open={connecting !== null} onClose={() => { if (!busy) setConnecting(null) }} fullWidth maxWidth="sm">
      <DialogTitle>{connecting?.id ? '重新授权 Codex' : '连接共享 Codex 账号'}</DialogTitle>
      <DialogContent><TextField fullWidth sx={{ mt: 1 }} label="账号名称" value={connecting?.label ?? ''} onChange={event => setConnecting(value => value ? { ...value, label: event.target.value } : value)} inputProps={{ maxLength: 80 }}/></DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => setConnecting(null)}>取消</Button><Button variant="contained" disabled={busy || !connecting?.label.trim()} onClick={() => void start()}>获取授权码</Button></DialogActions>
    </Dialog>
    <Dialog open={login !== null} onClose={() => { if (!busy) void closeLogin() }} fullWidth maxWidth="sm">
      <DialogTitle>Codex 授权</DialogTitle>
      <DialogContent><Stack gap={2}>
        <Alert severity={login?.status === 'connected' ? 'success' : login?.status === 'failed' || login?.status === 'expired' ? 'warning' : 'info'}>{statusLabels[login?.status ?? ''] ?? '正在获取状态'}</Alert>
        {login?.verification_url && <>
          <Typography>打开 OpenAI 授权页并输入下面的一次性代码。仅确认你刚刚在本平台发起的授权。</Typography>
          <Typography variant="h2" sx={{ fontFamily: 'monospace', userSelect: 'all' }}>{login.user_code}</Typography>
          <Link href={login.verification_url} target="_blank" rel="noopener noreferrer">打开 OpenAI 授权页</Link>
          <Typography variant="body2" color="text.secondary">有效期至 {new Date(login.expires_at * 1000).toLocaleTimeString('zh-CN')}。页面会自动查询授权结果。</Typography>
        </>}
        {login?.status === 'connected' && <Typography>授权已保存。请确认模型目录已同步，再通过平台重启需要使用 Codex 的开发机。</Typography>}
      </Stack></DialogContent>
      <DialogActions><Button disabled={busy} onClick={() => void closeLogin()}>{login?.status === 'pending' || login?.status === 'exchanging' ? '取消授权' : '关闭'}</Button></DialogActions>
    </Dialog>
    <ConfirmDialog open={removing !== null} title="移除 Codex 账号？" detail="该账号的授权将从平台删除，绑定到它的已有会话会停止模型访问。" confirmText="移除账号" danger busy={busy} onClose={() => setRemoving(null)} onConfirm={() => void remove()}/>
  </Box>
}
