import { Component, input, output } from '@angular/core';

@Component({
  selector: 'app-page-controls',
  template: `
    <div class="page-controls" role="group" aria-label="分頁">
      <button type="button" [disabled]="!previous()" (click)="pageChange.emit(page() - 1)">上一頁</button>
      <span aria-live="polite">第 {{ page() }} 頁</span>
      <button type="button" [disabled]="!next()" (click)="pageChange.emit(page() + 1)">下一頁</button>
    </div>
  `,
})
export class PageControls {
  readonly page = input.required<number>();
  readonly previous = input.required<boolean>();
  readonly next = input.required<boolean>();
  readonly pageChange = output<number>();
}
