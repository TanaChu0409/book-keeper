import { Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { RouterLink, RouterLinkActive, RouterOutlet, Routes } from '@angular/router';
import { Theme } from './core/theme';
import { Dashboard } from './features/dashboard';
import { EntryForm } from './features/entry-form';
import { Reports, Settings, Transactions } from './features/ledger-pages';

export const routes: Routes = [
  { path: '', component: Dashboard, title: '帳務總覽｜BookKeeper' },
  { path: 'transactions', component: Transactions, title: '帳務紀錄｜BookKeeper' },
  { path: 'new', component: EntryForm, title: '新增一筆｜BookKeeper' },
  { path: 'reports', component: Reports, title: '統計報表｜BookKeeper' },
  { path: 'settings', component: Settings, title: '設定｜BookKeeper' },
  { path: '**', redirectTo: '' },
];

@Component({
  selector: 'app-root',
  imports: [MatButtonModule, MatDialogModule, RouterLink, RouterLinkActive, RouterOutlet],
  template: `
    <a class="skip-link" href="#main-content">跳到主要內容</a>
    <header class="app-header">
      <a class="brand" routerLink="/" aria-label="BookKeeper 首頁"><span aria-hidden="true">▤</span> BookKeeper</a>
      <span class="demo-label">示範資料</span>
      <button mat-flat-button class="desktop-add" type="button" (click)="openEntry()">＋ 新增一筆</button>
    </header>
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
    <main id="main-content" tabindex="-1"><router-outlet /></main>
  `,
})
export class App {
  private readonly dialog = inject(MatDialog);
  protected readonly theme = inject(Theme);
  readonly links = [
    { path: '/', title: '首頁', icon: '⌂' },
    { path: '/transactions', title: '帳務', icon: '≡' },
    { path: '/reports', title: '報表', icon: '▥' },
    { path: '/settings', title: '設定', icon: '⚙' },
  ];

  openEntry(): void {
    this.dialog.open(EntryForm, { width: '480px', ariaLabelledBy: 'entry-title' });
  }
}
