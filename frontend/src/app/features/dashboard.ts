import { Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { DemoLedger } from '../core/demo-ledger';
import { formatTwd } from '../shared/money';
import { TransactionList } from '../shared/transaction-list';

@Component({
  selector: 'app-dashboard',
  imports: [RouterLink, TransactionList],
  template: `
    <div class="page-heading">
      <h1>帳務總覽</h1>
      <div class="month-picker" role="group" aria-label="月份切換">
        <button type="button" aria-label="上個月" (click)="ledger.shiftMonth(-1)">‹</button>
        <span aria-live="polite">{{ ledger.month().slice(0, 4) }} 年 {{ ledger.month().slice(5) }} 月</span>
        <button type="button" aria-label="下個月" (click)="ledger.shiftMonth(1)">›</button>
      </div>
    </div>
    <section class="summary-grid" aria-label="本期收支">
      <div class="summary-card balance-card">
        <span>本期結餘</span><strong>{{ money(ledger.summary().balance) }}</strong>
        <small>收入減支出</small>
      </div>
      <div class="summary-card">
        <span>本期收入</span><strong class="positive">{{ money(ledger.summary().income) }}</strong>
      </div>
      <div class="summary-card">
        <span>本期支出</span><strong>{{ money(ledger.summary().expense) }}</strong>
      </div>
    </section>
    <div class="dashboard-grid">
      <section class="paper" aria-labelledby="categories-heading">
        <div class="panel-heading"><h2 id="categories-heading">支出分類</h2></div>
        @if (ledger.summary().slices.length) {
          <div class="chart-area">
            <div class="donut" [style.background]="ledger.summary().chart" aria-hidden="true">
              <div><small>支出合計</small><strong>{{ money(ledger.summary().expense) }}</strong></div>
            </div>
          </div>
          <ul class="chart-legend">
            @for (slice of ledger.summary().slices; track slice.name) {
              <li><i [style.background]="'var(--category-' + slice.index + ')'" aria-hidden="true"></i>
                <span>{{ slice.name }}</span><strong>{{ money(slice.amount) }}</strong>
                <small>{{ slice.percent.toFixed(1) }}%</small>
              </li>
            }
          </ul>
        } @else {
          <p class="empty-state">本期還沒有支出。</p>
        }
      </section>
      <section class="paper" aria-labelledby="recent-heading">
        <div class="panel-heading">
          <h2 id="recent-heading">近期交易</h2><a routerLink="/transactions">查看帳務 <span aria-hidden="true">›</span></a>
        </div>
        <app-transaction-list [entries]="ledger.monthlyTransactions().slice(0, 5)" />
      </section>
    </div>
  `,
})
export class Dashboard {
  readonly ledger = inject(DemoLedger);
  readonly money = formatTwd;
}
