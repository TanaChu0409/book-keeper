import { HttpClient, HttpErrorResponse, HttpInterceptorFn, HttpParams } from '@angular/common/http';
import { inject, Injectable, signal } from '@angular/core';
import { Router } from '@angular/router';
import { parse, stringify } from 'lossless-json';
import { catchError, firstValueFrom, throwError } from 'rxjs';


const priorSessionKey = 'bookkeeper-session-seen';
export type TransactionKind = 'expense' | 'income';

export interface Profile {
  name: string;
  email: string;
}

export interface Category {
  id: string;
  name: string;
  isIncome: boolean;
}

export interface Entry {
  id: string;
  name: string;
  date: string;
  amount: bigint;
  category: Category;
  kind: TransactionKind;
}

export interface MonthlySummary {
  year: number;
  month: number;
  totalIncomeAmount: bigint;
  totalExpendAmount: bigint;
  sumAmount: bigint;
  expendituresByCategory: Array<{ labelId: string; labelName: string; amount: bigint }>;
  recentTransactions: Array<{
    id: string;
    kind: TransactionKind;
    name: string;
    date: string;
    amount: bigint;
    labelId: string;
    labelName: string;
  }>;
}

interface MonthlySummaryDto extends Omit<MonthlySummary, 'totalIncomeAmount' | 'totalExpendAmount' | 'sumAmount' | 'expendituresByCategory' | 'recentTransactions'> {
  totalIncomeAmount: number | bigint;
  totalExpendAmount: number | bigint;
  sumAmount: number | bigint;
  expendituresByCategory: Array<{ labelId: string; labelName: string; amount: number | bigint }>;
  recentTransactions: Array<{
    id: string;
    kind: TransactionKind;
    name: string;
    date: string;
    amount: number | bigint;
    labelId: string;
    labelName: string;
  }>;
}

type EntryRequest = Omit<Entry, 'id' | 'category'> & { categoryId: string };

interface IncomeDto {
  id: string;
  incomeName: string;
  incomeDateOnLocal: string;
  amount: number | bigint;
  label: Pick<Category, 'id' | 'name'>;
}

interface ExpenseDto {
  id: string;
  paymentName: string;
  paymentDateOnLocal: string;
  amount: number | bigint;
  label: Pick<Category, 'id' | 'name'>;
}

