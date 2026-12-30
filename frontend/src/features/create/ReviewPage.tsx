import { useEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { correctToken, type ScanPage } from '@/domain/scan'

type Selection = { key: string; word: string; value: string }

export function ReviewPage({ page, disabled, save }: {
  page: ScanPage
  disabled: boolean
  save: (page: ScanPage) => void
}) {
  const [selection, select] = useState<Selection | null>(null)
  const [error, setError] = useState('')
  const [full, setFull] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const evidence = new Map(page.review?.map(item => [item.key, item]))
  const item = selection && evidence.get(selection.key)
  useEffect(() => {
    if (!selection) return
    const src = URL.createObjectURL(page.file)
    setFull(src)
    dialog.current?.showModal()
    return () => URL.revokeObjectURL(src)
  }, [selection?.key, page.file])

  function field(text: string, prefix: string) {
    let index = 0
    return (text.trim() ? text.split(/(\s+)/u) : ['']).map(word => {
      if (/^\s+$/u.test(word) || (!word && text.trim())) return word
      const key = prefix + '.' + index++
      const info = evidence.get(key)
      const checked = page.edits?.[key] !== undefined
      const value = page.edits?.[key] ?? word
      const uncertain = info && info.confidence < 80
      const numeric = /[0-9%‰]/.test(word)
      const style = checked ? 'bg-emerald-100 text-emerald-950' : uncertain
        ? 'bg-amber-100 text-amber-950 underline decoration-dotted' : numeric
          ? 'bg-sky-100 text-sky-950 underline' : 'hover:bg-muted'
      return <button type="button" key={key} disabled={disabled}
        className={`max-w-full rounded px-0.5 text-left [overflow-wrap:anywhere] ${style}`}
        aria-label={`Проверить: ${value || 'пустая ячейка'}${checked ? ', проверено' : uncertain ? ', низкая уверенность' : ''}`}
        onClick={() => { setError(''); select({ key, word, value }) }}>{value || '＋'}</button>
    })
  }

  return <div className="mt-2 space-y-3 text-sm">
    <p className="leading-6 text-muted-foreground">
      Нажмите на слово для сверки. <span className="bg-amber-100 text-amber-950">Жёлтый</span> — оценка ниже 80,
      <span className="bg-sky-100 text-sky-950"> синий</span> — числа и проценты,
      <span className="bg-emerald-100 text-emerald-950"> зелёный</span> — проверено.
    </p>
    <div className="max-h-80 space-y-3 overflow-auto leading-8">
      {(page.original ?? page.blocks).map((block, i) => {
        if (block.kind === 'text') return <p className="whitespace-pre-wrap" key={i}>{field(block.text, String(i))}</p>
        if (block.kind !== 'table') return <p key={i}>{block.caption}</p>
        return <table key={i} className="w-full border-collapse">
          {block.caption && <caption>{block.caption}</caption>}
          <tbody>{block.rows.map((row, r) => <tr key={r}>
            {row.map((cell, c) => <td className="border px-2" key={c}>{field(cell ?? '', `${i}.${r}.${c}`)}</td>)}
          </tr>)}</tbody>
        </table>
      })}
    </div>
    {selection && <dialog ref={dialog} onClose={() => select(null)} aria-label="Сверка с фотографией"
      className="fixed inset-0 m-auto max-h-[90dvh] w-[min(92vw,28rem)] overflow-auto rounded-xl bg-card p-5 text-foreground shadow-lg backdrop:bg-black/50">
      <div className="space-y-4">
        <h3 className="text-lg font-medium">Сверка с фотографией</h3>
        <p>Распознано: {selection.word || 'пустая ячейка'}</p>
        {item && <p>Оценка OCR: {item.confidence} из 100</p>}
        {item?.crop && <img className="mx-auto max-h-32 w-full object-contain" src={item.crop} alt="Фрагмент выровненной страницы" />}
        <details open={!item?.crop}>
          <summary className="cursor-pointer">Исходная фотография</summary>
          {full && <img className="mt-2 max-h-72 w-full object-contain" src={full} alt="Лист целиком" />}
        </details>
        <label className="block">Значение для презентации
          <input autoFocus className="mt-1 w-full rounded border bg-background p-2 text-base" value={selection.value}
            maxLength={2000} onChange={event => select({ ...selection, value: event.target.value })}
            onKeyDown={event => { if (event.key === 'Enter') event.preventDefault() }} />
        </label>
        {error && <p role="alert">{error}</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="button" disabled={disabled || !selection.value.trim()} onClick={() => {
            try {
              save(correctToken(page, selection.key, selection.value))
              dialog.current?.close()
            } catch (reason) {
              setError(reason instanceof Error ? reason.message : 'Не удалось сохранить')
            }
          }}>{selection.value === selection.word ? 'Подтвердить' : 'Сохранить'}</Button>
          <Button type="button" variant="outline" onClick={() => dialog.current?.close()}>Отмена</Button>
        </div>
      </div>
    </dialog>}
  </div>
}
