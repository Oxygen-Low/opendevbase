import { Component, DestroyRef, EventEmitter, Input, OnChanges, Output, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { PREVIEW_MODE } from './preview-mode';

export interface CertStatus {
  state: 'secured' | 'pending' | 'expired';
  issuer: string | null; expires: number | null; days: number | null;
}

@Component({
  selector: 'odb-https-cert', templateUrl: './https-cert.html',
  styles: `
    h3 { margin-top:1.4rem; }
    button { margin:.45rem 0; }
    p { max-width:54rem; }
    .deferred { color:var(--muted); }
  `,
})
export class HttpsCert implements OnChanges {
  @Input({required:true}) site!: { id: string; name: string };
  @Output() expired = new EventEmitter<HttpErrorResponse>();
  readonly preview = inject(PREVIEW_MODE);
  private readonly http = inject(HttpClient);
  private readonly destroy = inject(DestroyRef);
  readonly status = signal<CertStatus | null>(null);
  readonly busy = signal(false);
  readonly message = signal('');
  private revision = 0;

  ngOnChanges() { if (this.site?.id && !this.busy()) this.load(); }

  expiry(cert: CertStatus) {
    return cert.expires === null ? '' : new Date(cert.expires * 1000).toISOString().slice(0, 10);
  }

  private post<T>(op: string, args: Record<string, string>) {
    return this.http.post<T>('/api/panel', { op, args }, { headers: { 'X-ODB-Panel': '1' } })
      .pipe(takeUntilDestroyed(this.destroy));
  }
  private failed(error: HttpErrorResponse, revision: number) {
    if (revision !== this.revision) return;
    this.busy.set(false);
    if (error.status === 401 || (error.status === 403 && error.error?.error === 'sign in again')) {
      this.expired.emit(error); return;
    }
    this.message.set((typeof error.error?.error === 'string' ? error.error.error : 'Certificate service unavailable')
      + '. Refresh the certificate before retrying.');
  }
  load(notice = '') {
    this.status.set(null);
    const revision = ++this.revision; this.message.set(notice); this.busy.set(true);
    this.post<CertStatus>('tls-status', { id: this.site.id }).subscribe({
      next: cert => { if (revision === this.revision) { this.status.set(cert); this.busy.set(false); } },
      error: e => this.failed(e, revision),
    });
  }
  secure() {
    if (this.busy()) return;
    const revision = ++this.revision; this.busy.set(true); this.message.set('Requesting certificate…');
    this.post<CertStatus>('tls-secure', { id: this.site.id }).subscribe({
      next: cert => {
        if (revision !== this.revision) return;
        this.status.set(cert); this.busy.set(false);
        this.message.set('Requested a certificate. A certificate authority can take a minute to verify the '
          + 'domain, so refresh to confirm it was issued.');
      },
      error: e => this.failed(e, revision),
    });
  }
}
