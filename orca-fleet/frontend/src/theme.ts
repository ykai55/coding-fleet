import { createTheme } from '@mui/material/styles'

export const theme = createTheme({
  palette: {
    mode: 'light',
    primary: { main: '#176b67', dark: '#0e4d4a', light: '#d7efeb' },
    secondary: { main: '#c36c36' },
    background: { default: '#f3f5f4', paper: '#ffffff' },
    text: { primary: '#172329', secondary: '#5b676c' },
    divider: '#dce3e1',
  },
  typography: {
    fontFamily: 'Inter, "Noto Sans SC", "PingFang SC", system-ui, sans-serif',
    h1: { fontSize: '2rem', fontWeight: 750, letterSpacing: '-0.03em' },
    h2: { fontSize: '1.35rem', fontWeight: 720 },
    h3: { fontSize: '1.05rem', fontWeight: 700 },
    button: { textTransform: 'none', fontWeight: 650 },
  },
  shape: { borderRadius: 12 },
  components: {
    MuiButton: { defaultProps: { disableElevation: true } },
    MuiCard: { styleOverrides: { root: { border: '1px solid #dce3e1', boxShadow: '0 3px 16px rgba(27,49,52,.045)' } } },
    MuiTextField: { defaultProps: { size: 'small' } },
    MuiDialog: { defaultProps: { fullWidth: true } },
  },
})
