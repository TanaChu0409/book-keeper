import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { App, routes } from './app';
import { DemoLedger } from './core/demo-ledger';
import { Dashboard } from './features/dashboard';
import { EntryForm } from './features/entry-form';
import { formatTwd, parseAmount, taipeiDate } from './shared/money';

describe('BookKeeper foundation', () => {
  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideRouter(routes)] });
  });

  it('formats integer TWD exactly and rejects unsupported inputs', () => {
    expect(formatTwd(9007199254740993n)).toBe('NT$9,007,199,254,740,993');
    expect(formatTwd(-200n)).toBe('−NT$200');
    expect(formatTwd(0n)).toBe('NT$0');
    expect(parseAmount('100.50')).toBeNull();
    expect(parseAmount('0')).toBeNull();
    expect(parseAmount('-200')).toBeNull();
    expect(parseAmount('1000000000000000000')).toBeNull();
    expect(parseAmount('9007199254740993')).toBe(9007199254740993n);
    expect(taipeiDate(new Date('2026-12-31T16:00:00Z'))).toBe('2027-01-01');
  });

  it('renders navigation for the primary pages', async () => {
    const fixture = TestBed.createComponent(App);
    await fixture.whenStable();
    const destinations = [...fixture.nativeElement.querySelectorAll('nav a')]
      .map((link: Element) => link.getAttribute('href'));
    expect(destinations).toEqual(['/', '/transactions', '/new', '/reports', '/settings']);
  });

  it('rejects fractions and updates the monthly dashboard after saving an integer', async () => {
    const harness = await RouterTestingHarness.create();
    const ledger = TestBed.inject(DemoLedger);
    const originalExpense = ledger.summary().expense;
    const form = await harness.navigateByUrl('/new', EntryForm);
    form.form.patchValue({ name: '晚餐', amount: '100.50', category: '餐飲' });
    form.save();
    harness.detectChanges();
    expect(harness.routeNativeElement?.textContent).toContain('請輸入 1 至 18 位的正整數金額');
    expect(ledger.summary().expense).toBe(originalExpense);

    form.form.controls.amount.setValue('200');
    form.save();
    form.save();
    await harness.navigateByUrl('/', Dashboard);
    expect(harness.routeNativeElement?.textContent).toContain(formatTwd(originalExpense + 200n));
    expect(harness.routeNativeElement?.textContent).toContain('晚餐');
  });
});
