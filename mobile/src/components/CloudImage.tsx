import React, { useEffect, useState } from 'react'
import { cloudClient } from '../services/cloudClient'

// In-memory Blob URL cache so chat & gallery images load once via fetch()
// (completely bypasses Chromium WebView's https:// mixed-content auto-upgrade on LAN HTTP servers!)
const blobUrlCache = new Map<string, string>()

interface CloudImageProps {
  src?: string
  alt: string
  className?: string
}

export const CloudImage: React.FC<CloudImageProps> = ({ src = '', alt, className }) => {
  const [resolvedSrc, setResolvedSrc] = useState<string | null>(() => {
    if (!src) return null
    if (src.startsWith('blob:') || src.startsWith('data:')) return src
    return blobUrlCache.get(src) || null
  })
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!src) return
    if (src.startsWith('blob:') || src.startsWith('data:')) {
      setResolvedSrc(src)
      setFailed(false)
      return
    }
    const cached = blobUrlCache.get(src)
    if (cached) {
      setResolvedSrc(cached)
      setFailed(false)
      return
    }

    let cancelled = false
    setFailed(false)

    const token = cloudClient.getToken()
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}

    fetch(src, { headers })
      .then((resp) => {
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
        return resp.blob()
      })
      .then((blob) => {
        if (cancelled) return
        const url = URL.createObjectURL(blob)
        blobUrlCache.set(src, url)
        setResolvedSrc(url)
      })
      .catch(() => {
        if (!cancelled) {
          // Last-resort fallback to direct src
          setResolvedSrc(src)
          setFailed(true)
        }
      })

    return () => {
      cancelled = true
    }
  }, [src])

  if (!resolvedSrc) {
    return (
      <div className="flex h-32 w-full items-center justify-center rounded-xl bg-black/[0.05] text-[12px] text-black/45">
        图片加载中…
      </div>
    )
  }

  return (
    <img
      src={resolvedSrc}
      alt={alt}
      className={className}
      onError={() => {
        if (!failed) setFailed(true)
      }}
    />
  )
}
