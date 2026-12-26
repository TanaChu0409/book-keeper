import { effect, Injectable, signal } from '@angular/core';

export type ThemeChoice = 'system' | 'light' | 'dark';

@Injectable({ providedIn: 'root' })
export class Theme {
  readonly choice = signal<ThemeChoice>('system');

  constructor() {
    try {
      const stored = localStorage.getItem('bookkeeper-theme');
      if (stored === 'light' || stored === 'dark') {
        this.choice.set(stored);
      }
    } catch {
      // A browser can disable preference storage.
    }

    effect(() => {
      const choice = this.choice();
      document.documentElement.dataset['theme'] = choice;
      try {
        localStorage.setItem('bookkeeper-theme', choice);
      } catch {
        // The selected theme still applies for this visit.
      }
    });
  }
}
