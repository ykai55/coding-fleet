import { useEffect, useRef, useState } from 'react'
import {
  Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions,
  DialogContent, DialogTitle, FormControlLabel, Grid, IconButton, InputAdornment,
  Stack, Tab, Tabs, TextField, Typography,
} from '@mui/material'
import AddRounded from '@mui/icons-material/AddRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import MoreHorizRounded from '@mui/icons-material/MoreHorizRounded'
import { api, json } from '../api'
import { ConfirmDialog, Empty, ErrorAlert, Loading, PageHeader, statusName } from '../components'
import { detailResponseIsCurrent, withoutPassword } from '../accountState'
import type { Account, Instance, Me, Stats } from '../types'

const defaults = { cpu: 2, memory_mb: 2048, disk_gb: 20 }

export function AccountsPage({ me }: { me: Me }) {
  const [users, setUsers] = useState<Account[]>([])
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<Account | null>(null)
  const [instance, setInstance] = useState<Instance | null>(null)
  const [stats, setStats] = useState<Stats | null>(null)
  const [error, setError] = useState<unknown>()
  const [createOpen, setCreateOpen] = useState(false)
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [disableOpen, setDisableOpen] = useState(false)
  const [busy, setBusy] = useState('')
  const [tab, setTab] = useState(0)
  const [replaceEnv, setReplaceEnv] = useState(false)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [form, setForm] = useState({ ...defaults, env: '{}', username: '', password: '', admin: false })
  const selectedIdRef = useRef<string | null>(null)
  const detailRequest = useRef(0)

  async function loadUsers() {
    try {
      const next = await api<Account[]>('/fleet/api/users')
      setUsers(next)
      return next
    } catch (reason) {
      setError(reason)
      return []
    }
  }

  async function loadDetail(user: Account) {
    const request = ++detailRequest.current
    selectedIdRef.current = user.id
    setSelected(user); setInstance(null); setStats(null); setLoadingDetail(true)
    setTab(0); setReplaceEnv(false); setPasswordOpen(false); setDisableOpen(false)
    setForm((old) => withoutPassword({ ...old, ...defaults, env: '{}' }))
    try {
      const [record, usage] = await Promise.all([
        api<Instance>(`/fleet/api/instances/${user.id}`),
        api<Stats>(`/fleet/api/instances/${user.id}/stats`),
      ])
      if (!detailResponseIsCurrent(request, detailRequest.current, user.id, selectedIdRef.current)) return
      setInstance(record); setStats(usage)
      setForm((old) => ({ ...old, cpu: record.cpu ?? 2, memory_mb: record.memory_mb ?? 2048, disk_gb: record.disk_gb ?? 20 }))
    } catch (reason) {
      if (request === detailRequest.current) setError(reason)
    } finally {
      if (request === detailRequest.current) setLoadingDetail(false)
    }
  }

  useEffect(() => { void loadUsers() }, [])

  async function run(name: string, task: () => Promise<unknown>, targetId?: string) {
    setBusy(name); setError(undefined)
    try {
      if (targetId && selectedIdRef.current !== targetId) throw new Error('所选账号已变化，请重新确认操作')
      await task()
      const refreshed = await loadUsers()
      if (targetId && selectedIdRef.current === targetId) {
        const current = refreshed.find((user) => user.id === targetId) ?? selected
        if (current) await loadDetail(current)
      }
      return true
    } catch (reason) {
      setError(reason)
      return false
    } finally { setBusy('') }
  }

  async function create() {
    const success = await run('create', () => api('/fleet/api/users', json('POST', {
      username: form.username, password: form.password, admin: form.admin,
    })))
    if (!success) return
    setCreateOpen(false)
    setForm((old) => ({ ...old, username: '', password: '', admin: false }))
  }

  async function configure() {
    if (form.cpu < 0.1 || form.cpu > 128 || !Number.isInteger(form.memory_mb) || form.memory_mb < 128 || form.memory_mb > 1048576 || !Number.isInteger(form.disk_gb) || form.disk_gb < 1 || form.disk_gb > 1048576) {
      setError(new Error('实例配额超出允许范围；内存和磁盘必须是整数'))
      return
    }
    let env: unknown
    if (replaceEnv) {
      try { env = JSON.parse(form.env) } catch { setError(new Error('环境变量必须是有效的 JSON 对象')); return }
      if (!env || Array.isArray(env) || typeof env !== 'object') { setError(new Error('环境变量必须是 JSON 对象')); return }
    }
    const payload: Record<string, unknown> = { cpu: form.cpu, memory_mb: form.memory_mb, disk_gb: form.disk_gb }
    if (replaceEnv) payload.env = env
    const targetId = selectedIdRef.current
    if (!targetId) return
    const success = await run('configure', () => api(`/fleet/api/instances/${targetId}`, json('PUT', payload)), targetId)
    if (!success) return
    setReplaceEnv(false)
    setForm((old) => ({ ...old, env: '{}' }))
  }

  function closePassword() { setPasswordOpen(false); setForm((old) => withoutPassword(old)) }
  const filtered = users.filter((user) => user.username.toLowerCase().includes(query.toLowerCase()))
  const needsProvisioning = instance?.status === 'missing' && instance.cpu == null

  return <>
    <PageHeader title="账号与实例" description="新建账号后，选择账号并保存实例配置以开通开发机，再执行启动。" action={<Button variant="contained" startIcon={<AddRounded />} onClick={() => { closePassword(); setDisableOpen(false); setCreateOpen(true) }}>创建账号</Button>} />
    {error && <Box mb={2}><ErrorAlert error={error} /></Box>}
    <Grid container spacing={2.5}>
      <Grid size={{ xs: 12, lg: 5 }}><Card><CardContent>
        <TextField fullWidth placeholder="搜索账号" aria-label="搜索账号" value={query} onChange={(event) => setQuery(event.target.value)} InputProps={{ startAdornment: <InputAdornment position="start"><SearchRounded /></InputAdornment> }} />
        <Stack mt={2} gap={1}>{filtered.map((user) => <Button key={user.id} color="inherit" onClick={() => void loadDetail(user)} sx={{ justifyContent: 'flex-start', p: 1.5, bgcolor: selected?.id === user.id ? 'primary.light' : 'transparent' }}><Box textAlign="left" flex={1}><Typography fontWeight={700}>{user.username}</Typography><Typography variant="caption" color="text.secondary">{user.admin ? '管理员' : '普通用户'} · {new Date(user.created_at).toLocaleDateString('zh-CN')}</Typography></Box><Chip size="small" color={user.disabled ? 'default' : 'success'} label={user.disabled ? '已禁用' : '可用'} /><MoreHorizRounded /></Button>)}</Stack>
        {!filtered.length && <Empty title="没有匹配账号" detail="调整关键词或创建新账号。" />}
      </CardContent></Card></Grid>
      <Grid size={{ xs: 12, lg: 7 }}>
        {!selected ? <Empty title="选择一个账号" detail="查看配额、资源状态和账号操作。" /> : loadingDetail || !instance || !stats ? <Loading label={`正在加载 ${selected.username}…`} /> : <Card><CardContent sx={{ p: 3 }}>
          <Stack direction="row" alignItems="center" gap={1}><Typography variant="h2" flex={1}>{selected.username}</Typography><Chip label={needsProvisioning ? '未开通' : instance.status === 'missing' ? '待启动' : statusName[instance.status] || '未知'} color={instance.status === 'running' ? 'success' : 'default'} /></Stack>
          {needsProvisioning && <Alert severity="info" sx={{ mt: 2 }}>开发机尚未开通。请在“实例配置”中确认配额并点击“保存实例配置”，然后到“资源与操作”启动。</Alert>}
          <Tabs value={tab} onChange={(_, value) => setTab(value)} sx={{ mt: 2 }}><Tab label="实例配置" /><Tab label="资源与操作" /><Tab label="账号安全" /></Tabs>
          {tab === 0 && <Stack gap={2.5} mt={3}>
            <Stack direction={{ xs: 'column', sm: 'row' }} gap={2}><TextField label="CPU 核数" type="number" required inputProps={{ min: 0.1, max: 128, step: 0.1 }} value={form.cpu} onChange={(event) => setForm({ ...form, cpu: Number(event.target.value) })} /><TextField label="内存 MiB" type="number" required inputProps={{ min: 128, max: 1048576 }} value={form.memory_mb} onChange={(event) => setForm({ ...form, memory_mb: Number(event.target.value) })} /><TextField label="磁盘 GiB" type="number" required inputProps={{ min: 1, max: 1048576 }} value={form.disk_gb} onChange={(event) => setForm({ ...form, disk_gb: Number(event.target.value) })} /></Stack>
            <Alert severity="info">环境变量的已有值不会回显。默认保留；只有明确勾选后才完整替换，填写 <code>{'{}'}</code> 将清空。</Alert>
            <FormControlLabel control={<Checkbox checked={replaceEnv} onChange={(event) => setReplaceEnv(event.target.checked)} />} label="替换全部环境变量" />
            {replaceEnv && <TextField label="环境变量 JSON" multiline minRows={5} value={form.env} onChange={(event) => setForm({ ...form, env: event.target.value })} inputProps={{ spellCheck: false }} />}
            <Button variant="contained" disabled={Boolean(busy) || loadingDetail} onClick={() => void configure()}>保存实例配置</Button>
          </Stack>}
          {tab === 1 && <Stack mt={3} gap={2}><Typography>CPU 使用率：{stats.cpu_percent == null ? '未知' : `${stats.cpu_percent.toFixed(1)}%`}</Typography><Typography>公共版本：{instance.applied_release == null ? '未知' : instance.applied_release || '未采用'}</Typography><Stack direction="row" gap={1} flexWrap="wrap">{['start', 'stop', 'restart', 'rebuild'].map((action) => <Button key={action} variant={action === 'start' ? 'contained' : 'outlined'} disabled={Boolean(busy) || loadingDetail || needsProvisioning} onClick={() => { if (action !== 'start' && !confirm('此操作会中断当前连接，确认继续？')) return; const targetId = selectedIdRef.current; if (!targetId) return; void run(action, () => api(`/fleet/api/instances/${targetId}/${action}`, json('POST', {})), targetId) }}>{({ start: '启动', stop: '停止', restart: '重启', rebuild: '重建（保留用户目录）' } as Record<string, string>)[action]}</Button>)}</Stack></Stack>}
          {tab === 2 && <Stack mt={3} gap={2}><Alert severity="warning">重置密码会撤销该账号全部登录；禁用会同时停止实例并保留用户数据。</Alert><Button variant="outlined" onClick={() => { setForm((old) => withoutPassword(old)); setDisableOpen(false); setPasswordOpen(true) }}>重置密码</Button><Button color="error" variant="outlined" disabled={selected.id === me.id || selected.disabled} onClick={() => { closePassword(); setDisableOpen(true) }}>禁用账号</Button></Stack>}
        </CardContent></Card>}
      </Grid>
    </Grid>

    <Dialog open={createOpen} onClose={() => { setCreateOpen(false); setForm((old) => withoutPassword(old)) }}><DialogTitle>创建账号</DialogTitle><DialogContent><Stack gap={2} pt={1}><TextField label="用户名" required helperText="3–64 位字母、数字、点、横线或下划线" value={form.username} onChange={(event) => setForm({ ...form, username: event.target.value })} /><TextField label="初始密码" type="password" required autoComplete="new-password" helperText="8–256 个字符" inputProps={{ minLength: 8, maxLength: 256 }} value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /><FormControlLabel control={<Checkbox checked={form.admin} onChange={(event) => setForm({ ...form, admin: event.target.checked })} />} label="授予管理员权限" /></Stack></DialogContent><DialogActions><Button onClick={() => { setCreateOpen(false); setForm((old) => withoutPassword(old)) }}>取消</Button><Button variant="contained" disabled={!/^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}$/.test(form.username) || form.password.length < 8 || Boolean(busy)} onClick={() => void create()}>创建</Button></DialogActions></Dialog>

    <Dialog open={passwordOpen} onClose={closePassword}><DialogTitle>重置 {selected?.username} 的密码</DialogTitle><DialogContent><TextField fullWidth sx={{ mt: 1 }} label="新密码" type="password" required autoComplete="new-password" helperText="8–256 个字符；保存后撤销该账号全部登录" inputProps={{ minLength: 8, maxLength: 256 }} value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></DialogContent><DialogActions><Button onClick={closePassword}>取消</Button><Button variant="contained" disabled={form.password.length < 8 || Boolean(busy)} onClick={() => { const targetId = selectedIdRef.current; const password = form.password; if (!targetId) return; void run('password', () => api(`/fleet/api/users/${targetId}/password`, json('POST', { password })), targetId).then((success) => { if (success) closePassword() }) }}>重置</Button></DialogActions></Dialog>

    <ConfirmDialog open={disableOpen} title="禁用账号并停止实例？" detail="该账号的所有会话将立即撤销，实例停止，个人数据保留。此操作当前无法在界面中撤销。" confirmText="禁用账号" danger busy={Boolean(busy)} onClose={() => setDisableOpen(false)} onConfirm={() => { const targetId = selectedIdRef.current; if (!targetId) return; void run('disable', () => api(`/fleet/api/users/${targetId}/disable`, json('POST', {})), targetId).then((success) => { if (success) setDisableOpen(false) }) }} />
  </>
}
