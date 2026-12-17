import React from 'react'

/**
 * Lightweight, zero-dependency Apple-typography Markdown renderer for mobile chat bubbles.
 * Safely turns headings, bold, inline code, fenced code blocks, blockquotes, lists, and
 * Markdown tables into crisp iOS-styled elements — never dumps raw ** or | --- | syntax.
 */

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = []
  // Match **bold**, `code`, [label](url)
  const tokenRe = /(\*\*[^*\n]+?\*\*|`[^`\n]+?`|\[[^\]\n]+?\]\(https?:\/\/[^\s)]+\))/g
  let last = 0
  let idx = 0
  let m: RegExpExecArray | null
  while ((m = tokenRe.exec(text)) !== null) {
    if (m.index > last) {
      nodes.push(text.slice(last, m.index))
    }
    const tok = m[0]
    if (tok.startsWith('**') && tok.endsWith('**')) {
      nodes.push(
        <strong key={`${keyPrefix}-b-${idx++}`} className="font-semibold text-black">
          {tok.slice(2, -2)}
        </strong>,
      )
    } else if (tok.startsWith('`') && tok.endsWith('`')) {
      nodes.push(
        <code
          key={`${keyPrefix}-c-${idx++}`}
          className="mx-0.5 inline-block rounded-[6px] bg-black/[0.06] px-1.5 py-[1px] font-mono text-[13px] font-medium text-black/85"
        >
          {tok.slice(1, -1)}
        </code>,
      )
    } else if (tok.startsWith('[')) {
      const lm = tok.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/)
      if (lm) {
        nodes.push(
          <a
            key={`${keyPrefix}-a-${idx++}`}
            href={lm[2]}
            target="_blank"
            rel="noreferrer"
            className="font-medium text-[#007AFF] underline decoration-[#007AFF]/35 underline-offset-2"
          >
            {lm[1]}
          </a>,
        )
      } else {
        nodes.push(tok)
      }
    }
    last = m.index + tok.length
  }
  if (last < text.length) {
    nodes.push(text.slice(last))
  }
  return nodes
}

function isTableDivider(line: string): boolean {
  const trimmed = line.trim()
  if (!trimmed.includes('|') || !trimmed.includes('-')) return false
  return /^\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?$/.test(trimmed)
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((c) => c.trim())
}

export const ChatMarkdown: React.FC<{ text: string }> = ({ text }) => {
  if (!text) return null
  const lines = text.replace(/\r\n/g, '\n').split('\n')
  const blocks: React.ReactNode[] = []
  let i = 0
  let key = 0

  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    // Skip extra blank lines
    if (!trimmed) {
      i++
      continue
    }

    // Fenced code block ```
    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim()
      const codeLines: string[] = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i++
      }
      if (i < lines.length) i++ // consume closing ```
      blocks.push(
        <div
          key={`code-${key++}`}
          className="my-2 overflow-hidden rounded-[14px] bg-[#1C1C1E] text-white/92 shadow-[0_2px_8px_rgba(0,0,0,0.08)]"
        >
          {lang && (
            <div className="border-b border-white/10 px-3 py-1 font-mono text-[10.5px] uppercase tracking-wider text-white/45">
              {lang}
            </div>
          )}
          <pre className="no-scrollbar overflow-x-auto px-3 py-2.5 font-mono text-[12.5px] leading-[1.5]">
            <code>{codeLines.join('\n')}</code>
          </pre>
        </div>,
      )
      continue
    }

    // Markdown table: header + divider + body rows
    if (trimmed.includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1])) {
      const headers = splitTableRow(line)
      i += 2
      const rows: string[][] = []
      while (i < lines.length && lines[i].trim().includes('|') && !isTableDivider(lines[i])) {
        rows.push(splitTableRow(lines[i]))
        i++
      }
      if(headers.join('|')==='商品|价格|店铺|规格' && rows.length && rows.every(row=>row.length===4)){
        blocks.push(<div key={`products-${key++}`} className="my-3 space-y-2">
          {rows.map(([title,price,shop,spec],index)=><article key={index} className="rounded-2xl border border-current/10 p-3 leading-5">
            <strong className="block text-[15px]">{renderInline(title,'title')}</strong>
            <div className="mt-1 text-[13px] opacity-70">{shop} · {spec}</div>
            <div className="mt-2 text-lg font-semibold text-teal-700">{renderInline(price,'price')}</div>
          </article>)}
        </div>)
        continue
      }
      blocks.push(
        <div
          key={`tbl-${key++}`}
          className="my-2.5 overflow-hidden rounded-[15px] bg-white/92 shadow-[0_0_0_0.5px_rgba(0,0,0,0.06),0_2px_8px_rgba(0,0,0,0.03)]"
        >
          <div className="no-scrollbar overflow-x-auto">
            <table className="w-full border-collapse text-left text-[12.5px]">
              <thead>
                <tr className="border-b border-black/[0.07] bg-black/[0.025]">
                  {headers.map((h, hi) => (
                    <th
                      key={hi}
                      className="whitespace-nowrap px-3 py-2 font-semibold text-black/80"
                    >
                      {renderInline(h, `th-${key}-${hi}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.055]">
                {rows.map((row, ri) => (
                  <tr key={ri} className={ri % 2 === 1 ? 'bg-black/[0.012]' : ''}>
                    {headers.map((_, ci) => (
                      <td
                        key={ci}
                        className="tabular-nums whitespace-nowrap px-3 py-2 text-black/82"
                      >
                        {renderInline(row[ci] ?? '', `td-${key}-${ri}-${ci}`)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>,
      )
      continue
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<div key={`hr-${key++}`} className="my-2.5 h-[0.5px] bg-black/[0.08]" />)
      i++
      continue
    }

    // Heading (# / ## / ###)
    const hMatch = trimmed.match(/^(#{1,3})\s+(.+)$/)
    if (hMatch) {
      const level = hMatch[1].length
      blocks.push(
        <div
          key={`h-${key++}`}
          className={`apple-headline font-semibold text-black ${
            level === 1 ? 'mt-2.5 mb-1 text-[16.5px]' : 'mt-2 mb-1 text-[15px]'
          }`}
        >
          {renderInline(hMatch[2], `h-${key}`)}
        </div>,
      )
      i++
      continue
    }

    // Blockquote (> ...)
    if (trimmed.startsWith('>')) {
      const quoteLines: string[] = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ''))
        i++
      }
      blocks.push(
        <div
          key={`q-${key++}`}
          className="my-2 rounded-[12px] border-l-[2.5px] border-black/20 bg-black/[0.035] px-3 py-2 text-[13.5px] leading-[1.52] text-black/72"
        >
          {quoteLines.map((ql, qi) => (
            <div key={qi}>{renderInline(ql, `q-${key}-${qi}`)}</div>
          ))}
        </div>,
      )
      continue
    }

    // Unordered list (- / * / •)
    if (/^([-*•])\s+/.test(trimmed)) {
      const items: string[] = []
      while (i < lines.length && /^([-*•])\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^([-*•])\s+/, ''))
        i++
      }
      blocks.push(
        <ul key={`ul-${key++}`} className="my-1.5 space-y-1 pl-1">
          {items.map((item, li) => (
            <li key={li} className="flex items-start gap-2">
              <span className="mt-[9px] h-[4.5px] w-[4.5px] shrink-0 rounded-full bg-black/38" />
              <span className="min-w-0 flex-1">{renderInline(item, `ul-${key}-${li}`)}</span>
            </li>
          ))}
        </ul>,
      )
      continue
    }

    // Ordered list (1. / 2.)
    if (/^\d+[.)、]\s+/.test(trimmed)) {
      const items: { num: string; body: string }[] = []
      while (i < lines.length && /^\d+[.)、]\s+/.test(lines[i].trim())) {
        const om = lines[i].trim().match(/^(\d+)[.)、]\s+(.+)$/)
        if (om) items.push({ num: om[1], body: om[2] })
        i++
      }
      blocks.push(
        <ol key={`ol-${key++}`} className="my-1.5 space-y-1 pl-0.5">
          {items.map((item, li) => (
            <li key={li} className="flex items-start gap-2">
              <span className="tabular-nums mt-[1px] shrink-0 text-[13.5px] font-semibold text-black/48">
                {item.num}.
              </span>
              <span className="min-w-0 flex-1">{renderInline(item.body, `ol-${key}-${li}`)}</span>
            </li>
          ))}
        </ol>,
      )
      continue
    }

    // Ordinary paragraph (merge consecutive plain lines until blank or block token)
    const paraLines: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !lines[i].trim().startsWith('```') &&
      !lines[i].trim().startsWith('>') &&
      !/^#{1,3}\s+/.test(lines[i].trim()) &&
      !/^([-*•]|\d+[.)、])\s+/.test(lines[i].trim()) &&
      !/^(-{3,}|\*{3,}|_{3,})$/.test(lines[i].trim()) &&
      !(lines[i].trim().includes('|') && i + 1 < lines.length && isTableDivider(lines[i + 1]))
    ) {
      paraLines.push(lines[i])
      i++
    }
    blocks.push(
      <p key={`p-${key++}`} className="my-1 first:mt-0 last:mb-0">
        {paraLines.map((pl, pi) => (
          <React.Fragment key={pi}>
            {pi > 0 && <br />}
            {renderInline(pl, `p-${key}-${pi}`)}
          </React.Fragment>
        ))}
      </p>,
    )
  }

  return <div className="space-y-1">{blocks}</div>
}
