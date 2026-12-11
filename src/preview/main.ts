import { HttpBackend, provideHttpClient } from '@angular/common/http';
import { provideBrowserGlobalErrorListeners } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { App } from '../app/app';
import { PREVIEW_MODE } from '../app/preview-mode';
import { PreviewBackend } from './backend';

bootstrapApplication(App, { providers: [
  provideBrowserGlobalErrorListeners(), provideHttpClient(),
  { provide: HttpBackend, useClass: PreviewBackend }, { provide: PREVIEW_MODE, useValue: true },
] }).catch(error => console.error(error));
