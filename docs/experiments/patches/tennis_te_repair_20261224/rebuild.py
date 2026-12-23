import sys,sqlite3,time
sys.path.insert(0,'src'); path=sys.argv[1]; assert 'scratch/tennis-te-repair' in path
from pathlib import Path
import tennis_wc.store.db as db
db.get_db_path=lambda: Path(path)
import tennis_wc.model.elo_builder as eb
c=sqlite3.connect(path); c.execute('delete from player_elo_history'); c.commit(); c.close()
t=time.time(); print(path[-6:],eb.build_sackmann_elo(),round(time.time()-t))
