import { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, RefreshCw, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { movePage, type ScanPage } from '@/domain/scan'

function Thumbnail({ file }: { file: File }) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    const src = URL.createObjectURL(file)
    setUrl(src)
    return () => URL.revokeObjectURL(src)
  }, [file])
  return url ? <img src={url} loading="lazy" alt="" className="h-16 w-12 shrink-0 rounded border object-contain" /> : null
}

export function ScanPages({ pages, disabled, update, replace }: {
  pages: ScanPage[]
  disabled: boolean
  update: (next: ScanPage[]) => void
  replace: (file: File, index: number) => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const target = useRef(0)
  return <div className="space-y-3">
    <p className="text-sm text-muted-foreground">Добавьте фото или выберите несколько снимков. Проверьте порядок, текст и числа.</p>
    <input type="file" accept="image/jpeg,image/png,image/webp" className="hidden" ref={input}
      onChange={event => {
        const file = event.target.files?.[0]
        if (file) replace(file, target.current)
        event.target.value = ''
      }} />
    <ol className="divide-y">
      {pages.map(({ file, blocks }, i) => (
        <li key={i} className="min-w-0 py-3">
          <div className="flex items-center gap-3">
            <Thumbnail file={file} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{i + 1}. {file.name}</p>
              <div className="flex flex-wrap gap-1">
                <Button type="button" size="icon-sm" variant="outline" aria-label={`Страница ${i+1} выше`}
                  disabled={disabled || i === 0} onClick={() => update(movePage(pages, i, i-1))}><ArrowUp /></Button>
                <Button type="button" size="icon-sm" variant="outline" aria-label={`Страница ${i+1} ниже`}
                  disabled={disabled || i === pages.length-1} onClick={() => update(movePage(pages, i, i+1))}><ArrowDown /></Button>
                <Button type="button" size="icon-sm" variant="outline" aria-label={`Заменить страницу ${i+1}`}
                  disabled={disabled} onClick={() => { target.current = i; input.current?.click() }}><RefreshCw /></Button>
                <Button type="button" size="icon-sm" variant="ghost" aria-label={`Удалить страницу ${i+1}`}
                  disabled={disabled} onClick={() => update(pages.filter((_, n) => n !== i))}><Trash2 /></Button>
              </div>
            </div>
          </div>
          <details open={pages.length === 1} className="mt-2">
            <summary className="cursor-pointer text-sm">Текст страницы {i + 1}</summary>
            <pre className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-words text-sm">
              {blocks.map(b => b.kind === 'text' ? b.text : b.kind === 'table'
                ? b.rows.map(row => row.join('  |  ')).join('\n') : b.caption).join('\n\n')}
            </pre>
          </details>
        </li>
      ))}
    </ol>
  </div>
}
