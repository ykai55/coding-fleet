import { useEffect, useState } from 'react'
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from '@mui/material'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import { Loading } from '../components'
import type { MobilePairInfo } from '../types'

export function MobilePairDialog({ open, onClose, username, loading, error, pairing }: {
  open: boolean
  onClose: () => void
  username?: string
  loading: boolean
  error: string
  pairing: MobilePairInfo | null
}) {
  const [copied, setCopied] = useState(false)
  useEffect(() => { if (open) setCopied(false) }, [open])

  async function copy() {
    if (!pairing) return
    try {
      await navigator.clipboard.writeText(pairing.pairingUrl)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1800)
    } catch { setCopied(false) }
  }

  return <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
    <DialogTitle>{username ? `${username} 的手机配对` : '手机配对'}</DialogTitle>
    <DialogContent>
      <Stack gap={2.5} pt={1}>
        <Alert severity="warning">手机配对码等同于密码，请只在自己的手机上使用，不要转发给他人。</Alert>
        {loading && <Loading label="正在生成手机配对码…" />}
        {error && <Alert severity="error">{error}</Alert>}
        {pairing && <>
          <Alert severity="info">用 Orca 手机 App 扫描下面的二维码；或在手机 App 点“粘贴配对码”粘贴下方链接。手机配对码与桌面端配对码不通用。</Alert>
          <Box textAlign="center">
            <Box component="img" src={pairing.qrDataUrl} alt="Orca 手机配对二维码" sx={{ width: 270, height: 270, bgcolor: '#fff', p: 1.5, borderRadius: 2, border: '1px solid #dce3e1' }} />
          </Box>
          <Box>
            <Typography variant="subtitle2" mb={1}>手机配对码</Typography>
            <Stack direction="row" gap={1} alignItems="flex-start">
              <TextField fullWidth multiline minRows={3} value={pairing.pairingUrl} inputProps={{ readOnly: true, style: { fontFamily: 'monospace', fontSize: 12 } }} />
              <Button startIcon={<ContentCopyRounded />} onClick={() => void copy()}>{copied ? '已复制' : '复制'}</Button>
            </Stack>
          </Box>
          <Typography variant="body2" color="text.secondary" sx={{ wordBreak: 'break-all' }}>
            服务器地址：{pairing.serverAddress} · 模式：{pairing.connectionMode === 'local-only' ? '直连（无需 Orca Relay）' : (pairing.connectionMode || '直连')}
          </Typography>
        </>}
      </Stack>
    </DialogContent>
    <DialogActions><Button onClick={onClose}>关闭</Button></DialogActions>
  </Dialog>
}