export interface Page<T> {
  items: T[];
  hasPreviousPage: boolean;
  hasNextPage: boolean;
  page: number;
  totalCount: number;
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);
  private csrf: Promise<string> | undefined;
  readonly profile = signal<Profile | null>(null);
  readonly entryRevision = signal(0);

  async restore(): Promise<Profile | null> {
    try {
      const profile = await this.get<Profile>('/api/users/me');
      this.profile.set(profile);
      this.setSessionHint(true);
      return profile;
    } catch (error) {
      if (!(error instanceof HttpErrorResponse) || error.status !== 401) {
        throw error;
      }

      this.clearSession();
      return null;
    }
  }

  async signIn(email: string, password: string): Promise<void> {
    await this.write('POST', '/api/web/session/login', { email, password });
    this.csrf = undefined;
  }

  async register(email: string, name: string, password: string, confirmPassword: string): Promise<void> {
    await this.write('POST', '/api/web/session/register', { email, name, password, confirmPassword });
    this.csrf = undefined;
  }

  async signOut(): Promise<void> {
    try {
      await this.write('POST', '/api/web/session/logout');
    } catch (error) {
      if (await this.restore()) {
        throw error;
      }
    }

    this.clearSession();
  }

  hadSession(): boolean {
    try {
      return this.profile() !== null || sessionStorage.getItem(priorSessionKey) === '1';
    } catch {
      return this.profile() !== null;
    }
  }

  private setSessionHint(present: boolean): void {
    try {
      if (present) sessionStorage.setItem(priorSessionKey, '1');
      else sessionStorage.removeItem(priorSessionKey);
    } catch {
      // Session cookies still work when private storage is unavailable.
    }
  }

  clearSession(): void {
    this.setSessionHint(false);
    this.profile.set(null);
    this.csrf = undefined;
  }

  async category(id: string): Promise<Category | null> {
    try {
      return await this.get('/api/labels/' + encodeURIComponent(id));
    } catch (error) {
      if (error instanceof HttpErrorResponse && error.status === 404) return null;
      throw error;
    }
  }

  categories(kind: TransactionKind, page = 1): Promise<Page<Category>> {
    const params = new HttpParams().set('page', page).set('pageSize', 20);
    const path = kind === 'income' ? 'incomes' : 'expenditures';
    return this.get('/api/labels/' + path, params);
  }

  saveCategory(kind: TransactionKind, name: string, id?: string): Promise<unknown> {
    const body = { name, isIncome: kind === 'income' };
    return id ? this.write('PUT', '/api/labels/' + encodeURIComponent(id), body) : this.write('POST', '/api/labels', body);
  }

  deleteCategory(id: string): Promise<unknown> {
    return this.write('DELETE', '/api/labels/' + encodeURIComponent(id));
  }

  async entries(kind: TransactionKind, page: number): Promise<Page<Entry>> {
    const params = new HttpParams().set('page', page).set('pageSize', 10);
    if (kind === 'income') {
      const result = await this.get<Page<IncomeDto>>('/api/incomes', params);
      return { ...result, items: result.items.map(incomeEntry) };
    }

    const result = await this.get<Page<ExpenseDto>>('/api/expenditures', params);
    return { ...result, items: result.items.map(expenseEntry) };
  }

  async monthlySummary(year: number, month: number): Promise<MonthlySummary> {
    const params = new HttpParams().set('year', year).set('month', month);
    const dto = await this.get<MonthlySummaryDto>('/api/statistics/live-monthly', params);
    return {
      ...dto,
      totalIncomeAmount: BigInt(dto.totalIncomeAmount),
      totalExpendAmount: BigInt(dto.totalExpendAmount),
      sumAmount: BigInt(dto.sumAmount),
      expendituresByCategory: dto.expendituresByCategory.map(category => ({ ...category, amount: BigInt(category.amount) })),
      recentTransactions: dto.recentTransactions.map(transaction => ({ ...transaction, amount: BigInt(transaction.amount) })),
    };
  }

  async entry(kind: TransactionKind, id: string): Promise<Entry> {
    const url = entryUrl(kind, id);
    return kind === 'income'
      ? incomeEntry(await this.get<IncomeDto>(url))
      : expenseEntry(await this.get<ExpenseDto>(url));
  }

  async saveEntry(entry: EntryRequest, id?: string): Promise<void> {
    const { kind, name, date, amount, categoryId: labelId } = entry;
    const body = kind === 'income'
      ? { incomeName: name, incomeDateOnUtc: date, amount, labelId }
      : { paymentName: name, paymentDateOnUtc: date, amount, labelId };

    await this.write(id ? 'PUT' : 'POST', entryUrl(kind, id), body);
    this.entryRevision.update(revision => revision + 1);
  }

  async deleteEntry(kind: TransactionKind, id: string): Promise<void> {
    await this.write('DELETE', entryUrl(kind, id));
    this.entryRevision.update(revision => revision + 1);
  }

  private async get<T>(url: string, params?: HttpParams): Promise<T> {
    return decode(await firstValueFrom(this.http.get(url, { params, responseType: 'text' })));
  }

  private async write(method: string, url: string, body?: object): Promise<unknown> {
    this.csrf ??= this.get<{ requestToken: string }>('/api/web/session/csrf')
      .then(result => result.requestToken)
      .catch((error: unknown) => {
        this.csrf = undefined;
        throw error;
      });

    const token = await this.csrf;
    const headers = { 'Content-Type': 'application/json', 'X-BookKeeper-CSRF': token };
    try {
      const response = await firstValueFrom(this.http.request(method, url, {
        body: stringify(body), headers, responseType: 'text',
      }));
      return response ? decode(response) : undefined;
    } catch (error) {
      if (error instanceof HttpErrorResponse && (error.status === 400 || error.status === 401)) {
        this.csrf = undefined;
      }
      throw error;
    }
  }
}

function decode<T>(response: string): T {
  return parse(response, null, { parseNumber: (value: string) => {
    const numeric = Number(value);
    return /^-?\d+$/.test(value) && !Number.isSafeInteger(numeric) ? BigInt(value) : numeric;
  } }) as T;
}

function entryUrl(kind: TransactionKind, id?: string): string {
  const path = kind === 'income' ? '/api/incomes' : '/api/expenditures';
  return id ? path + '/' + encodeURIComponent(id) : path;
}

function incomeEntry(dto: IncomeDto): Entry {
  return {
    id: dto.id, name: dto.incomeName, date: dto.incomeDateOnLocal, amount: BigInt(dto.amount),
    category: { ...dto.label, isIncome: true }, kind: 'income',
  };
}

function expenseEntry(dto: ExpenseDto): Entry {
  return {
    id: dto.id, name: dto.paymentName, date: dto.paymentDateOnLocal, amount: BigInt(dto.amount),
    category: { ...dto.label, isIncome: false }, kind: 'expense',
  };
}

export const expireOnUnauthorized: HttpInterceptorFn = (request, next) => {
  const api = inject(Api);
  const router = inject(Router);
  return next(request).pipe(catchError((error: unknown) => {
    if (error instanceof HttpErrorResponse && error.status === 401 && api.profile()
      && !request.url.startsWith('/api/web/session') && request.url !== '/api/users/me') {
      api.clearSession();
      void router.navigate(['/login'], { queryParams: { expired: true, next: router.url } });
    }
    return throwError(() => error);
  }));
};

export function mutationError(error: unknown): string {
  if (error instanceof HttpErrorResponse) {
    if (error.status === 400) return '資料未通過驗證，請檢查欄位後再試。';
    if (error.status === 404) return '找不到這筆資料或分類。';
    if (error.status === 409) return '資料已存在，請檢查後再試。';
  }

  return '無法確認儲存結果。請先重新查看紀錄，再決定是否重試。';
}
