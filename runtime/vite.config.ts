import config from './packages/web/vite.config';
import { mergeConfig } from 'vite';
export default mergeConfig(config, { build: { reportCompressedSize: false } });
