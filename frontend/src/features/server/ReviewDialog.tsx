import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, ListChecks, LoaderCircle } from 'lucide-react'
import type { createServerApi, SlideReview } from '@/api/server-api'
import { toApiError } from '@/api/errors'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog'

const reasons = {
  scope: 'Условия и ограничения', status: 'План, прогноз или результат',
  metric: 'Название показателя', event: 'Событие и его дата',
  number: 'Число и единицы измерения', other: 'Недостаточно опоры в источнике',
}

type Props = {
  api: Pick<ReturnType<typeof createServerApi>, 'review'>
  id: string
  token: string
  selected: number
  disabled: boolean
  slides: { id: string; title: string }[]
  onSelect: (id: string) => void
}

export function ReviewDialog({ api, id, token, slides, selected, disabled, onSelect }: Props) {
  const [open, setOpen] = useState(false)
  const [progress, setProgress] = useState('')
  const [error, setError] = useState('')
  const [results, setResults] = useState<Record<number, SlideReview>>({})
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  const stop = () => {
    active.current?.abort()
    active.current = null
    setProgress('')
  }
  async function check(indices: number[]) {
    if (active.current) return
    const controller = new AbortController()
    active.current = controller
    setError('')
    let index = 0
    try {
      for (const i of indices) {
        index = i
        setProgress(`Проверяем слайд ${i + 1} из ${slides.length}`)
        const result = await api.review(id, token, i + 1, controller.signal)
        if (controller.signal.aborted) return
        setResults(prev => ({ ...prev, [i]: result }))
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        const err = toApiError(e)
        if (err.code === 'conflict') setResults({})
        setError(`Проверка остановлена на слайде ${index + 1}. ${err.code === 'timeout' ? 'Сервер не успел ответить.' : err.message}`)
      }
    } finally {
      if (active.current === controller) stop()
    }
  }
  const remaining = slides.map((_, i) => i).filter(i => !results[i])
  const total = Object.values(results).reduce((n, r) => n + r.issues.length, 0)
  return (
    <Dialog open={open} onOpenChange={value => { setOpen(value); if (!value) stop() }}>
      <DialogTrigger asChild>
        <Button size="sm" variant="ghost" disabled={disabled} aria-label="Проверить факты" title="Проверить факты">
          <ListChecks /><span className="hidden lg:inline">Проверить факты</span>
          {total > 0 && <span className="rounded-full bg-secondary px-2">{total}</span>}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] max-w-2xl gap-4 overflow-y-auto p-5 sm:p-7">
        <DialogHeader>
          <DialogTitle>Сверка с источником</DialogTitle>
          <DialogDescription>
            При запуске текст выбранных слайдов и фрагменты исходника отправятся в DeepSeek через TeamoRouter.
            Заметки докладчика не отправляются. Проверка не меняет слайды.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-wrap gap-2">
          {progress ? <Button variant="outline" onClick={stop}>Остановить</Button> : <>
            <Button disabled={disabled} onClick={() => void check([selected])}>
              Проверить слайд {selected + 1}
            </Button>
            {remaining.length > 0 && <Button disabled={disabled} variant="outline" onClick={() => void check(remaining)}>
              {remaining.length === slides.length ? 'Проверить все' : `Проверить остальные (${remaining.length})`}
            </Button>}
          </>}
        </div>
        <div role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          {progress ? <><LoaderCircle className="size-4 animate-spin" />{progress}</> :
            `Слайдов с результатом — ${slides.length - remaining.length} из ${slides.length}. Замечаний — ${total}.`}
        </div>
        {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
        {slides.map((slide, i) => {
          const result = results[i]
          if (!result) return null
          return (
            <section key={slide.id} className="min-w-0 space-y-3 border-t border-border pt-3 [overflow-wrap:anywhere]">
              <button type="button" className="flex w-full items-center gap-2 text-left font-medium hover:underline"
                onClick={() => { stop(); setOpen(false); onSelect(slide.id) }}>
                <span>Слайд {i + 1} · {slide.title}</span><ArrowUpRight className="size-4 shrink-0" />
              </button>
              {result.skipped > 0 && <p className="text-sm text-muted-foreground">
                Не удалось проверить фрагментов — {result.skipped}. Сверьте их вручную.
              </p>}
              {result.issues.length === 0 && <p className="text-sm text-muted-foreground">
                {result.checked ? 'В проверенном тексте замечаний нет.' : 'Нет проверенных фрагментов.'}
              </p>}
              {result.issues.map((issue, j) => (
                <div key={j} className="space-y-2 border-l-2 border-brand bg-background p-3 text-sm">
                  <p className="font-medium">{reasons[issue.reason]}</p>
                  <p>«{issue.fragment}»</p>
                  <details>
                    <summary className="cursor-pointer text-muted-foreground">
                      Сравнить с источником{issue.page != null ? ` · стр. ${issue.page}` : ''}
                    </summary>
                    <blockquote className="mt-2 whitespace-pre-wrap">{issue.quote}</blockquote>
                  </details>
                </div>
              ))}
            </section>
          )
        })}
        <p className="text-xs text-muted-foreground">Модель может ошибаться. Результаты доступны до выхода из редактора или изменения презентации.</p>
      </DialogContent>
    </Dialog>
  )
}
