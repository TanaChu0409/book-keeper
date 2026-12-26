import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { routes } from './app';
import { Api, expireOnUnauthorized } from './core/api';
import { Settings } from './features/ledger-pages';
import { EntryForm } from './features/entry-form';
import { Dashboard } from './features/dashboard';
import { formatTwd, parseAmount, taipeiDate } from './shared/money';

describe('BookKeeper connected UI', () => {
  let api: Api;
  let http: HttpTestingController;

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      providers: [provideRouter(routes), provideHttpClient(withInterceptors([expireOnUnauthorized])), provideHttpClientTesting()],
    });
    api = TestBed.inject(Api);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    try { http.verify(); } finally { TestBed.resetTestingModule(); }
  });

  it('formats integer TWD and validates the Taiwan date and whole-unit inputs', () => {
    expect(formatTwd(9007199254740993n)).toBe('NT$9,007,199,254,740,993');
    expect(formatTwd(-200n)).toBe('−NT$200');
    expect(parseAmount('100.50')).toBeNull();
    expect(parseAmount('0')).toBeNull();
    expect(parseAmount('1000000000000000000')).toBeNull();
    expect(parseAmount('9007199254740993')).toBe(9007199254740993n);
    expect(taipeiDate(new Date('2026-12-31T16:00:00Z'))).toBe('2027-01-01');
  });

  it('checks the server on reload and clears local UI state on expired sessions', async () => {
    const initial = api.restore();
    http.expectOne('/api/users/me').flush('{"name":"測試","email":"profile@example.test"}');
    expect((await initial)?.email).toBe('profile@example.test');
    expect(api.hadSession()).toBe(true);

    const reloaded = api.restore();
    http.expectOne('/api/users/me').flush('', { status: 401, statusText: 'Unauthorized' });
    expect(await reloaded).toBeNull();
    expect(api.profile()).toBeNull();
    expect(api.hadSession()).toBe(false);
  });

  it('keeps exact amount digits in both directions and authorizes writes with CSRF', async () => {
    const save = api.saveEntry({
      kind: 'income', name: 'Big salary', date: '2026-12-26', amount: 9007199254740993n, categoryId: 'label-id',
    });
    http.expectOne('/api/web/session/csrf').flush('{"requestToken":"test-csrf"}');
    const request = await vi.waitFor(() => http.expectOne('/api/incomes'));
    expect(request.request.headers.get('X-BookKeeper-CSRF')).toBe('test-csrf');
    expect(request.request.headers.has('Authorization')).toBe(false);
    expect(request.request.body).toContain('"amount":9007199254740993');
    request.flush('"entry-id"');
    await save;

    const read = api.entries('income', 1);
    http.expectOne('/api/incomes?page=1&pageSize=10').flush(
      '{"items":[{"id":"entry-id","incomeName":"Big salary","incomeDateOnLocal":"2026-12-26","amount":9007199254740993,"label":{"id":"label-id","name":"Salary"}}],"page":1,"totalCount":1}',
    );
    expect((await read).items[0].amount).toBe(9007199254740993n);
  });

  it('reads live monthly totals and category amounts without losing integer precision', async () => {
    const summary = api.monthlySummary(2026, 12);
    http.expectOne('/api/statistics/live-monthly?year=2026&month=12').flush(
      '{"year":2026,"month":12,"totalIncomeAmount":9007199254740993,"totalExpendAmount":3,"sumAmount":9007199254740990,' +
      '"expendituresByCategory":[{"labelId":"food","labelName":"餐飲","amount":3}],"recentTransactions":[' +
      '{"id":"income-id","kind":"income","name":"薪資","date":"2026-12-10","amount":9007199254740993,"labelId":"salary","labelName":"薪資"}]}',
    );

    const result = await summary;
    expect(result.totalIncomeAmount).toBe(9007199254740993n);
    expect(result.expendituresByCategory[0].amount).toBe(3n);
    expect(result.recentTransactions[0].amount).toBe(9007199254740993n);
  });

  it('ignores an older month response and reloads the dashboard after ledger writes', async () => {
    const fixture = TestBed.createComponent(Dashboard);
    fixture.componentInstance.selectedMonth.set('2026-01');
    fixture.detectChanges();
    const january = await vi.waitFor(() => http.expectOne('/api/statistics/live-monthly?year=2026&month=1'));

    fixture.componentInstance.moveMonth(1);
    fixture.detectChanges();
    const february = await vi.waitFor(() => http.expectOne('/api/statistics/live-monthly?year=2026&month=2'));
    february.flush('{"year":2026,"month":2,"totalIncomeAmount":200,"totalExpendAmount":50,"sumAmount":150,"expendituresByCategory":[],"recentTransactions":[]}');
    january.flush('{"year":2026,"month":1,"totalIncomeAmount":100,"totalExpendAmount":70,"sumAmount":30,"expendituresByCategory":[],"recentTransactions":[]}');
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('NT$150');
      expect(fixture.nativeElement.textContent).not.toContain('NT$30');
    });

    api.entryRevision.update(revision => revision + 1);
    const refreshed = await vi.waitFor(() => http.expectOne('/api/statistics/live-monthly?year=2026&month=2'));
    refreshed.flush('{"year":2026,"month":2,"totalIncomeAmount":250,"totalExpendAmount":50,"sumAmount":200,"expendituresByCategory":[],"recentTransactions":[]}');
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('NT$200');
    });
  });

  it('clears categories from the previous kind when loading the new kind fails', async () => {
    const fixture = TestBed.createComponent(Settings);
    fixture.detectChanges();
    http.expectOne('/api/labels/expenditures?page=1&pageSize=20').flush(
      '{"items":[{"id":"transport","name":"舊的支出分類","isIncome":false}],"page":1,"totalCount":1}',
    );
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('舊的支出分類');
    });
    fixture.componentInstance.openKind('income');
    http.expectOne('/api/labels/incomes?page=1&pageSize=20').flush('', { status: 500, statusText: 'Server Error' });
    await vi.waitFor(() => {
      fixture.detectChanges();
      expect(fixture.nativeElement.textContent).toContain('無法載入分類');
    });
    expect(fixture.nativeElement.textContent).not.toContain('舊的支出分類');
  });

  it('waits for transaction details before displaying editable controls', async () => {
    const harness = await RouterTestingHarness.create();
    const navigation = harness.navigateByUrl('/transactions/expense/entry-id/edit', EntryForm);
    const profile = await vi.waitFor(() => http.expectOne('/api/users/me'));
    profile.flush('{"name":"測試","email":"profile@example.test"}');
    const entry = await vi.waitFor(() => http.expectOne('/api/expenditures/entry-id'));
    await navigation;
    expect(harness.routeNativeElement?.textContent).toContain('載入交易中');
    expect(harness.routeNativeElement?.querySelector('input')).toBeNull();

    entry.flush('{"id":"entry-id","paymentName":"原交易","paymentDateOnLocal":"2026-12-26","amount":200,"label":{"id":"travel","name":"交通"}}');
    const label = await vi.waitFor(() => http.expectOne('/api/labels/travel'));
    label.flush('{"id":"travel","name":"交通","isIncome":false}');
    const categories = await vi.waitFor(() => http.expectOne('/api/labels/expenditures?page=1&pageSize=20'));
    categories.flush('{"items":[{"id":"travel","name":"交通","isIncome":false}],"page":1,"totalCount":1}');
    await vi.waitFor(() => {
      harness.detectChanges();
      expect(harness.routeNativeElement?.querySelector<HTMLInputElement>('input[inputmode="numeric"]')?.value).toBe('200');
    });
  });

  it('renders the login route without preloading business data', async () => {
    const harness = await RouterTestingHarness.create('/login?expired=true');
    expect(harness.routeNativeElement?.textContent).toContain('登入已逾期，請重新登入。');
  });
});
