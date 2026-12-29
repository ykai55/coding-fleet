import { useEffect, useRef, useState } from 'react'
import {
  Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions,
  DialogContent, DialogTitle, FormControlLabel, Grid, IconButton, InputAdornment,
  Stack, Tab, Tabs, TextField, Typography,
} from '@mui/material'
import AddRounded from '@mui/icons-material/AddRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import MoreHorizRounded from '@mui/icons-material/MoreHorizRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import OpenInNewRounded from '@mui/icons-material/OpenInNewRounded'
import SmartphoneRounded from '@mui/icons-material/SmartphoneRounded'
import { api, json } from '../api'
import { ConfirmDialog, Empty, ErrorAlert, Loading, PageHeader, statusName } from '../components'
import { detailResponseIsCurrent, withoutPassword } from '../accountState'
import { MobilePairDialog } from './MobilePairDialog'
import type { Account, Instance, Me, MobilePairInfo, PairInfo, Stats } from '../types'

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
  const [pairOpen, setPairOpen] = useState(false)
  const [pairing, setPairing] = useState<PairInfo | null>(null)
  const [pairError, setPairError] = useState('')
  const [pairLoading, setPairLoading] = useState(false)
  const [copied, setCopied] = useState('')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [mobilePairing, setMobilePairing] = useState<MobilePairInfo | null>(null)
  const [mobileError, setMobileError] = useState('')
  const [mobileLoading, setMobileLoading] = useState(false)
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

  async function openPairing() {
    const targetId = selectedIdRef.current
    if (!targetId) return
    setPairOpen(true); setPairing(null); setPairError(''); setPairLoading(true); setCopied('')
    try {
      setPairing(await api<PairInfo>(`/fleet/api/instances/${targetId}/pairing`))
    } catch (reason) {
      setPairError(reason instanceof Error ? reason.message : '获取配对码失败')
    } finally { setPairLoading(false) }
  }

  async function openMobilePairing() {
    const targetId = selectedIdRef.current
    if (!targetId) return
    setMobileOpen(true); setMobilePairing(null); setMobileError(''); setMobileLoading(true)
    try {
      setMobilePairing(await api<MobilePairInfo>(`/fleet/api/instances/${targetId}/mobile-pairing`))
    } catch (reason) {
      setMobileError(reason instanceof Error ? reason.message : '获取手机配对码失败')
    } finally { setMobileLoading(false) }
  }

  async function copy(label: string, value: string) {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(label)
      window.setTimeout(() => setCopied(''), 1800)
    } catch { setCopied('') }
  }

  function closePassword() { setPasswordOpen(false); setForm((old) => withoutPassword(old)) }
  const filtered = users.filter((user) => user.username.toLowerCase().includes(query.toLowerCase()))
  const needsProvisioning = instance?.status === 'missing' && instance.cpu == null

  return <>
    <PageHeader title="账号与实例" description="新建账号后，选择账号并保存实例配置以开通 Orca 实例，再执行启动。" action={<Button variant="contained" startIcon={<AddRounded />} onClick={() => { closePassword(); setDisableOpen(false); setCreateOpen(true) }}>创建账号</Button>} />
    {error != null && <Box mb={2}><ErrorAlert error={error} /></Box>}
    <Grid container spacing={2.5}>
      <Grid size={{ xs: 12, lg: 5 }}><Card><CardContent>
        <TextField fullWidth placeholder="搜索账号" aria-label="搜索账号" value={query} onChange={(event) => setQuery(event.target.value)} InputProps={{ startAdornment: <InputAdornment position="start"><SearchRounded /></InputAdornment> }} />
        <Stack mt={2} gap={1}>{filtered.map((user) => <Button key={user.id} color="inherit" onClick={() => void loadDetail(user)} sx={{ justifyContent: 'flex-start', p: 1.5, bgcolor: selected?.id === user.id ? 'primary.light' : 'transparent' }}><Box textAlign="left" flex={1}><Typography fontWeight={700}>{user.username}</Typography><Typography variant="caption" color="text.secondary" display="block" sx={{ wordBreak: 'break-all' }}>{user.server_address}</Typography></Box><Chip size="small" color={user.disabled ? 'default' : 'success'} label={user.disabled ? '已禁用' : '可用'} /><MoreHorizRounded /></Button>)}</Stack>
        {!filtered.length && <Empty title="没有匹配账号" detail="调整关键词或创建新账号。" />}
      </CardContent></Card></Grid>
      <Grid size={{ xs: 12, lg: 7 }}>
        {!selected ? <Empty title="选择一个账号" detail="查看配额、资源状态、连接方式和账号操作。" /> : loadingDetail || !instance || !stats ? <Loading label={`正在加载 ${selected.username}…`} /> : <Card><CardContent sx={{ p: 3 }}>
          <Stack direction="row" alignItems="center" gap={1}><Typography variant="h2" flex={1}>{selected.username}</Typography><Chip label={needsProvisioning ? '未开通' : instance.status === 'missing' ? '待启动' : statusName[instance.status] || '未知'} color={instance.status === 'running' ? 'success' : 'default'} /></Stack>
          <Typography variant="body2" color="text.secondary" mt={0.5} sx={{ wordBreak: 'break-all' }}>服务器：{selected.server_address}</Typography>
          {needsProvisioning && <Alert severity="info" sx={{ mt: 2 }}>实例尚未开通。请在“实例配置”中确认配额并点击“保存实例配置”，然后到“资源与操作”启动。</Alert>}
          {instance.error && <Alert severity="warning" sx={{ mt: 2 }}>{instance.error}</Alert>}
          <Tabs value={tab} onChange={(_, value) => setTab(value)} sx={{ mt: 2 }}><Tab label="实例配置" /><Tab label="资源与操作" /><Tab label="账号安全" /></Tabs>
          {tab === 0 && <Stack gap={2.5} mt={3}>
            <Stack direction={{ xs: 'column', sm: 'row' }} gap={2}><TextField label="CPU 核数" type="number" required inputProps={{ min: 0.1, max: 128, step: 0.1 }} value={form.cpu} onChange={(event) => setForm({ ...form, cpu: Number(event.target.value) })} /><TextField label="内存 MiB" type="number" required inputProps={{ min: 128, max: 1048576 }} value={form.memory_mb} onChange={(event) => setForm({ ...form, memory_mb: Number(event.target.value) })} /><TextField label="磁盘 GiB" type="number" required inputProps={{ min: 1, max: 1048576 }} value={form.disk_gb} onChange={(event) => setForm({ ...form, disk_gb: Number(event.target.value) })} /></Stack>
            <Alert severity="info">环境变量的已有值不会回显。默认保留；只有明确勾选后才完整替换，填写 <code>{'{}'}</code> 将清空。环境变量变更需要“重建”后生效。</Alert>
            <FormControlLabel control={<Checkbox checked={replaceEnv} onChange={(event) => setReplaceEnv(event.target.checked)} />} label="替换全部环境变量" />
            {replaceEnv && <TextField label="环境变量 JSON" multiline minRows={5} value={form.env} onChange={(event) => setForm({ ...form, env: event.target.value })} inputProps={{ spellCheck: false }} />}
            <Button variant="contained" disabled={Boolean(busy) || loadingDetail} onClick={() => void configure()}>保存实例配置</Button>
          </Stack>}
          {tab === 1 && <Stack mt={3} gap={2}>
            <Typography>CPU 使用率：{stats.cpu_percent == null ? '未知' : `${stats.cpu_percent.toFixed(1)}%`}</Typography>
            <Typography>磁盘配额：{stats.disk_enforced === true ? '已强制执行' : '当前未强制执行'}</Typography>
            <Stack direction="row" gap={1} flexWrap="wrap">
              {['start', 'stop', 'restart', 'rebuild'].map((action) => <Button key={action} variant={action === 'start' ? 'contained' : 'outlined'} disabled={Boolean(busy) || loadingDetail || needsProvisioning} onClick={() => { if (action !== 'start' && !confirm('此操作会中断当前连接，确认继续？')) return; const targetId = selectedIdRef.current; if (!targetId) return; void run(action, () => api(`/fleet/api/instances/${targetId}/${action}`, json('POST', {})), targetId) }}>{({ start: '启动', stop: '停止', restart: '重启', rebuild: '重建（保留用户目录）' } as Record<string, string>)[action]}</Button>)}
            </Stack>
            <Stack direction="row" gap={1} flexWrap="wrap">
              <Button variant="outlined" startIcon={<OpenInNewRounded />} href={selected.instance_url}>打开该用户 Web 工作台</Button>
              <Button variant="outlined" startIcon={<ContentCopyRounded />} disabled={instance.status !== 'running'} onClick={() => void openPairing()}>获取该用户配对码</Button>
              <Button variant="outlined" startIcon={<SmartphoneRounded />} disabled={instance.status !== 'running'} onClick={() => void openMobilePairing()}>手机配对</Button>
            </Stack>
          </Stack>}
          {tab === 2 && <Stack mt={3} gap={2}><Alert severity="warning">重置密码会撤销该账号全部登录；禁用会同时停止实例并保留用户数据。</Alert><Button variant="outlined" onClick={() => { setForm((old) => withoutPassword(old)); setDisableOpen(false); setPasswordOpen(true) }}>重置密码</Button><Button color="error" variant="outlined" disabled={selected.id === me.id || selected.disabled} onClick={() => { closePassword(); setDisableOpen(true) }}>禁用账号</Button></Stack>}
        </CardContent></Card>}
      </Grid>
    </Grid>

    <Dialog open={createOpen} onClose={() => { setCreateOpen(false); setForm((old) => withoutPassword(old)) }}><DialogTitle>创建账号</DialogTitle><DialogContent><Stack gap={2} pt={1}><TextField label="用户名" required helperText="3–32 位小写字母、数字或横线；同时作为服务器子域名" value={form.username} onChange={(event) => setForm({ ...form, username: event.target.value })} /><TextField label="初始密码" type="password" required autoComplete="new-password" helperText="8–256 个字符" inputProps={{ minLength: 8, maxLength: 256 }} value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /><FormControlLabel control={<Checkbox checked={form.admin} onChange={(event) => setForm({ ...form, admin: event.target.checked })} />} label="授予管理员权限" /></Stack></DialogContent><DialogActions><Button onClick={() => { setCreateOpen(false); setForm((old) => withoutPassword(old)) }}>取消</Button><Button variant="contained" disabled={!/^[a-z0-9][a-z0-9-]{2,31}$/.test(form.username.trim().toLowerCase()) || form.password.length < 8 || Boolean(busy)} onClick={() => void create()}>创建</Button></DialogActions></Dialog>

    <Dialog open={passwordOpen} onClose={closePassword}><DialogTitle>重置 {selected?.username} 的密码</DialogTitle><DialogContent><TextField fullWidth sx={{ mt: 1 }} label="新密码" type="password" required autoComplete="new-password" helperText="8–256 个字符；保存后撤销该账号全部登录" inputProps={{ minLength: 8, maxLength: 256 }} value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></DialogContent><DialogActions><Button onClick={closePassword}>取消</Button><Button variant="contained" disabled={form.password.length < 8 || Boolean(busy)} onClick={() => { const targetId = selectedIdRef.current; const password = form.password; if (!targetId) return; void run('password', () => api(`/fleet/api/users/${targetId}/password`, json('POST', { password })), targetId).then((success) => { if (success) closePassword() }) }}>重置</Button></DialogActions></Dialog>

    <ConfirmDialog open={disableOpen} title="禁用账号并停止实例？" detail="该账号的所有会话将立即撤销，实例停止，个人数据保留。此操作当前无法在界面中撤销。" confirmText="禁用账号" danger busy={Boolean(busy)} onClose={() => setDisableOpen(false)} onConfirm={() => { const targetId = selectedIdRef.current; if (!targetId) return; void run('disable', () => api(`/fleet/api/users/${targetId}/disable`, json('POST', {})), targetId).then((success) => { if (success) setDisableOpen(false) }) }} />

    <Dialog open={pairOpen} onClose={() => setPairOpen(false)} maxWidth="md" fullWidth>
      <DialogTitle>{selected?.username} 的连接信息</DialogTitle>
      <DialogContent>
        <Stack gap={2.5} pt={1}>
          <Alert severity="warning">配对链接等同于密码，请只发送给账号本人。</Alert>
          {pairLoading && <Loading label="正在获取配对码…" />}
          {pairError && <Alert severity="error">{pairError}</Alert>}
          {pairing && <>
            <Box><Typography variant="subtitle2" mb={1}>服务器地址</Typography><Stack direction="row" gap={1} alignItems="center"><TextField fullWidth value={pairing.serverAddress} inputProps={{ readOnly: true }} /><Button startIcon={<ContentCopyRounded />} onClick={() => void copy('server', pairing.serverAddress)}>{copied === 'server' ? '已复制' : '复制'}</Button></Stack></Box>
            <Box><Typography variant="subtitle2" mb={1}>桌面客户端配对码</Typography><Stack direction="row" gap={1} alignItems="flex-start"><TextField fullWidth multiline minRows={3} value={pairing.pairingUrl} inputProps={{ readOnly: true, style: { fontFamily: 'monospace', fontSize: 12 } }} /><Button startIcon={<ContentCopyRounded />} onClick={() => void copy('pair', pairing.pairingUrl)}>{copied === 'pair' ? '已复制' : '复制'}</Button></Stack></Box>
            <Box><Typography variant="subtitle2" mb={1}>Web 客户端</Typography><Stack direction="row" gap={1} flexWrap="wrap"><Button variant="outlined" startIcon={<OpenInNewRounded />} href={pairing.webClientUrl} target="_blank" rel="noopener noreferrer">打开 Web 客户端</Button><Button startIcon={<ContentCopyRounded />} onClick={() => void copy('web', pairing.webClientUrl)}>{copied === 'web' ? '已复制' : '复制链接'}</Button></Stack></Box>
          </>}
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={() => setPairOpen(false)}>关闭</Button></DialogActions>
    </Dialog>
    <MobilePairDialog open={mobileOpen} onClose={() => setMobileOpen(false)} username={selected?.username} loading={mobileLoading} error={mobileError} pairing={mobilePairing} />
  </>
}
