export type ApiErrorCode =
  | 'validation' // запрос не прошёл проверку на клиенте или сервер вернул 400/422
  | 'network' // нет соединения с сервером
  | 'timeout' // сервер не ответил за отведённое время
  | 'aborted' // пользователь отменил генерацию
  | 'rate_limited' // 429
  | 'server' // 5xx или иная ошибка сервера
  | 'invalid_response' // ответ не соответствует контракту
  | 'unknown'
  | 'unauthorized'
  | 'forbidden'
  | 'not_found'
  | 'conflict'

const DEFAULT_MESSAGES: Record<ApiErrorCode, string> = {
  validation: 'Проверьте исходный текст и параметры презентации.',
  network: 'Не удалось связаться с сервером. Проверьте подключение к сети и попробуйте ещё раз.',
  timeout: 'Сервер не успел подготовить презентацию. Попробуйте ещё раз или сократите текст.',
  aborted: 'Генерация отменена.',
  rate_limited: 'Слишком много запросов. Подождите минуту и попробуйте снова.',
  server: 'На сервере произошла ошибка. Попробуйте ещё раз чуть позже.',
  invalid_response: 'Сервер вернул данные в неожиданном формате. Сообщите об этом разработчикам.',
  unknown: 'Что-то пошло не так. Попробуйте ещё раз.',
  unauthorized: 'Сессия истекла. Войдите снова.',
  forbidden: 'Запрос отклонён. Обновите страницу и повторите вход.',
  not_found: 'Презентация или задание не найдены.',
  conflict: 'Документ изменился или уже обрабатывается. Обновите его.',
}

export class ApiError extends Error {
  readonly code: ApiErrorCode
  readonly status?: number
  readonly requestId?: string
  /** Технические подробности — для консоли и отчёта разработчикам, не для пользователя */
  readonly details?: unknown

  constructor(code: ApiErrorCode, options: { message?: string; status?: number; requestId?: string; details?: unknown } = {}) {
    super(options.message ?? DEFAULT_MESSAGES[code])
    this.name = 'ApiError'
    this.code = code
    this.status = options.status
    this.requestId = options.requestId
    this.details = options.details
  }

  get retryable(): boolean {
    return this.code !== 'validation' && this.code !== 'aborted'
  }
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error
  if (error instanceof DOMException && error.name === 'AbortError') return new ApiError('aborted')
  return new ApiError('unknown', { details: error })
}
