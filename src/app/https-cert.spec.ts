import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { HttpsCert } from './https-cert';

const secured = { state: 'secured', issuer: "Let's Encrypt", expires: 4070908800, days: 88 };
const pending = { state: 'pending', issuer: null, expires: null, days: null };

function mount() {
  TestBed.configureTestingModule({ imports: [HttpsCert], providers: [provideHttpClient(), provideHttpClientTesting()] });
  const f = TestBed.createComponent(HttpsCert), h = TestBed.inject(HttpTestingController);
  f.componentRef.setInput('site', { id: 's1', name: 'mine.test' });
  f.detectChanges();
  return { f, h, el: f.nativeElement as HTMLElement };
}

it('reports a secured certificate without offering a request', () => {
  const { f, h, el } = mount();
  const load = h.expectOne('/api/panel');
  expect(load.request.body).toEqual({ op: 'tls-status', args: { id: 's1' } });
  load.flush(secured);
  f.detectChanges();
  expect(el.textContent).toContain('Secured');
  expect(el.textContent).toContain("Let's Encrypt");
  expect(el.textContent).toContain('2099-01-01');
  expect(el.textContent).toContain('88 days');
  expect(el.querySelector('button.primary')).toBeNull();
  h.verify();
});

it('requests a certificate when none is stored and shows the readback', () => {
  const { f, h, el } = mount();
  h.expectOne('/api/panel').flush(pending);
  f.detectChanges();
  expect(el.textContent).toContain('No certificate');
  const request = el.querySelector<HTMLButtonElement>('button.primary')!;
  expect(request.textContent).toContain('Request certificate');
  request.click();
  f.detectChanges();
  const secure = h.expectOne('/api/panel');
  expect(secure.request.body).toEqual({ op: 'tls-secure', args: { id: 's1' } });
  expect(secure.request.headers.get('X-ODB-Panel')).toBe('1');
  secure.flush(secured);
  f.detectChanges();
  expect(el.textContent).toContain('Requested a certificate');
  expect(el.textContent).toContain('Secured');
  h.verify();
});

it('offers another request for an expired certificate', () => {
  const { f, h, el } = mount();
  h.expectOne('/api/panel').flush({ state: 'expired', issuer: "Let's Encrypt", expires: 1000000000, days: -3 });
  f.detectChanges();
  expect(el.textContent).toContain('expired');
  expect(el.querySelector<HTMLButtonElement>('button.primary')?.textContent).toContain('Request certificate');
  h.verify();
});

it('reports an ended session instead of a certificate', () => {
  const { f, h, el } = mount();
  let seen: unknown = null;
  f.componentInstance.expired.subscribe(event => (seen = event));
  h.expectOne('/api/panel').flush({ error: 'sign in again' }, { status: 403, statusText: 'Forbidden' });
  f.detectChanges();
  expect(seen).not.toBeNull();
  expect(el.textContent).not.toContain('Secured');
  h.verify();
});
