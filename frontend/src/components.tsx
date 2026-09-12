import type { ReactNode } from 'react'
import { Alert, Box, Button, Card, CardContent, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Typography } from '@mui/material'

export function PageHeader({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" alignItems={{ sm: 'center' }} gap={2} mb={3}>
    <Box><Typography variant="h1">{title}</Typography><Typography color="text.secondary" mt={0.5}>{description}</Typography></Box>{action}
  </Stack>
}

export function Loading({ label = '正在加载…' }: { label?: string }) {
  return <Stack alignItems="center" justifyContent="center" minHeight={260} gap={2}><CircularProgress size={30} /><Typography color="text.secondary">{label}</Typography></Stack>
}

export function Empty({ title, detail }: { title: string; detail: string }) {
  return <Card><CardContent sx={{ py: 6, textAlign: 'center' }}><Typography variant="h3">{title}</Typography><Typography color="text.secondary" mt={1}>{detail}</Typography></CardContent></Card>
}

export function ErrorAlert({ error, retry }: { error: unknown; retry?: () => void }) {
  return <Alert severity="error" action={retry && <Button color="inherit" onClick={retry}>重试</Button>}>{error instanceof Error ? error.message : '请求失败，请稍后重试'}</Alert>
}

export function ConfirmDialog({ open, title, detail, confirmText = '确认', danger = false, busy = false, onClose, onConfirm }: {
  open: boolean; title: string; detail: ReactNode; confirmText?: string; danger?: boolean; busy?: boolean; onClose: () => void; onConfirm: () => void
}) {
  return <Dialog open={open} onClose={busy ? undefined : onClose}><DialogTitle>{title}</DialogTitle><DialogContent><Typography color="text.secondary">{detail}</Typography></DialogContent><DialogActions><Button onClick={onClose} disabled={busy}>取消</Button><Button variant="contained" color={danger ? 'error' : 'primary'} onClick={onConfirm} disabled={busy}>{busy ? '处理中…' : confirmText}</Button></DialogActions></Dialog>
}

export const statusName: Record<string, string> = { running: '运行中', stopped: '已停止', missing: '未配置', error: '异常', starting: '启动中', created: '已创建', unknown: '未知' }
export const formatBytes = (value?: number | null) => value == null ? '未知' : value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(1)} GiB` : `${(value / 1024 ** 2).toFixed(0)} MiB`
