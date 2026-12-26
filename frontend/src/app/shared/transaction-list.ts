import { Component, input } from '@angular/core';
import { Transaction } from '../core/demo-ledger';
import { formatTwd } from './money';

@Component({
  selector: 'app-transaction-list',
  template: `
    @if (entries().length) {
      <ul class="transaction-list">
        @for (entry of entries(); track entry.id) {
          <li>
            <span class="entry-icon" [class.positive]="entry.kind === 'income'" aria-hidden="true">
              {{ entry.kind === 'income' ? '↙' : '↗' }}
            </span>
            <div class="entry-details"><strong>{{ entry.name }}</strong><small>{{ entry.category }}</small></div>
            <time [attr.datetime]="entry.date">{{ entry.date }}</time>
            <strong class="entry-amount" [class.positive]="entry.kind === 'income'">
              <span class="visually-hidden">{{ entry.kind === 'income' ? '收入' : '支出' }}</span>
              {{ entry.kind === 'income' ? '+' : '' }}{{ money(entry.kind === 'income' ? entry.amount : -entry.amount) }}
            </strong>
          </li>
        }
      </ul>
    } @else {
      <p class="empty-state">這段期間還沒有交易。</p>
    }
  `,
})
export class TransactionList {
  readonly entries = input.required<readonly Transaction[]>();
  readonly money = formatTwd;
}
