import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DnsRecords } from './dns-records';

function mount() {
  TestBed.configureTestingModule({imports:[DnsRecords],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(DnsRecords); const h=TestBed.inject(HttpTestingController);
  f.componentRef.setInput('site',{id:'s1',name:'mine.test'}); f.detectChanges();
  return { f, h, el: f.nativeElement as HTMLElement };
}

it('only reports an empty zone after a successful list', () => {
  const { f, h, el } = mount();
  expect(el.textContent).not.toContain('No custom DNS records');
  h.expectOne('/api/panel').flush({}, { status: 503, statusText: 'Unavailable' }); f.detectChanges();
  expect(el.textContent).toContain('DNS service unavailable');
  expect(el.textContent).not.toContain('No custom DNS records');
  f.componentInstance.load();
  h.expectOne('/api/panel').flush({ records: [] }); f.detectChanges();
  expect(el.textContent).toContain('No custom DNS records');
  h.verify();
});

it('retains a failed add and its draft across a same-site refresh', () => {
  const { f, h, el } = mount();
  h.expectOne('/api/panel').flush({ records: [] }); f.detectChanges();
  const name = el.querySelector<HTMLInputElement>('[name=recordName]')!;
  name.value = 'draft';
  f.componentInstance.add(name.value, 'A', '192.0.2.7', el.querySelector('form')!);
  const add = h.expectOne('/api/panel');
  f.componentRef.setInput('site', { id: 's1', name: 'mine.test' }); f.detectChanges();
  h.expectNone('/api/panel');
  add.flush({ error: 'Not published' }, { status: 400, statusText: 'Bad Request' }); f.detectChanges();
  expect(el.textContent).toContain('Not published');
  expect(name.value).toBe('draft');
  h.verify();
});

it('lists its own site records and adds only name, type and content', () => {
  const { f, h, el } = mount();
  const list=h.expectOne('/api/panel'); expect(list.request.body).toEqual({op:'dns-list',args:{id:'s1'}});
  list.flush({records:[{id:'7',name:'www',type:'A',content:'192.0.2.7',ttl:300}]}); f.detectChanges();
  expect(el.textContent).toContain('www');
  el.querySelector<HTMLInputElement>('[name=recordName]')!.value='blog';
  el.querySelector<HTMLSelectElement>('[name="type"]')!.value='CNAME';
  el.querySelector<HTMLInputElement>('[name=content]')!.value='target.mine.test';
  el.querySelector('form')!.dispatchEvent(new Event('submit',{cancelable:true}));
  const create=h.expectOne('/api/panel');
  expect(create.request.body).toEqual({op:'dns-add',args:{id:'s1',name:'blog',type:'CNAME',content:'target.mine.test'}});
  expect(create.request.headers.get('X-ODB-Panel')).toBe('1'); create.flush({ok:true});
  h.expectOne('/api/panel').flush({records:[{id:'8',name:'blog',type:'CNAME',content:'target.mine.test.',ttl:300}]}); f.detectChanges();
  expect(el.textContent).toContain('target.mine.test.');
  h.verify();
});

it('deletes a record by its id', () => {
  const { f, h, el } = mount();
  h.expectOne('/api/panel').flush({records:[{id:'7',name:'www',type:'A',content:'192.0.2.7',ttl:300}]}); f.detectChanges();
  el.querySelector<HTMLButtonElement>('button[aria-label="Delete A record www"]')!.click();
  const remove=h.expectOne('/api/panel');
  expect(remove.request.body).toEqual({op:'dns-remove',args:{id:'s1',record:'7'}});
  f.componentRef.setInput('site', { id: 's1', name: 'mine.test' }); f.detectChanges();
  h.expectNone('/api/panel');
  remove.flush({ok:true}); h.expectOne('/api/panel').flush({records:[]}); f.detectChanges();
  expect(el.textContent).toContain('No custom DNS records');
  h.verify();
});
