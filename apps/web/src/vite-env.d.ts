/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string
  readonly VITE_DATA_SOURCE?: 'api' | 'fixture'
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
