import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { bootstrapApplication } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { App, routes } from './app/app';
import { expireOnUnauthorized } from './app/core/api';

bootstrapApplication(App, {
  providers: [provideRouter(routes), provideHttpClient(withInterceptors([expireOnUnauthorized]))],
}).catch((error: unknown) => console.error(error));
