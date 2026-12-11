import { HttpBackend, HttpErrorResponse, HttpRequest, HttpResponse } from '@angular/common/http';
import { DOCUMENT, inject, Injectable } from '@angular/core';
import { of, throwError } from 'rxjs';
import type { Snapshot } from '../app/panel';

function site(slug: string, live: boolean) {
  return {
    id: slug, name: `${slug}.test`, live: Number(live), release: live ? 'preview-release' : null,
    ns: [`${slug}.a.ns.preview.test`, `${slug}.b.ns.preview.test`],
  };
}

// Only the preview entry point installs this transport. There is no next handler,
// cookie, network client, browser storage or connection to the production broker.
@Injectable()
export class PreviewBackend extends HttpBackend {
  private readonly tenant = new URL(inject(DOCUMENT).URL).searchParams.get('view') === 'user';
  private readonly data: Snapshot = {
    actor: this.tenant ? 'odb-river' : 'root', role: this.tenant ? 'user' : 'admin',
    users: this.tenant ? [] : [{ name: 'odb-river', role: 'user' }, { name: 'odb-morgan', role: 'admin' }],
    sites: [site(this.tenant ? 'river-journal' : 'northstar-studio', true), site('meadow-catalog', false)],
  };

  private readonly boxes=new Map<string,{address:string;state:'ready'}[]>();
  private readonly records=new Map<string,{id:string;name:string;type:string;content:string;ttl:number}[]>();
  private nextRecord=1;

  override handle(req: HttpRequest<unknown>) {
    if (req.method === 'GET' && req.url === '/api/health') {
      return of(new HttpResponse({ body: { status: 'preview', time: new Date().toISOString() } }));
    }
    const fail = (message: string, status = 400) => throwError(() => new HttpErrorResponse({ status, error: { error: message } }));
    if (req.method !== 'POST' || req.url !== '/api/panel') return fail('No live API in preview.', 404);
    const { op, args = {} } = (req.body ?? {}) as { op?: string; args?: Record<string, string> };
    const ok = () => of(new HttpResponse({ body: { ok: true } }));
    if (op === 'status') return of(new HttpResponse({ body: structuredClone(this.data) }));
    if(op==='mail-list'||op==='mail-create'){
      const s=this.data.sites.find(v=>v.id===args['id']); if(!s)return fail('not your site',403);
      const boxes=this.boxes.get(s.id)??[];
      if(op==='mail-list')return of(new HttpResponse({body:{enabled:true,url:null,boxes:structuredClone(boxes)}}));
      if(!s.live)return fail('activate DNS first'); const local=(args['local']??'').toLowerCase();
      if(args['password']!==''||local.length>64||!/^([a-z0-9]+[._-])*[a-z0-9]+$/.test(local))return fail('use a sample local name, no password');
      const address=local+'@'+s.name;if(boxes.length>=25||boxes.some(b=>b.address===address))return fail('mailbox exists or quota reached');
      this.boxes.set(s.id,[...boxes,{address,state:'ready'}]);return ok();
    }
    if(op==='dns-list'||op==='dns-add'||op==='dns-remove'){
      const s=this.data.sites.find(v=>v.id===args['id']); if(!s)return fail('not your site',403);
      const records=this.records.get(s.id)??[];
      if(op==='dns-list')return of(new HttpResponse({body:{records:structuredClone(records)}}));
      if(!s.live)return fail('activate DNS first');
      if(op==='dns-add'){
        const type=args['type']??''; const name=(args['name']??'').trim().toLowerCase(); const value=(args['content']??'').trim();
        if(!['A','AAAA','CNAME','TXT','MX','SRV','CAA'].includes(type))return fail('unsupported record type');
        if(type==='CNAME'&&(name===''||name==='@'))return fail('a CNAME cannot be the zone apex');
        if(name.length>200||value.length===0||value.length>1024)return fail('invalid record content');
        if(records.length>=100)return fail('DNS record limit reached');
        this.records.set(s.id,[...records,{id:String(this.nextRecord++),name:name||'@',type,content:value,ttl:300}]);
        return ok();
      }
      if(!records.some(r=>r.id===args['record']))return fail('unknown record');
      this.records.set(s.id,records.filter(r=>r.id!==args['record'])); return ok();
    }
    if(op==='tls-status'||op==='tls-secure'){
      const s=this.data.sites.find(v=>v.id===args['id']); if(!s)return fail('not your site',403);
      if(!s.live)return fail('activate DNS first');
      if(op==='tls-secure'&&!s.release)return fail('publish a release before requesting a certificate');
      return of(new HttpResponse({body:s.release
        ?{state:'secured',issuer:"Let's Encrypt",expires:Math.floor(Date.now()/1000)+88*86400,days:88}
        :{state:'pending',issuer:null,expires:null,days:null}}));
    }
    if (op === 'add') {
      const domain = (args['domain'] || '').toLowerCase();
      if (!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.test$/.test(domain)) return fail('Use a sample domain ending in .test, such as field-notes.test.');
      if (!this.data.sites.some(s => s.name === domain)) this.data.sites.push(site(domain.slice(0, -5), false));
      return ok();
    }
    if (op === 'activate' || op === 'deploy') {
      const target = this.data.sites.find(s => s.id === args['id']);
      if (!target) return fail('Unknown preview domain.');
      if (op === 'activate') target.live = 1;
      else {
        if (!target.live || !/^https:\/\/github\.com\/[\w-]+\/[\w.-]+$/.test(args['repo'] ?? '')) return fail('Activate DNS and use a sample GitHub HTTPS URL.');
        target.release = 'preview-release';
      }
      return ok();
    }
    if (op === 'create' || op === 'role') {
      if (this.tenant) return fail('Administrator preview only.', 403);
      const name = args['name'];
      const user = this.data.users.find(u => u.name === name);
      if (op === 'create') {
        if (user || !/^odb-[a-z][a-z0-9]{0,19}$/.test(name ?? '')) return fail('Choose an unused demo username starting with odb-.');
        this.data.users.push({ name, role: 'user' });
      } else {
        const role = args['role'];
        if (!user || (role !== 'user' && role !== 'admin')) return fail('Unknown preview role or account.');
        user.role = role;
      }
      return ok();
    }
    return fail('Unavailable in preview.');
  }
}
