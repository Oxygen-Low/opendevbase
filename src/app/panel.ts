import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, DOCUMENT, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { PREVIEW_MODE } from './preview-mode';
import { Sidebar } from './sidebar';
import { Webmail } from './webmail';
import { AddRequest, DomainManager } from './domain-manager';
import { DomainToolPage } from './domain-tool-page';
import { resolveTool, toolHref, ToolRoute } from './domain-tools';
import { DeployRequest } from './git-deploy';
import { PAGES, WorkspacePage } from './workspace-pages';

type Role = 'user' | 'admin';
interface Account { name: string; role: Role; revoking?: number }
export interface Site { id: string; name: string; ns: string[]; live: number; release: string | null }
export interface Snapshot { actor: string; role: Role; users: Account[]; sites: Site[] }
type Operation = 'status' | 'login' | 'logout' | 'create' | 'role' | 'add' | 'activate' | 'deploy';

@Component({
  selector: 'odb-panel', templateUrl: './panel.html', styleUrl: './panel.css',
  imports: [Sidebar, DomainManager, DomainToolPage, Webmail],
  host: { '(document:visibilitychange)': 'onVisibilityChange()', '(window:hashchange)': 'syncPage(true)',
          '(window:popstate)': 'syncPage(true)', '(click)': 'onWorkspaceLink($event)' },
})
export class Panel {
  readonly preview = inject(PREVIEW_MODE);
  private readonly http = inject(HttpClient);
  private readonly doc = inject(DOCUMENT);
  get search() { return this.doc.location.search; }
  get prefix() { return '/' + this.search; }
  private readonly destroyRef = inject(DestroyRef);
  readonly state = signal<Snapshot | null>(null);
  readonly signedOut = signal(false);
  readonly busy = signal('');
  readonly notice = signal('');
  readonly error = signal('');
  readonly review = signal<Account | null>(null);
  readonly pages = computed(() => PAGES.filter(p => !p.admin || this.state()?.role === 'admin'));
  readonly page = signal<WorkspacePage>(PAGES[0]);
  readonly toolRoute = signal<ToolRoute | null | undefined>(undefined);
  readonly expandedDomainIds = signal<ReadonlySet<string>>(new Set());
  readonly heading = computed(() => this.toolRoute() === null ? 'Tool unavailable' : this.toolRoute()?.tool.label ?? this.page().label);
  readonly published = computed(() => this.state()?.sites.filter(s => s.release).length ?? 0);
  readonly pending = computed(() => this.state()?.sites.filter(s => !s.live).length ?? 0);

