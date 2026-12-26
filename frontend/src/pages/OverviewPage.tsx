import { useEffect, useState } from 'react'
import { Alert, Box, Button, Card, CardContent, Chip, Grid, LinearProgress, Stack, Typography } from '@mui/material'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import StopRounded from '@mui/icons-material/StopRounded'
import RestartAltRounded from '@mui/icons-material/RestartAltRounded'
import { api, json } from '../api'
import { ErrorAlert, formatBytes, Loading, PageHeader, statusName } from '../components'
import type { Account, Instance, Me, Stats } from '../types'

interface System { ready: boolean; quota_mode: string; quota_enforced: boolean }

export function OverviewPage({ me }: { me: Me }) {
  const [instance, setInstance] = useState<Instance | null>(null); const [stats, setStats] = useState<Stats | null>(null)
  const [system, setSystem] = useState<System | null>(null); const [users, setUsers] = useState<Account[]>([])
  const [error, setError] = useState<unknown>(); const [action, setAction] = useState('')
  async function load() {
    try {
      const requests: [Promise<Instance>, Promise<Stats>, Promise<System>] = [api(`/fleet/api/instances/${me.id}`), api(`/fleet/api/instances/${me.id}/stats`), api('/fleet/api/system')]
      const [nextInstance, nextStats, nextSystem] = await Promise.all(requests)
      setInstance(nextInstance); setStats(nextStats); setSystem(nextSystem)
      if (me.admin) setUsers(await api('/fleet/api/users'))
    } catch (reason) { setError(reason) }
  }
  useEffect(() => { void load(); const timer = window.setInterval(() => { if (!document.hidden) void load() }, 10000); return () => clearInterval(timer) }, [])
  async function lifecycle(name: string) { setAction(name); try { await api(`/fleet/api/instances/${me.id}/${name}`, json('POST', {})); await load() } catch (reason) { setError(reason) } finally { setAction('') } }
  if (!instance || !stats || !system) return error ? <ErrorAlert error={error} retry={() => void load()} /> : <Loading />
  const needsProvisioning = instance.status === 'missing' && instance.cpu == null
  const resource = (label: string, used: number | null, limit: number | null) => <Box><Stack direction="row" justifyContent="space-between"><Typography>{label}</Typography><Typography color="text.secondary">{formatBytes(used)} / {formatBytes(limit)}</Typography></Stack><LinearProgress variant={used != null && limit ? 'determinate' : 'indeterminate'} value={used != null && limit ? Math.min(100, used / limit * 100) : undefined} sx={{ mt: 1, height: 7, borderRadius: 4 }} /></Box>
  return <><PageHeader title={`你好，${me.username}`} description="查看开发机状态、平台就绪度与资源使用情况。" action={<Button variant="contained" href={me.instance_url} target="_blank" rel="noopener noreferrer">打开开发机</Button>} />
    {!system.ready && <Alert severity="warning" sx={{ mb: 3 }}>控制服务尚未就绪，请联系平台管理员。</Alert>}
    {needsProvisioning && <Alert severity="info" sx={{ mb: 3 }}>{me.admin ? '开发机尚未开通。请在“账号与实例”中选择自己的账号，确认配额并保存实例配置，再启动开发机。' : '开发机尚未开通，请联系管理员配置资源。开通后即可在此启动。'}</Alert>}
    <Grid container spacing={2.5}>
      <Grid size={{ xs: 12, md: 7 }}><Card sx={{ height: '100%' }}><CardContent sx={{ p: 3 }}><Stack direction="row" justifyContent="space-between" alignItems="center"><Box><Typography variant="overline" color="text.secondary">我的实例</Typography><Typography variant="h2" mt={.5}>开发工作站</Typography></Box><Chip color={instance.status === 'running' ? 'success' : instance.status === 'error' ? 'error' : 'default'} label={needsProvisioning ? '未开通' : instance.status === 'missing' ? '待启动' : statusName[instance.status] || '未知'} /></Stack>
        <Stack gap={2.5} mt={4}>{resource('内存', stats.memory_bytes, stats.memory_limit_bytes)}{resource('磁盘', stats.disk_used_bytes, stats.disk_limit_bytes)}<Stack direction="row" justifyContent="space-between"><Typography>CPU 使用率</Typography><Typography>{stats.cpu_percent == null ? '未知' : `${stats.cpu_percent.toFixed(1)}%`}</Typography></Stack></Stack>
        <Stack direction="row" gap={1} mt={4} flexWrap="wrap"><Button startIcon={<PlayArrowRounded />} variant="contained" disabled={Boolean(action) || needsProvisioning || instance.status === 'running'} onClick={() => void lifecycle('start')}>启动</Button><Button startIcon={<StopRounded />} disabled={Boolean(action) || instance.status !== 'running'} onClick={() => void lifecycle('stop')}>停止</Button><Button startIcon={<RestartAltRounded />} disabled={Boolean(action) || instance.status !== 'running'} onClick={() => void lifecycle('restart')}>重启</Button></Stack>
      </CardContent></Card></Grid>
      <Grid size={{ xs: 12, md: 5 }}><Stack gap={2.5} height="100%"><Card><CardContent><Typography variant="overline" color="text.secondary">当前公共版本</Typography><Typography variant="h2" mt={1}>{instance.applied_release == null ? '未知' : instance.applied_release || '未采用'}</Typography><Typography variant="body2" color="text.secondary" mt={1}>新激活版本会在实例下次启动时采用。</Typography></CardContent></Card>
        <Card><CardContent><Typography variant="overline" color="text.secondary">配额策略</Typography><Typography variant="h2" mt={1}>{system.quota_enforced ? '硬配额已启用' : '磁盘硬配额未启用'}</Typography><Typography variant="body2" color="text.secondary" mt={1}>{system.quota_mode || '模式未知'} · 磁盘限制 {stats.disk_enforced === true ? '已执行' : stats.disk_enforced === false ? '未执行' : '未知'}</Typography></CardContent></Card>
        {me.admin && <Card><CardContent><Typography variant="overline" color="text.secondary">账号概况</Typography><Typography variant="h2" mt={1}>{users.filter((user) => !user.disabled).length} 个可用账号</Typography><Typography variant="body2" color="text.secondary" mt={1}>共 {users.length} 个账号，{users.filter((user) => user.admin).length} 位管理员</Typography></CardContent></Card>}
      </Stack></Grid>
    </Grid>{error && <Box mt={2}><ErrorAlert error={error} /></Box>}</>
}
