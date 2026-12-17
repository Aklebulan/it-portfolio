"""Offline disposable PostgreSQL and mocked-provider duplicate-risk probe.
Never connects to hosted services or sends notifications.
"""
import os, subprocess, tempfile, sys
from pathlib import Path
from unittest.mock import patch

ROOT=Path('/home/daytona/workspace/steady-push-timeout-fix-20261217')
sys.path.insert(0,str(ROOT))
from reminder_dispatcher import worker

class SimulatedStore:
    def __init__(self, commit_before_lost_ack):
        self.state='pending'; self.sends=0; self.finishes=0; self.commit=commit_before_lost_ack
    def enqueue(self): pass
    def claim(self,limit):
        if self.state not in ('pending','retry'): return []
        self.state='leased'; return [{'id':'test-job','lease_token':'test-lease'}]
    def prepare(self,jid,token): return {'subscription': {'dummy':True}}
    def finish(self,jid,token):
        self.finishes+=1
        if self.finishes==1:
            if self.commit: self.state='sent'
            raise worker.RpcError('simulated acknowledgement loss')
        self.state='sent'; return True
    def fail(self,jid,token,kind,permanent,revoke):
        if self.state!='leased': return 'stale_lease'
        self.state='retry'; return 'retry'

settings=worker.Settings('https://example.invalid','test','test','test')
for committed in (False,True):
    store=SimulatedStore(committed)
    def simulated_provider(*args, **kwargs): store.sends+=1
    with patch.object(worker,'send_web_push_bounded',side_effect=simulated_provider):
        first=worker.run_once(settings,store)
        second=worker.run_once(settings,store)
    assert store.sends == (1 if committed else 2), (committed,store.sends)
    assert store.state=='sent'
    print(f'PASS mocked provider: finish_committed_before_response_loss={committed}; provider_accepts={store.sends}; final_state={store.state}; first={first}; second={second}')

PG=Path('/usr/lib/postgresql/17/bin')
with tempfile.TemporaryDirectory(prefix='steady_duplicate_probe_') as temp:
    t=Path(temp); data=t/'data'; sock=t/'sock'; sock.mkdir()
    def run(args, **kw): return subprocess.run(args,check=True,capture_output=True,text=True,timeout=45,**kw)
    run([str(PG/'initdb'),'-D',str(data),'--no-locale','--encoding=UTF8','--auth-local=trust','--auth-host=reject'])
    port='55479'
    run([str(PG/'pg_ctl'),'-D',str(data),'-l',str(t/'pg.log'),'-o',f"-k {sock} -p {port} -c listen_addresses=''",'-w','start'])
    try:
        psql=[str(PG/'psql'),'-X','-v','ON_ERROR_STOP=1','-h',str(sock),'-p',port,'-U',os.environ.get('USER','daytona'),'-d','postgres']
        setup='''create role anon nologin; create role authenticated nologin; create role service_role nologin;
create schema auth; create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$ select null::uuid $$;
create table public.tasks(id uuid primary key,user_id uuid not null,title text not null,created_at timestamptz default now(),deadline timestamptz not null,completed_at timestamptz);
'''
        run(psql,input=setup)
        run(psql+['-f',str(ROOT/'supabase/migrations/202612140002_phone_web_push.sql')])
        run(psql+['-f',str(ROOT/'supabase/migrations/202612170001_prepare_reminder_delivery_owner_guard.sql')])
        sql='''
insert into auth.users values ('00000000-0000-0000-0000-000000000001');
insert into public.tasks(id,user_id,title,deadline) values ('10000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000001','dummy',now()-interval '1 day');
insert into public.reminder_push_subscriptions(id,user_id,endpoint,p256dh,auth_secret) values ('40000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000001','https://fcm.googleapis.com/fcm/send/example',repeat('A',50),repeat('B',20));
do $$ declare n bigint; oldtoken uuid; newtoken uuid; job uuid; oldfinish boolean; item jsonb; begin
 n:=public.enqueue_due_reminders(); if n<>1 then raise exception 'first enqueue %',n; end if;
 n:=public.enqueue_due_reminders(); if n<>0 then raise exception 'duplicate enqueue %',n; end if;
 update public.reminder_outbox set state='sent',updated_at=now()-interval '31 days';
 n:=public.enqueue_due_reminders(); if n<>0 or exists(select 1 from public.reminder_outbox) then raise exception 'retention cleanup mismatch'; end if;
 n:=public.enqueue_due_reminders(); if n<>1 then raise exception 're-enqueue after retention %',n; end if;
 raise notice 'PASS sent retention: overdue task was re-enqueued on the next tick';
 update public.reminder_outbox set state='dead',updated_at=now()-interval '91 days';
 n:=public.enqueue_due_reminders(); if n<>0 or exists(select 1 from public.reminder_outbox) then raise exception 'dead retention cleanup mismatch'; end if;
 n:=public.enqueue_due_reminders(); if n<>1 then raise exception 'dead re-enqueue %',n; end if;
 raise notice 'PASS dead retention: overdue task was re-enqueued on the next tick';
 select id,lease_token into job,oldtoken from public.claim_reminder_jobs(1);
 item:=public.prepare_reminder_delivery(job,oldtoken); if item is null then raise exception 'first prepare failed'; end if;
 update public.reminder_outbox set lease_expires_at=now()-interval '1 second' where id=job;
 select lease_token into newtoken from public.claim_reminder_jobs(1);
 oldfinish:=public.finish_reminder_delivery(job,oldtoken);
 item:=public.prepare_reminder_delivery(job,newtoken);
 if oldfinish is distinct from false or item is null or newtoken=oldtoken then raise exception 'lease reclaim mismatch'; end if;
 raise notice 'PASS stale lease: first worker cannot finish; second worker can prepare the same job';
end $$;
'''
        r=run(psql,input=sql); print(r.stdout); print(r.stderr)
    finally:
        run([str(PG/'pg_ctl'),'-D',str(data),'-m','immediate','-w','stop'])
print('PASS: all tests offline; disposable socket-only database stopped and removed')
