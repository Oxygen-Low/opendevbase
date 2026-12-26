import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Panel } from './panel';

const tenant = { actor: 'odb-ada', role: 'user', users: [], sites: [] };
const site = { id: 'site-509', name: 'one.test', owner: tenant.actor, live: 0, release: null,
  ns: ['claim509.a.example.test', 'claim509.b.example.test'] };
const admin = { actor: 'root', role: 'admin', users: [{ name: 'odb-ada', role: 'user' },
  { name: 'odb-river', role: 'admin' }], sites: [] };

describe('Hosting panel', () => {
  let fixture: ComponentFixture<Panel>, http: HttpTestingController, el: HTMLElement;
  beforeEach(() => {
    window.history.replaceState(null, '', '/');
    TestBed.configureTestingModule({ imports: [Panel], providers: [provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Panel);
    el = fixture.nativeElement;
    fixture.detectChanges();
  });
  afterEach(() => http.verify());

  function request(op: string, args: Record<string, string> = {}) {
    const req = http.expectOne('/api/panel');
    expect(req.request.method).toBe('POST');
    expect(req.request.headers.get('X-ODB-Panel')).toBe('1');
    expect(req.request.body).toEqual({ op, args });
    return req;
  }
  function status(data: object) { request('status').flush(data); fixture.detectChanges(); }
  function openPage(page: string) {
    const hash = '#/' + page;
    expect(el.querySelector(`nav a[href="/${hash}"]`), `sidebar route ${page}`).not.toBeNull();
    window.history.replaceState(null, '', hash);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
  }

  it('lands on Overview without management forms and mounts only the requested page', () => {
    status({ ...admin, sites: [site] });
    expect(el.querySelector('main h1')?.textContent).toBe('Overview');
    expect(el.querySelector('main form')).toBeNull();
    openPage('accounts');
    expect(el.querySelector('main h1')?.textContent).toBe('Accounts');
    expect(el.querySelector('[name="name"]')).not.toBeNull();
    expect(el.querySelector('[name="domain"]')).toBeNull();
    expect(el.querySelector('a[aria-current="page"]')?.getAttribute('href')).toBe('/#/accounts');
  });

  it('does not mount an admin page from a tenant deep link', () => {
    window.history.replaceState(null, '', '#/host-access');
    status(tenant);
    expect(el.querySelector('main h1')?.textContent).toBe('Overview');
    expect(el.querySelector('a[href="/#/host-access"]')).toBeNull();
    expect(window.location.hash).toBe('#/overview');
  });
  it('gives normal tenants a Webmail sidebar page without admin privileges', () => {
    status(tenant); openPage('webmail');
    expect(el.querySelector('main h1')?.textContent).toBe('Webmail');
    expect(el.textContent).toContain('No verified domains');
    expect(el.querySelector('a[href="/#/accounts"]')).toBeNull();
  });
  it('offers no Deployments sidebar page because deployment lives under each domain', () => {
    status({ ...tenant, sites: [{ ...site, live: 1 }] });
    expect([...el.querySelectorAll('nav a')].map(a => a.textContent?.trim())).toEqual(['Overview', 'Domains', 'Webmail']);
    window.history.replaceState(null, '', '#/deployments');
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    fixture.detectChanges();
    expect(el.querySelector('main h1')?.textContent).toBe('Overview');
    expect(window.location.hash).toBe('#/overview');
  });
  function button(label: string) {
    const b = [...el.querySelectorAll('button')].find(b => (b.getAttribute('aria-label') ?? b.textContent)?.trim() === label);
    expect(b, `button: ${label}`).toBeDefined();
    return b!;
  }
  function click(label: string) { button(label).click(); fixture.detectChanges(); }
  function follow(path: string) {
    const a = el.querySelector<HTMLAnchorElement>(`a[href="${path}"]`);
    expect(a, `link: ${path}`).not.toBeNull();
    a!.click(); fixture.detectChanges();
    expect(window.location.pathname + window.location.search + window.location.hash).toBe(path);
  }
  function fill(name: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(`[name="${name}"]`)!;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return input;
  }

  it('restores the account and renders its claim-specific nameservers, not admin controls', () => {
    status({ ...tenant, sites: [site] });
    expect(el.textContent).toContain('odb-ada');
    openPage('domains');
    follow('/domain/one.test/dns');
    expect([...el.querySelectorAll('.nameservers code')].map(n => n.textContent)).toEqual(site.ns);
    expect(el.textContent).not.toContain('Create account');
    expect(el.textContent).not.toContain('Host access');
    expect(el.textContent).not.toContain('Deploy from Git');
  });

  it('registers a domain, checks its real claim ID, and shows pending-delegation feedback', () => {
    status(tenant);
    openPage('domains');
    click('Add domain');
    fill('domain', site.name);
    click('Add domain');
    request('add', { domain: site.name }).flush({ ok: true });
    status({ ...tenant, sites: [site] });
    click('Check delegation');
    request('activate', { id: site.id }).flush({ error: 'delegation pending at parent' }, { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('delegation pending at parent');
    expect(el.textContent).toContain(tenant.actor);
    click('Check delegation');
    request('activate', { id: site.id }).flush({ ok: true });
    status({ ...tenant, sites: [{ ...site, live: 1 }] });
    request('dns-list', { id: site.id }).flush({ records: [] });
    expect(el.textContent).toContain('DNS active');
  });

  it('obtains a published link only after deploying a live site and reading back a release', () => {
    status({ ...tenant, sites: [{ ...site, live: 1 }] });
    openPage('domains');
    follow('/domain/one.test/git');
    expect(el.querySelector('a[href^="https://"]')).toBeNull();
    const repo = 'https://github.com/org/test-site';
    fill('repo', repo);
    click('Deploy from Git');
    request('deploy', { id: site.id, repo }).flush({ release: 'r-2', url: `https://${site.name}` });
    status({ ...tenant, sites: [{ ...site, live: 1, release: 'r-2' }] });
    expect(el.querySelector('a[href^="https://"]')?.getAttribute('href')).toBe(`https://${site.name}`);
  });

  it('keeps independently expanded domains open across tool navigation and dashboard refresh', () => {
    const other = { ...site, name: 'two.test', id: 'second-site' };
    status({ ...tenant, sites: [site, other] }); openPage('domains');
    click(other.name);
    const expanded = () => [...el.querySelectorAll('button.domain-head[aria-expanded="true"]')]
      .map(row => row.getAttribute('aria-label'));
    expect(expanded()).toEqual([site.name, other.name]);
    expect(el.querySelectorAll('article .tools')).toHaveLength(2);
    follow('/domain/two.test/files'); follow('/#/domains');
    expect(expanded()).toEqual([site.name, other.name]);
    click('Refresh dashboard'); status({ ...tenant, sites: [other, site] });
    expect(expanded()).toEqual([other.name, site.name]);
    click(site.name);
    expect(expanded()).toEqual([other.name]);
    click(other.name);
    click('Refresh dashboard'); status({ ...tenant, sites: [site, other] });
    expect(expanded()).toEqual([]);
    expect(el.querySelectorAll('article .tools')).toHaveLength(0);
  });

  it('links to a separate tool page, retains its domain across refresh, and returns to the expanded row', () => {
    const second = { ...site, id: 'other-id', name: 'two.test', live: 1 };
    const snapshot = { ...tenant, sites: [site, second] };
    status(snapshot); openPage('domains');
    const row = (name: string) => el.querySelector<HTMLElement>(`article[aria-label="${name}"]`)!;
    expect(button(site.name).getAttribute('aria-expanded')).toBe('true');
    expect(button(second.name).getAttribute('aria-expanded')).toBe('false');
    click(site.name);
    expect(row(site.name).querySelector('.tools')).toBeNull();
    click(second.name); follow('/domain/two.test/git');
    expect(el.querySelector('h1')?.textContent).toBe('Git deployment');
    expect(el.querySelector('odb-domain-manager')).toBeNull();
    click('Refresh dashboard'); status(snapshot);
    fill('repo', 'https://github.com/org/second'); click('Deploy from Git');
    request('deploy', {id: second.id, repo:'https://github.com/org/second'}).flush({release:'r2',url:'https://two.test'});
    status({...snapshot, sites:[site,{...second,release:'r2'}]});
    expect(el.querySelector('a[href="https://two.test"]')).not.toBeNull();
    follow('/#/domains');
    expect(button(second.name).getAttribute('aria-expanded')).toBe('true');
    click(site.name); follow('/domain/one.test/git');
    expect(el.querySelector('input[name=repo]')).toBeNull();
    follow('/domain/one.test/files');
    expect(el.textContent).toContain('/sites/one.test');
    expect(el.textContent).not.toContain('/srv/opendevbase/users/');
    follow('/domain/one.test/node');
    expect(el.textContent).toContain('npm --offline start');
    expect(el.textContent).not.toContain('r2');
  });

  describe('domain tool history', () => {
    const first = { ...site, live: 1, release: 'r1' };
    const second = { ...first, id: 'other', name: 'two.test' };
    const snapshot = { ...tenant, sites: [first, second] };
    function visit(target: typeof first, tool: string) {
      window.history.replaceState(null, '', `/domain/${target.name}/${tool}`);
      window.dispatchEvent(new PopStateEvent('popstate'));
      fixture.detectChanges();
    }
    beforeEach(() => status(structuredClone(snapshot)));

    it('preserves a Git draft on refresh but resets it for another site', () => {
      visit(first, 'git');
      const repo = 'https://github.com/org/first';
      fill('repo', repo);
      click('Refresh dashboard'); status(snapshot);
      expect(el.querySelector<HTMLInputElement>('[name=repo]')!.value).toBe(repo);
      visit(second, 'git');
      expect(el.querySelector<HTMLInputElement>('[name=repo]')!.value).toBe('');
    });

    it('isolates DNS drafts and results, including a failed read and retry', () => {
      visit(first, 'dns');
      const record = { id: '7', type: 'A', name: 'oldhost', content: '192.0.2.7', ttl: 300 };
      request('dns-list', { id: first.id }).flush({ records: [record] }); fixture.detectChanges();
      fill('recordName', 'draft');
      click('Refresh dashboard'); status(snapshot);
      request('dns-list', { id: first.id }).flush({ records: [record] }); fixture.detectChanges();
      expect(el.querySelector<HTMLInputElement>('[name=recordName]')!.value).toBe('draft');
      visit(second, 'dns');
      expect(el.querySelector<HTMLInputElement>('[name=recordName]')!.value).toBe('');
      expect(el.textContent).not.toContain('oldhost');
      request('dns-list', { id: second.id }).flush({}, { status: 503, statusText: 'Unavailable' }); fixture.detectChanges();
      expect(el.querySelector('button[aria-label^="Delete"]')).toBeNull();
      click('Refresh records');
      request('dns-list', { id: second.id }).flush({ records: [{ ...record, name: 'newhost' }] }); fixture.detectChanges();
      expect(el.textContent).toContain('newhost');
      expect(el.textContent).not.toContain('oldhost');
    });

    it('cancels outstanding reads and never shows the previous certificate', () => {
      visit(first, 'tls');
      request('tls-status', { id: first.id }).flush({ state: 'secured', issuer: 'Old issuer', expires: null }); fixture.detectChanges();
      click('Refresh certificate');
      const pending = request('tls-status', { id: first.id });
      visit(second, 'tls');
      expect(pending.cancelled).toBe(true);
      expect(el.textContent).not.toContain('Old issuer');
      request('tls-status', { id: second.id }).flush({}, { status: 503, statusText: 'Unavailable' }); fixture.detectChanges();
      expect(el.textContent).not.toContain('Secured.');
      click('Refresh certificate');
      request('tls-status', { id: second.id }).flush({ state: 'pending' }); fixture.detectChanges();
      expect(el.textContent).toContain('No certificate yet');
    });

    it('keeps a DNS write in charge of readback across dashboard refresh', () => {
      visit(first, 'dns');
      request('dns-list', { id: first.id }).flush({ records: [] }); fixture.detectChanges();
      fill('recordName', 'www'); fill('content', '192.0.2.7'); click('Add DNS record');
      const add = request('dns-add', { id: first.id, name: 'www', type: 'A', content: '192.0.2.7' });
      click('Refresh dashboard'); status(snapshot);
      http.expectNone('/api/panel');
      expect(button('Add DNS record').disabled).toBe(true);
      add.flush({ ok: true });
      request('dns-list', { id: first.id }).flush({ records: [] }); fixture.detectChanges();
      expect(el.textContent).toContain('DNS record published');
    });
  });

  it('resolves a direct tool URL from the authorized snapshot only and fails closed on unavailable routes', () => {
    window.history.replaceState(null,'','/domain/one.test/dns?view=user');
    status({...tenant,sites:[site]});
    expect(el.querySelector('h1')?.textContent).toBe('DNS settings');
    expect(el.querySelector('a[href="/domain/one.test/git?view=user"]')).not.toBeNull();
    for (const path of ['/domain/other.test/git','/domain/one.test/unknown','/domain/%ZZ/files']) {
      window.history.replaceState(null,'',path); window.dispatchEvent(new PopStateEvent('popstate')); fixture.detectChanges();
      expect(el.querySelector('h1')?.textContent).toBe('Tool unavailable');
      expect(el.querySelector('odb-git-deploy, .nameservers, odb-domain-manager')).toBeNull();
      http.expectNone('/api/panel');
    }
  });

  it('creates an account as a user without sending role or actor; newly listed accounts come from status', () => {
    status({ ...admin, users: [] });
    const key = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';
    openPage('accounts');
    fill('name', 'odb-lark');
    fill('key', key);
    click('Create account');
    request('create', { name: 'odb-lark', key }).flush({ ok: true });
    status({ ...admin, users: [{ name: 'odb-lark', role: 'user' }] });
    expect(button('Promote odb-lark')).toBeDefined();
    expect(el.textContent).not.toContain('odb-ada');
  });

  it('rechecks the session when returning to an open tab after another operator changes its role', () => {
    status({ ...admin, actor: 'odb-river' });
    document.dispatchEvent(new Event('visibilitychange'));
    request('status').flush({ error: 'sign in again' }, { status: 403, statusText: 'Forbidden' });
    fixture.detectChanges();
    expect(el.textContent).toContain('Sign in to OpenDevBase');
    expect(el.textContent).not.toContain('Host access');
  });

  it('does not treat a forbidden operation as an expired session or show fictitious success', () => {
    status(admin);
    openPage('accounts');
    click('Promote odb-ada');
    click('Confirm promotion');
    request('role', { name: 'odb-ada', role: 'admin' }).flush({ error: 'admin required' }, { status: 403, statusText: 'Forbidden' });
    fixture.detectChanges();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('admin required');
    expect(button('Promote odb-ada')).toBeDefined();
    http.expectNone('/api/panel');
  });

  it('warns against retrying an uncertain role change until the account list has been refreshed', () => {
    status(admin);
    openPage('accounts');
    click('Demote odb-river');
    click('Confirm demotion');
    request('role', { name: 'odb-river', role: 'user' }).flush({ error: 'broker unavailable' }, { status: 503, statusText: 'Unavailable' });
    fixture.detectChanges();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Refresh the dashboard before retrying');
    click('Refresh dashboard');
    status({ ...admin, users: [{ name: 'odb-river', role: 'user' }] });
    expect(button('Promote odb-river')).toBeDefined();
  });

  it('never solicits a ticket on an unavailable endpoint and lets the operator retry', () => {
    request('status').flush({ error: 'Not Found' }, { status: 404, statusText: 'Not Found' });
    fixture.detectChanges();
    expect(el.querySelector('input[name=ticket]')).toBeNull();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('HTTPS panel address');
    click('Retry connection');
    status(tenant);
    openPage('domains');
    expect(el.textContent).toContain('No domains');
  });

  it('promotes only the chosen account after explicit host-root confirmation, then reads back its role', () => {
    status({ ...admin, users: [...admin.users, { name: 'root', role: 'admin' }] });
    openPage('accounts');
    expect(el.textContent).not.toContain('Demote root');
    click('Promote odb-ada');
    expect(el.querySelector('.confirmation')?.textContent).toMatch(/odb-ada[\s\S]*full root privileges on the Ubuntu host/i);
    http.expectNone('/api/panel');
    click('Cancel');
    http.expectNone('/api/panel');
    expect(el.querySelector('.confirmation')).toBeNull();
    click('Promote odb-ada');
    click('Confirm promotion');
    request('role', { name: 'odb-ada', role: 'admin' }).flush({ ok: true });
    status({ ...admin, users: [{ name: 'odb-ada', role: 'admin' }] });
    expect(button('Demote odb-ada')).toBeTruthy();
    expect(el.querySelector('[role=status]')?.textContent).toContain('odb-ada');
  });

  it('blocks promotion while host sessions are revoking and unlocks only on a clean status readback', () => {
    status({ ...admin, users: [{ name: 'odb-test', role: 'user', revoking: 1 }] });
    openPage('accounts');
    expect(el.textContent).toContain('Revoking host sessions');
    expect(button('Promote odb-test').disabled).toBe(true);
    click('Promote odb-test');
    expect(el.querySelector('.confirmation')).toBeNull();
    http.expectNone('/api/panel');
    click('Refresh dashboard');
    status({ ...admin, users: [{ name: 'odb-test', role: 'user', revoking: 0 }] });
    expect(el.textContent).not.toContain('Revoking host sessions');
    expect(button('Promote odb-test').disabled).toBe(false);
    click('Promote odb-test');
    expect(el.querySelector('.confirmation')?.textContent).toContain('full root privileges');
  });

  it('demotes the selected administrator, not a default account, and reloads the server list', () => {
    status(admin);
    openPage('accounts');
    click('Demote odb-river');
    expect(el.querySelector('.confirmation')?.textContent).toMatch(/revok/i);
    http.expectNone('/api/panel');
    click('Confirm demotion');
    request('role', { name: 'odb-river', role: 'user' }).flush({ ok: true });
    status({ ...admin, users: admin.users.map(u => ({ ...u, role: 'user' })) });
    expect(button('Promote odb-river')).toBeTruthy();
  });

  it('drops a demoted administrator’s invalid session and uses the new role only after fresh sign-in', () => {
    status({ ...admin, actor: 'odb-river' });
    openPage('host-access');
    expect(el.textContent).toContain('ssh -t odb-river@HOST odb-shell');
    expect(el.textContent).toContain('sftp -s odb-files odb-river@HOST');
    openPage('accounts');
    click('Demote odb-river');
    click('Confirm demotion');
    request('role', { name: 'odb-river', role: 'user' }).flush({ ok: true });
    request('status').flush({ error: 'sign in again' }, { status: 403, statusText: 'Forbidden' });
    fixture.detectChanges();
    expect(el.querySelector('[role=alert]')?.textContent).toMatch(/session has ended/i);
    expect(el.textContent).not.toContain('odb-ada');
    expect(el.textContent).not.toContain('Host access');
    fill('ticket', 'fresh-test-ticket');
    click('Sign in');
    request('login', { ticket: 'fresh-test-ticket' }).flush({ ok: true });
    status({ ...tenant, actor: 'odb-river' });
    expect(el.textContent).toContain('odb-river');
    expect(el.textContent).not.toContain('Create account');
  });

  it('exchanges a ticket once, clears the field immediately, and loads authoritative status', () => {
    request('status').flush({ error: 'sign in first' }, { status: 401, statusText: 'Unauthorized' });
    fixture.detectChanges();
    expect(el.textContent).toContain('sudo odb-login');
    const input = fill('ticket', 'one-use-test-ticket');
    click('Sign in');
    expect(input.value).toBe('');
    request('login', { ticket: 'one-use-test-ticket' }).flush({ ok: true });
    status(admin);
    openPage('accounts');
    expect(el.textContent).toContain('Create account');
    click('Sign out');
    request('logout').flush({ ok: true });
    fixture.detectChanges();
    expect(el.textContent).toContain('Sign in to OpenDevBase');
    expect(el.textContent).not.toContain('odb-river');
  });

  it('shows owner DNS records only for a live domain', () => {
    status({ ...tenant, sites: [{ ...site, live: 1 }] });
    openPage('domains');
    follow('/domain/one.test/dns');
    request('dns-list', { id: site.id }).flush({ records: [{ id: '1', name: 'www', type: 'A', content: '192.0.2.7', ttl: 300 }] });
    fixture.detectChanges();
    expect(el.querySelector('odb-dns-records')).not.toBeNull();
    expect(el.textContent).toContain('www');
    expect([...el.querySelectorAll('.nameservers code')].map(n => n.textContent)).toEqual(site.ns);
  });

  it('shows the HTTPS certificate tool for a live domain with a published release', () => {
    status({ ...tenant, sites: [{ ...site, live: 1, release: 'r-1' }] });
    openPage('domains');
    follow('/domain/one.test/tls');
    request('tls-status', { id: site.id }).flush({ state: 'secured', issuer: "Let's Encrypt", expires: 4070908800, days: 88 });
    fixture.detectChanges();
    expect(el.querySelector('h1')?.textContent).toBe('HTTPS');
    expect(el.querySelector('odb-https-cert')).not.toBeNull();
    expect(el.textContent).toContain("Let's Encrypt");
  });

  it('asks for a release before a certificate on a live domain with no deployment', () => {
    status({ ...tenant, sites: [{ ...site, live: 1 }] });
    openPage('domains');
    follow('/domain/one.test/tls');
    http.expectNone('/api/panel');
    expect(el.querySelector('odb-https-cert')).toBeNull();
    expect(el.textContent).toContain('Publish a release');
  });
});
