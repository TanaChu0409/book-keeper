import { Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { RouterLink } from '@angular/router';
import { Api } from '../core/api';

@Component({
  selector: 'app-dashboard',
  imports: [RouterLink, MatButtonModule],
  template: `
    <div class="page-heading"><h1>帳務總覽</h1></div>
    <section class="paper" aria-label="記帳入口">
      <h2>{{ api.profile()?.name }}，你好</h2>
      <p class="form-notice">你可以新增一筆收支，或查看已儲存的帳務紀錄。</p>
      <div class="record-actions">
        <a mat-flat-button routerLink="/new">新增一筆</a>
        <a mat-button routerLink="/transactions">查看帳務</a>
      </div>
    </section>
  `,
})
export class Dashboard {
  readonly api = inject(Api);
}
