import { ChangeDetectorRef, Component, effect, inject, OnInit } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api, Category, Entry, mutationError, Page, TransactionKind } from '../core/api';
import { Theme, ThemeChoice } from '../core/theme';
import { formatTwd } from '../shared/money';
import { PageControls } from '../shared/page-controls';

@Component({
  selector: 'app-transactions',
  imports: [PageControls, MatButtonModule, RouterLink],
  templateUrl: './transactions.html',
})
export class Transactions {
  private readonly api = inject(Api);
  private readonly changes = inject(ChangeDetectorRef);
  private readonly query = toSignal(inject(ActivatedRoute).queryParamMap);
  readonly money = formatTwd;
  kind: TransactionKind = 'expense';
  result: Page<Entry> | null = null;
  loading = true;
  error = '';
  confirming: string | null = null;
  busy = false;
  private request = 0;

  constructor() {
    effect(() => {
      this.api.entryRevision();
      const kind = this.query()?.get('kind');
      if (kind === 'income' || kind === 'expense') this.kind = kind;
      void this.load(1);
    });
  }

  setKind(kind: TransactionKind): void {
    this.kind = kind;
    this.result = null;
    this.confirming = null;
    void this.load(1);
  }

  async load(page: number): Promise<void> {
    const request = ++this.request;
    this.error = '';
    this.loading = true;
    try {
      const result = await this.api.entries(this.kind, page);
      if (request === this.request) this.result = result;
    } catch {
      if (request === this.request) this.error = '無法載入帳務紀錄，請重試。';
    } finally {
      if (request === this.request) this.loading = false;
      this.changes.markForCheck();
    }
  }

  async remove(entry: Entry): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      await this.api.deleteEntry(entry.kind, entry.id);
      this.confirming = null;
      const page = this.result?.page ?? 1;
      await this.load(this.result?.items.length === 1 && page > 1 ? page - 1 : page);
    } catch (error) {
      this.error = mutationError(error);
    } finally {
      this.busy = false;
      this.changes.markForCheck();
    }
  }
}

@Component({
  selector: 'app-reports',
  template: `
    <div class="page-heading"><h1>統計報表</h1></div>
    <p class="paper">歷史報表將於後續階段開放。</p>
  `,
})
export class Reports {}

@Component({
  selector: 'app-settings',
  imports: [MatButtonModule, ReactiveFormsModule, PageControls],
  templateUrl: './settings.html',
})
export class Settings implements OnInit {
  readonly theme = inject(Theme);
  readonly api = inject(Api);
  private readonly changes = inject(ChangeDetectorRef);
  private readonly router = inject(Router);
  readonly themes: { value: ThemeChoice; label: string }[] = [
    { value: 'system', label: '跟隨系統' },
    { value: 'light', label: '淺色' },
    { value: 'dark', label: '深色' },
  ];
  readonly name = new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.maxLength(500)] });
  kind: TransactionKind = 'expense';
  result: Page<Category> | null = null;
  editing: Category | null = null;
  confirming: Category | null = null;
  loading = true;
  busy = false;
  error = '';
  private request = 0;

  ngOnInit(): void {
    void this.load(1);
  }

  openKind(kind: TransactionKind): void {
    this.kind = kind;
    this.result = null;
    this.confirming = null;
    this.reset();
    void this.load(1);
  }

  edit(category: Category): void {
    this.editing = category;
    this.name.setValue(category.name);
  }

  reset(): void {
    this.editing = null;
    this.name.reset();
  }

  async load(page: number): Promise<void> {
    const request = ++this.request;
    this.loading = true;
    this.error = '';
    try {
      const result = await this.api.categories(this.kind, page);
      if (this.request === request) this.result = result;
    } catch {
      if (this.request === request) this.error = '無法載入分類，請重試。';
    } finally {
      if (this.request === request) this.loading = false;
      this.changes.markForCheck();
    }
  }

  async save(): Promise<void> {
    const name = this.name.value.trim();
    if (this.busy) return;
    if (!name || this.name.invalid) {
      this.error = '請輸入分類名稱。';
      return;
    }

    this.busy = true;
    try {
      const page = this.editing ? this.result?.page ?? 1 : 1;
      const kind = this.editing ? (this.editing.isIncome ? 'income' : 'expense') : this.kind;
      await this.api.saveCategory(kind, name, this.editing?.id);
      this.reset();
      await this.load(page);
    } catch (error) {
      this.error = mutationError(error);
    } finally {
      this.busy = false;
      this.changes.markForCheck();
    }
  }

  async remove(): Promise<void> {
    if (this.busy || !this.confirming) return;
    this.busy = true;
    try {
      await this.api.deleteCategory(this.confirming.id);
      this.confirming = null;
      this.reset();
      const page = this.result?.page ?? 1;
      await this.load(this.result?.items.length === 1 && page > 1 ? page - 1 : page);
    } catch (error) {
      this.error = mutationError(error);
    } finally {
      this.busy = false;
      this.changes.markForCheck();
    }
  }

  async logout(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      await this.api.signOut();
      await this.router.navigateByUrl('/login');
    } catch {
      this.error = '無法確認登出結果，請重試。';
    } finally {
      this.busy = false;
      this.changes.markForCheck();
    }
  }
}
