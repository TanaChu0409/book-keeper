import { ChangeDetectorRef, Component, effect, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { RouterLink } from '@angular/router';
import { Api, MonthlySummary } from '../core/api';
import { formatTwd, taipeiDate } from '../shared/money';

@Component({
  selector: 'app-dashboard',
  imports: [RouterLink, MatButtonModule],
  templateUrl: './dashboard.html',
  styleUrl: './dashboard.scss',
})
export class Dashboard {
  readonly api = inject(Api);
  private readonly changes = inject(ChangeDetectorRef);
  readonly selectedMonth = signal(currentTaipeiMonth());
  summary: MonthlySummary | null = null;
  loading = true;
  error = false;
  private request = 0;
  private readonly earliestMonth = '1900-01';

  constructor() {
    effect(() => {
      this.api.entryRevision();
      this.selectedMonth();
      void this.loadSummary();
    });
  }

  get monthLabel(): string {
    const [year, month] = this.selectedMonth().split('-');
    return `${year} 年 ${Number(month)} 月`;
  }

  get canGoForward(): boolean {
    return this.selectedMonth() < currentTaipeiMonth();
  }

  get canGoBack(): boolean {
    return this.selectedMonth() > this.earliestMonth;
  }

  moveMonth(delta: -1 | 1): void {
    const [year, month] = this.selectedMonth().split('-').map(Number);
    const date = new Date(Date.UTC(year, month - 1 + delta, 1));
    this.selectedMonth.set(`${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}`);
  }

  retry(): void {
    void this.loadSummary();
  }

  amount(value: bigint): string {
    return formatTwd(value);
  }

  isNegative(value: bigint): boolean {
    return value < 0n;
  }

  share(amount: bigint): number {
    const total = this.summary?.totalExpendAmount ?? 0n;
    return total > 0n ? Number((amount * 10_000n) / total) / 100 : 0;
  }

  percentage(amount: bigint): string {
    return `${this.share(amount).toFixed(1)}%`;
  }

  private async loadSummary(): Promise<void> {
    const request = ++this.request;
    const selected = this.selectedMonth();
    const [year, month] = selected.split('-').map(Number);
    this.loading = true;
    this.error = false;
    this.changes.markForCheck();

    try {
      const summary = await this.api.monthlySummary(year, month);
      if (request === this.request && selected === this.selectedMonth()) this.summary = summary;
    } catch {
      if (request === this.request && selected === this.selectedMonth()) this.error = true;
    } finally {
      if (request === this.request && selected === this.selectedMonth()) this.loading = false;
      this.changes.markForCheck();
    }
  }
}

function currentTaipeiMonth(): string {
  return taipeiDate().slice(0, 7);
}
