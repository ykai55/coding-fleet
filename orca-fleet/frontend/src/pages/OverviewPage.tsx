import { useEffect, useState } from 'react'
import {
  Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle,
  Grid, LinearProgress, Stack, TextField, Typography,
} from '@mui/material'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import StopRounded from '@mui/icons-material/StopRounded'
import RestartAltRounded from '@mui/icons-material/RestartAltRounded'
import LinkRounded from '@mui/icons-material/LinkRounded'
import OpenInNewRounded from '@mui/icons-material/OpenInNewRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import SmartphoneRounded from '@mui/icons-material/SmartphoneRounded'
import { api, json } from '../api'
import { ErrorAlert, formatBytes, Loading, PageHeader, statusName } from '../components'
import { MobilePairDialog } from './MobilePairDialog'
import type { Account, Instance, Me, MobilePairInfo, PairInfo, Stats } from '../types'

interface System { ready: boolean; quota_mode: string; quota_enforced: boolean }

export function OverviewPage({ me }: { me: Me }) {
  const [instance, setInstance] = useState<Instance | null>(null)
  const [stats, setStats] = useState<Stats | null>(null)
  const [system, setSystem] = useState<System | null>(null)
  const [users, setUsers] = useState<Account[]>([])
  const [error, setError] = useState<unknown>()
  const [action, setAction] = useState('')
  const [pairOpen, setPairOpen] = useState(false)
  const [pairing, setPairing] = useState<PairInfo | null>(null)
  const [pairError, setPairError] = useState('')
  const [pairLoading, setPairLoading] = useState(false)
  const [copied, setCopied] = useState('')
  const [mobileOpen, setMobileOpen] = useState(false)
  const [mobilePairing, setMobilePairing] = useState<MobilePairInfo | null>(null)
  const [mobileError, setMobileError] = useState('')
  const [mobileLoading, setMobileLoading] = useState(false)

  async function load() {
    try {
      const requests: [Promise<Instance>, Promise<Stats>, Promise<System>] = [
        api(`/fleet/api/instances/${me.id}`),
        api(`/fleet/api/instances/${me.id}/stats`),
        api('/fleet/api/system'),
      ]
      const [nextInstance, nextStats, nextSystem] = await Promise.all(requests)
      setInstance(nextInstance)
      setStats(nextStats)
      setSystem(nextSystem)
      if (me.admin) setUsers(await api('/fleet/api/users'))
    } catch (reason) { setError(reason) }
  }

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => { if (!document.hidden) void load() }, 10000)
    return () => clearInterval(timer)
  }, [])

  async function lifecycle(name: string) {
    setAction(name)
    setError(undefined)
    try {
      await api(`/fleet/api/instances/${me.id}/${name}`, json('POST', {}))
      await load()
    } catch (reason) { setError(reason) } finally { setAction('') }
  }

  async function openPairing() {
    setPairOpen(true)
    setPairing(null)
    setPairError('')
    setPairLoading(true)
    setCopied('')
    try {
      setPairing(await api<PairInfo>(`/fleet/api/instances/${me.id}/pairing`))
    } catch (reason) {
      setPairError(reason instanceof Error ? reason.message : '获取配对码失败')
    } finally { setPairLoading(false) }
  }

  async function openMobilePairing() {
    setMobileOpen(true)
    setMobilePairing(null)
    setMobileError('')
    setMobileLoading(true)
    try {
      setMobilePairing(await api<MobilePairInfo>(`/fleet/api/instances/${me.id}/mobile-pairing`))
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

  if (!instance || !stats || !system) return error ? <ErrorAlert error={error} retry={() => void load()} /> : <Loading />
  const needsProvisioning = instance.status === 'missing' && instance.cpu == null
  const running = instance.status === 'running'
  const resource = (label: string, used: number | null, limit: number | null) => <Box>
    <Stack direction="row" justifyContent="space-between"><Typography>{label}</Typography><Typography color="text.secondary">{formatBytes(used)} / {formatBytes(limit)}</Typography></Stack>
    <LinearProgress variant={used != null && limit ? 'determinate' : 'indeterminate'} value={used != null && limit ? Math.min(100, used / limit * 100) : undefined} sx={{ mt: 1, height: 7, borderRadius: 4 }} />
  </Box>

  return <>
    <PageHeader title={`你好，${me.username}`} description="查看你的 Orca 服务器、实例状态与资源使用情况。" action={<Button variant="contained" startIcon={<OpenInNewRounded />} href={me.instance_url}>打开我的 Orca</Button>} />
    {!system.ready && <Alert severity="warning" sx={{ mb: 3 }}>控制服务尚未就绪，请联系平台管理员。</Alert>}
    {needsProvisioning && <Alert severity="info" sx={{ mb: 3 }}>{me.admin ? '你的 Orca 实例尚未开通。请在“账号与实例”中确认配额并保存实例配置，再启动实例。' : 'Orca 实例尚未开通，请联系管理员配置资源。开通后即可在此启动。'}</Alert>}
    {error != null && <Box mb={2}><ErrorAlert error={error} /></Box>}
    <Grid container spacing={2.5}>
      <Grid size={{ xs: 12, md: 7 }}><Card sx={{ height: '100%' }}><CardContent sx={{ p: 3 }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center"><Box><Typography variant="overline" color="text.secondary">我的实例</Typography><Typography variant="h2" mt={.5}>Orca 工作台</Typography></Box><Chip color={running ? 'success' : instance.status === 'error' ? 'error' : 'default'} label={needsProvisioning ? '未开通' : instance.status === 'missing' ? '待启动' : statusName[instance.status] || '未知'} /></Stack>
        <Stack gap={2.5} mt={4}>{resource('内存', stats.memory_bytes, stats.memory_limit_bytes)}{resource('磁盘', stats.disk_used_bytes, stats.disk_limit_bytes)}<Stack direction="row" justifyContent="space-between"><Typography>CPU 使用率</Typography><Typography>{stats.cpu_percent == null ? '未知' : `${stats.cpu_percent.toFixed(1)}%`}</Typography></Stack></Stack>
        {instance.error && <Alert severity="warning" sx={{ mt: 2 }}>{instance.error}</Alert>}
        <Stack direction="row" gap={1} mt={4} flexWrap="wrap">
          <Button startIcon={<PlayArrowRounded />} variant="contained" disabled={Boolean(action) || needsProvisioning || running} onClick={() => void lifecycle('start')}>启动</Button>
          <Button startIcon={<StopRounded />} disabled={Boolean(action) || instance.status !== 'running'} onClick={() => void lifecycle('stop')}>停止</Button>
          <Button startIcon={<RestartAltRounded />} disabled={Boolean(action) || !running} onClick={() => void lifecycle('restart')}>重启</Button>
        </Stack>
      </CardContent></Card></Grid>
      <Grid size={{ xs: 12, md: 5 }}><Stack gap={2.5} height="100%">
        <Card><CardContent>
          <Typography variant="overline" color="text.secondary">我的 Orca 服务器</Typography>
          <Typography variant="h2" mt={1} sx={{ wordBreak: 'break-all', fontSize: 18 }}>{me.server_address}</Typography>
          <Typography variant="body2" color="text.secondary" mt={1}>Web 工作台和官方桌面客户端都连接这个地址。</Typography>
          <Stack direction="row" gap={1} mt={2.5} flexWrap="wrap">
            <Button variant="contained" startIcon={<OpenInNewRounded />} href={me.instance_url}>打开 Web 工作台</Button>
            <Button variant="outlined" startIcon={<LinkRounded />} disabled={!running || pairLoading} onClick={() => void openPairing()}>获取配对码</Button>
            <Button variant="outlined" startIcon={<SmartphoneRounded />} disabled={!running || mobileLoading} onClick={() => void openMobilePairing()}>手机配对</Button>
          </Stack>
        </CardContent></Card>
        <Card><CardContent>
          <Typography variant="overline" color="text.secondary">配额策略</Typography>
          <Typography variant="h2" mt={1}>{system.quota_enforced ? '硬配额已启用' : '磁盘硬配额未启用'}</Typography>
          <Typography variant="body2" color="text.secondary" mt={1}>{system.quota_mode || '模式未知'} · CPU/内存/PID 由 Docker 限制；磁盘限制 {stats.disk_enforced === true ? '已执行' : '当前未强制执行'}</Typography>
        </CardContent></Card>
        {me.admin && <Card><CardContent>
          <Typography variant="overline" color="text.secondary">账号概况</Typography>
          <Typography variant="h2" mt={1}>{users.filter((user) => !user.disabled).length} 个可用账号</Typography>
          <Typography variant="body2" color="text.secondary" mt={1}>共 {users.length} 个账号，{users.filter((user) => user.admin).length} 位管理员</Typography>
        </CardContent></Card>}
      </Stack></Grid>
    </Grid>

    <Dialog open={pairOpen} onClose={() => setPairOpen(false)} maxWidth="md" fullWidth>
      <DialogTitle>连接你的 Orca</DialogTitle>
      <DialogContent>
        <Stack gap={2.5} pt={1}>
          <Alert severity="warning">配对链接等同于密码，请只发送给本人，不要公开。</Alert>
          {pairLoading && <Loading label="正在获取配对码…" />}
          {pairError && <Alert severity="error">{pairError}</Alert>}
          {pairing && <>
            <Box>
              <Typography variant="subtitle2" mb={1}>服务器地址</Typography>
              <Stack direction="row" gap={1} alignItems="center"><TextField fullWidth value={pairing.serverAddress} inputProps={{ readOnly: true }} /><Button startIcon={<ContentCopyRounded />} onClick={() => void copy('server', pairing.serverAddress)}>{copied === 'server' ? '已复制' : '复制'}</Button></Stack>
            </Box>
            <Box>
              <Typography variant="subtitle2" mb={1}>桌面客户端配对码（官方 Orca 客户端 → Settings → Remote Orca Servers → Add server）</Typography>
              <Stack direction="row" gap={1} alignItems="flex-start"><TextField fullWidth multiline minRows={3} value={pairing.pairingUrl} inputProps={{ readOnly: true, style: { fontFamily: 'monospace', fontSize: 12 } }} /><Button startIcon={<ContentCopyRounded />} onClick={() => void copy('pair', pairing.pairingUrl)}>{copied === 'pair' ? '已复制' : '复制'}</Button></Stack>
            </Box>
            <Box>
              <Typography variant="subtitle2" mb={1}>浏览器直接进入（Web 客户端）</Typography>
              <Stack direction="row" gap={1} alignItems="center" flexWrap="wrap"><Button variant="outlined" startIcon={<OpenInNewRounded />} href={pairing.webClientUrl} target="_blank" rel="noopener noreferrer">打开 Web 客户端</Button><Button startIcon={<ContentCopyRounded />} onClick={() => void copy('web', pairing.webClientUrl)}>{copied === 'web' ? '已复制' : '复制链接'}</Button></Stack>
            </Box>
          </>}
        </Stack>
      </DialogContent>
      <DialogActions><Button onClick={() => setPairOpen(false)}>关闭</Button></DialogActions>
    </Dialog>
    <MobilePairDialog open={mobileOpen} onClose={() => setMobileOpen(false)} username={me.username} loading={mobileLoading} error={mobileError} pairing={mobilePairing} />
  </>
}
