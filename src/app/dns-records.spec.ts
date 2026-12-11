import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { DnsRecords } from './dns-records';

it('lists its own site records and adds only name, type and content', () => {
  TestBed.configureTestingModule({imports:[DnsRecords],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(DnsRecords); const h=TestBed.inject(HttpTestingController);
  f.componentRef.setInput('site',{id:'s1',name:'mine.test'}); f.detectChanges();
  const list=h.expectOne('/api/panel'); expect(list.request.body).toEqual({op:'dns-list',args:{id:'s1'}});
  list.flush({records:[{id:'7',name:'www',type:'A',content:'192.0.2.7',ttl:300}]}); f.detectChanges();
  const el:HTMLElement=f.nativeElement; expect(el.textContent).toContain('www');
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
  TestBed.configureTestingModule({imports:[DnsRecords],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(DnsRecords); const h=TestBed.inject(HttpTestingController);
  f.componentRef.setInput('site',{id:'s1',name:'mine.test'}); f.detectChanges();
  h.expectOne('/api/panel').flush({records:[{id:'7',name:'www',type:'A',content:'192.0.2.7',ttl:300}]}); f.detectChanges();
  const el:HTMLElement=f.nativeElement;
  el.querySelector<HTMLButtonElement>('button[aria-label="Delete A record www"]')!.click();
  const remove=h.expectOne('/api/panel');
  expect(remove.request.body).toEqual({op:'dns-remove',args:{id:'s1',record:'7'}});
  remove.flush({ok:true}); h.expectOne('/api/panel').flush({records:[]}); f.detectChanges();
  expect(el.textContent).toContain('No custom DNS records');
  h.verify();
});