import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Webmail } from './webmail';
import { PREVIEW_MODE } from './preview-mode';

it('posts only the selected live site id and clears the mailbox password before readback', () => {
  TestBed.configureTestingModule({imports:[Webmail],providers:[provideHttpClient(),provideHttpClientTesting()]});
  const f=TestBed.createComponent(Webmail); const h=TestBed.inject(HttpTestingController);
  const s={id:'s1',name:'mine.test',live:1,ns:[],release:null};
  f.componentRef.setInput('sites',[s,{...s,id:'s2',name:'waiting.test',live:0}]); f.detectChanges();
  const listed={enabled:true,url:'https://webmail.edge.test/',boxes:[]};
  const list=h.expectOne('/api/panel'); expect(list.request.body).toEqual({op:'mail-list',args:{id:'s1'}}); list.flush(listed); f.detectChanges();
  const el:HTMLElement=f.nativeElement; expect(el.querySelectorAll('option').length).toBe(1);
  const local=el.querySelector<HTMLInputElement>('[name=local]')!, pw=el.querySelector<HTMLInputElement>('[name=mailpass]')!;
  local.value='help'; pw.value='test-fixture-secret!'; el.querySelector('form')!.dispatchEvent(new Event('submit',{cancelable:true}));
  const create=h.expectOne('/api/panel'); expect(create.request.body).toEqual({op:'mail-create',args:{id:'s1',local:'help',password:'test-fixture-secret!'}});
  expect(pw.value).toBe(''); expect(create.request.headers.get('X-ODB-Panel')).toBe('1'); create.flush({ok:true});
  h.expectOne('/api/panel').flush({...listed,boxes:[{address:'help@mine.test',state:'ready'}]}); f.detectChanges();
  expect(el.textContent).toContain('help@mine.test'); expect(el.querySelector('a')?.href).toBe(listed.url); h.verify();
});
it('makes preview credentials impossible and never offers a live webmail link', () => {
  TestBed.configureTestingModule({imports:[Webmail],providers:[provideHttpClient(),provideHttpClientTesting(),
    {provide:PREVIEW_MODE,useValue:true}]});
  const f=TestBed.createComponent(Webmail); const h=TestBed.inject(HttpTestingController);
  f.componentRef.setInput('sites',[{id:'s1',name:'mine.test',live:1,ns:[],release:null}]); f.detectChanges();
  h.expectOne('/api/panel').flush({enabled:true,url:null,boxes:[]}); f.detectChanges();
  const el:HTMLElement=f.nativeElement; const pass=el.querySelector<HTMLInputElement>('[name=mailpass]')!;
  expect(pass.disabled).toBe(true);
  expect(pass.placeholder).toContain('Not collected');
  expect(el.querySelector('a[href^="https://webmail"]')).toBeNull();
  el.querySelector<HTMLInputElement>('[name=local]')!.value='help';
  el.querySelector('form')!.dispatchEvent(new Event('submit',{cancelable:true}));
  const create=h.expectOne('/api/panel');
  expect(create.request.body.args).toEqual({id:'s1',local:'help',password:''});
  create.flush({ok:true}); h.expectOne('/api/panel').flush({enabled:true,url:null,boxes:[{address:'help@mine.test',state:'ready'}]}); f.detectChanges();
  expect(el.textContent).toContain('help@mine.test'); h.verify();
});
