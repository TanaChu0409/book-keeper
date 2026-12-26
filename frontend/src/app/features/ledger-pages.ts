import { Component, computed, inject, signal } from '@angular/core';
import { DemoLedger, TransactionKind } from '../core/demo-ledger';
import { Theme, ThemeChoice } from '../core/theme';
import { formatTwd } from '../shared/money';
import { TransactionList } from '../shared/transaction-list';

@Component({
  selector: 'app-transactions',
  imports: [TransactionList],
  template: `
    <div class="page-heading"><h1>帳務紀錄</h1></div>
    <section class="paper" aria-label="帳務紀錄列表">
      <div class="entry-kinds" role="group" aria-label="交易類型">
        <button type="button" [attr.aria-pressed]="kind() === 'expense'" (click)="kind.set('expense')">支出</button>
        <button type="button" [attr.aria-pressed]="kind() === 'income'" (click)="kind.set('income')">收入</button>
      </div>
      <app-transaction-list [entries]="entries()" />
    </section>
  `,
})
export class Transactions {
  private readonly ledger = inject(DemoLedger);
  readonly kind = signal<TransactionKind>('expense');
  readonly entries = computed(() => this.ledger.transactions().filter(entry => entry.kind === this.kind()));
}

@Component({
  selector: 'app-reports',
  template: `
    <div class="page-heading"><h1>統計報表</h1></div>
    <section class="paper" aria-labelledby="report-heading">
      <div class="panel-heading"><h2 id="report-heading">{{ ledger.month() }} 月報預覽</h2></div>
      @if (ledger.monthlyTransactions().length) {
        <dl class="report-values">
          <div><dt>收入</dt><dd>{{ money(ledger.summary().income) }}</dd></div>
          <div><dt>支出</dt><dd>{{ money(ledger.summary().expense) }}</dd></div>
          <div><dt>結餘</dt><dd>{{ money(ledger.summary().balance) }}</dd></div>
        </dl>
      } @else {
        <p class="empty-state">尚無統計。</p>
      }
    </section>
  `,
})
export class Reports {
  readonly ledger = inject(DemoLedger);
  readonly money = formatTwd;
}

@Component({
  selector: 'app-settings',
  template: `
    <div class="page-heading"><h1>設定</h1></div>
    <section class="paper" aria-labelledby="theme-heading">
      <div class="panel-heading"><h2 id="theme-heading">外觀主題</h2></div>
      <div class="entry-kinds" role="group" aria-label="外觀主題">
        @for (option of themes; track option.value) {
          <button type="button" [attr.aria-pressed]="theme.choice() === option.value"
            (click)="theme.choice.set(option.value)">{{ option.label }}</button>
        }
      </div>
    </section>
  `,
})
export class Settings {
  readonly theme = inject(Theme);
  readonly themes: { value: ThemeChoice; label: string }[] = [
    { value: 'system', label: '跟隨系統' },
    { value: 'light', label: '淺色' },
    { value: 'dark', label: '深色' },
  ];
}
