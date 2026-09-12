import { useEffect, useState } from 'react'
import { Alert, Box, Button, Card, CardContent, Checkbox, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, Grid, Stack, TextField, Typography } from '@mui/material'
import PublishRounded from '@mui/icons-material/PublishRounded'
import DownloadRounded from '@mui/icons-material/DownloadRounded'
import UploadFileRounded from '@mui/icons-material/UploadFileRounded'
import { api, ApiError, json } from '../api'
import { ConfirmDialog, Empty, ErrorAlert, Loading, PageHeader } from '../components'
import { useDraft } from '../DraftContext'
import { validateReleaseLimits } from '../files'
import type { DraftEnvelope, Release } from '../types'
import { publishDraftRevision } from '../publish'

interface ReleaseSummary { id: string; created_at: string }
interface Releases { current: string | null; releases: ReleaseSummary[] }

export function ReleasesPage() {
  const draft = useDraft()
  const [data, setData] = useState<Releases | null>(null)
  const [active, setActive] = useState<Release | null>(null)
  const [error, setError] = useState<unknown>()
  const [publishPreview, setPublishPreview] = useState<{ envelope: DraftEnvelope; dirty: boolean } | null>(null)
  const [rawOpen, setRawOpen] = useState(false)
  const [activate, setActivate] = useState<string | null>(null)
  const [loadId, setLoadId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function load() {
    try { setData(await api('/fleet/api/releases')) } catch (reason) { setError(reason) }
  }
  useEffect(() => { void load() }, [])
  useEffect(() => {
    if (!data?.current) { setActive(null); return }
    api<Release>(`/fleet/api/releases/${encodeURIComponent(data.current)}`).then(setActive).catch(setError)
  }, [data?.current])

  if (!draft.envelope || !data) return error ? <ErrorAlert error={error} retry={() => void load()} /> : <Loading />

  async function publish(id: string, activateAfter: boolean) {
    if (!publishPreview) return
    setBusy(true); setError(undefined)
    try {
      const before = draft.current()
      if (before.remoteRevision !== null) throw new Error('检测到服务器有更新，请加载最新版后再发布')
      if (JSON.stringify(before.envelope?.release) !== JSON.stringify(publishPreview.envelope.release)) throw new Error('预览后草稿已变化，请关闭并重新确认发布内容')
      let confirmed = publishPreview.envelope
      if (publishPreview.dirty) {
        confirmed = await draft.save()
        if (JSON.stringify(draft.current().envelope?.release) !== JSON.stringify(confirmed.release)) throw new Error('保存期间草稿又有修改，本次未发布；请保存并重新预览')
        setPublishPreview({ envelope: confirmed, dirty: false })
      }
      validateReleaseLimits({ ...confirmed.release, id })
      await publishDraftRevision({ revision: confirmed.revision, id, activate: activateAfter })
      setPublishPreview(null)
      await load()
    } catch (reason) { if(reason instanceof ApiError&&reason.status===409)draft.reportConflict();setError(reason) } finally { setBusy(false) }
  }

  async function doActivate() {
    if (!activate) return
    setBusy(true)
    try { await api(`/fleet/api/releases/${encodeURIComponent(activate)}/activate`, json('POST', {})); setActivate(null); await load() }
    catch (reason) { setError(reason) } finally { setBusy(false) }
  }
  async function doLoad() {
    if (!loadId) return
    setBusy(true)
    try { await draft.loadRelease(loadId); setLoadId(null) } catch (reason) { setError(reason) } finally { setBusy(false) }
  }
  function exportDraft() {
    const blob = new Blob([JSON.stringify(draft.envelope!.release, null, 2)], { type: 'application/json' })
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'coding-fleet-draft.json'; link.click(); URL.revokeObjectURL(link.href)
  }
  const sections = [['模型与运行配置', 'config'], ['公共指令', 'rules'], ['SKILL', 'skills']] as const
  const changed = active ? sections.filter(([, key]) => JSON.stringify(active[key]) !== JSON.stringify(draft.envelope!.release[key])).map(([label]) => label) : sections.map(([label]) => label)

  return <>
    <PageHeader title="版本发布" description="预览共享草稿，通过 revision CAS 原子创建不可变版本。" action={<Stack direction="row" gap={1}><Button startIcon={<DownloadRounded />} onClick={exportDraft}>导出草稿</Button><Button variant="contained" startIcon={<PublishRounded />} onClick={() => setPublishPreview({ envelope: draft.envelope!, dirty: draft.dirty })} disabled={draft.remoteRevision !== null}>发布新版本</Button></Stack>} />
    {draft.remoteRevision !== null && <Alert severity="warning" sx={{ mb: 2 }}>服务器已有更新，加载最新版前禁止发布。</Alert>}
    {error && <Box mb={2}><ErrorAlert error={error} /></Box>}
    <Grid container spacing={2.5}>
      <Grid size={{ xs: 12, lg: 5 }}><Card><CardContent><Typography variant="h2">草稿概览</Typography><Stack gap={1.5} mt={2}><Typography>Revision：{draft.envelope.revision}</Typography><Typography>Provider：{Object.keys((draft.envelope.release.config.provider ?? {}) as object).length}</Typography><Typography>MCP：{Object.keys((draft.envelope.release.config.mcp ?? {}) as object).length}</Typography><Typography>公共指令：{Object.keys(draft.envelope.release.rules).length}</Typography><Typography>SKILL：{Object.keys(draft.envelope.release.skills).length}</Typography></Stack><Typography fontWeight={700} mt={3}>相对当前激活版本</Typography><Stack direction="row" gap={1} mt={1} flexWrap="wrap">{changed.length ? changed.map((label) => <Chip key={label} color="warning" size="small" label={`${label}有变化`} />) : <Chip color="success" size="small" label="内容一致" />}</Stack><Button startIcon={<UploadFileRounded />} sx={{ mt: 3 }} onClick={() => setRawOpen(true)}>高级 JSON 导入 / 预览</Button></CardContent></Card></Grid>
      <Grid size={{ xs: 12, lg: 7 }}><Card><CardContent><Typography variant="h2">历史版本</Typography><Typography color="text.secondary" mt={1}>当前激活：{data.current || '无'}。激活只修改版本指针，不会重启实例。</Typography><Stack gap={1} mt={2}>{data.releases.map((item) => <Stack key={item.id} direction={{ xs: 'column', sm: 'row' }} alignItems={{ sm: 'center' }} gap={1} p={1.5} border={1} borderColor="divider" borderRadius={2}><Box flex={1}><Typography fontWeight={700}>{item.id}{data.current === item.id ? ' · 当前' : ''}</Typography><Typography variant="caption" color="text.secondary">{new Date(item.created_at).toLocaleString('zh-CN')}</Typography></Box><Button onClick={() => setLoadId(item.id)}>载入为草稿</Button><Button variant="outlined" disabled={data.current === item.id} onClick={() => setActivate(item.id)}>激活</Button></Stack>)}</Stack>{!data.releases.length && <Empty title="尚无发布版本" detail="保存草稿后发布第一个不可变版本。" />}</CardContent></Card></Grid>
    </Grid>
    <PublishDialog key={`${publishPreview?.envelope.revision}:${publishPreview?.dirty}`} open={publishPreview !== null} busy={busy} revision={publishPreview?.envelope.revision ?? 0} dirty={publishPreview?.dirty ?? false} onClose={() => setPublishPreview(null)} onPublish={publish} />
    {rawOpen && <RawDialog open release={draft.envelope.release} onClose={() => setRawOpen(false)} onApply={(release) => { draft.setRelease(release); setRawOpen(false) }} />}
    <ConfirmDialog open={activate !== null} title={`激活版本 ${activate ?? ''}？`} detail="新版本将在每个实例下次容器启动时采用，不会自动重启当前运行实例。" busy={busy} confirmText="确认激活" onClose={() => setActivate(null)} onConfirm={() => void doActivate()} />
    <ConfirmDialog open={loadId !== null} title={`载入 ${loadId ?? ''} 为草稿？`} detail="历史版本内容将替换当前草稿的 config、rules 和 skills；载入后仍需显式保存。" busy={busy} confirmText="载入草稿" onClose={() => setLoadId(null)} onConfirm={() => void doLoad()} />
  </>
}

function PublishDialog({ open, busy, revision, dirty, onClose, onPublish }: { open: boolean; busy: boolean; revision: number; dirty: boolean; onClose: () => void; onPublish: (id: string, activate: boolean) => Promise<void> }) {
  const [id, setId] = useState(''); const [activate, setActivate] = useState(false)
  const valid = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(id) && !['current', 'draft'].includes(id)
  return <Dialog open={open} onClose={busy ? undefined : onClose}><DialogTitle>发布不可变版本</DialogTitle><DialogContent><Stack gap={2} pt={1}><Alert severity={dirty ? 'warning' : 'info'}>本次预览基于 revision {revision}。{dirty ? '将先保存此快照；保存期间若又发生编辑，本次发布会被阻止。' : '将通过 revision CAS 原子发布。'}</Alert><TextField label="唯一版本 ID" required value={id} onChange={(event) => setId(event.target.value)} helperText="1–64 位字母、数字、横线或下划线；发布后不可覆盖" /><FormControlLabel control={<Checkbox checked={activate} onChange={(event) => setActivate(event.target.checked)} />} label="发布后立即激活（仅在实例下次启动时采用）" /><Alert severity="info">发布不会自动重启任何实例。</Alert></Stack></DialogContent><DialogActions><Button onClick={onClose} disabled={busy}>取消</Button><Button variant="contained" disabled={!valid || busy} onClick={() => void onPublish(id, activate)}>{busy ? (dirty ? '保存并发布中…' : '发布中…') : (dirty ? '保存草稿并发布' : '发布版本')}</Button></DialogActions></Dialog>
}

export function RawDialog({ open, release, onClose, onApply }: { open: boolean; release: Release; onClose: () => void; onApply: (release: Release) => void }) {
  const [raw, setRaw] = useState(JSON.stringify(release, null, 2)); const [error, setError] = useState('')
  function apply() { try { const value = JSON.parse(raw) as Release; if (!value || typeof value.config !== 'object' || typeof value.rules !== 'object' || typeof value.skills !== 'object') throw new Error('必须包含 config、rules、skills 对象'); onApply({ ...value, id: 'draft' }) } catch (reason) { setError(reason instanceof Error ? reason.message : 'JSON 无效') } }
  return <Dialog open={open} onClose={onClose} maxWidth="lg"><DialogTitle>高级草稿 JSON</DialogTitle><DialogContent>{error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}<Alert severity="warning" sx={{ mb: 2 }}>完整 JSON 仅用于高级导入和未知字段检查。导入会替换内存草稿，但仍需显式保存。</Alert><TextField fullWidth multiline minRows={22} value={raw} onChange={(event) => setRaw(event.target.value)} inputProps={{ spellCheck: false, 'aria-label': '完整草稿 JSON' }} /></DialogContent><DialogActions><Button onClick={onClose}>取消</Button><Button variant="contained" onClick={apply}>应用到草稿</Button></DialogActions></Dialog>
}
