import { computed, Injectable, signal } from '@angular/core';
import { taipeiDate } from '../shared/money';

export type TransactionKind = 'expense' | 'income';

export interface Transaction {
  readonly id: number;
  readonly kind: TransactionKind;
  readonly name: string;
  readonly category: string;
  readonly amount: bigint;
  readonly date: string;
}

export const categories: Record<TransactionKind, readonly string[]> = {
  expense: ['餐飲', '交通', '生活購物', '休閒娛樂'],
  income: ['薪資', '兼職收入', '其他收入'],
};

function initialTransactions(month: string): Transaction[] {
  return [
    { id: 1, kind: 'income', name: '本月薪資', category: '薪資', amount: 52000n, date: `${month}-01` },
    { id: 2, kind: 'expense', name: '日常通勤', category: '交通', amount: 4800n, date: `${month}-01` },
    { id: 3, kind: 'expense', name: '生活用品', category: '生活購物', amount: 8250n, date: `${month}-01` },
    { id: 4, kind: 'income', name: '設計接案', category: '兼職收入', amount: 3200n, date: `${month}-01` },
    { id: 5, kind: 'expense', name: '聚餐與外食', category: '餐飲', amount: 10650n, date: `${month}-01` },
    { id: 6, kind: 'expense', name: '週末活動', category: '休閒娛樂', amount: 3250n, date: `${month}-01` },
  ];
}

@Injectable({ providedIn: 'root' })
export class DemoLedger {
  private readonly currentMonth = taipeiDate().slice(0, 7);
  private readonly entries = signal(initialTransactions(this.currentMonth));
  private nextId = 7;

  readonly month = signal(this.currentMonth);
  readonly transactions = computed(() => [...this.entries()].sort((left, right) =>
    right.date.localeCompare(left.date) || right.id - left.id
  ));
  readonly monthlyTransactions = computed(() => this.transactions().filter(entry =>
    entry.date.startsWith(this.month())
  ));
  readonly summary = computed(() => {
    let income = 0n;
    let expense = 0n;
    const amounts = new Map<string, bigint>();

    for (const entry of this.monthlyTransactions()) {
      if (entry.kind === 'income') {
        income += entry.amount;
      } else {
        expense += entry.amount;
        amounts.set(entry.category, (amounts.get(entry.category) ?? 0n) + entry.amount);
      }
    }

    let start = 0;
    const slices = categories.expense.flatMap((name, index) => {
      const amount = amounts.get(name) ?? 0n;
      if (amount === 0n) {
        return [];
      }

      const percent = Number(amount * 10000n / expense) / 100;
      const slice = { name, amount, percent, index, start };
      start += percent;
      return [slice];
    });

    const colors = slices.map((slice, index) => {
      const end = index === slices.length - 1 ? 100 : slice.start + slice.percent;
      return `var(--category-${slice.index}) ${slice.start}% ${end}%`;
    });

    return {
      balance: income - expense, income, expense, slices,
      chart: colors.length ? `conic-gradient(${colors.join(', ')})` : '',
    };
  });

  add(transaction: Omit<Transaction, 'id'>): void {
    this.entries.update(entries => [...entries, { ...transaction, id: this.nextId++ }]);
    this.month.set(transaction.date.slice(0, 7));
  }

  shiftMonth(offset: number): void {
    const [year, month] = this.month().split('-').map(Number);
    this.month.set(new Date(Date.UTC(year, month - 1 + offset, 1)).toISOString().slice(0, 7));
  }
}
