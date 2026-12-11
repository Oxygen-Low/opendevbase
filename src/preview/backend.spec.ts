import { HttpBackend, HttpClient, provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { PreviewBackend } from './backend';
import type { Snapshot } from '../app/panel';

function mount(query = '') {
  window.history.replaceState(null, '', '/' + query);
  TestBed.configureTestingModule({ providers: [provideHttpClient(), { provide: HttpBackend, useClass: PreviewBackend }] });
  const http = TestBed.inject(HttpClient);
  return <T>(op: string, args = {}) => firstValueFrom(http.post<T>('/api/panel', { op, args }));
}

afterEach(() => window.history.replaceState(null, '', '/'));

it('opens a populated root workspace without sending any network requests or asking for a ticket', async () => {
  const post = mount();
  const data = await post<Snapshot>('status');
  expect(data.actor).toBe('root');
  expect(data.sites.some(s => s.release && s.live)).toBe(true);
  expect(data.sites.some(s => !s.live && s.ns.length === 2)).toBe(true);
  expect(data.users.some(u => u.role === 'user')).toBe(true);
  expect(data.sites.every(s => s.name.endsWith('.test'))).toBe(true);
});

it('simulates a deployment and a promotion in this preview instance only', async () => {
  const post = mount();
  await post('add', { domain: 'field-notes.test' });
  const snapshot = await post<Snapshot>('status');
  const id = snapshot.sites.find(s => s.name === 'field-notes.test')!.id;
  await expect(post('deploy', { id, repo: 'https://github.com/example/site' })).rejects.toMatchObject({status:400});
  await post('activate', {id});
  await post('deploy', {id, repo: 'https://github.com/example/site'});
  await post('create', { name:'odb-sam' });
  await post('role', {name:'odb-sam', role:'admin'});
  const changed = await post<Snapshot>('status');
  expect(changed.sites.find(s => s.id === id)?.release).toBeTruthy();
  expect(changed.users.find(u => u.name === 'odb-sam')?.role).toBe('admin');
  TestBed.resetTestingModule();
  expect((await mount()<Snapshot>('status')).sites).toHaveLength(2);
});

it('shows the tenant view without accounts or administrative actions', async () => {
  const post = mount('?view=user');
  expect(await post('status')).toMatchObject({actor:'odb-river', role:'user', users:[]});
  await expect(post('role', {name:'odb-river',role:'admin'})).rejects.toMatchObject({status:403});
});

it('simulates mail only on a live own preview domain, without credentials or external links',async()=>{
  const post=mount('?view=user');const s=await post<Snapshot>('status');const id=s.sites.find(x=>x.live)!.id;
  await expect(post('mail-create',{id:'foreign',local:'help',password:''})).rejects.toMatchObject({status:403});
  await post('mail-create',{id,local:'help',password:''});
  const r=await post<{url:null;boxes:{address:string}[]}>('mail-list',{id});
  expect(r.url).toBeNull();expect(r.boxes[0].address).toBe('help@'+s.sites.find(x=>x.id===id)!.name);
});

it('simulates owner DNS records only on a live preview domain', async () => {
  const post = mount('?view=user');
  const s = await post<Snapshot>('status');
  const id = s.sites.find(x => x.live)!.id;
  await expect(post('dns-list', { id: 'foreign' })).rejects.toMatchObject({status:403});
  const before = await post<{records:{id:string;name:string}[]}>('dns-list', { id });
  await post('dns-add', { id, name: 'www', type: 'A', content: '192.0.2.7' });
  await expect(post('dns-add', { id, name: '@', type: 'CNAME', content: 'target.test' })).rejects.toMatchObject({status:400});
  const after = await post<{records:{id:string;name:string}[]}>('dns-list', { id });
  expect(before.records).toHaveLength(0);
  expect(after.records).toEqual([{id:'1',name:'www',type:'A',content:'192.0.2.7',ttl:300}]);
  await post('dns-remove', { id, record: after.records[0].id });
  expect((await post<{records:unknown[]}>('dns-list', { id })).records).toEqual([]);
});

it('simulates a Let’s Encrypt certificate only for a live published preview domain', async () => {
  const post = mount('?view=user');
  const s = await post<Snapshot>('status');
  const live = s.sites.find(x => x.live)!, idle = s.sites.find(x => !x.live)!;
  await expect(post('tls-status', { id: 'foreign' })).rejects.toMatchObject({status:403});
  await expect(post('tls-status', { id: idle.id })).rejects.toMatchObject({status:400});
  expect(await post('tls-status', { id: live.id })).toMatchObject({ state: 'secured', issuer: "Let's Encrypt" });
  await post('activate', { id: idle.id });
  expect(await post('tls-status', { id: idle.id })).toMatchObject({ state: 'pending', issuer: null });
  await expect(post('tls-secure', { id: idle.id })).rejects.toMatchObject({status:400});
  await post('deploy', { id: idle.id, repo: 'https://github.com/example/site' });
  expect(await post('tls-secure', { id: idle.id })).toMatchObject({ state: 'secured' });
});

