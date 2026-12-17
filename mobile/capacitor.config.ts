import type { CapacitorConfig } from '@capacitor/cli'

const config: CapacitorConfig = {
  appId: 'com.phonework.grokbot',
  appName: 'Grok Bot',
  webDir: 'dist',
  server: {
    androidScheme: 'https',
    cleartext: true,
  },
  android: {
    backgroundColor: '#f2f2f7',
    allowMixedContent: true,
  },
}

export default config
