import React, { useId } from 'react'
import { Star } from 'lucide-react'
import type { BotShape, BotStatus } from '../types'

interface BotAvatarProps {
  shape: BotShape
  color: string
  size?: number
  eyeTilt?: number
  isPrimary?: boolean
  status?: BotStatus
  animate?: boolean
  className?: string
}

export const BOT_COLOR_PALETTE = [
  { name: '可可棕', hex: '#8C5835' },
  { name: '极光紫', hex: '#7B4CE2' },
  { name: '曜石黑', hex: '#18181B' },
  { name: '深海蓝', hex: '#0071EC' },
  { name: '松石绿', hex: '#0D9488' },
  { name: '珊瑚橙', hex: '#EA580C' },
  { name: '莓果粉', hex: '#DB2777' },
  { name: '森野绿', hex: '#28A745' },
  { name: '琥珀金', hex: '#D97706' },
]

export const BOT_SHAPES: { id: BotShape; label: string }[] = [
  { id: 'cloud', label: '云朵' },
  { id: 'circle', label: '圆形' },
  { id: 'squircle', label: '圆角方' },
  { id: 'blob', label: '水滴团' },
  { id: 'clover', label: '四叶草' },
  { id: 'flower', label: '花朵' },
  { id: 'star', label: '星星' },
  { id: 'heart', label: '爱心' },
  { id: 'shield', label: '盾牌' },
  { id: 'hex', label: '六边形' },
  { id: 'gem', label: '宝石' },
  { id: 'egg', label: '蛋形' },
]

function renderShapePath(shape: BotShape, fill: string, stroke?: string) {
  switch (shape) {
    case 'cloud':
      return (
        <path
          d="M23.5 52C14.8 52 8 45.8 8 38.2C8 32.1 12.4 26.9 18.4 25.4C19.6 16.5 27.1 10 36.2 10C41.8 10 46.8 12.6 50.1 16.7C51.7 16.2 53.4 16 55.2 16C63.6 16 70.4 22.3 71.1 30.4C75.7 32.2 79 36.6 79 41.8C79 47.7 74.1 52 67.6 52H23.5Z"
          transform="translate(-3.5, 9) scale(0.95)"
          fill={fill}
        />
      )
    case 'circle':
      return <circle cx="40" cy="40" r="34" fill={fill} />
    case 'squircle':
      return <rect x="8" y="8" width="64" height="64" rx="22" fill={fill} />
    case 'blob':
      return (
        <path
          d="M40 7C58 7 72 18 73 36C74 54 62 72 41 73C20 74 7 58 8 39C9 20 22 7 40 7Z"
          fill={fill}
        />
      )
    case 'clover':
      return (
        <g fill={fill}>
          <circle cx="28" cy="28" r="19" />
          <circle cx="52" cy="28" r="19" />
          <circle cx="28" cy="52" r="19" />
          <circle cx="52" cy="52" r="19" />
          <rect x="24" y="24" width="32" height="32" />
        </g>
      )
    case 'flower':
      return (
        <g fill={fill}>
          <circle cx="40" cy="21" r="15" />
          <circle cx="58" cy="34" r="15" />
          <circle cx="51" cy="55" r="15" />
          <circle cx="29" cy="55" r="15" />
          <circle cx="22" cy="34" r="15" />
          <circle cx="40" cy="40" r="20" />
        </g>
      )
    case 'star':
      return (
        <path
          d="M40 6L49.5 25.5L71 28.5L55.5 43.5L59 65L40 55L21 65L24.5 43.5L9 28.5L30.5 25.5L40 6Z"
          stroke={stroke || fill}
          strokeWidth="6"
          strokeLinejoin="round"
          fill={fill}
        />
      )
    case 'heart':
      return (
        <path
          d="M40 70C40 70 10 52 10 30C10 18.5 18.8 10 29 10C34.5 10 38.4 13 40 16.5C41.6 13 45.5 10 51 10C61.2 10 70 18.5 70 30C70 52 40 70 40 70Z"
          fill={fill}
        />
      )
    case 'shield':
      return (
        <path
          d="M40 7L68 17V39C68 56.5 55.8 68.2 40 73C24.2 68.2 12 56.5 12 39V17L40 7Z"
          fill={fill}
        />
      )
    case 'hex':
      return (
        <path
          d="M40 6L69 22.5V57.5L40 74L11 57.5V22.5L40 6Z"
          stroke={stroke || fill}
          strokeWidth="5"
          strokeLinejoin="round"
          fill={fill}
        />
      )
    case 'gem':
      return (
        <path
          d="M23 12H57L72 30L40 71L8 30L23 12Z"
          stroke={stroke || fill}
          strokeWidth="4"
          strokeLinejoin="round"
          fill={fill}
        />
      )
    case 'egg':
      return (
        <path
          d="M40 7C57 7 68 29 68 47C68 63 56 73 40 73C24 73 12 63 12 47C12 29 23 7 40 7Z"
          fill={fill}
        />
      )
  }
}

