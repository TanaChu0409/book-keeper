import { Component, effect, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { ActivatedRoute, CanActivateFn, Router, RouterLink, RouterLinkActive, RouterOutlet, Routes } from '@angular/router';
import { Api } from './core/api';
import { Theme } from './core/theme';
import { Dashboard } from './features/dashboard';
import { EntryForm } from './features/entry-form';
import { Reports, Settings, Transactions } from './features/ledger-pages';
import { internalPath, SignIn } from './features/sign-in';

const protectedPage: CanActivateFn = async (_route, state) => {
  const api = inject(Api);
  const router = inject(Router);
  const wasSignedIn = api.hadSession();
  try {
    const profile = await api.restore();
    return profile ? true : router.createUrlTree(['/login'], {
      queryParams: { next: internalPath(state.url), expired: wasSignedIn ? true : undefined },
    });
  } catch {
    return router.createUrlTree(['/unavailable'], { queryParams: { next: internalPath(state.url) } });
  }
};

@Component({
  selector: 'app-unavailable',
  imports: [RouterLink],
  template: `
    <h1>目前無法連線</h1>
    <p class="form-notice" role="status">請確認網路連線後重試。</p>
    <a [routerLink]="retry">重試</a>
  `,
})
export class Unavailable {
  readonly retry = internalPath(inject(ActivatedRoute).snapshot.queryParamMap.get('next'));
}

export const routes: Routes = [
  { path: '', component: Dashboard, title: '帳務總覽｜BookKeeper', canActivate: [protectedPage] },
  { path: 'transactions', component: Transactions, title: '帳務紀錄｜BookKeeper', canActivate: [protectedPage] },
  { path: 'transactions/:kind/:id/edit', component: EntryForm, title: '編輯交易｜BookKeeper', canActivate: [protectedPage] },
  { path: 'new', component: EntryForm, title: '新增一筆｜BookKeeper', canActivate: [protectedPage] },
  { path: 'reports', component: Reports, title: '統計報表｜BookKeeper', canActivate: [protectedPage] },
  { path: 'settings', component: Settings, title: '設定｜BookKeeper', canActivate: [protectedPage] },
  { path: 'login', component: SignIn, title: '登入｜BookKeeper' },
  { path: 'register', component: SignIn, title: '註冊｜BookKeeper', data: { register: true } },
  { path: 'unavailable', component: Unavailable, title: '無法連線｜BookKeeper' },
  { path: '**', redirectTo: '' },
];

@Component({
  selector: 'app-root',
  imports: [MatButtonModule, MatDialogModule, RouterLink, RouterLinkActive, RouterOutlet],
  template: `
    <a class="skip-link" href="#main-content">跳到主要內容</a>
    <header class="app-header">
      <a class="brand" routerLink="/" aria-label="BookKeeper 首頁"><span aria-hidden="true">▤</span> BookKeeper</a>
      @if (api.profile()) {
        <button mat-flat-button class="desktop-add" type="button" (click)="openEntry()">＋ 新增一筆</button>
      }
    </header>
    @if (api.profile()) {
      <nav class="app-nav" aria-label="主要導覽">
        @for (link of links; track link.path) {
          @if (link.path === '/reports') {
            <a class="mobile-add" routerLink="/new" aria-label="新增一筆">＋</a>
          }
          <a [routerLink]="link.path" routerLinkActive="active-link" ariaCurrentWhenActive="page"
             [routerLinkActiveOptions]="{ exact: true }">
            <span aria-hidden="true">{{ link.icon }}</span> {{ link.title }}
          </a>
        }
      </nav>
    }
    <main id="main-content" tabindex="-1" [class.signed-out]="!api.profile()"><router-outlet /></main>
  `,
})
export class App {
  private readonly dialog = inject(MatDialog);
  protected readonly theme = inject(Theme);
  readonly api = inject(Api);
  readonly links = [
    { path: '/', title: '首頁', icon: '⌂' },
    { path: '/transactions', title: '帳務', icon: '≡' },
    { path: '/reports', title: '報表', icon: '▥' },
    { path: '/settings', title: '設定', icon: '⚙' },
  ];

  constructor() {
    effect(() => {
      if (!this.api.profile()) this.dialog.closeAll();
    });
  }

  openEntry(): void {
    this.dialog.open(EntryForm, { width: '480px', ariaLabelledBy: 'entry-title' });
  }
}
