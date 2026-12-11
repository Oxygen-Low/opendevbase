import { Injectable, inject, signal } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { catchError, map, of } from 'rxjs';

export interface HealthResponse {
  status: string;
  time: string;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);

  readonly health = signal<{ ok: boolean; data: HealthResponse | null }>({
    ok: false,
    data: null,
  });

  refresh(): void {
    this.http
      .get<HealthResponse>('/api/health')
      .pipe(
        map((data) => ({ ok: true as const, data })),
        catchError(() => of({ ok: false as const, data: null })),
      )
      .subscribe((result) => this.health.set(result));
  }
}