  onWorkspaceLink(event: MouseEvent) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[href]') : null;
    const win = this.doc.defaultView;
    if (!win || !link || (link.target && link.target !== '_self') || link.hasAttribute('download')) return;
    const url = new URL(link.href);
    if (url.origin !== win.location.origin || url.search !== this.search ||
        !(url.pathname.startsWith('/domain/') || (url.pathname === '/' && url.hash.startsWith('#/')))) return;
    event.preventDefault();
    if (url.href !== win.location.href) win.history.pushState(null, '', url);
    this.syncPage(true);
  }

  syncPage(navigated = false) {
    const win = this.doc.defaultView;
    const session = this.state();
    if (!session || !win) return;
    const hash = win.location.hash;
    const route = resolveTool(win.location.pathname, session.sites);
    this.toolRoute.set(route);
    if (route && !this.expandedDomainIds().has(route.site.id)) {
      this.expandedDomainIds.update(ids => new Set(ids).add(route.site.id));
    }
    const section = route === undefined ? hash : '#/domains';
    const next = this.pages().find(p => section === '#/' + p.id) ?? PAGES[0];
    if (route === undefined && hash && hash !== '#/' + next.id) win.history.replaceState(win.history.state, '', this.prefix + '#/' + next.id);
    this.page.set(next);
    this.doc.title = `${this.heading()}${route ? ' · ' + route.site.name : ''} · OpenDevBase${this.preview ? ' preview' : ''}`;
    if (navigated) {
      this.review.set(null);
      this.notice.set('');
      this.error.set('');
      win.requestAnimationFrame(() => this.doc.getElementById('page-heading')?.focus());
    }
  }

  constructor() { this.loadStatus('', true); }

  private post<T>(op: Operation, args: Record<string, string> = {}) {
    return this.http.post<T>('/api/panel', { op, args }, { headers: { 'X-ODB-Panel': '1' } })
      .pipe(takeUntilDestroyed(this.destroyRef));
  }

  refresh() { if (!this.busy()) this.loadStatus('Dashboard refreshed.'); }

  onVisibilityChange() {
    if (this.doc.visibilityState === 'visible' && this.state() && !this.busy()) this.loadStatus('');
  }

  private loadStatus(success: string, initial = false, afterReadback?: (data: Snapshot) => void) {
    this.review.set(null);
    this.busy.set('Checking session…');
    this.error.set('');
    this.notice.set('');
    this.post<Snapshot>('status').subscribe({
      next: data => {
        const retained = this.state()?.actor === data.actor
          ? data.sites.filter(site => this.expandedDomainIds().has(site.id))
          : data.sites.slice(0, 1);
        this.expandedDomainIds.set(new Set(retained.map(site => site.id)));
        this.state.set(data);
        afterReadback?.(data);
        this.syncPage();
        this.signedOut.set(false);
        this.notice.set(success);
        this.busy.set('');
      },
      error: (err: HttpErrorResponse) => {
        this.state.set(null);
        this.signedOut.set(false);
        this.doc.title = 'OpenDevBase';
        this.failure(err);
        if (initial && err.status === 401) this.error.set('');
      },
    });
  }

  failure(err: HttpErrorResponse) {
    this.busy.set('');
    this.notice.set('');
    const detail = typeof err.error?.error === 'string' ? err.error.error : '';
    if (err.status === 401 || (err.status === 403 && detail === 'sign in again')) {
      this.doc.title = 'Sign in · OpenDevBase';
      this.review.set(null);
      this.state.set(null);
      this.signedOut.set(true);
      this.error.set('Your session has ended. Sign in again with a new one-time ticket.');
    } else if (err.status === 404) {
      this.error.set('The hosting panel is not available here. Open the HTTPS panel address from your operator.');
    } else if (detail === 'invalid ticket') {
      this.error.set('This ticket is invalid, expired, or already used. Request a new ticket and try again.');
    } else {
      this.error.set(detail || 'Could not reach the panel. Check your connection and try again.');
    }
  }

  act(op: Exclude<Operation, 'status'>, args: Record<string, string>, working: string, success: string, form?: HTMLFormElement, afterReadback?: (data: Snapshot) => void) {
    if (this.busy()) return;
    this.review.set(null);
    this.error.set('');
    this.notice.set('');
    this.busy.set(working);
    this.post<{ url?: string }>(op, args).subscribe({
      next: result => {
        form?.reset();
        if (op === 'logout') {
          this.state.set(null);
          this.doc.title = 'Sign in · OpenDevBase';
          this.signedOut.set(true);
          this.notice.set(success);
          this.busy.set('');
        } else {
          this.loadStatus(result.url ? `Published: ${result.url}` : success, false, afterReadback);
        }
      },
      error: (err: HttpErrorResponse) => {
        this.failure(err);
        // A host operation may have committed before its HTTP response failed.
        if (this.state() && (err.status === 0 || err.status >= 500)) {
          this.error.update(detail => `${detail} — the outcome is not confirmed. Refresh the dashboard before retrying.`);
        }
      },
    });
  }

  login(ticket: HTMLInputElement) {
    const value = ticket.value.trim();
    ticket.value = '';
    this.act('login', { ticket: value }, 'Signing in…', 'Signed in.');
  }

  addDomain({ name, form }: AddRequest) {
    const from = this.doc.location.href;
    this.act('add', { domain: name }, 'Adding domain…', 'Domain added. Review its nameservers below.', form, data => {
      if (this.doc.location.href === from && data.sites.some(site => site.name === name)) {
        this.doc.defaultView?.history.pushState(null, '', toolHref(name, 'dns', this.search));
      }
    });
  }

  activate(site: Site) {
    this.act('activate', { id: site.id }, `Checking delegation for ${site.name}…`, `DNS active for ${site.name}.`);
  }

  deploy({ site, repo, form }: DeployRequest) {
    this.act('deploy', { id: site.id, repo: repo.trim() }, `Deploying ${site.name}. This may take several minutes…`, 'Deployment completed.', form);
  }

  createAccount(name: string, key: string, form: HTMLFormElement) {
    this.act('create', { name: name.trim(), key: key.trim() }, 'Creating account…', `Created ${name} with the user role.`, form);
  }

  reviewRole(account: Account) {
    if (account.role === 'user' && account.revoking) return;
    this.notice.set('');
    this.error.set('');
    const next = account.role === 'admin' ? 'user' : 'admin';
    this.review.set(this.review()?.name === account.name ? null : { name: account.name, role: next });
  }

  confirmRole() {
    const change = this.review();
    if (change) this.act('role', { name: change.name, role: change.role }, 'Changing role…',
      `${change.name} is now ${change.role === 'admin' ? 'an administrator' : 'a user'}. A new ticket is required to sign in.`);
  }
}