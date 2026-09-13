import config from './packages/web/vite.config';
import { mergeConfig } from 'vite';
export default mergeConfig(config, {
  build: { reportCompressedSize: false },
  plugins: [{
    name: 'fleet-default-language',
    transformIndexHtml() {
      return [{
        tag: 'script',
        children: 'window.__OPENCHAMBER_HOST_LANGUAGE__ = "zh-CN";',
        injectTo: 'head-prepend' as const,
      }];
    },
  }],
});
