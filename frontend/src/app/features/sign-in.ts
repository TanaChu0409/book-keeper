import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectorRef, Component, inject } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Api, mutationError } from '../core/api';

@Component({
  selector: 'app-sign-in',
  imports: [MatButtonModule, ReactiveFormsModule, RouterLink],
  template: `
    <section class="entry-form paper" [attr.aria-label]="registering ? '註冊' : '登入'">
      <h1>{{ registering ? '註冊' : '登入' }}</h1>
      @if (expired) { <p class="form-notice" role="status">登入已逾期，請重新登入。</p> }
      @if (error) { <p class="form-notice field-error" role="alert">{{ error }}</p> }
      <form [formGroup]="form" (ngSubmit)="submit()">
        <div class="form-fields">
          @if (registering) {
            <label>名稱<input formControlName="name" autocomplete="name" maxlength="100" required></label>
          }
          <label>電子郵件<input formControlName="email" type="email" autocomplete="username" required></label>
          <label>密碼<input formControlName="password" type="password" required
            [attr.autocomplete]="registering ? 'new-password' : 'current-password'"></label>
          @if (registering) {
            <label>確認密碼<input formControlName="confirmPassword" type="password" autocomplete="new-password" required></label>
          }
        </div>
        <div class="form-actions">
          <a mat-button [routerLink]="registering ? '/login' : '/register'">{{ registering ? '回到登入' : '建立帳號' }}</a>
          <button mat-flat-button type="submit" [disabled]="busy">{{ registering ? '註冊' : '登入' }}</button>
        </div>
      </form>
    </section>
  `,
})
export class SignIn {
  private readonly api = inject(Api);
  private readonly changes = inject(ChangeDetectorRef);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  readonly registering = this.route.snapshot.data['register'] === true;
  readonly expired = this.route.snapshot.queryParamMap.has('expired');
  readonly form = inject(FormBuilder).nonNullable.group({
    name: [''],
    email: ['', [Validators.required, Validators.email]],
    password: ['', Validators.required],
    confirmPassword: [''],
  });
  busy = false;
  error = '';

  async submit(): Promise<void> {
    const { email, name, password, confirmPassword } = this.form.getRawValue();
    if (this.busy) return;
    if (this.form.invalid || (this.registering && (!name.trim() || password !== confirmPassword))) {
      this.error = '請檢查電子郵件、名稱和密碼。';
      return;
    }

    this.busy = true;
    this.error = '';
    try {
      if (this.registering) {
        await this.api.register(email, name.trim(), password, confirmPassword);
      } else {
        await this.api.signIn(email, password);
      }

      const next = internalPath(this.route.snapshot.queryParamMap.get('next'));
      await this.router.navigateByUrl(next);
    } catch (error) {
      this.error = error instanceof HttpErrorResponse && error.status === 401
        ? '電子郵件或密碼有誤。'
        : mutationError(error);
    } finally {
      this.busy = false;
      this.changes.markForCheck();
    }
  }
}

export function internalPath(path: string | null): string {
  if (!path?.startsWith('/')) return '/';
  const root = path.split(/[/?#]/)[1];
  return ['transactions', 'reports', 'settings', 'new'].includes(root) ? path : '/';
}
