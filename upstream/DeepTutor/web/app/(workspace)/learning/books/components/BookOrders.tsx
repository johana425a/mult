'use client'

import { useTranslation } from 'react-i18next'
import { MaterialNotes } from '@/components/space/learning/MaterialNotes'
import { useBookOrders } from '@/hooks/useBookOrders'
import { bookErrorMessage } from '@/lib/book-errors'
import { filesOf, type BookOrder } from '@/lib/book-orders'

/** How far each file of an order has been read. */
export function OrderedFiles({ order }: { order: BookOrder }) {
  const files = filesOf(order).map((file, index) => ({ key: String(index), label: file.label }))
  return (
    <MaterialNotes
      items={files}
      progress={new Map(order.progress.map((row, index) => [String(index), row]))}
    />
  )
}

/** Books that are being prepared, or could not be. A finished one is in the library as a draft. */
export function BookOrders({
  onRetry,
  onDrop,
}: {
  onRetry: (order: BookOrder) => void
  onDrop: (order: BookOrder) => void
}) {
  const { t, i18n } = useTranslation()
  const orders = useBookOrders()
  if (!orders.length) return null
  const button = 'rounded-lg border border-border px-2.5 py-1 text-xs font-medium hover:bg-muted'
  return (
    <ul aria-label={t('Books being prepared')} className="mb-6 space-y-2">
      {orders.map(order => (
        <li
          key={order.id}
          className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-border bg-card px-4 py-3"
        >
          <div className="min-w-0 flex-1 space-y-1">
            <p className="truncate text-sm font-medium">{order.payload.user_intent}</p>
            <p role={order.state === 'failed' ? 'alert' : 'status'} className="text-xs text-muted-foreground">
              {order.state === 'failed'
                ? bookErrorMessage(order.error, t, i18n.language, 'create')
                : order.state === 'planning'
                  ? t('Writing the proposal…')
                  : t('Reading the materials to their end…')}
            </p>
            <OrderedFiles order={order} />
          </div>
          {order.state !== 'planning' && (
            <div className="flex shrink-0 gap-2">
              {order.state === 'failed' && (
                <button type="button" className={button} onClick={() => onRetry(order)}>
                  {t('Try again')}
                </button>
              )}
              <button type="button" className={button} onClick={() => onDrop(order)}>
                {order.state === 'failed' ? t('Remove') : t('Stop waiting')}
              </button>
            </div>
          )}
        </li>
      ))}
    </ul>
  )
}
