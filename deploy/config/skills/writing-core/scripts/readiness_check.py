#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, pathlib, re, sys
HEX16=re.compile(r'^[0-9a-f]{16}$')
IDS={'R-ARG','R-LEGAL','R-EVIDENCE','R-PID','R-TABLE','R-CONFLICT','R-GAP','R-DELIVERY'}
def validate(d):
 e=[]
 for k in ('schema_version','project','scope','mode','verdict','body_sha256','checks','must_fix','handoff'):
  if k not in d: e.append(('E_FIELD_MISSING',k))
 if d.get('scope') not in ('section','report'): e.append(('E_SCHEMA','scope'))
 if d.get('mode') not in ('pre_audit','pre_delivery'): e.append(('E_SCHEMA','mode'))
 allowed={'pre_audit':{'READY_FOR_AUDIT','NEEDS_FIXES','BLOCKED'},'pre_delivery':{'READY','NEEDS_FIXES','BLOCKED'}}
 if d.get('verdict') not in allowed.get(d.get('mode'),set()): e.append(('E_VERDICT_INVALID','verdict'))
 if not HEX16.match(str(d.get('body_sha256') or '')): e.append(('E_BODY_HASH_MISMATCH','body_sha256'))
 checks=d.get('checks') or []
 if not isinstance(checks,list) or not checks: e.append(('E_SCHEMA','checks'))
 ids={x.get('id') for x in checks if isinstance(x,dict)}
 for x in sorted(IDS-ids): e.append(('E_FIELD_MISSING','check:'+x))
 for x in checks:
  if x.get('status') not in ('pass','fail','not_applicable'): e.append(('E_SCHEMA','check status'))
 mf=d.get('must_fix') or []
 fails=[x.get('id') for x in checks if x.get('status')=='fail']
 if fails and not mf: e.append(('E_MUST_FIX_INCONSISTENT','fail without must_fix'))
 if mf and d.get('verdict') in ('READY','READY_FOR_AUDIT'): e.append(('E_MUST_FIX_INCONSISTENT','ready with must_fix'))
 if d.get('mode')=='pre_delivery' and d.get('audit_ok') is not True: e.append(('E_AUDIT_MISSING','audit_ok'))
 return e
if __name__=='__main__':
 p=sys.argv[-1]; d=json.loads(pathlib.Path(p).read_text(encoding='utf-8')); e=validate(d)
 print(json.dumps({'ok':not e,'errors':[{'code':a,'where':b} for a,b in e]},ensure_ascii=False,indent=2)); sys.exit(0 if not e else 1)
