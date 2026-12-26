import { Component, DestroyRef, EventEmitter, Input, OnChanges, Output, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { PREVIEW_MODE } from './preview-mode';

export interface DnsRecord { id: string; name: string; type: string; content: string; ttl: number }

@Component({
  selector: 'odb-dns-records', templateUrl: './dns-records.html',
  styles: `
    h3 { margin-top:1.4rem; }
    table { width:100%; border-collapse:collapse; font-size:.86rem; margin:.6rem 0; }
    th,td { text-align:left; padding:.45rem .5rem; border-bottom:1px solid var(--line); overflow-wrap:anywhere; }
    th { color:var(--muted); font:600 .69rem/1.5 var(--mono); text-transform:uppercase; letter-spacing:.075em; }
    form { display:grid; gap:.5rem; max-width:35rem; margin-top:1rem; }
    label { display:grid; gap:.3rem; font-weight:550; }
    select,input { color:var(--text); background:var(--input); border:1px solid var(--line); padding:.55rem; border-radius:.4rem; }
    .types { display:grid; grid-template-columns:6rem minmax(0,1fr); gap:.5rem; }
  `,
})
export class DnsRecords implements OnChanges {
  @Input({required:true}) site!: { id: string; name: string };
  @Output() expired = new EventEmitter<HttpErrorResponse>();
  readonly preview = inject(PREVIEW_MODE);
  readonly types = ['A','AAAA','CNAME','TXT','MX','SRV','CAA'];
  private readonly http = inject(HttpClient);
  private readonly destroy = inject(DestroyRef);
  readonly records = signal<DnsRecord[] | null>(null);
  readonly busy = signal(false);
  readonly message = signal('');
  private revision = 0;

  ngOnChanges() { if (this.site?.id && !this.busy()) this.load(); }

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
    this.message.set((typeof error.error?.error === 'string' ? error.error.error : 'DNS service unavailable')
      + '. Refresh the record list before retrying.');
  }
  load(notice = '') {
    this.records.set(null);
    const revision = ++this.revision; this.message.set(notice); this.busy.set(true);
    this.post<{records:DnsRecord[]}>('dns-list', { id: this.site.id }).subscribe({
      next: r => { if (revision === this.revision) { this.records.set(r.records); this.busy.set(false); } },
      error: e => this.failed(e, revision),
    });
  }
  add(name: string, type: string, content: string, form: HTMLFormElement) {
    if (this.busy()) return;
    const revision = ++this.revision; this.busy.set(true); this.message.set('Publishing DNS record…');
    this.post<{ok:boolean}>('dns-add', { id: this.site.id, name: name.trim(), type, content: content.trim() }).subscribe({
      next: () => {
        if (revision !== this.revision) return;
        form.reset();
        this.load('DNS record published.');
      },
      error: e => this.failed(e, revision),
    });
  }
  remove(record: DnsRecord) {
    if (this.busy()) return;
    const revision = ++this.revision; this.busy.set(true); this.message.set('Removing DNS record…');
    this.post<{ok:boolean}>('dns-remove', { id: this.site.id, record: record.id }).subscribe({
      next: () => { if (revision === this.revision) this.load('DNS record removed.'); },
      error: e => this.failed(e, revision),
    });
  }
}
