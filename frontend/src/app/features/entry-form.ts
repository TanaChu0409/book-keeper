import { ChangeDetectorRef, Component, inject, OnInit } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialogRef } from '@angular/material/dialog';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api, Category, mutationError, Page, TransactionKind } from '../core/api';
import { parseAmount, taipeiDate } from '../shared/money';
import { PageControls } from '../shared/page-controls';

@Component({
  selector: 'app-entry-form',
  imports: [MatButtonModule, ReactiveFormsModule, RouterLink, PageControls],
  templateUrl: './entry-form.html',
})
export class EntryForm implements OnInit {
  private readonly api = inject(Api);
  private readonly changes = inject(ChangeDetectorRef);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  readonly dialog = inject(MatDialogRef<EntryForm, boolean>, { optional: true });
  readonly id = this.dialog ? null : this.route.snapshot.paramMap.get('id');
  entryReady = !this.id;
  readonly form = inject(FormBuilder).nonNullable.group({
    amount: ['', [Validators.required, Validators.maxLength(18)]],
    name: ['', [Validators.required, Validators.maxLength(80)]],
    category: ['', Validators.required],
    date: [taipeiDate(), Validators.required],
  });

  kind: TransactionKind = 'expense';
  categories: Page<Category> | null = null;
  selected: Category | null = null;
  saving = false;
  submitted = false;
  loading = true;
  error = '';
  loadError = false;
  private request = 0;
  private categoryPage = 1;

  async ngOnInit(): Promise<void> {
    if (this.route.snapshot.paramMap.get('kind') === 'income') this.kind = 'income';
    if (this.id) {
      this.loading = true;
      this.loadError = false;
      try {
        const entry = await this.api.entry(this.kind, this.id);
        this.form.patchValue({ amount: entry.amount.toString(), name: entry.name, date: entry.date });
        this.selected = await this.api.category(entry.category.id);
        if (this.selected) this.form.controls.category.setValue(this.selected.id);
        this.entryReady = true;
      } catch {
        this.loading = false;
        this.loadError = true;
        this.changes.markForCheck();
        return;
      }
    }

    await this.loadCategories(1);
  }

  get amountInvalid(): boolean {
    const control = this.form.controls.amount;
    return (this.submitted || control.touched) && parseAmount(control.value) === null;
  }

  get choices(): Category[] {
    const page = this.categories?.items ?? [];
    return this.selected && !page.some(item => item.id === this.selected?.id) ? [this.selected, ...page] : page;
  }

  pickCategory(id: string): void {
    this.selected = this.choices.find(option => option.id === id) ?? null;
  }

  async setKind(kind: TransactionKind): Promise<void> {
    if (this.kind !== kind) {
      this.kind = kind;
      this.categories = null;
      this.selected = null;
      this.form.controls.category.reset();
      await this.loadCategories(1);
    }
  }

  retryLoad(): Promise<void> {
    return this.entryReady ? this.loadCategories(this.categoryPage) : this.ngOnInit();
  }

  async loadCategories(page: number): Promise<void> {
    this.categoryPage = page;
    const current = ++this.request;
    this.loading = true;
    this.loadError = false;
    try {
      const categories = await this.api.categories(this.kind, page);
      if (current === this.request) this.categories = categories;
    } catch {
      if (current === this.request) this.loadError = true;
    } finally {
      if (current === this.request) this.loading = false;
      this.changes.markForCheck();
    }
  }

  async save(): Promise<void> {
    this.submitted = true;
    const { name, amount: rawAmount, category, date } = this.form.getRawValue();
    const amount = parseAmount(rawAmount);
    if (this.saving || this.loading || this.loadError || this.form.invalid || amount === null || !name.trim()) return;

    this.saving = true;
    this.error = '';
    try {
      await this.api.saveEntry({ kind: this.kind, name: name.trim(), amount, categoryId: category, date }, this.id ?? undefined);
      this.dialog?.close(true);
      await this.router.navigate(['/transactions'], { queryParams: { kind: this.kind } });
    } catch (error) {
      this.error = mutationError(error);
    } finally {
      this.saving = false;
      this.changes.markForCheck();
    }
  }
}
