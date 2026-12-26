import { Component, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatDialogRef } from '@angular/material/dialog';
import { Router, RouterLink } from '@angular/router';
import { categories, DemoLedger, TransactionKind } from '../core/demo-ledger';
import { parseAmount, taipeiDate } from '../shared/money';

@Component({
  selector: 'app-entry-form',
  imports: [MatButtonModule, ReactiveFormsModule, RouterLink],
  template: `
    <section class="entry-form paper" aria-labelledby="entry-title">
      <h1 id="entry-title">新增一筆</h1>
      <form [formGroup]="form" (ngSubmit)="save()">
        <div class="entry-kinds" role="group" aria-label="交易類型">
          <button type="button" [attr.aria-pressed]="kind === 'expense'" (click)="setKind('expense')">支出</button>
          <button type="button" [attr.aria-pressed]="kind === 'income'" (click)="setKind('income')">收入</button>
        </div>
        <div class="form-fields">
          <label class="amount-field">金額（NT$）
            <input formControlName="amount" type="text" inputmode="numeric" placeholder="0"
              required [attr.aria-invalid]="amountInvalid" aria-describedby="amount-help">
          </label>
          <small id="amount-help" [class.field-error]="amountInvalid">
            {{ amountInvalid ? '請輸入 1 至 18 位的正整數金額。' : '金額以整數元記錄。' }}
          </small>
          <label>名稱<input formControlName="name" type="text" required maxlength="80" placeholder="例如晚餐"></label>
          @if (submitted && !form.controls.name.value.trim()) { <small class="field-error">請輸入交易名稱。</small> }
          <div class="select-field">
            <label for="transaction-category">分類</label>
            <select id="transaction-category" formControlName="category" required>
              <option value="">選擇分類</option>
              @for (category of availableCategories; track category) { <option [value]="category">{{ category }}</option> }
            </select>
          </div>
          @if (submitted && !form.controls.category.value) { <small class="field-error">請選擇分類。</small> }
          <label>日期<input formControlName="date" type="date" required></label>
          @if (submitted && !form.controls.date.value) { <small class="field-error">請選擇日期。</small> }
        </div>
        <div class="form-actions">
          @if (dialog) {
            <button mat-button type="button" (click)="dialog.close()">取消</button>
          } @else {
            <a mat-button routerLink="/">取消</a>
          }
          <button mat-flat-button type="submit" [disabled]="saved">儲存</button>
        </div>
      </form>
    </section>
  `,
})
export class EntryForm {
  private readonly ledger = inject(DemoLedger);
  private readonly router = inject(Router);
  readonly dialog = inject(MatDialogRef<EntryForm, boolean>, { optional: true });
  readonly form = inject(FormBuilder).nonNullable.group({
    amount: ['', [Validators.required, Validators.maxLength(18)]],
    name: ['', [Validators.required, Validators.maxLength(80)]],
    category: ['', Validators.required],
    date: [taipeiDate(), Validators.required],
  });

  kind: TransactionKind = 'expense';
  saved = false;
  submitted = false;

  get availableCategories(): readonly string[] {
    return categories[this.kind];
  }

  get amountInvalid(): boolean {
    const control = this.form.controls.amount;
    return (this.submitted || control.touched) && parseAmount(control.value) === null;
  }

  setKind(kind: TransactionKind): void {
    if (this.kind !== kind) {
      this.kind = kind;
      this.form.controls.category.reset();
    }
  }

  save(): void {
    this.submitted = true;
    const { name, amount: rawAmount, category, date } = this.form.getRawValue();
    const amount = parseAmount(rawAmount);
    if (this.saved || this.form.invalid || amount === null || !name.trim()) {
      return;
    }

    this.saved = true;
    this.ledger.add({ kind: this.kind, name: name.trim(), amount, category, date });
    if (this.dialog) {
      this.dialog.close(true);
    } else {
      void this.router.navigateByUrl('/');
    }
  }
}
