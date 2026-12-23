'use client'

import { useSyncExternalStore } from 'react'
import { bookOrders, subscribeBookOrders, type BookOrder } from '@/lib/book-orders'

const NONE: readonly BookOrder[] = []

/** The books that were asked for and have no proposal yet. */
export function useBookOrders(): readonly BookOrder[] {
  return useSyncExternalStore(subscribeBookOrders, bookOrders, () => NONE)
}
