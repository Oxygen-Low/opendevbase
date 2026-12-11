import { InjectionToken } from '@angular/core';

// Presentation only. Production authorization lives on the server.
export const PREVIEW_MODE = new InjectionToken('OpenDevBase preview mode', { factory: () => false });
