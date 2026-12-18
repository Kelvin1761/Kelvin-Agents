import json,sys,tempfile,datetime
from pathlib import Path
root=Path.cwd(); sys.path[:0]=[str(root/'Horse_Racing_Dashboard'),str(root/'.agents/skills/nba')]
from backend.services import nba_tracking as t
from types import ModuleType
mod=ModuleType('nba_featured_clv'); mod.annotate=lambda *a,**k:None; mod.summary=lambda *a,**k:None; sys.modules['nba_featured_clv']=mod
with tempfile.TemporaryDirectory() as td:
 p=Path(td); src=p/'analysis'; src.mkdir(); lr=p/'market'; (lr/'ledger').mkdir(parents=True)
 day=datetime.date(2026,10,25); end=datetime.date(2026,12,7); data=Path.home()/'WongChoiData'
 while day<=end:
  d=str(day); folder=data/'Wong Choi NBA Analysis'/f'{d} NBA Analysis'; ledger=data/'NBA_Market_Eval/ledger'/f'{d}.jsonl'
  if folder.exists(): (src/folder.name).symlink_to(folder,target_is_directory=True)
  if ledger.exists(): (lr/'ledger'/ledger.name).symlink_to(ledger)
  day+=datetime.timedelta(days=1)
 t._featured_forward_counts=lambda: {}; t._featured_v2=lambda *a: {}; t._recal_forward=lambda *a: {}; t._bet_return_days=lambda *a: []
 out=t.build_tracking([src],lr,t._firewall(),cache_dir=p/'cache',clv_cache_dir=p/'cache')
 Path('/private/tmp/nba_audit_dec18_results.json').write_text(json.dumps(out))
 print('covered',len(out['covered_dates']),'records',len(out['records']),'featured',len(out['featured_records']),'warnings',out['warnings'])
