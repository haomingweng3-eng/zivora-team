import type { CapacitorConfig } from '@capacitor/cli'

const config: CapacitorConfig = {
  appId: 'com.phonework.grokbot',
  appName: 'Zivora',
  webDir: 'dist',
  // Bridge calls now contain private notes, OCR and model inputs.
  loggingBehavior: 'none',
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