export const BotAvatar: React.FC<BotAvatarProps> = ({
  shape,
  color,
  size = 44,
  eyeTilt = 0,
  isPrimary = false,
  status,
  animate = true,
  className = '',
}) => {
  const uid = useId().replace(/:/g, '')
  const bodyGradId = `bot-body-${uid}`
  const specGradId = `bot-spec-${uid}`
  const rimGradId = `bot-rim-${uid}`
  const eyeYOffset = shape === 'cloud' ? 3 : shape === 'egg' ? 3 : 0

  return (
    <div
      className={`relative inline-flex shrink-0 items-center justify-center select-none ${className}`}
      style={{ width: size, height: size }}
    >
      <svg
        viewBox="0 0 80 80"
        width={size}
        height={size}
        className="overflow-visible"
        style={{
          filter: `drop-shadow(0 5px 11px color-mix(in srgb, ${color} 26%, rgba(0, 0, 0, 0.12))) drop-shadow(0 1px 2px rgba(0, 0, 0, 0.08))`,
        }}
      >
        <defs>
          {/* Sculpted Apple matte-ceramic directional body lighting */}
          <linearGradient id={bodyGradId} x1="25%" y1="0%" x2="75%" y2="100%">
            <stop offset="0%" stopColor={`color-mix(in srgb, ${color} 86%, white)`} />
            <stop offset="48%" stopColor={color} />
            <stop offset="100%" stopColor={`color-mix(in srgb, ${color} 82%, black)`} />
          </linearGradient>
          {/* Soft studio top-left specular dome highlight */}
          <radialGradient id={specGradId} cx="36%" cy="22%" r="58%">
            <stop offset="0%" stopColor="#FFFFFF" stopOpacity="0.34" />
            <stop offset="48%" stopColor="#FFFFFF" stopOpacity="0.06" />
            <stop offset="100%" stopColor="#FFFFFF" stopOpacity="0" />
          </radialGradient>
          {/* Subtle bottom ambient bounce light */}
          <linearGradient id={rimGradId} x1="0%" y1="65%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#000000" stopOpacity="0" />
            <stop offset="100%" stopColor="#000000" stopOpacity="0.16" />
          </linearGradient>
        </defs>

        {/* Sculpted ceramic silhouette */}
        {renderShapePath(shape, `url(#${bodyGradId})`, `url(#${bodyGradId})`)}
        {/* Top-left studio catchlight */}
        {renderShapePath(shape, `url(#${specGradId})`, 'none')}
        {/* Bottom depth grounding */}
        {renderShapePath(shape, `url(#${rimGradId})`, 'none')}

        {/* Iconic vertical pill eyes with crisp soft depth */}
        <g
          transform={`translate(0, ${eyeYOffset}) rotate(${eyeTilt} 40 40)`}
          className={animate ? 'bot-eyes-blink' : ''}
        >
          <rect
            x="29.5"
            y="32.4"
            width="7.2"
            height="17"
            rx="3.6"
            fill="rgba(0,0,0,0.14)"
          />
          <rect
            x="43.3"
            y="32.4"
            width="7.2"
            height="17"
            rx="3.6"
            fill="rgba(0,0,0,0.14)"
          />
          <rect
            x="29.5"
            y="31.5"
            width="7.2"
            height="17"
            rx="3.6"
            fill="#FFFFFF"
          />
          <rect
            x="43.3"
            y="31.5"
            width="7.2"
            height="17"
            rx="3.6"
            fill="#FFFFFF"
          />
        </g>
      </svg>

      {isPrimary && (
        <span
          className="absolute -right-0.5 -bottom-0.5 flex items-center justify-center rounded-full text-white ring-2 ring-white"
          style={{
            width: Math.max(15, size * 0.34),
            height: Math.max(15, size * 0.34),
            background: 'linear-gradient(180deg, #FFB340 0%, #F59E0B 100%)',
            boxShadow: '0 2px 5px rgba(245, 158, 11, 0.35)',
          }}
        >
          <Star
            size={Math.max(9, size * 0.2)}
            fill="currentColor"
            strokeWidth={2}
          />
        </span>
      )}

      {!isPrimary && status === 'working' && (
        <span
          className="absolute -right-0.5 -bottom-0.5 flex items-center justify-center rounded-full bg-[#34C759] ring-2 ring-white"
          style={{ width: 11, height: 11 }}
        >
          <span className="h-full w-full animate-ping rounded-full bg-[#34C759] opacity-60" />
        </span>
      )}

      {!isPrimary && status === 'needs_attention' && (
        <span
          className="absolute -right-0.5 -bottom-0.5 flex items-center justify-center rounded-full bg-[#FF9500] ring-2 ring-white"
          style={{ width: 11, height: 11 }}
        />
      )}
    </div>
  )
}
