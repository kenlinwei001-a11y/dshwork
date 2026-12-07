#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, pathlib, sys
def validate(d):
 e=[]
 for k in ('schema_version','project','scope','status','claims','unresolved','contrastive','staleness','next_actions'):
  if k not in d: e.append(('E_FIELD_MISSING',k))
 if d.get('status') not in ('complete','needs_followup','blocked'): e.append(('E_SCHEMA','status'))
 if not d.get('claims'): e.append(('E_CLAIM_MISSING','claims'))
 if d.get('status')=='complete' and not d.get('checkpoint'): e.append(('E_CHECKPOINT_MISSING','checkpoint'))
 b=d.get('build') or {}
 if d.get('scope')=='report' and d.get('status')=='complete' and not b.get('ok'): e.append(('E_BUILD_FAILED','build'))
 c=d.get('contrastive') or {}
 for k in ('previous_task','difference','repeat_patterns'):
  if k not in c: e.append(('E_CONTRASTIVE_MISSING','contrastive.'+k))
 for x in (d.get('staleness') or []):
  if not all(x.get(k) for k in ('skill','signal','action')): e.append(('E_STALENESS_ACTION','staleness'))
 return e
if __name__=='__main__':
 p=sys.argv[-1]; d=json.loads(pathlib.Path(p).read_text(encoding='utf-8')); e=validate(d)
 print(json.dumps({'ok':not e,'errors':[{'code':a,'where':b} for a,b in e]},ensure_ascii=False,indent=2)); sys.exit(0 if not e else 1)
